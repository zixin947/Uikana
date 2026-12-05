import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Response
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.dependencies import (
    get_ai_service_client,
    get_mcp_service,
    get_rag_service,
    get_settings_service,
    get_store,
)
from app.errors import ApiError
from app.schemas.agent_operations import AgentOperationOut, AgentOperationsOut
from app.schemas.agent_runtime import (
    AgentRunOut,
    ApprovalDecisionIn,
    ApprovalOut,
    CancelAgentRunIn,
    CommandJobOut,
    CommandJobOutputOut,
    CommandJobRerunIn,
    ConversationAgentRunsOut,
    RunInputIn,
    RunInputReceiptOut,
    ToolApprovalMode,
    ToolAuditEventsOut,
    ToolAuditStatus,
    ToolPermissionRuleCreateIn,
    ToolPermissionRuleOut,
    ToolPermissionRulesOut,
    ToolSettingsIn,
    ToolSettingsOut,
    WorkspaceAccessOut,
    WorkspaceIn,
    WorkspaceOut,
)
from app.schemas.conversations import DeleteOut
from app.schemas.file_changes import (
    AgentFileChangeDecisionIn,
    AgentFileChangeDetailOut,
    AgentFileChangeOut,
    AgentFileChangesBulkDecisionIn,
    AgentFileChangesBulkDecisionOut,
    AgentFileChangesOut,
)
from app.services.agent_operations import AgentOperationService
from app.services.agent_readiness import AgentReadiness
from app.services.agent_runtime import (
    AgentRuntimeService,
    mark_run_terminal_in_store,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.context_compression import ContextCompressionService
from app.services.file_changes import (
    FileChangeService,
)
from app.services.host_operations import iter_ai_events_with_host_operations
from app.services.mcp import McpService
from app.services.rag import RagService
from app.services.kernel_runtime import get_kernel_runtime
from app.services.run_inputs import RunInputs
from app.services.run_options import RunOptions
from app.services.settings import SettingsService
from app.sse import encode_sse
from app.store import LocalStore

router = APIRouter(tags=["agent-runtime"])


@router.get(
    "/api/v1/conversations/{conversation_id}/agent-operations",
    response_model=AgentOperationsOut,
)
async def list_agent_operations(
    conversation_id: str,
    store: LocalStore = Depends(get_store),
) -> AgentOperationsOut:
    return await AgentOperationService(store).list_for_conversation(conversation_id)


@router.get(
    "/api/v1/agent-operations/{operation_id}",
    response_model=AgentOperationOut,
)
async def get_agent_operation(
    operation_id: UUID,
    store: LocalStore = Depends(get_store),
) -> AgentOperationOut:
    return await AgentOperationService(store).get(operation_id)


def get_agent_runtime_service(
    store: LocalStore = Depends(get_store),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
) -> AgentRuntimeService:
    return AgentRuntimeService(store, ai_client)


@router.get(
    "/api/v1/conversations/{conversation_id}/workspace",
    response_model=WorkspaceOut,
)
async def get_workspace(
    conversation_id: str,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> WorkspaceOut:
    return await service.get_workspace(conversation_id)


@router.put(
    "/api/v1/conversations/{conversation_id}/workspace",
    response_model=WorkspaceOut,
)
async def save_workspace(
    conversation_id: str,
    request: WorkspaceIn,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> WorkspaceOut:
    return await service.save_workspace(conversation_id, request)


@router.post(
    "/api/v1/conversations/{conversation_id}/workspace/check-access",
    response_model=WorkspaceAccessOut,
)
async def check_workspace_access(
    conversation_id: str,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> WorkspaceAccessOut:
    return await service.check_workspace_access(conversation_id)


@router.get(
    "/api/v1/conversations/{conversation_id}/tool-settings",
    response_model=ToolSettingsOut,
)
async def get_tool_settings(
    conversation_id: str,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> ToolSettingsOut:
    return await service.get_tool_settings(conversation_id)


@router.put(
    "/api/v1/conversations/{conversation_id}/tool-settings",
    response_model=ToolSettingsOut,
)
async def save_tool_settings(
    conversation_id: str,
    request: ToolSettingsIn,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> ToolSettingsOut:
    return await service.save_tool_settings(conversation_id, request)


@router.get(
    "/api/v1/conversations/{conversation_id}/tool-permission-rules",
    response_model=ToolPermissionRulesOut,
)
async def list_tool_permission_rules(
    conversation_id: str,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> ToolPermissionRulesOut:
    return await service.list_tool_permission_rules(conversation_id)


@router.post(
    "/api/v1/conversations/{conversation_id}/tool-permission-rules",
    response_model=ToolPermissionRuleOut,
)
async def create_tool_permission_rule(
    conversation_id: str,
    request: ToolPermissionRuleCreateIn,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> ToolPermissionRuleOut:
    return await service.create_tool_permission_rule(conversation_id, request)


@router.delete(
    "/api/v1/tool-permission-rules/{rule_id}",
    response_model=DeleteOut,
)
async def delete_tool_permission_rule(
    rule_id: UUID,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> DeleteOut:
    await service.delete_tool_permission_rule(rule_id)
    return DeleteOut()


@router.get(
    "/api/v1/tool-audit-events",
    response_model=ToolAuditEventsOut,
)
async def list_tool_audit_events(
    conversation_id: str | None = Query(default=None, alias="conversationId"),
    tool_name: str | None = Query(default=None, alias="toolName"),
    relative_path: str | None = Query(default=None, alias="relativePath"),
    status: ToolAuditStatus | None = Query(default=None),
    mode: ToolApprovalMode | None = Query(default=None),
    created_from: int | None = Query(default=None, alias="createdFrom"),
    created_to: int | None = Query(default=None, alias="createdTo"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50),
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> ToolAuditEventsOut:
    return await service.list_tool_audit_events(
        conversation_id=conversation_id,
        tool_name=tool_name,
        relative_path=relative_path,
        status=status,
        mode=mode,
        created_from=created_from,
        created_to=created_to,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/api/v1/conversations/{conversation_id}/agent-runs",
    response_model=ConversationAgentRunsOut,
    response_model_exclude_unset=True,
)
async def list_conversation_agent_runs(
    conversation_id: str,
    has_file_changes: bool | None = Query(default=None, alias="hasFileChanges"),
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> ConversationAgentRunsOut:
    return await service.list_conversation_agent_runs(
        conversation_id,
        has_file_changes=has_file_changes,
        limit=limit,
        cursor=cursor,
    )


@router.get("/api/v1/agent-runs/{run_id}", response_model=AgentRunOut)
async def get_agent_run(
    run_id: UUID,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
    store: LocalStore = Depends(get_store),
) -> AgentRunOut:
    return get_kernel_runtime(store).snapshot(run_id) or await service.get_agent_run(
        run_id
    )


@router.post(
    "/api/v1/agent-runs/{run_id}/cancel",
    response_model=AgentRunOut,
    responses={202: {"model": AgentRunOut}},
)
async def cancel_agent_run(
    run_id: UUID,
    request: CancelAgentRunIn,
    response: Response,
    store: LocalStore = Depends(get_store),
    client: AiServiceClient = Depends(get_ai_service_client),
) -> AgentRunOut:
    kernel_run = get_kernel_runtime(store).cancel(run_id, request.conversation_id)
    if kernel_run is not None:
        if kernel_run.finished_at is None:
            response.status_code = 202
        return kernel_run
    service = AgentRuntimeService(store, client)
    run = await service.get_agent_run_snapshot(run_id)
    if run.conversation_id != request.conversation_id:
        raise ApiError(404, "agent_run_not_found", "运行不存在。")
    if run.finished_at is not None:
        return run
    key = str(run_id)

    async def cleanup() -> None:
        owner = store.agent_stream_owners.get(key)
        try:
            if owner is not None and not owner.done():
                owner.cancel()
                await asyncio.gather(owner, return_exceptions=True)
            if run.runtime_instance_id is not None and run.runtime_epoch is not None:
                cancelled = await client.cancel_agent_run(
                    key,
                    {
                        "conversationId": run.conversation_id,
                        "runtimeInstanceId": run.runtime_instance_id,
                        "runtimeEpoch": run.runtime_epoch,
                    },
                )
            else:
                cancelled = owner is not None
            await mark_run_terminal_in_store(
                store, run_id, "cancelled" if cancelled or owner else "interrupted"
            )
            await RunOptions(store, run.conversation_id).settle(key)
        except AiServiceError:
            return
        finally:
            store.agent_cancellations.pop(key, None)

    task = store.agent_cancellations.get(key)
    if task is None:
        task = asyncio.create_task(cleanup())
        store.agent_cancellations[key] = task
    await asyncio.wait({task}, timeout=0.2)
    result = await service.get_agent_run_snapshot(run_id)
    if result.finished_at is None:
        response.status_code = 202
    return result


@router.get(
    "/api/v1/agent-runs/{run_id}/file-changes",
    response_model=AgentFileChangesOut,
)
async def list_agent_file_changes(
    run_id: UUID,
    store: LocalStore = Depends(get_store),
) -> AgentFileChangesOut:
    return await FileChangeService(store).list_changes(run_id)


@router.get(
    "/api/v1/agent-runs/{run_id}/file-changes/{change_id}",
    response_model=AgentFileChangeDetailOut,
)
async def get_agent_file_change(
    run_id: UUID,
    change_id: UUID,
    response: Response,
    store: LocalStore = Depends(get_store),
) -> AgentFileChangeDetailOut:
    response.headers["Cache-Control"] = "no-store"
    return await FileChangeService(store).get_detail(run_id, change_id)


@router.patch(
    "/api/v1/agent-runs/{run_id}/file-changes/{change_id}",
    response_model=AgentFileChangeOut,
)
async def decide_agent_file_change(
    run_id: UUID,
    change_id: UUID,
    request: AgentFileChangeDecisionIn,
    store: LocalStore = Depends(get_store),
) -> AgentFileChangeOut:
    return await FileChangeService(store).decide(run_id, change_id, request)


@router.patch(
    "/api/v1/agent-runs/{run_id}/file-changes",
    response_model=AgentFileChangesBulkDecisionOut,
)
async def decide_agent_file_changes_bulk(
    run_id: UUID,
    request: AgentFileChangesBulkDecisionIn,
    store: LocalStore = Depends(get_store),
) -> AgentFileChangesBulkDecisionOut:
    return await FileChangeService(store).decide_bulk(run_id, request)


@router.post(
    "/api/v1/agent-runs/{run_id}/approvals/{approval_id}",
    response_model=ApprovalOut,
)
async def resolve_approval(
    run_id: UUID,
    approval_id: UUID,
    request: ApprovalDecisionIn,
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
    store: LocalStore = Depends(get_store),
) -> ApprovalOut:
    decision = get_kernel_runtime(store).decide(run_id, approval_id, request)
    if decision is not None:
        return decision
    return await service.resolve_approval(run_id, approval_id, request)


@router.post(
    "/api/v1/agent-runs/{run_id}/inputs",
    response_model=RunInputReceiptOut,
    status_code=201,
)
async def accept_agent_input(
    run_id: UUID,
    item: RunInputIn,
    response: Response,
    store: LocalStore = Depends(get_store),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
) -> RunInputReceiptOut:
    inputs = RunInputs(store, str(run_id))
    receipt, created = await inputs.accept(item)
    response.status_code = 201 if created else 200
    if receipt.state == "queued":
        await inputs.deliver(ai_client)
        return await inputs.receipt(item.input_id)
    return receipt


@router.post(
    "/api/v1/agent-runs/{run_id}/resume/stream",
    response_class=StreamingResponse,
)
async def resume_agent_run_stream(
    run_id: UUID,
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    store: LocalStore = Depends(get_store),
    mcp_service: McpService = Depends(get_mcp_service),
    settings_service: SettingsService = Depends(get_settings_service),
    rag_service: RagService = Depends(get_rag_service),
) -> StreamingResponse:
    service = AgentRuntimeService(store, ai_client)
    run = await service.get_agent_run_snapshot(run_id)
    run_key = str(run_id)
    if run_key in store.active_agent_streams or run.finished_at is not None:
        raise ApiError(409, "agent_checkpoint_conflict", "运行正在推进或已经结束。")
    if run.parent_run_id is not None or run_key in store.agent_cancellations:
        raise ApiError(
            409, "agent_subtask_conflict", "该运行由所属父回合推进或正在取消。"
        )
    store.active_agent_streams.add(run_key)
    readiness = AgentReadiness(store, run_key, run.conversation_id)
    if run.loop and run.loop.code == "agent_goal_confirmation_required":
        ticket = await readiness.ticket()
        if (
            ticket
            and ticket.get("goal_confirmation") is not None
            and not ticket.get("confirmation_tag")
        ):
            store.active_agent_streams.discard(run_key)
            raise ApiError(
                409, "agent_goal_confirmation_required", "请先确认目标验收。"
            )
    clarification = bool(
        run.inputs is not None
        and run.loop
        and run.loop.code == "agent_clarification_required"
        and run.loop.checkpoint_id
    )
    if clarification and run.loop:
        try:
            await RunInputs(store, run_key).require_clarification_delivery(
                str(run.loop.checkpoint_id), ai_client
            )
        except BaseException:
            store.active_agent_streams.discard(run_key)
            raise

    class ResumeResponse(StreamingResponse):
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            try:
                await super().__call__(scope, receive, send)
            finally:
                try:
                    await body.aclose()
                finally:
                    store.agent_stream_owners.pop(run_key, None)
                    store.active_agent_streams.discard(run_key)

    async def stream_events() -> AsyncGenerator[bytes, None]:
        if owner := asyncio.current_task():
            store.agent_stream_owners[run_key] = owner
        try:
            if not clarification and not await readiness.resolve(ai_client):
                yield encode_sse(
                    "error",
                    {
                        "code": "agent_completion_conflict",
                        "message": "完成复核未确认。",
                    },
                )
                return
            done = None
            async with aclosing(
                iter_ai_events_with_host_operations(
                    ai_client.resume_agent_run_stream(str(run_id)),
                    ai_client=ai_client,
                    store=store,
                    mcp_service=mcp_service,
                    selected_skill_ids=[],
                    readiness=readiness,
                    manual_resume=True,
                    inputs=(
                        RunInputs(store, run_key) if run.inputs is not None else None
                    ),
                    settings_service=settings_service,
                )
            ) as active_stream:
                async for event, payload in active_stream:
                    if (
                        event == "message"
                        and payload.get("kind") == "_context_memory_degraded"
                    ):
                        public = await ContextCompressionService(
                            store
                        ).consume_memory_degraded(run.conversation_id, payload)
                        if public is not None:
                            yield encode_sse("message", public)
                        continue
                    forwarded = await service.process_ai_sse_event(
                        event,
                        payload,
                        default_run_id=run_id,
                        default_conversation_id=run.conversation_id,
                    )
                    for forwarded_event, forwarded_payload in forwarded:
                        if forwarded_event == "done":
                            done = forwarded_payload
                            continue
                        yield encode_sse(forwarded_event, forwarded_payload)
            if done is not None:
                options = RunOptions(store, run.conversation_id)
                following, message_id = await options.settle(run_key)
                if message_id:
                    yield encode_sse(
                        "message",
                        {
                            "kind": "goal_turn_committed",
                            "runId": run_key,
                            "messageId": message_id,
                            "conversationId": run.conversation_id,
                        },
                    )
                if following is None:
                    yield encode_sse("done", done)
                    return
                from app.api.chat import make_chat_response
                from app.schemas.chat import ChatMessageIn, ChatStreamIn
                from app.services.chat_history import ChatHistoryService

                history = (
                    await ChatHistoryService(store).list_messages(run.conversation_id)
                ).messages
                messages = [
                    ChatMessageIn(role=m.role, id=m.id, content=m.content)
                    for m in history
                ]
                if not any(m.role == "user" for m in messages):
                    messages.insert(
                        0,
                        ChatMessageIn(
                            role="user",
                            id=following["trigger_message_id"],
                            content=following["goal_text"],
                        ),
                    )
                request = ChatStreamIn(
                    conversationId=run.conversation_id,
                    collaborationMode="goal",
                    messages=messages,
                )
                response = await make_chat_response(
                    request,
                    settings_service,
                    ai_client,
                    store,
                    rag_service,
                    mcp_service,
                    continuation=following,
                )
                async for chunk in response.body_iterator:
                    yield chunk.encode() if isinstance(chunk, str) else bytes(chunk)
        except asyncio.CancelledError:
            await asyncio.shield(
                mark_run_terminal_in_store(
                    store,
                    run_id,
                    "cancelled",
                )
            )
            raise
        except AiServiceError as error:
            if await readiness.ticket() is not None:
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
            await service.mark_run_failed(run_id, str(error))
            yield encode_sse(
                "error",
                {"code": "ai_service_error", "message": str(error)},
            )
        except ValueError:
            await service.mark_run_failed(run_id, "AI 返回了无效事件。")
            yield encode_sse(
                "error",
                {"code": "ai_service_error", "message": "AI 编排服务返回了无效事件。"},
            )
        except ApiError as error:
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
                        "runId": str(run_id),
                    },
                )
            else:
                yield encode_sse(
                    "error",
                    {
                        "code": error.code,
                        "message": error.message,
                        "detail": error.detail,
                    },
                )
        except Exception:
            await asyncio.shield(
                mark_run_terminal_in_store(
                    store,
                    run_id,
                    "failed",
                    reason="恢复运行失败。",
                )
            )
            yield encode_sse(
                "error",
                {"code": "agent_run_resume_failed", "message": "恢复运行失败。"},
            )

    body = stream_events()
    return ResumeResponse(
        body,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/api/v1/conversations/{conversationId}/command-jobs/stream",
    response_class=StreamingResponse,
)
async def stream_command_jobs(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    cursor: int = Query(default=0, ge=0),
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> StreamingResponse:
    await service.validate_command_job_stream(conversation_id)

    async def stream_events() -> AsyncIterator[bytes]:
        async for event, payload in service.stream_command_jobs(
            conversation_id, cursor
        ):
            if event == "heartbeat":
                yield b": heartbeat\n\n"
            elif payload is not None:
                yield encode_sse(event, payload)

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get(
    "/api/v1/conversations/{conversationId}/command-jobs",
    response_model=list[CommandJobOut],
)
async def list_command_jobs(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> list[CommandJobOut]:
    return await service.list_command_jobs(conversation_id)


@router.get("/api/v1/command-jobs/{jobId}", response_model=CommandJobOut)
async def get_command_job(
    job_id: Annotated[str, Path(alias="jobId")],
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> CommandJobOut:
    return await service.get_command_job(job_id)


@router.get("/api/v1/command-jobs/{jobId}/output", response_model=CommandJobOutputOut)
async def get_command_job_output(
    job_id: Annotated[str, Path(alias="jobId")],
    cursor: int = Query(default=0),
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> CommandJobOutputOut:
    return await service.get_command_job_output(job_id, cursor)


@router.post("/api/v1/command-jobs/{jobId}/kill", response_model=CommandJobOut)
async def kill_command_job(
    job_id: Annotated[str, Path(alias="jobId")],
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> CommandJobOut:
    return await service.kill_command_job(job_id)


@router.post(
    "/api/v1/command-jobs/{jobId}/rerun",
    response_model=CommandJobOut,
    status_code=201,
)
async def rerun_command_job(
    request: CommandJobRerunIn,
    job_id: Annotated[str, Path(alias="jobId")],
    service: AgentRuntimeService = Depends(get_agent_runtime_service),
) -> CommandJobOut:
    return await service.rerun_command_job(job_id, request)
