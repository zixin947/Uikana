from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field, field_validator

from app.config import get_config
from app.dependencies import get_settings_service, get_store
from app.errors import ApiError
from app.schemas.agent_runtime import (
    AgentQuestionOut,
    AgentRunOut,
    AgentRunsOut,
    ApprovalDecisionIn,
    ApprovalOut,
    CancelAgentRunIn,
    CommandJobOut,
    QuestionReplyIn,
    StopCommandIn,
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
    session_permission_mode,
)
from app.schemas.conversations import DeleteOut
from app.services.kernel_runtime import get_kernel_runtime
from app.services.settings import SettingsService
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import JsonObject, LocalStore

router = APIRouter(tags=["workspace", "kernel"])


def get_workspace_settings(
    store: LocalStore = Depends(get_store),
) -> WorkspaceSettingsService:
    return WorkspaceSettingsService(store)


@router.get(
    "/api/v1/conversations/{conversation_id}/workspace",
    response_model=WorkspaceOut,
)
async def get_workspace(
    conversation_id: str,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
) -> WorkspaceOut:
    return await service.get_workspace(conversation_id)


@router.put(
    "/api/v1/conversations/{conversation_id}/workspace",
    response_model=WorkspaceOut,
)
async def save_workspace(
    conversation_id: str,
    request: WorkspaceIn,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
) -> WorkspaceOut:
    return await service.save_workspace(conversation_id, request)


@router.post(
    "/api/v1/conversations/{conversation_id}/workspace/check-access",
    response_model=WorkspaceAccessOut,
)
async def check_workspace_access(
    conversation_id: str,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
) -> WorkspaceAccessOut:
    return await service.check_workspace_access(conversation_id)


@router.get(
    "/api/v1/conversations/{conversation_id}/tool-settings",
    response_model=ToolSettingsOut,
)
async def get_tool_settings(
    conversation_id: str,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
) -> ToolSettingsOut:
    return await service.get_tool_settings(conversation_id)


@router.put(
    "/api/v1/conversations/{conversation_id}/tool-settings",
    response_model=ToolSettingsOut,
)
async def save_tool_settings(
    conversation_id: str,
    request: ToolSettingsIn,
    store: LocalStore = Depends(get_store),
) -> ToolSettingsOut:
    return await get_kernel_runtime(store).set_tool_settings(
        conversation_id, session_permission_mode(request.tool_approval_mode)
    )


@router.get(
    "/api/v1/conversations/{conversation_id}/tool-permission-rules",
    response_model=ToolPermissionRulesOut,
)
async def list_tool_permission_rules(
    conversation_id: str,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
) -> ToolPermissionRulesOut:
    return await service.list_tool_permission_rules(conversation_id)


@router.post(
    "/api/v1/conversations/{conversation_id}/tool-permission-rules",
    response_model=ToolPermissionRuleOut,
)
async def create_tool_permission_rule(
    conversation_id: str,
    request: ToolPermissionRuleCreateIn,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
) -> ToolPermissionRuleOut:
    return await service.create_tool_permission_rule(conversation_id, request)


@router.delete(
    "/api/v1/tool-permission-rules/{rule_id}",
    response_model=DeleteOut,
)
async def delete_tool_permission_rule(
    rule_id: UUID,
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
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
    service: WorkspaceSettingsService = Depends(get_workspace_settings),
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


class SteerIn(BaseModel):
    text: str = Field(min_length=1, max_length=16_384)

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("请输入指引。")
        return trimmed


@router.get(
    "/api/v1/conversations/{conversation_id}/agent-runs", response_model=AgentRunsOut
)
async def list_conversation_agent_runs(
    conversation_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: UUID | None = Query(default=None),
    store: LocalStore = Depends(get_store),
) -> AgentRunsOut:
    return get_kernel_runtime(store).history(conversation_id, limit, cursor)


@router.get("/api/v1/agent-runs/{run_id}", response_model=AgentRunOut)
async def get_agent_run(
    run_id: UUID, store: LocalStore = Depends(get_store)
) -> AgentRunOut:
    result = get_kernel_runtime(store).snapshot(run_id)
    if result is None:
        raise ApiError(404, "agent_run_not_found", "运行不存在。")
    return result


@router.post("/api/v1/agent-runs/{run_id}/cancel", response_model=AgentRunOut)
async def cancel_agent_run(
    run_id: UUID,
    request: CancelAgentRunIn,
    response: Response,
    store: LocalStore = Depends(get_store),
) -> AgentRunOut:
    result = get_kernel_runtime(store).cancel(run_id, request.conversation_id)
    if result is None:
        raise ApiError(404, "agent_run_not_found", "运行不存在。")
    if result.finished_at is None:
        response.status_code = 202
    return result


@router.get(
    "/api/v1/agent-runs/{run_id}/commands/jobs", response_model=list[CommandJobOut]
)
async def command_jobs(
    run_id: UUID,
    conversation_id: str = Query(alias="conversationId"),
    store: LocalStore = Depends(get_store),
) -> list[CommandJobOut]:
    return await get_kernel_runtime(store).command_jobs(run_id, conversation_id)


@router.post("/api/v1/agent-runs/{run_id}/commands/stop")
async def stop_command(
    run_id: UUID,
    request: StopCommandIn,
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await get_kernel_runtime(store).stop_command(run_id, request)


@router.post(
    "/api/v1/agent-runs/{run_id}/approvals/{approval_id}", response_model=ApprovalOut
)
async def resolve_approval(
    run_id: UUID,
    approval_id: UUID,
    request: ApprovalDecisionIn,
    store: LocalStore = Depends(get_store),
) -> ApprovalOut:
    result = await get_kernel_runtime(store).decide(run_id, approval_id, request)
    if result is None:
        raise ApiError(404, "approval_not_found", "审批不存在。")
    return result


@router.post(
    "/api/v1/agent-runs/{run_id}/questions/{question_id}",
    response_model=AgentQuestionOut,
)
async def answer_question(
    run_id: UUID,
    question_id: UUID,
    request: QuestionReplyIn,
    store: LocalStore = Depends(get_store),
) -> AgentQuestionOut:
    return await get_kernel_runtime(store).answer_question(run_id, question_id, request)


@router.post("/api/v1/agent-runs/{run_id}/steer")
async def steer(
    run_id: UUID, request: SteerIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await get_kernel_runtime(store).steer(run_id, request.text)


@router.post("/api/v1/agent-runs/{run_id}/goal/pause")
async def pause_goal(
    run_id: UUID, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await get_kernel_runtime(store).pause_goal(run_id)


class RewindPreviewIn(BaseModel):
    turn: int = Field(ge=0)


class RewindDecisionIn(BaseModel):
    token: str = Field(min_length=20, max_length=128)
    apply: bool


@router.get("/api/v1/conversations/{conversation_id}/kernel/files")
async def kernel_files(
    conversation_id: str,
    path: str | None = Query(None, min_length=1, max_length=4096),
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await get_kernel_runtime(store).control.files(
        get_config().kernel_binary, conversation_id, path
    )


@router.post("/api/v1/conversations/{conversation_id}/kernel/rewind/preview")
async def kernel_rewind_preview(
    conversation_id: str,
    request: RewindPreviewIn,
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await get_kernel_runtime(store).control.preview(
        get_config().kernel_binary, conversation_id, request.turn
    )


@router.post("/api/v1/conversations/{conversation_id}/kernel/rewind/decision")
async def kernel_rewind_decision(
    conversation_id: str,
    request: RewindDecisionIn,
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    control = get_kernel_runtime(store).control
    if request.apply:
        return await control.commit(conversation_id, request.token)
    await control.discard(conversation_id, request.token)
    return {"discarded": True}


@router.post("/api/v1/conversations/{conversation_id}/kernel/compact")
async def kernel_compact(
    conversation_id: str,
    connection: Request,
    store: LocalStore = Depends(get_store),
    settings: SettingsService = Depends(get_settings_service),
) -> JsonObject:
    return await get_kernel_runtime(store).compact(
        conversation_id,
        settings,
        get_config().kernel_binary,
        connection.scope.get("server"),
    )
