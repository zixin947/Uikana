from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

SessionPermissionMode = Literal["auto", "plan"]
ToolApprovalMode = Literal["ask", "auto", "yolo", "plan"]


def session_permission_mode(value: object) -> SessionPermissionMode:
    return "plan" if value == "plan" else "auto"


WorkspacePlatform = Literal["macos"]
WorkspaceAccessStatus = Literal["unknown", "ok", "missing", "denied", "partial"]
WorkspaceBindingMode = Literal["project", "explicit", "isolated"]
RuleScope = Literal["conversation", "workspace"]
RuleMatchType = Literal["literal", "glob"]
RuleDecision = Literal["allow", "ask", "deny"]
RuleCreatedFrom = Literal["user", "approval"]
RunStatus = Literal[
    "running",
    "waiting_approval",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
    "paused",
]
ApprovalStatus = Literal["pending", "approved", "denied", "expired", "interrupted"]
# 跳过：用户不替 Agent 作选择，Agent 停下来等下一条消息。
QuestionStatus = Literal["pending", "answered", "skipped", "expired", "interrupted"]
DecisionScope = Literal["once", "conversation", "workspace"]
ToolAuditRecordType = Literal["tool_execution", "approval_decision"]
ToolAuditEventName = Literal["started", "done", "approval_resolved"]
ToolAuditStatus = Literal[
    "started", "succeeded", "failed", "denied", "approved", "expired"
]


class WorkspaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_path: str | None = Field(default=None, alias="workspacePath")
    binding_mode: Literal["project", "explicit"] | None = Field(
        default=None, alias="bindingMode"
    )
    workspace_platform: WorkspacePlatform = Field(
        default="macos",
        alias="workspacePlatform",
    )

    @model_validator(mode="after")
    def validate_binding(self) -> "WorkspaceIn":
        if self.binding_mode == "project":
            if self.workspace_path is not None:
                raise ValueError("使用项目目录时请勿指定目录路径。")
        elif self.workspace_path is None:
            raise ValueError("请选择工作文件夹。")
        return self


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    workspace_id: str = Field(alias="workspaceId")
    workspace_name: str = Field(alias="workspaceName")
    folder_id: str = Field(alias="folderId")
    workspace_path: str | None = Field(alias="workspacePath")
    workspace_platform: WorkspacePlatform = Field(alias="workspacePlatform")
    binding_mode: WorkspaceBindingMode = Field(alias="bindingMode")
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
    tool_approval_mode: SessionPermissionMode = Field(alias="toolApprovalMode")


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


class CancelAgentRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    conversation_id: str = Field(alias="conversationId", min_length=1, max_length=160)


class StopCommandIn(CancelAgentRunIn):
    kind: Literal["call", "job"]
    id: str = Field(min_length=1, max_length=256)


class CommandJobOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    command: str
    status: Literal["running", "done", "failed", "killed", "interrupted"]
    output: str
    started_at: int = Field(alias="startedAt")
    exit_code: int | None = Field(default=None, alias="exitCode")


class AgentRunOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    conversation_id: str = Field(alias="conversationId")
    trigger_message_id: str | None = Field(alias="triggerMessageId")
    status: RunStatus
    workspace_path: str = Field(alias="workspacePath")
    workspace_platform: str = Field(alias="workspacePlatform")
    tool_approval_mode: ToolApprovalMode = Field(alias="toolApprovalMode")
    model: str
    failure_reason: str | None = Field(alias="failureReason")
    interrupted_reason: str | None = Field(alias="interruptedReason")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    started_at: int | None = Field(alias="startedAt")
    finished_at: int | None = Field(alias="finishedAt")
    goal: dict[str, Any] | None = None
    steps: list[dict[str, Any]] = Field(default_factory=list)
    command_jobs: list[CommandJobOut] = Field(default_factory=list, alias="commandJobs")
    approvals: list["ApprovalOut"] = Field(default_factory=list)
    questions: list["AgentQuestionOut"] = Field(default_factory=list)


class ApprovalDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision: Literal["approved", "denied"]
    decision_scope: DecisionScope | None = Field(default=None, alias="decisionScope")
    reason: str | None = None


class ApprovalOut(BaseModel):
    approval_scope: Literal["once"] | None = Field(default=None, alias="approvalScope")
    allow_always: bool = Field(default=False, alias="allowAlways")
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


class QuestionOptionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    description: str = ""


class QuestionItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    header: str
    question: str
    options: list[QuestionOptionOut]
    multi_select: bool = Field(alias="multiSelect")


class QuestionAnswerIn(BaseModel):
    """other 为用户自己写的回答，可与多选项同时提交，单选题二者只能有一项。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    question_id: str = Field(alias="questionId", min_length=1, max_length=64)
    selected: list[str] = Field(default_factory=list, max_length=8)
    other: str = Field(default="", max_length=4096)


class QuestionReplyIn(BaseModel):
    """answers 为空表示跳过。"""

    model_config = ConfigDict(extra="forbid")

    answers: list[QuestionAnswerIn] = Field(max_length=8)


class AgentQuestionOut(BaseModel):
    """Agent 在回合中向用户提出的一组问题，回答后同一回合继续。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    questions: list[QuestionItemOut]
    status: QuestionStatus
    answers: list[QuestionAnswerIn] = Field(default_factory=list)
    created_at: int = Field(alias="createdAt")
    resolved_at: int | None = Field(alias="resolvedAt")


class AgentRunsOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    items: list[AgentRunOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")
