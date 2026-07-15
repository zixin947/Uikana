from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ModelsListInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: SecretStr = Field(alias="apiKey")
    base_url: str = Field(alias="baseUrl")


class ModelsListInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: list[str]


class ChatMessageInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class PermissionRuleInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    scope: Literal["conversation", "workspace"]
    conversation_id: str | None = Field(default=None, alias="conversationId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    tool_name: str = Field(alias="toolName")
    subject: str
    match_type: Literal["literal", "glob"] = Field(alias="matchType")
    decision: Literal["allow", "ask", "deny"]
    created_from: Literal["user", "approval"] | None = Field(
        default=None,
        alias="createdFrom",
    )


class ChatStreamInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: SecretStr = Field(alias="apiKey")
    base_url: str = Field(alias="baseUrl")
    model: str
    temperature: float = Field(ge=0, le=2)
    messages: list[ChatMessageInternalIn] = Field(min_length=1)
    conversation_id: str | None = Field(default=None, alias="conversationId")
    run_id: str | None = Field(default=None, alias="runId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    workspace_platform: Literal["macos"] | None = Field(
        default=None,
        alias="workspacePlatform",
    )
    tool_approval_mode: Literal["ask", "auto", "yolo"] | None = Field(
        default=None,
        alias="toolApprovalMode",
    )
    permission_rules: list[PermissionRuleInternalIn] = Field(
        default_factory=list,
        alias="permissionRules",
    )

    @property
    def is_agent_request(self) -> bool:
        return all(
            value is not None
            for value in (
                self.conversation_id,
                self.run_id,
                self.workspace_path,
                self.workspace_platform,
                self.tool_approval_mode,
            )
        )


class ApprovalDecisionInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision: Literal["approved", "denied"]
    decision_scope: Literal["once", "conversation", "workspace"] | None = Field(
        default=None,
        alias="decisionScope",
    )
    reason: str | None = None


class RuntimeHealthInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch")
    started_at: int = Field(alias="startedAt")
    active_run_ids: list[str] = Field(alias="activeRunIds")
    active_job_ids: list[str] = Field(alias="activeJobIds")


class RuntimeActionInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    ok: bool = True
    status: str
    detail: dict[str, Any] = Field(default_factory=dict)


class WorkspacePreflightInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_path: str = Field(alias="workspacePath", min_length=1)
    workspace_platform: Literal["macos"] = Field(alias="workspacePlatform")
    checks: list[Literal["read", "write", "bash"]] = Field(min_length=1)


class WorkspacePreflightInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    access_status: Literal["ok", "missing", "denied", "partial"] = Field(
        alias="accessStatus"
    )
    runtime_owner: str = Field(alias="runtimeOwner")
    read_ok: bool = Field(alias="readOk")
    write_ok: bool = Field(alias="writeOk")
    bash_ok: bool = Field(alias="bashOk")
    error_code: str | None = Field(default=None, alias="errorCode")
    message: str | None = None
