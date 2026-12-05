import asyncio
import hashlib
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.config import get_config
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
from app.services.images import MAX_IMAGES, REQUEST_IMAGE_LIMIT, ImageAttachments
from app.services.keychain import KeychainError
from app.services.mcp import McpService
from app.services.rag import RagService
from app.services.kernel_runtime import get_kernel_runtime
from app.services.run_inputs import RunInputs, filter_chat_inputs
from app.services.run_options import (
    OPTIONS,
    TTL_MS,
    GoalRenewalIn,
    RunOptions,
    execution_step,
    managed_steps,
)
from app.services.settings import SettingsService
from app.services.team_projects import verify_project
from app.services.team_sessions import require_session
from app.services.turn_anchors import workspace_identity
from app.sse import encode_sse, parse_sse_event
from app.store import JsonObject, LocalStore, now_ms

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])
logger = logging.getLogger(__name__)
PROTECTED_BUDGET_MESSAGE = (
    "关键上下文超过模型容量，请减少附件或输入，或选择更大上下文模型后重试。"
)
PLANNER_INSTRUCTION = (
    "为当前工作区制定可由用户逐项审核的执行计划。你的会话只负责只读规划。"
    "需要时先读取文件。最终仅输出 1 至 16 行，每行使用 运行 `单条字面命令` "
    "或 写入 `相对文件路径` 要求。命令必须互不重复，可独立检查退出码。"
    "文件路径必须相对工作区，每个写入步骤只处理一个文件。"
    "命令不使用重定向、管道或 shell 展开。"
    "总长度不超过 4000 字。如果不能提出可验证的计划，请说明原因。"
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
    connection: Request,
    settings_service: SettingsService = Depends(get_settings_service),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    store: LocalStore = Depends(get_store),
    rag_service: RagService = Depends(get_rag_service),
    mcp_service: McpService = Depends(get_mcp_service),
) -> StreamingResponse:
    binary = get_config().kernel_binary
    if binary is not None:
        response = await get_kernel_runtime(store).response(
            request, settings_service, binary, connection.scope.get("server")
        )
        if response is not None:
            return response
    return await make_chat_response(
        request, settings_service, ai_client, store, rag_service, mcp_service
    )


@router.post("/goal/renew", response_class=StreamingResponse)
async def renew_goal_stream(
    request: GoalRenewalIn,
    settings_service: SettingsService = Depends(get_settings_service),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    store: LocalStore = Depends(get_store),
    rag_service: RagService = Depends(get_rag_service),
    mcp_service: McpService = Depends(get_mcp_service),
) -> StreamingResponse:
    option = await RunOptions(store, request.conversation_id).renew_goal(request)
    history = (
        await ChatHistoryService(store).list_messages(request.conversation_id)
    ).messages
    return await make_chat_response(
        ChatStreamIn(
            conversationId=request.conversation_id,
            collaborationMode="goal",
            planId=option.get("plan_id"),
            messages=[
                ChatMessageIn(id=m.id, role=m.role, content=m.content) for m in history
            ],
        ),
        settings_service,
        ai_client,
        store,
        rag_service,
        mcp_service,
        continuation=option,
    )


async def make_chat_response(
    request: ChatStreamIn,
    settings_service: SettingsService,
    ai_client: AiServiceClient,
    store: LocalStore,
    rag_service: RagService,
    mcp_service: McpService,
    *,
    continuation: JsonObject | None = None,
) -> StreamingResponse:
    if request.goal_planner_model and not request.goal_planning:
        raise ApiError(
            409, "agent_run_options_conflict", "规划模型只用于独立目标规划。"
        )
    if request.skill_ids:
        await ExtensionSnapshotService(store, mcp_service).build_snapshot(
            conversation_id=request.conversation_id,
            selected_skill_ids=request.skill_ids,
        )

    async def stream_turn(
        request: ChatStreamIn, option: JsonObject | None
    ) -> AsyncGenerator[bytes, None]:
        run_id = None
        accept_run_inputs = False
        readiness = None
        rag_enabled_for_request = False
        rag_terminal_seen = False
        rag_completed_pending = False
        stream_done = False
        rag_request_id: str | None = None
        rag_preflight_degraded: dict[str, object] | None = None
        target_user_message_id: str | None = None
        plan_deltas: list[str] = []
        planner_source: tuple[str, str] | None = None
        plan_chars = 0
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
            follow_up_message_id = None
            if request.conversation_id is not None:
                chat_messages, follow_up_message_id = await filter_chat_inputs(
                    store, request.conversation_id, chat_messages
                )
            images = ImageAttachments(store)
            image_refs: dict[str, list[str]] = {}
            image_records: dict[str, JsonObject] = {}
            if request.conversation_id is not None:
                async with store.transaction():
                    image_refs = ChatHistoryService(store).image_references(
                        request.conversation_id
                    )
                    if image_refs or any(
                        item.image_attachment_ids for item in chat_messages
                    ):
                        image_records = images.records()
            image_cache: dict[str, dict[str, Any]] = {}

            def serialize_messages(
                messages: list[ChatMessageIn],
            ) -> list[dict[str, Any]]:
                return messages_with_images(
                    messages,
                    images,
                    image_refs,
                    image_records,
                    request.conversation_id,
                    image_cache,
                )

            raw_user = next(
                (msg for msg in reversed(chat_messages) if msg.role == "user"), None
            )
            # 020 组合正文已无法证明原始边界，只能降低信任，不能解析标签恢复权限。
            if (
                raw_user is not None
                and '<uikana-context version="1">' in raw_user.content
            ):
                raw_user = None
            source_input: dict[str, Any] = {
                "user": (
                    {"messageId": raw_user.id, "text": raw_user.content}
                    if raw_user is not None
                    else None
                ),
                "confirmedPlan": None,
            }
            runtime_context: dict[str, str | None] | None = None
            run_permission_rules: list[JsonObject] = []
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

            if request.goal_planning:
                if (
                    request.collaboration_mode != "plan"
                    or request.plan_id
                    or request.skill_ids
                    or option
                    or not runtime_context
                    or not request.conversation_id
                    or raw_user is None
                    or not raw_user.id
                ):
                    raise ApiError(
                        409,
                        "agent_run_options_conflict",
                        "请在工作区中单独启动目标规划。",
                    )
                identity = workspace_identity(runtime_context.get("workspacePath"))
                async with store.transaction():
                    original = ChatHistoryService(store).message_record(
                        request.conversation_id, raw_user.id
                    )
                if (
                    not identity
                    or not original
                    or original["role"] != "user"
                    or original["content"] != raw_user.content
                    or not raw_user.content.strip()
                ):
                    raise ApiError(
                        409,
                        "agent_run_options_conflict",
                        "无法核对目标输入和当前工作区。",
                    )
                if request.goal_planner_model and request.goal_planner_model not in {
                    settings.model,
                    *settings.available_models,
                }:
                    raise ApiError(
                        409,
                        "agent_run_options_conflict",
                        "规划模型不在当前连接的模型列表中。",
                    )
                planner_source = (
                    hashlib.sha256(raw_user.content.encode()).hexdigest(),
                    identity,
                )
                runtime_context = {
                    **runtime_context,
                    "collaborationMode": "plan",
                    "goalText": None,
                    "goalStatus": "idle",
                }
                initial_context = None
                protected = {}
                chat_messages = original_messages = [raw_user]

            messages = (
                serialize_messages(chat_messages) if runtime_context is None else []
            )
            collaboration_mode = request.collaboration_mode
            goal_text = request.goal_text.strip() if request.goal_text else None
            source_user_message_id = last_user_message_id(chat_messages)
            attachment_context: str | None = None
            plan_system_message: dict[str, str] | None = (
                {"role": "system", "content": PLANNER_INSTRUCTION}
                if planner_source
                else None
            )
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
                source_input["confirmedPlan"] = {
                    "planId": request.plan_id,
                    "text": plan_context,
                }
                plan_system_message = {
                    "role": "system",
                    "content": (
                        "用户已经确认以下计划。本轮必须按该计划执行；如计划与当前上下文冲突，"
                        "先说明冲突并请求用户确认，不要擅自扩大范围。\n\n"
                        f"{plan_context}"
                    ),
                }
                messages = [plan_system_message, *messages]

            model = request.goal_planner_model or settings.model
            payload = {
                "apiKey": api_key,
                "baseUrl": settings.base_url,
                "model": model,
                "temperature": settings.temperature,
                "messages": messages,
            }
            context_window = settings.context_windows_for(settings.base_url).get(model)
            if context_window is not None:
                payload["contextWindowTokens"] = context_window
            if collaboration_mode != "chat":
                payload["collaborationMode"] = collaboration_mode
            if goal_text:
                payload["goalText"] = goal_text
            if request.conversation_id is not None:
                payload["conversationId"] = request.conversation_id
            if request.conversation_id is not None and planner_source is None:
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
                    if planner_source is not None:
                        snapshot = None
                    else:
                        snapshot = await ExtensionSnapshotService(
                            store,
                            mcp_service,
                        ).build_snapshot(
                            conversation_id=request.conversation_id,
                            selected_skill_ids=request.skill_ids,
                        )
                    if snapshot is not None:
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
                    negotiate = getattr(ai_client, "negotiate_harness", None)
                    peer = await negotiate() if negotiate else None
                    if planner_source and (
                        peer is None or "goal-planner-v1" not in peer[2]
                    ):
                        raise ApiError(
                            409,
                            "agent_run_options_unsupported",
                            "当前 AI 服务不支持独立目标规划。",
                        )
                    if peer and "source-v1" in peer[2]:
                        payload["sourceInput"] = source_input
                    if option is not None:
                        required = {"source-v1", "inputs-v1"}
                        if option["project_checks"]:
                            required.add("project-checks-v1")
                        if option["auto_continue"]:
                            required.add("goal-turn-v1")
                        if option.get("independent_planning"):
                            required.add("goal-planner-v1")
                        if option.get("read_only_subtasks"):
                            required.add("readonly-subtask-v1")
                        if option.get("team_mode"):
                            required.add("agent-team-v1")
                        if option.get("team_projects") or option.get(
                            "continue_subtask_id"
                        ):
                            required.add("agent-team-tree-v1")
                        if peer is None or not required <= peer[2]:
                            raise ApiError(
                                409,
                                "agent_run_options_unsupported",
                                "当前 AI 服务版本不支持所选运行方式。",
                            )
                        if option["project_checks"]:
                            payload["projectChecks"] = True
                            with_previous = RunOptions(
                                store, conversation_id
                            ).prior_project_snapshot(option)
                            if with_previous is not None:
                                payload["inheritedProjectChecks"] = with_previous
                        if option.get("read_only_subtasks"):
                            payload["readOnlySubtasks"] = True
                        if option.get("team_mode"):
                            payload["teamMode"] = option["team_mode"]
                            if peer and "agent-team-tree-v1" in peer[2]:
                                payload["teamTree"] = True
                            if option.get("team_projects") or option.get(
                                "continue_subtask_id"
                            ):
                                if collaboration_mode == "plan":
                                    raise ApiError(
                                        409,
                                        "agent_team_scope_conflict",
                                        "请在聊天模式下运行团队任务。",
                                    )
                                async with store.transaction():
                                    projects = option.get("team_projects", [])
                                    for grant in projects:
                                        verify_project(store, grant)
                                    if projects:
                                        payload["teamProjects"] = projects
                                    if session_id := option.get("continue_subtask_id"):
                                        if source_input["confirmedPlan"] is not None:
                                            raise ApiError(
                                                409,
                                                "agent_team_scope_conflict",
                                                "已确认的计划需要单独执行。",
                                            )
                                        saved = require_session(
                                            store, session_id, conversation_id
                                        )
                                        task = (
                                            raw_user.content.strip() if raw_user else ""
                                        )
                                        if not task or len(task) > 2048:
                                            raise ApiError(
                                                422,
                                                "agent_team_instruction_invalid",
                                                "子会话续接指令需为 1 至 2048 字。",
                                            )
                                        payload["teamContinuation"] = {
                                            "task": task,
                                            "continueSessionId": session_id,
                                            "profileId": saved["profile"],
                                            "relativePaths": saved["paths"],
                                            "writePaths": saved["write_paths"],
                                            **(
                                                {"projectId": saved["project_id"]}
                                                if saved["project_id"]
                                                else {}
                                            ),
                                        }
                        if option["auto_continue"]:
                            if option.get("plan_id"):
                                plan_system_message = None
                            ordinal = option["turns_used"] + 1
                            step = execution_step(option, ordinal)
                            file_path = step.get("path")
                            command = step.get("command")
                            source_input["user"] = {
                                "messageId": option["trigger_message_id"],
                                "text": (
                                    f"写入 `{file_path}`"
                                    if file_path
                                    else f"运行 `{command}`"
                                ),
                            }
                            if option.get("plan_id"):
                                source_input["confirmedPlan"] = {
                                    "planId": option["plan_id"],
                                    "text": source_input["user"]["text"],
                                }
                            payload["goalTurn"] = {
                                "goalId": option["goal_id"],
                                "ordinal": ordinal,
                                "scope": (
                                    "final"
                                    if ordinal == len(option["steps"])
                                    else "step"
                                ),
                                "stepSourceIds": [f"step-{ordinal}"],
                                "remaining": option["remaining"],
                                "deadlineAt": option.get(
                                    "deadline_at", now_ms() + TTL_MS
                                ),
                                **({"filePath": file_path} if file_path else {}),
                            }
                    runtime_service = AgentRuntimeService(store, ai_client)
                    payload["agentLoopProtocol"] = 1
                    run_permission_rules = (
                        await runtime_service.runtime_permission_rules(conversation_id)
                    )
                    payload["permissionRules"] = run_permission_rules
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
                    retained, indexes = protected_chat_messages(
                        original_messages, selected, protected
                    )
                    wire_messages = serialize_messages(retained)
                    if attachment_context is not None:
                        wire_messages = append_context_to_last_user_message(
                            wire_messages, attachment_context
                        )
                    if plan_system_message is not None:
                        wire_messages.insert(0, plan_system_message)
                        indexes = [0, *(index + 1 for index in indexes)]
                    if option is not None and option["auto_continue"]:
                        step = option["turns_used"] + 1
                        contract = execution_step(option, step)
                        instruction_text = (
                            f"只允许写入 {contract['path']}。"
                            f"要求为 {contract['task']}。"
                            "检查文件并完成写入，保留审批与文件验收。"
                            if contract["kind"] == "artifact"
                            else f"当前命令为 {contract['command']}。"
                            "根据本步真实结果作答。"
                        )
                        instruction = {
                            "role": "system",
                            "content": (
                                f"按用户已授权的持续目标完成当前第 {step} 步。"
                                + instruction_text
                            ),
                        }
                        wire_messages = [instruction, *wire_messages]
                        indexes = [0, *(index + 1 for index in indexes)]
                    payload["messages"] = wire_messages
                    if indexes:
                        payload["contextProtection"] = {
                            "protectedMessageIndexes": indexes
                        }
                    else:
                        payload.pop("contextProtection", None)
                    if context is not None:
                        payload["contextCompression"] = {
                            key: value
                            for key, value in context.items()
                            if key != "selectedRange"
                        }
                    else:
                        payload.pop("contextCompression", None)

                embedding = (
                    await rag_service.conversation_memory_embedding()
                    if initial_context is not None
                    and not initial_context.get("selectedRange")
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
                    ) = (
                        ([], None)
                        if planner_source
                        else await compression_service.prepare_chat(
                            conversation_id,
                            model=model,
                            base_url=settings.base_url,
                            api_key=api_key,
                            budget_estimate=budget.estimate if budget else None,
                        )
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
                if (
                    context_compression_payload is not None
                    and not context_compression_payload.get("selectedRange")
                ):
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
                    reserved = (option or {}).get("reserved_run_id")
                    candidate_run_id = UUID(reserved) if reserved else uuid4()
                    accept_run_inputs = bool(
                        peer and {"source-v1", "inputs-v1"} <= peer[2]
                    )
                    run_id = await runtime_service.create_agent_run_record(
                        conversation_id,
                        model=str(payload["model"]),
                        trigger_message_id=last_user_message_id(chat_messages),
                        trigger_message_text=raw_user.content if raw_user else None,
                        run_id=candidate_run_id,
                        input_protocol=accept_run_inputs,
                        team_tree=bool(payload.get("teamTree")),
                        team_source_rules=run_permission_rules,
                        follow_up_message_id=follow_up_message_id,
                        option=option,
                    )
                    store.active_agent_streams.add(str(run_id))
                    if owner := asyncio.current_task():
                        store.agent_stream_owners[str(run_id)] = owner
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

            async with aclosing(
                iter_ai_events_with_host_operations(
                    (
                        ai_client.stream_chat(payload, harness_inputs=True)
                        if accept_run_inputs
                        else ai_client.stream_chat(payload)
                    ),
                    ai_client=ai_client,
                    store=store,
                    mcp_service=mcp_service,
                    selected_skill_ids=request.skill_ids,
                    readiness=readiness,
                    inputs=RunInputs(store, str(run_id)) if accept_run_inputs else None,
                    settings_service=settings_service,
                )
            ) as active_stream:
                async for event, ai_payload in active_stream:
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
                            plan_text = "".join(plan_deltas)
                            if planner_source:
                                _, plan_text = managed_steps(plan_text)
                            plan = await ChatHistoryService(store).create_plan(
                                request.conversation_id,
                                source_message_id=source_user_message_id,
                                content_markdown=plan_text,
                                planner_source=planner_source,
                            )
                            if planner_source:
                                yield encode_sse(
                                    "delta", {"delta": plan_text, "runId": str(run_id)}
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
                        delta = str(ai_payload.get("delta"))
                        if planner_source is not None:
                            plan_chars += len(delta)
                            if plan_chars > 8192:
                                raise ApiError(
                                    409,
                                    "agent_run_options_conflict",
                                    "规划结果超过字数上限。",
                                )
                            plan_deltas.append(delta)
                            continue
                        if collaboration_mode == "plan":
                            plan_deltas.append(delta)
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
                if option is not None:
                    await asyncio.shield(
                        RunOptions(store, option["conversation_id"]).settle(
                            str(run_id), expected_record=option["id"]
                        )
                    )
                store.agent_stream_owners.pop(str(run_id), None)
                store.active_agent_streams.discard(str(run_id))
            if (
                request.conversation_id is not None
                and not request.goal_planning
                and not (stream_done and rag_completed_pending)
            ):
                await asyncio.shield(
                    rag_service.clear_pending_citations(request.conversation_id)
                )

    async def stream_events() -> AsyncIterator[bytes]:
        user = next((m for m in reversed(request.messages) if m.role == "user"), None)
        options = (
            RunOptions(store, request.conversation_id)
            if request.conversation_id
            else None
        )
        try:
            option = (
                continuation
                if continuation is not None
                else (
                    await options.for_trigger(
                        user.id, user.content, plan_id=request.plan_id
                    )
                    if options and user
                    else None
                )
            )
            current = request
            while True:
                done = None
                output: list[str] = []
                async with aclosing(stream_turn(current, option)) as turn:
                    async for raw in turn:
                        if option is None or options is None:
                            yield raw
                            continue
                        parsed = parse_sse_event(raw.decode())
                        if parsed is not None and parsed[0] == "done":
                            done = (raw, parsed[1])
                            continue
                        if parsed is not None and parsed[0] == "delta":
                            output.append(str(parsed[1].get("delta", "")))
                        yield raw
                if option is None or options is None or done is None:
                    return
                raw, result = done
                run = result.get("runId")
                following, message_id = (
                    await options.settle(run, expected_record=option["id"])
                    if isinstance(run, str)
                    else (None, None)
                )
                if message_id:
                    yield encode_sse(
                        "message",
                        {
                            "kind": "goal_turn_committed",
                            "runId": run,
                            "messageId": message_id,
                            "conversationId": options.conversation_id,
                        },
                    )
                if following is None:
                    yield raw
                    return
                current = current.model_copy(
                    update={
                        "messages": [
                            *current.messages,
                            ChatMessageIn(
                                role="assistant", id=message_id, content="".join(output)
                            ),
                        ],
                    }
                )
                option = following
        except ApiError as error:
            yield encode_sse(
                "error",
                {"code": error.code, "message": error.message, "detail": error.detail},
            )

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def recover_goal_rounds(
    store: LocalStore,
    ai_client: AiServiceClient,
    settings_service: SettingsService,
    rag_service: RagService,
    mcp_service: McpService,
) -> None:
    """启动时只处理已提交前驱预留的续轮，已分派的运行由原运行时对账。"""
    async with store.transaction():
        candidates = [
            (row["conversation_id"], row["id"])
            for row in store.read_items(OPTIONS)
            if row["turns_used"] and row["state"] in {"armed", "running", "waiting"}
        ]
    for conversation, option_id in candidates:
        while (
            option := await RunOptions(store, conversation).recovered_successor(
                option_id
            )
        ) is not None:
            history = (
                await ChatHistoryService(store).list_messages(conversation)
            ).messages
            request = ChatStreamIn(
                conversationId=conversation,
                collaborationMode="goal",
                planId=option.get("plan_id"),
                messages=[
                    ChatMessageIn(id=m.id, role=m.role, content=m.content)
                    for m in history
                ],
            )
            response = await make_chat_response(
                request,
                settings_service,
                ai_client,
                store,
                rag_service,
                mcp_service,
                continuation=option,
            )
            body = response.body_iterator
            try:
                async for _ in body:
                    pass
            finally:
                close = getattr(body, "aclose", None)
                if close:
                    await close()
            # 预检失败时票据尚未消费；普通重连不能无限重试。
            async with store.transaction():
                RunOptions(store, conversation).pause_reservation_in_transaction(
                    option["id"], option["revision"]
                )


def protected_chat_messages(
    originals: list[ChatMessageIn],
    selected: list[ChatMessageIn],
    protected: dict[str, ChatMessageIn],
) -> tuple[list[ChatMessageIn], list[int]]:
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
        retained,
        [
            index
            for index, item in enumerate(retained)
            if item.id in protected or item.role == "system" or item is latest_user
        ],
    )


def messages_with_images(
    messages: list[ChatMessageIn],
    images: ImageAttachments,
    references: dict[str, list[str]],
    records: dict[str, JsonObject],
    conversation_id: str | None,
    cache: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    wire: list[dict[str, Any]] = [
        {"role": item.role, "content": item.content} for item in messages
    ]
    inherited = {image for ids in references.values() for image in ids}
    remaining_size = REQUEST_IMAGE_LIMIT
    remaining_count = MAX_IMAGES
    for index in range(len(messages) - 1, -1, -1):
        item = messages[index]
        ids = (
            [str(image) for image in item.image_attachment_ids]
            if item.image_attachment_ids is not None
            else references.get(item.id or "", [])
        )
        if not ids:
            continue
        if item.role != "user" or conversation_id is None:
            raise ApiError(
                422, "image_scope_invalid", "图片只能附加在当前会话的用户消息中。"
            )
        rows = images.authorize(ids, records, conversation_id, inherited)
        total = sum(row["size"] for row in rows)
        if len(rows) > remaining_count or total > remaining_size:
            continue
        remaining_count -= len(rows)
        remaining_size -= total
        blocks = []
        for row in rows:
            image_id = row["id"]
            if image_id not in cache:
                cache[image_id] = images.model_block(row)
            blocks.append(cache[image_id])
        wire[index]["images"] = blocks
    return wire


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
    start = 0
    if runtime.get("selectedRange"):
        from_id = coverage.get("fromMessageId")
        found = next(
            (
                index
                for index, message in enumerate(chat_messages)
                if message.id == from_id
            ),
            None,
        )
        if not isinstance(from_id, str) or found is None or found > through_index:
            return chat_messages
        start = found
    keep_ids = {
        value
        for key in ("recentRawMessageIds", "keyMessageIds")
        for value in retention.get(key, [])
        if isinstance(value, str)
    }
    filtered = [
        message
        for index, message in enumerate(chat_messages)
        if index < start or index > through_index or message.id in keep_ids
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
    messages: list[dict[str, Any]],
    attachment_context: str,
) -> list[dict[str, Any]]:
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
