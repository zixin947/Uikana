from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

Sha256 = Annotated[
    str,
    StringConstraints(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    ),
]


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


class CommandJobRerunInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: UUID = Field(alias="requestId")
    source_job_id: str = Field(alias="sourceJobId")
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    workspace_path: str = Field(alias="workspacePath")
    cwd: str = Field(max_length=4096)
    command: str = Field(max_length=16384)
    tool_approval_mode: Literal["ask", "auto", "yolo"] = Field(alias="toolApprovalMode")
    permission_rules: list[PermissionRuleInternalIn] = Field(alias="permissionRules")
    confirmed: bool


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


class FileChangeSnapshotInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    run_id: str = Field(alias="runId")
    change_id: str = Field(alias="changeId")
    phase: Literal["before", "after"]
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    content: str | None


class FileChangeSnapshotAckInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    run_id: str = Field(alias="runId")
    change_id: str = Field(alias="changeId")
    phase: Literal["before", "after"]
    persisted_sha256: Sha256 | None = Field(alias="persistedSha256")


class FileChangeSnapshotAckInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    status: Literal["acknowledged"] = "acknowledged"


def validate_file_change_relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or "\x00" in value
        or "\\" in value
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or path.as_posix() != value
    ):
        raise ValueError("文件变更路径必须是规范化工作区相对路径。")
    return value


class PrivateFileChangeSnapshotInternal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    exists: bool
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    snapshot_handle: str = Field(
        alias="snapshotHandle",
        min_length=43,
        max_length=256,
        pattern=r"^[A-Za-z0-9_-]+$",
    )

    @model_validator(mode="after")
    def validate_snapshot(self) -> "PrivateFileChangeSnapshotInternal":
        if self.exists and (self.sha256 is None or self.encoding != "utf-8"):
            raise ValueError("存在的快照必须包含 sha256 和 UTF-8 编码。")
        if not self.exists and (
            self.sha256 is not None or self.size != 0 or self.encoding is not None
        ):
            raise ValueError("不存在的快照不能包含文件正文元数据。")
        return self


class PrivateFileChangeEventBase(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(alias="schemaVersion")
    event_id: str = Field(alias="eventId")
    run_id: str = Field(alias="runId", min_length=1)
    conversation_id: str = Field(alias="conversationId", min_length=1)
    change_id: str = Field(alias="changeId", min_length=1)
    tool_call_id: str = Field(alias="toolCallId", min_length=1)
    tool_name: Literal["write_file", "edit_file"] = Field(alias="toolName")
    relative_path: str = Field(alias="relativePath")
    sequence: int = Field(ge=1)
    captured_at: int = Field(alias="capturedAt", ge=0)

    _validate_relative_path = field_validator("relative_path")(
        validate_file_change_relative_path
    )

    def validate_event_id(self, phase: str) -> None:
        if self.event_id != f"{self.run_id}:{self.change_id}:{phase}":
            raise ValueError("private 文件事件 eventId 与绑定字段不一致。")


class FileChangePrepareInternalEvent(PrivateFileChangeEventBase):
    kind: Literal["_file_change_prepare"]
    before: PrivateFileChangeSnapshotInternal
    planned_after_sha256: Sha256 = Field(alias="plannedAfterSha256")
    planned_after_size: int = Field(alias="plannedAfterSize", ge=0, le=1_048_576)

    @model_validator(mode="after")
    def validate_prepare(self) -> "FileChangePrepareInternalEvent":
        self.validate_event_id("prepare")
        return self


class FileChangeCommitInternalEvent(PrivateFileChangeEventBase):
    kind: Literal["_file_change_commit"]
    after: PrivateFileChangeSnapshotInternal

    @model_validator(mode="after")
    def validate_commit(self) -> "FileChangeCommitInternalEvent":
        self.validate_event_id("commit")
        if not self.after.exists:
            raise ValueError("commit after 快照必须存在。")
        return self


class FileChangeAbortInternalEvent(PrivateFileChangeEventBase):
    kind: Literal["_file_change_abort"]
    error_code: str = Field(alias="errorCode", min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def validate_abort(self) -> "FileChangeAbortInternalEvent":
        self.validate_event_id("abort")
        return self


PrivateFileChangeInternalEvent = Annotated[
    FileChangePrepareInternalEvent
    | FileChangeCommitInternalEvent
    | FileChangeAbortInternalEvent,
    Field(discriminator="kind"),
]
PRIVATE_FILE_CHANGE_INTERNAL_EVENT_ADAPTER: TypeAdapter[
    PrivateFileChangeInternalEvent
] = TypeAdapter(PrivateFileChangeInternalEvent)


class ToolStepInternalEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["tool_step_started", "tool_step_succeeded", "tool_step_failed"]
    event_id: str = Field(alias="eventId")
    run_id: str = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    tool_call_id: str = Field(alias="toolCallId")
    tool_name: str = Field(alias="toolName")
    relative_path: str | None = Field(default=None, alias="relativePath")
    error_code: str | None = Field(default=None, alias="errorCode")
    created_at: int = Field(alias="createdAt", ge=0)

    @field_validator("relative_path")
    @classmethod
    def validate_optional_path(cls, value: str | None) -> str | None:
        return validate_file_change_relative_path(value) if value is not None else None
