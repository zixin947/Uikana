from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.agent_loop import AgentLoopSummaryOut
from app.schemas.file_changes import AgentFileChangeSummaryOut

ToolApprovalMode = Literal["ask", "auto", "yolo"]
WorkspacePlatform = Literal["macos"]
WorkspaceAccessStatus = Literal["unknown", "ok", "missing", "denied", "partial"]
RuleScope = Literal["conversation", "workspace"]
RuleMatchType = Literal["literal", "glob"]
RuleDecision = Literal["allow", "ask", "deny"]
RuleCreatedFrom = Literal["user", "approval"]
RunStatus = Literal[
    "running",
    "waiting_host",
    "waiting_approval",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
]
ApprovalStatus = Literal["pending", "approved", "denied", "expired"]
DecisionScope = Literal["once", "conversation", "workspace"]
CommandJobStatus = Literal["running", "succeeded", "failed", "killed", "interrupted"]
ToolAuditRecordType = Literal["tool_execution", "approval_decision"]
ToolAuditEventName = Literal["started", "done", "approval_resolved"]
ToolAuditStatus = Literal[
    "started", "succeeded", "failed", "denied", "approved", "expired"
]


class WorkspaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_path: str = Field(alias="workspacePath")
    workspace_platform: WorkspacePlatform = Field(
        default="macos",
        alias="workspacePlatform",
    )


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    workspace_id: str = Field(alias="workspaceId")
    workspace_name: str = Field(alias="workspaceName")
    folder_id: str = Field(alias="folderId")
    workspace_path: str | None = Field(alias="workspacePath")
    workspace_platform: WorkspacePlatform = Field(alias="workspacePlatform")
    missing: bool = False
    access_status: WorkspaceAccessStatus = Field(
        default="unknown",
        alias="accessStatus",
    )
    runtime_owner: str | None = Field(default=None, alias="runtimeOwner")
    access_checked_at: int | None = Field(default=None, alias="accessCheckedAt")
    access_error_code: str | None = Field(default=None, alias="accessErrorCode")


class WorkspaceAccessOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    workspace_id: str | None = Field(alias="workspaceId")
    workspace_path: str | None = Field(alias="workspacePath")
    access_status: WorkspaceAccessStatus = Field(alias="accessStatus")
    runtime_owner: str | None = Field(alias="runtimeOwner")
    checked_at: int = Field(alias="checkedAt")
    error_code: str | None = Field(alias="errorCode")
    message: str | None = None


class ToolSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    tool_approval_mode: ToolApprovalMode = Field(alias="toolApprovalMode")


class ToolSettingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    tool_approval_mode: ToolApprovalMode = Field(alias="toolApprovalMode")


class ToolPermissionRuleCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    scope: RuleScope
    tool_name: str = Field(alias="toolName")
    subject: str
    match_type: RuleMatchType = Field(alias="matchType")
    decision: RuleDecision


class ToolPermissionRuleOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    conversation_id: str | None = Field(alias="conversationId")
    workspace_id: str | None = Field(alias="workspaceId")
    scope: RuleScope
    tool_name: str = Field(alias="toolName")
    subject: str
    match_type: RuleMatchType = Field(alias="matchType")
    decision: RuleDecision
    created_from: RuleCreatedFrom = Field(alias="createdFrom")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class ToolPermissionRulesOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    rules: list[ToolPermissionRuleOut]


class ToolAuditEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    record_type: ToolAuditRecordType = Field(alias="recordType")
    event: ToolAuditEventName
    run_id: UUID | None = Field(alias="runId")
    conversation_id: str | None = Field(alias="conversationId")
    workspace_id: str | None = Field(alias="workspaceId")
    approval_id: UUID | None = Field(alias="approvalId")
    relative_path: str | None = Field(alias="relativePath")
    tool_name: str = Field(alias="toolName")
    decision: RuleDecision | None
    decision_scope: DecisionScope | None = Field(alias="decisionScope")
    mode: ToolApprovalMode
    status: ToolAuditStatus
    error_code: str | None = Field(alias="errorCode")
    byte_count: int | None = Field(alias="byteCount")
    content_sha256: str | None = Field(alias="contentSha256")
    created_at: int = Field(alias="createdAt")


class ToolAuditEventsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[ToolAuditEventOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class RunInputIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, hide_input_in_errors=True
    )
    conversation_id: str = Field(alias="conversationId", min_length=1)
    input_id: UUID = Field(alias="inputId")
    text: str = Field(min_length=1, max_length=4096, repr=False)
    reply_to_checkpoint_id: UUID | None = Field(
        default=None, alias="replyToCheckpointId"
    )

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if not value.strip() or len(value.encode("utf-8")) > 16 * 1024:
            raise ValueError("补充文字无效。")
        return value


class RunInputReceiptOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    conversation_id: str = Field(alias="conversationId")
    run_id: UUID = Field(alias="runId")
    input_id: UUID = Field(alias="inputId")
    message_id: str = Field(alias="messageId")
    sequence: int = Field(strict=True, ge=1)
    revision: int = Field(strict=True, ge=1)
    state: Literal["queued", "consumed", "follow_up", "unconfirmed"]
    reply_to_checkpoint_id: UUID | None = Field(alias="replyToCheckpointId")


class TurnEndOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    message_id: str = Field(alias="messageId")
    ordinal: int = Field(ge=1)


class CancelAgentRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    conversation_id: str = Field(alias="conversationId", min_length=1, max_length=160)


class AgentRunOut(BaseModel):
    turn_end: TurnEndOut | None = Field(default=None, alias="turnEnd")
    parent_run_id: UUID | None = Field(default=None, alias="parentRunId")
    team_session_id: UUID | None = Field(default=None, alias="teamSessionId")
    team_project_id: str | None = Field(default=None, alias="teamProjectId")
    team_project_title: str | None = Field(default=None, alias="teamProjectTitle")
    inputs: list[RunInputReceiptOut] | None = None
    project_checks: list[Literal["pending", "passed", "failed"]] | None = Field(
        default=None, alias="projectChecks"
    )
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    conversation_id: str = Field(alias="conversationId")
    trigger_message_id: str | None = Field(alias="triggerMessageId")
    status: RunStatus
    workspace_path: str = Field(alias="workspacePath")
    loop: AgentLoopSummaryOut | None = None
    workspace_platform: str = Field(alias="workspacePlatform")
    tool_approval_mode: ToolApprovalMode = Field(alias="toolApprovalMode")
    model: str
    runtime_instance_id: str | None = Field(alias="runtimeInstanceId")
    runtime_epoch: int | None = Field(alias="runtimeEpoch")
    failure_reason: str | None = Field(alias="failureReason")
    interrupted_reason: str | None = Field(alias="interruptedReason")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    started_at: int | None = Field(alias="startedAt")
    finished_at: int | None = Field(alias="finishedAt")


class ConversationAgentRunOut(BaseModel):
    turn_end: TurnEndOut | None = Field(default=None, alias="turnEnd")
    turn_start_message_id: str | None = Field(default=None, alias="turnStartMessageId")
    subtask_profile: str | None = Field(default=None, alias="subtaskProfile")
    subtask_writable: bool | None = Field(default=None, alias="subtaskWritable")
    parent_run_id: UUID | None = Field(default=None, alias="parentRunId")
    team_session_id: UUID | None = Field(default=None, alias="teamSessionId")
    team_project_id: str | None = Field(default=None, alias="teamProjectId")
    team_project_title: str | None = Field(default=None, alias="teamProjectTitle")
    input_enabled: bool | None = Field(default=None, alias="inputEnabled")
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    loop: AgentLoopSummaryOut | None = None
    conversation_id: str = Field(alias="conversationId")
    trigger_message_id: str | None = Field(alias="triggerMessageId")
    status: RunStatus
    has_file_changes: bool = Field(alias="hasFileChanges")
    file_change_summary: AgentFileChangeSummaryOut = Field(alias="fileChangeSummary")
    file_change_recovery_required: bool = Field(alias="fileChangeRecoveryRequired")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    finished_at: int | None = Field(alias="finishedAt")


class ConversationAgentRunsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    items: list[ConversationAgentRunOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class ApprovalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision: Literal["approved", "denied"]
    decision_scope: DecisionScope | None = Field(default=None, alias="decisionScope")
    reason: str | None = None


class ApprovalOut(BaseModel):
    approval_scope: Literal["once"] | None = Field(default=None, alias="approvalScope")
    team_project_id: str | None = Field(default=None, alias="teamProjectId")
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    tool_name: str = Field(alias="toolName")
    subject: str
    args: dict[str, Any]
    status: ApprovalStatus
    decision_scope: DecisionScope | None = Field(alias="decisionScope")
    reason: str | None
    created_at: int = Field(alias="createdAt")
    resolved_at: int | None = Field(alias="resolvedAt")


class CommandJobOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    run_id: UUID | None = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    display_command: str = Field(alias="displayCommand")
    command_preview: str = Field(alias="commandPreview", max_length=512)
    cwd_relative: str | None = Field(alias="cwdRelative")
    status: CommandJobStatus
    exit_code: int | None = Field(alias="exitCode")
    run_in_background: bool = Field(alias="runInBackground")
    output_start_offset: int = Field(alias="outputStartOffset")
    output_end_offset: int = Field(alias="outputEndOffset")
    output_truncated: bool = Field(alias="outputTruncated")
    interrupted_reason: str | None = Field(alias="interruptedReason")
    duration_ms: int | None = Field(alias="durationMs")
    can_stop: bool = Field(alias="canStop")
    can_rerun: bool = Field(alias="canRerun")
    rerun_block_reason: str | None = Field(alias="rerunBlockReason")
    rerun_from_job_id: str | None = Field(alias="rerunFromJobId")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    started_at: int | None = Field(alias="startedAt")
    finished_at: int | None = Field(alias="finishedAt")


class CommandJobRerunIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: UUID = Field(alias="requestId")
    confirmed: bool = False


class CommandJobOutputOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    job_id: str = Field(alias="jobId")
    cursor: int
    output: str
    truncated: bool


class RuntimeHealthOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch")
    started_at: int = Field(alias="startedAt")
