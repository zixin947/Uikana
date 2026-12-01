import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.dependencies import (
    get_ai_service_client,
    get_mcp_service,
    get_rag_service,
    get_settings_service,
    get_store,
)
from app.errors import ApiError
from app.schemas.chat import ChatMessageIn, ChatStreamIn
from app.schemas.context_compression import ContextBudgetInternalOut
from app.schemas.conversations import ContextLength
from app.services.agent_readiness import AgentReadiness
from app.services.agent_runtime import (
    AgentRuntimeService,
    mark_run_terminal_in_store,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.attachments import AttachmentsService
from app.services.chat_history import ChatHistoryService
from app.services.context_compression import ContextCompressionService
from app.services.extension_installer import ExtensionInstallService
from app.services.extension_snapshot import ExtensionSnapshotService
from app.services.host_operations import iter_ai_events_with_host_operations
from app.services.keychain import KeychainError
from app.services.mcp import McpService
from app.services.rag import RagService
from app.services.settings import SettingsService
from app.sse import encode_sse
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])
logger = logging.getLogger(__name__)
PROTECTED_BUDGET_MESSAGE = (
    "关键上下文超过模型容量，请减少附件或输入，或选择更大上下文模型后重试。"
)


async def check_chat_budget(
    ai_client: AiServiceClient, payload: dict[str, Any]
) -> ContextBudgetInternalOut | None:
    try:
        budget = await ai_client.check_context_budget(payload)
    except AiServiceError as error:
        if not error.request_not_sent:
            raise
        # 服务尚不可达时，后续请求仍受 AI 最终预算门保护。
        return None
    if not budget.fits:
        raise ApiError(
            409, "context_protected_budget_exceeded", PROTECTED_BUDGET_MESSAGE
        )
    return budget


@router.post("/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamIn,
    settings_service: SettingsService = Depends(get_settings_service),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    store: LocalStore = Depends(get_store),
    rag_service: RagService = Depends(get_rag_service),
    mcp_service: McpService = Depends(get_mcp_service),
) -> StreamingResponse:
    if request.skill_ids:
        await ExtensionSnapshotService(store, mcp_service).build_snapshot(
            conversation_id=request.conversation_id,
            selected_skill_ids=request.skill_ids,
        )

    async def stream_events() -> AsyncIterator[bytes]:
        run_id = None
        readiness = None
        rag_enabled_for_request = False
        rag_terminal_seen = False
        rag_completed_pending = False
        stream_done = False
        rag_request_id: str | None = None
        rag_preflight_degraded: dict[str, object] | None = None
        target_user_message_id: str | None = None
        plan_deltas: list[str] = []
        compression_preflight_events: list[dict[str, object]] = []
        compression_service: ContextCompressionService | None = None
        protected: dict[str, ChatMessageIn] = {}
        initial_context: dict[str, Any] | None = None
        try:
            if request.conversation_id is not None:
                await rag_service.clear_pending_citations(request.conversation_id)
            settings, api_key = await asyncio.gather(
                settings_service.load_file(),
                settings_service.get_api_key(),
            )
            if not api_key:
                yield encode_sse("message", {"role": "assistant"})
                yield encode_sse(
                    "error",
                    {"code": "api_key_required", "message": "请先保存 API Key。"},
                )
                return

            chat_messages = request.messages
            runtime_context: dict[str, str | None] | None = None
            if request.conversation_id:
                chat_history = ChatHistoryService(store)
                context_length, latest_divider_message_id = (
                    await chat_history.get_context_controls(request.conversation_id)
                )
                runtime_context = await chat_history.get_agent_runtime_context(
                    request.conversation_id
                )
                compression_service = ContextCompressionService(
                    store, ai_client, settings_service, rag_service
                )
                initial_context = await compression_service.active_runtime_payload(
                    request.conversation_id
                )
                protected = await compression_service.chat_protected_messages(
                    request.conversation_id
                )
                original_messages = trim_messages_after_divider(
                    chat_messages, latest_divider_message_id
                )
                chat_messages = trim_messages_by_user_turns(
                    original_messages, context_length
                )

            messages = [message.model_dump(exclude={"id"}) for message in chat_messages]
            collaboration_mode = request.collaboration_mode
            goal_text = request.goal_text.strip() if request.goal_text else None
            source_user_message_id = last_user_message_id(chat_messages)
            attachment_context: str | None = None
            plan_system_message: dict[str, str] | None = None
            if request.attachment_ids:
                attachment_context = await build_attachment_context(
                    AttachmentsService(store),
                    request.attachment_ids,
                )
            if (
                request.conversation_id is not None
                and request.plan_id
                and collaboration_mode != "plan"
            ):
                plan_context = await ChatHistoryService(store).confirmed_plan_context(
                    request.conversation_id,
                    request.plan_id,
                )
                plan_system_message = {
                    "role": "system",
                    "content": (
                        "用户已经确认以下计划。本轮必须按该计划执行；如计划与当前上下文冲突，"
                        "先说明冲突并请求用户确认，不要擅自扩大范围。\n\n"
                        f"{plan_context}"
                    ),
                }
                messages = [plan_system_message, *messages]

            payload = {
                "apiKey": api_key,
                "baseUrl": settings.base_url,
                "model": settings.model,
                "temperature": settings.temperature,
                "messages": messages,
            }
            if collaboration_mode != "chat":
                payload["collaborationMode"] = collaboration_mode
            if goal_text:
                payload["goalText"] = goal_text
            if request.conversation_id is not None:
                payload["conversationId"] = request.conversation_id
                rag_request_id = f"ragreq_{uuid4().hex}"
                target_user_message_id = last_user_message_id(chat_messages)
                try:
                    rag_payload = await rag_service.conversation_chat_rag(
                        request.conversation_id,
                        disabled=request.rag_mode == "disabled",
                        request_id=rag_request_id,
                    )
                except ApiError as error:
                    if error.code not in {
                        "rag_embedding_not_configured",
                        "rag_service_unavailable",
                    }:
                        raise
                    rag_payload = None
                    rag_preflight_degraded = rag_service.chat_runtime_degraded(
                        rag_request_id,
                        error.code,
                    )
                if rag_payload is not None:
                    payload["rag"] = rag_payload
                    rag_enabled_for_request = True
                    await rag_service.begin_citation_request(
                        request.conversation_id,
                        request_id=rag_request_id,
                        target_user_message_id=target_user_message_id,
                    )
            if runtime_context is not None:
                effective_collaboration_mode = collaboration_mode
                if (
                    collaboration_mode == "chat"
                    and runtime_context.get("collaborationMode") == "goal"
                ):
                    effective_collaboration_mode = "goal"
                if not goal_text and runtime_context.get("goalText"):
                    payload["goalText"] = runtime_context.get("goalText")
                if runtime_context.get("goalStatus"):
                    payload["goalStatus"] = runtime_context.get("goalStatus")
                payload.update(runtime_context)
                if effective_collaboration_mode != "chat":
                    payload["collaborationMode"] = effective_collaboration_mode
                else:
                    payload.pop("collaborationMode", None)
                if goal_text:
                    payload["goalText"] = goal_text
                if (
                    payload.get("collaborationMode") == "goal"
                    and request.conversation_id is not None
                ):
                    active_goal = await ChatHistoryService(store).get_active_goal(
                        request.conversation_id,
                    )
                    if active_goal is not None:
                        payload["goalState"] = active_goal.model_dump(
                            mode="json",
                            by_alias=True,
                        )
                extensions_payload: dict[str, object] | None = None
                try:
                    snapshot = await ExtensionSnapshotService(
                        store,
                        mcp_service,
                    ).build_snapshot(
                        conversation_id=request.conversation_id,
                        selected_skill_ids=request.skill_ids,
                    )
                    extensions_payload = snapshot.model_dump(
                        mode="json",
                        by_alias=True,
                    )
                except ApiError as error:
                    if request.skill_ids:
                        raise
                    yield encode_sse(
                        "message",
                        {
                            "kind": "extensions_degraded",
                            "code": error.code,
                            "message": "扩展快照暂不可用，本次已继续普通聊天。",
                        },
                    )
                conversation_id = request.conversation_id
                if conversation_id is None:
                    raise ApiError(400, "conversation_required", "会话不存在。")
                assert compression_service is not None
                has_extensions = extensions_payload is not None and any(
                    extensions_payload.get(key)
                    for key in ("skills", "mcpServers", "degradedReasons")
                )
                should_start_run = bool(runtime_context.get("workspacePath")) or (
                    has_extensions
                )
                if should_start_run:
                    runtime_service = AgentRuntimeService(store, ai_client)
                    payload["agentLoopProtocol"] = 1
                    payload["permissionRules"] = (
                        await runtime_service.runtime_permission_rules(conversation_id)
                    )
                    if has_extensions:
                        payload["extensions"] = extensions_payload

                def assemble(
                    context: dict[str, Any] | None, *, degraded: bool = False
                ) -> None:
                    selected = chat_messages
                    if degraded:
                        selected = trim_messages_by_user_turns(selected, 10)
                    elif context is not None:
                        selected = trim_messages_for_snapshot(selected, context)
                    wire_messages, indexes = protected_chat_messages(
                        original_messages, selected, protected
                    )
                    if attachment_context is not None:
                        wire_messages = append_context_to_last_user_message(
                            wire_messages, attachment_context
                        )
                    if plan_system_message is not None:
                        wire_messages.insert(0, plan_system_message)
                        indexes = [0, *(index + 1 for index in indexes)]
                    payload["messages"] = wire_messages
                    if indexes:
                        payload["contextProtection"] = {
                            "protectedMessageIndexes": indexes
                        }
                    else:
                        payload.pop("contextProtection", None)
                    if context is not None:
                        payload["contextCompression"] = context
                    else:
                        payload.pop("contextCompression", None)

                embedding = (
                    await rag_service.conversation_memory_embedding()
                    if initial_context is not None
                    else None
                )
                if initial_context is not None and embedding is not None:
                    initial_context["embedding"] = embedding.wire()
                assemble(initial_context)
                budget = await check_chat_budget(ai_client, payload)
                try:
                    (
                        compression_preflight_events,
                        context_compression_payload,
                    ) = await compression_service.prepare_chat(
                        conversation_id,
                        model=settings.model,
                        base_url=settings.base_url,
                        api_key=api_key,
                        budget_estimate=budget.estimate if budget else None,
                    )
                except (ApiError, AiServiceError):
                    context_compression_payload = (
                        await compression_service.active_runtime_payload(
                            conversation_id
                        )
                    )
                    compression_preflight_events = [
                        {
                            "kind": "context_compaction_degraded",
                            "compressionId": f"ctxc_degraded_{uuid4().hex}",
                            "code": "context_compaction_service_unavailable",
                            "message": (
                                "上下文压缩暂不可用，本轮已使用安全滑动窗口继续。"
                            ),
                            "fallback": "sliding_window",
                        }
                    ]
                compression_degraded = any(
                    event.get("kind") == "context_compaction_degraded"
                    for event in compression_preflight_events
                )
                if context_compression_payload is not None:
                    if initial_context is None:
                        embedding = await rag_service.conversation_memory_embedding()
                    if embedding is not None:
                        context_compression_payload["embedding"] = embedding.wire()
                if (
                    context_compression_payload != initial_context
                    or compression_degraded
                ):
                    protected = await compression_service.chat_protected_messages(
                        conversation_id
                    )
                    assemble(context_compression_payload, degraded=compression_degraded)
                    await check_chat_budget(ai_client, payload)
                if should_start_run:
                    run_id = uuid4()
                    store.active_agent_streams.add(str(run_id))
                    await runtime_service.create_agent_run_record(
                        conversation_id,
                        model=settings.model,
                        trigger_message_id=last_user_message_id(chat_messages),
                        run_id=run_id,
                    )
                    payload["runId"] = str(run_id)
                    readiness = AgentReadiness(store, str(run_id), conversation_id)
            else:
                if attachment_context is not None:
                    payload["messages"] = append_context_to_last_user_message(
                        messages, attachment_context
                    )
                await check_chat_budget(ai_client, payload)

            for compression_event in compression_preflight_events:
                yield encode_sse("message", compression_event)

            if rag_preflight_degraded is not None:
                yield encode_sse("message", rag_preflight_degraded)

            async for event, ai_payload in iter_ai_events_with_host_operations(
                ai_client.stream_chat(payload),
                ai_client=ai_client,
                store=store,
                mcp_service=mcp_service,
                selected_skill_ids=request.skill_ids,
                readiness=readiness,
            ):
                rag_kind = ai_payload.get("kind") if event == "message" else None
                if rag_kind == "_context_memory_degraded":
                    if compression_service is not None and request.conversation_id:
                        public = await compression_service.consume_memory_degraded(
                            request.conversation_id, ai_payload
                        )
                        if public is not None:
                            yield encode_sse("message", public)
                    continue
                if (
                    event == "message"
                    and ai_payload.get("kind") == "extension_install_requested"
                    and run_id is not None
                ):
                    forwarded = await ExtensionInstallService(
                        store,
                        mcp_service,
                    ).handle_ai_request(
                        ai_payload,
                        default_run_id=run_id,
                        default_conversation_id=request.conversation_id,
                    )
                    for forwarded_event, forwarded_payload in forwarded:
                        yield encode_sse(forwarded_event, forwarded_payload)
                    continue
                if (
                    event == "message"
                    and ai_payload.get("kind") == "goal_state"
                    and request.conversation_id is not None
                ):
                    goal = await ChatHistoryService(store).persist_goal_state(
                        request.conversation_id,
                        ai_payload,
                    )
                    ai_payload = {
                        **ai_payload,
                        "goal": goal.model_dump(mode="json", by_alias=True),
                    }
                if (
                    rag_kind
                    in {
                        "rag_retrieval_started",
                        "rag_retrieval_completed",
                        "rag_retrieval_degraded",
                    }
                    and not rag_enabled_for_request
                ):
                    continue
                if rag_kind in {
                    "rag_retrieval_completed",
                    "rag_retrieval_degraded",
                }:
                    if rag_terminal_seen:
                        continue
                    rag_terminal_seen = True
                if rag_kind in {
                    "rag_retrieval_started",
                    "rag_retrieval_completed",
                    "rag_retrieval_degraded",
                }:
                    ai_payload = await rag_service.sanitize_rag_message(
                        ai_payload,
                        conversation_id=request.conversation_id,
                        expected_request_id=rag_request_id,
                        target_user_message_id=target_user_message_id,
                    )
                    rag_completed_pending = (
                        ai_payload.get("kind") == "rag_retrieval_completed"
                        and ai_payload.get("used") is True
                    )
                if event in {"error", "abort"}:
                    rag_completed_pending = False
                if event == "done":
                    stream_done = True
                    if (
                        request.conversation_id is not None
                        and ai_payload.get("status") == "goal_waiting_confirmation"
                    ):
                        await ChatHistoryService(store).set_goal_status(
                            request.conversation_id,
                            "waiting_confirmation",
                        )
                    if (
                        request.conversation_id is not None
                        and ai_payload.get("status") == "plan_ready"
                    ):
                        plan = await ChatHistoryService(store).create_plan(
                            request.conversation_id,
                            source_message_id=source_user_message_id,
                            content_markdown="".join(plan_deltas),
                        )
                        yield encode_sse(
                            "message",
                            {
                                "kind": "plan_proposed",
                                "plan": plan.model_dump(
                                    mode="json",
                                    by_alias=True,
                                ),
                            },
                        )
                        ai_payload = {
                            **ai_payload,
                            "planId": plan.id,
                            "status": "plan_ready",
                        }
                if event == "delta" and ai_payload.get("delta"):
                    plan_deltas.append(str(ai_payload.get("delta")))
                if run_id is not None:
                    forwarded = await AgentRuntimeService(
                        store,
                        ai_client,
                    ).process_ai_sse_event(
                        event,
                        ai_payload,
                        default_run_id=run_id,
                        default_conversation_id=request.conversation_id,
                    )
                    for forwarded_event, forwarded_payload in forwarded:
                        yield encode_sse(forwarded_event, forwarded_payload)
                else:
                    yield encode_sse(event, ai_payload)
        except asyncio.CancelledError:
            await asyncio.shield(
                mark_run_terminal_in_store(
                    store,
                    run_id,
                    "cancelled",
                )
            )
            raise
        except KeychainError as error:
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {"code": "settings_storage_error", "message": str(error)},
            )
        except AiServiceError as error:
            if readiness is not None and await readiness.ticket() is not None:
                if error.status_code in {404, 410}:
                    await mark_run_terminal_in_store(store, run_id, "interrupted")
                yield encode_sse(
                    "error",
                    {
                        "code": "agent_completion_conflict",
                        "message": "完成复核未确认。",
                    },
                )
                return
            if run_id is not None:
                await AgentRuntimeService(store).mark_run_failed(
                    run_id,
                    str(error),
                )
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {
                    "code": error.code,
                    "message": str(error),
                },
            )
        except ValueError:
            if run_id is not None:
                await AgentRuntimeService(store).mark_run_failed(
                    run_id, "AI 返回了无效事件。"
                )
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {"code": "ai_service_error", "message": "AI 编排服务返回了无效事件。"},
            )
        except ApiError as error:
            if run_id is not None:
                await asyncio.shield(
                    mark_run_terminal_in_store(
                        store,
                        run_id,
                        (
                            "interrupted"
                            if error.code == "agent_run_interrupted"
                            else "failed"
                        ),
                        reason=error.message,
                    )
                )
            if error.code == "file_change_persistence_failed":
                yield encode_sse(
                    "message",
                    {
                        "kind": "service_recovery_required",
                        "code": "file_change_persistence_failed",
                        "runId": str(run_id) if run_id is not None else None,
                    },
                )
            else:
                yield encode_sse("message", {"role": "assistant"})
                yield encode_sse(
                    "error",
                    {
                        "code": error.code,
                        "message": error.message,
                        "detail": error.detail,
                    },
                )
        except Exception as error:
            logger.error("聊天流处理失败（类型=%s）", type(error).__name__)
            if run_id is not None:
                await asyncio.shield(
                    mark_run_terminal_in_store(
                        store,
                        run_id,
                        "failed",
                        reason="聊天运行失败。",
                    )
                )
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {"code": "chat_stream_failed", "message": "聊天运行失败。"},
            )
        finally:
            if run_id is not None:
                store.active_agent_streams.discard(str(run_id))
            if request.conversation_id is not None and not (
                stream_done and rag_completed_pending
            ):
                await asyncio.shield(
                    rag_service.clear_pending_citations(request.conversation_id)
                )

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def protected_chat_messages(
    originals: list[ChatMessageIn],
    selected: list[ChatMessageIn],
    protected: dict[str, ChatMessageIn],
) -> tuple[list[dict[str, str]], list[int]]:
    selected_objects = {id(item) for item in selected}
    latest_user = next(
        (item for item in reversed(originals) if item.role == "user"), None
    )
    request_ids = {
        item.id
        for item in originals
        if item is not latest_user or item.id is None or protected.get(item.id) == item
    }
    # 客户端上下文窗口可能已经省略了关键原文，从事实记录补回。
    retained = [item for key, item in protected.items() if key not in request_ids]
    for item in originals:
        if (
            id(item) in selected_objects
            or item is latest_user
            or item.role == "system"
            or item.id in protected
        ):
            retained.append(
                protected.get(item.id, item)
                if item.id is not None and item is not latest_user
                else item
            )
    return (
        [item.model_dump(exclude={"id"}) for item in retained],
        [
            index
            for index, item in enumerate(retained)
            if item.id in protected or item.role == "system" or item is latest_user
        ],
    )


def trim_messages_for_context(
    chat_messages: list[ChatMessageIn],
    context_length: ContextLength,
    latest_divider_message_id: str | None,
) -> list[ChatMessageIn]:
    messages = trim_messages_after_divider(chat_messages, latest_divider_message_id)
    return trim_messages_by_user_turns(messages, context_length)


def trim_messages_for_snapshot(
    chat_messages: list[ChatMessageIn],
    runtime: dict[str, object],
) -> list[ChatMessageIn]:
    snapshot = runtime.get("snapshot")
    if not isinstance(snapshot, dict):
        return chat_messages
    coverage = snapshot.get("coverage")
    retention = snapshot.get("retention")
    if not isinstance(coverage, dict) or not isinstance(retention, dict):
        return chat_messages
    through_message_id = coverage.get("throughMessageId")
    if not isinstance(through_message_id, str):
        return chat_messages
    through_index = next(
        (
            index
            for index, message in enumerate(chat_messages)
            if message.id == through_message_id
        ),
        None,
    )
    if through_index is None:
        return chat_messages
    keep_ids = {
        value
        for key in ("recentRawMessageIds", "keyMessageIds")
        for value in retention.get(key, [])
        if isinstance(value, str)
    }
    filtered = [
        message
        for index, message in enumerate(chat_messages)
        if index > through_index or message.id in keep_ids
    ]
    return filtered or chat_messages[-1:]


def last_user_message_id(chat_messages: list[ChatMessageIn]) -> str | None:
    for message in reversed(chat_messages):
        if message.role == "user":
            return message.id
    return None


def trim_messages_after_divider(
    chat_messages: list[ChatMessageIn],
    latest_divider_message_id: str | None,
) -> list[ChatMessageIn]:
    if latest_divider_message_id is None:
        return chat_messages

    for index in range(len(chat_messages) - 1, -1, -1):
        if chat_messages[index].id == latest_divider_message_id:
            return chat_messages[index + 1 :] or chat_messages[-1:]
    return chat_messages


def trim_messages_by_user_turns(
    chat_messages: list[ChatMessageIn],
    context_length: ContextLength,
) -> list[ChatMessageIn]:
    if context_length == "infinite":
        return chat_messages

    user_indexes = [
        index for index, message in enumerate(chat_messages) if message.role == "user"
    ]
    if not user_indexes:
        return chat_messages

    keep_user_turns = int(context_length)
    if keep_user_turns == 0:
        start_index = user_indexes[-1]
    else:
        start_index = (
            user_indexes[-keep_user_turns] if len(user_indexes) > keep_user_turns else 0
        )
    return chat_messages[start_index:]


async def build_attachment_context(
    service: AttachmentsService,
    attachment_ids: list[UUID],
) -> str:
    attachment_details = await service.get_attachment_contents(attachment_ids)
    file_contexts = [
        "\n".join(
            [
                f"--- BEGIN LOCAL FILE: {attachment.name} ---",
                attachment.content,
                f"--- END LOCAL FILE: {attachment.name} ---",
            ]
        )
        for attachment in attachment_details
    ]
    return "\n".join(
        [
            "以下内容来自用户主动添加的本地文件快照，请基于它回答问题：",
            *file_contexts,
        ]
    )


def append_context_to_last_user_message(
    messages: list[dict[str, str]],
    attachment_context: str,
) -> list[dict[str, str]]:
    updated_messages = [dict(message) for message in messages]
    for index in range(len(updated_messages) - 1, -1, -1):
        if updated_messages[index].get("role") == "user":
            updated_messages[index]["content"] = "\n".join(
                [updated_messages[index]["content"], "", attachment_context]
            )
            return updated_messages

    updated_messages[-1]["content"] = "\n".join(
        [updated_messages[-1]["content"], "", attachment_context]
    )
    return updated_messages
