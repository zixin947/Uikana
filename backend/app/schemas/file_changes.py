from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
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
FileChangeToolName = Literal["write_file", "edit_file"]
FileChangeStatus = Literal["pending", "accepted", "rejected", "reverted"]
FileChangeDecision = Literal["accepted", "rejected", "reverted"]
FileChangeIngestState = Literal["prepared", "complete", "recovery_required"]
FileChangeLedgerEventName = Literal[
    "prepared",
    "committed",
    "aborted",
    "recovered_commit",
    "decision_applied",
    "decision_recovered",
]


def validate_relative_path(value: str) -> str:
    if not value or "\x00" in value or "\\" in value:
        raise ValueError("文件变更路径必须是规范化工作区相对路径。")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in value.split("/")):
        raise ValueError("文件变更路径必须是规范化工作区相对路径。")
    if path.as_posix() != value:
        raise ValueError("文件变更路径必须是规范化工作区相对路径。")
    return value


class FileChangeModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class AgentFileSnapshotMetaOut(FileChangeModel):
    exists: bool
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: bool
    truncated: bool
    content_available: bool = Field(alias="contentAvailable")

    @model_validator(mode="after")
    def validate_snapshot(self) -> AgentFileSnapshotMetaOut:
        if not self.exists and (
            self.sha256 is not None
            or self.size != 0
            or self.encoding is not None
            or self.content_available
        ):
            raise ValueError("不存在的快照不能包含正文元数据。")
        if self.exists and (self.sha256 is None or self.encoding != "utf-8"):
            raise ValueError("存在的文本快照必须包含 sha256 和 UTF-8 编码。")
        return self


class AgentFileChangeOut(FileChangeModel):
    id: UUID
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    tool_call_id: str = Field(alias="toolCallId", min_length=1)
    tool_name: FileChangeToolName = Field(alias="toolName")
    relative_path: str = Field(alias="relativePath")
    project_title: str | None = Field(default=None, alias="projectTitle")
    sequence: int = Field(ge=1)
    previous_change_id: UUID | None = Field(alias="previousChangeId")
    status: FileChangeStatus
    revision: int = Field(ge=1)
    actionable: bool
    blocked_by_change_id: UUID | None = Field(alias="blockedByChangeId")
    before: AgentFileSnapshotMetaOut
    after: AgentFileSnapshotMetaOut
    created_at: int = Field(alias="createdAt", ge=0)
    updated_at: int = Field(alias="updatedAt", ge=0)
    decided_at: int | None = Field(alias="decidedAt", ge=0)

    _validate_relative_path = field_validator("relative_path")(validate_relative_path)


class AgentFileChangeDetailOut(AgentFileChangeOut):
    before_content: str | None = Field(alias="beforeContent")
    after_content: str | None = Field(alias="afterContent")
    diff_available: bool = Field(alias="diffAvailable")


class AgentFileChangeSummaryOut(FileChangeModel):
    pending: int = Field(ge=0)
    accepted: int = Field(ge=0)
    rejected: int = Field(ge=0)
    reverted: int = Field(ge=0)
    total: int = Field(ge=0)


class AgentFileChangesOut(FileChangeModel):
    run_id: UUID = Field(alias="runId")
    items: list[AgentFileChangeOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")
    summary: AgentFileChangeSummaryOut


class AgentFileChangeDecisionIn(FileChangeModel):
    decision: FileChangeDecision
    expected_sha256: Sha256 = Field(alias="expectedSha256")
    idempotency_key: str = Field(alias="idempotencyKey", min_length=1, max_length=128)


class AgentFileChangeBulkItemIn(FileChangeModel):
    change_id: UUID = Field(alias="changeId")
    expected_sha256: Sha256 = Field(alias="expectedSha256")
    idempotency_key: str = Field(alias="idempotencyKey", min_length=1, max_length=128)


class AgentFileChangesBulkDecisionIn(FileChangeModel):
    decision: FileChangeDecision
    items: list[AgentFileChangeBulkItemIn] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_unique_changes(self) -> AgentFileChangesBulkDecisionIn:
        change_ids = [item.change_id for item in self.items]
        if len(change_ids) != len(set(change_ids)):
            raise ValueError("批量文件决策中的 changeId 不能重复。")
        return self


class AgentFileChangeErrorOut(FileChangeModel):
    code: str
    message: str
    details: dict[str, str | int | None] | None = None


class AgentFileChangeBulkResultOut(FileChangeModel):
    change_id: UUID = Field(alias="changeId")
    ok: bool
    change: AgentFileChangeOut | None = None
    error: AgentFileChangeErrorOut | None = None

    @model_validator(mode="after")
    def validate_result(self) -> AgentFileChangeBulkResultOut:
        if self.ok == (self.change is None) or self.ok == (self.error is not None):
            raise ValueError("批量文件决策结果必须只包含 change 或 error。")
        return self


class AgentFileChangesBulkSummaryOut(FileChangeModel):
    requested: int = Field(ge=0)
    succeeded: int = Field(ge=0)
    failed: int = Field(ge=0)


class AgentFileChangesBulkDecisionOut(FileChangeModel):
    run_id: UUID = Field(alias="runId")
    decision: FileChangeDecision
    atomic: Literal[False] = False
    results: list[AgentFileChangeBulkResultOut]
    summary: AgentFileChangesBulkSummaryOut


class PrivateFileSnapshotIn(FileChangeModel):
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
    def validate_snapshot(self) -> PrivateFileSnapshotIn:
        if self.exists:
            if self.sha256 is None or self.encoding != "utf-8":
                raise ValueError("存在的 private 快照必须包含完整绑定字段。")
        elif self.sha256 is not None or self.size != 0 or self.encoding is not None:
            raise ValueError("不存在的 private 快照不能携带正文元数据。")
        return self


class FileChangeSnapshotInternalOut(FileChangeModel):
    run_id: UUID = Field(alias="runId")
    change_id: UUID = Field(alias="changeId")
    phase: Literal["before", "after"]
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    content: str | None

    @model_validator(mode="after")
    def validate_content(self) -> FileChangeSnapshotInternalOut:
        if self.content is None:
            if self.sha256 is not None or self.size != 0 or self.encoding is not None:
                raise ValueError("空快照正文必须匹配不存在文件的元数据。")
            return self
        encoded = self.content.encode("utf-8")
        if (
            self.sha256 is None
            or self.encoding != "utf-8"
            or len(encoded) != self.size
            or hashlib.sha256(encoded).hexdigest() != self.sha256
        ):
            raise ValueError("快照正文与 sha256/size 元数据不一致。")
        return self


class FileChangeSnapshotAckInternalIn(FileChangeModel):
    run_id: UUID = Field(alias="runId")
    change_id: UUID = Field(alias="changeId")
    phase: Literal["before", "after"]
    persisted_sha256: Sha256 | None = Field(alias="persistedSha256")


class FileChangeSnapshotAckInternalOut(FileChangeModel):
    ok: Literal[True]
    status: Literal["acknowledged"]


class PrivateFileChangeEventBase(FileChangeModel):
    schema_version: Literal[1] = Field(alias="schemaVersion")
    event_id: str = Field(alias="eventId", min_length=1, max_length=256)
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId", min_length=1)
    change_id: UUID = Field(alias="changeId")
    tool_call_id: str = Field(alias="toolCallId", min_length=1, max_length=256)
    tool_name: FileChangeToolName = Field(alias="toolName")
    relative_path: str = Field(alias="relativePath")
    project_id: str | None = Field(
        default=None, alias="projectId", min_length=1, max_length=160
    )
    sequence: int = Field(ge=1)
    captured_at: int = Field(alias="capturedAt", ge=0)

    _validate_relative_path = field_validator("relative_path")(validate_relative_path)

    def validate_event_id(self, phase: str) -> None:
        expected = f"{self.run_id}:{self.change_id}:{phase}"
        if self.event_id != expected:
            raise ValueError("private 文件事件 eventId 与绑定字段不一致。")


class FileChangePrepareEventIn(PrivateFileChangeEventBase):
    kind: Literal["_file_change_prepare"]
    before: PrivateFileSnapshotIn
    planned_after_sha256: Sha256 = Field(alias="plannedAfterSha256")
    planned_after_size: int = Field(alias="plannedAfterSize", ge=0, le=1_048_576)

    @model_validator(mode="after")
    def validate_prepare(self) -> FileChangePrepareEventIn:
        self.validate_event_id("prepare")
        return self


class FileChangeCommitEventIn(PrivateFileChangeEventBase):
    kind: Literal["_file_change_commit"]
    after: PrivateFileSnapshotIn

    @model_validator(mode="after")
    def validate_commit(self) -> FileChangeCommitEventIn:
        self.validate_event_id("commit")
        if not self.after.exists:
            raise ValueError("commit after 快照必须存在。")
        return self


class FileChangeAbortEventIn(PrivateFileChangeEventBase):
    kind: Literal["_file_change_abort"]
    error_code: str = Field(alias="errorCode", min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def validate_abort(self) -> FileChangeAbortEventIn:
        self.validate_event_id("abort")
        return self


PrivateFileChangeEvent = Annotated[
    FileChangePrepareEventIn | FileChangeCommitEventIn | FileChangeAbortEventIn,
    Field(discriminator="kind"),
]
PRIVATE_FILE_CHANGE_EVENT_ADAPTER: TypeAdapter[PrivateFileChangeEvent] = TypeAdapter(
    PrivateFileChangeEvent
)


class FileChangeDetectedEventOut(FileChangeModel):
    project_title: str | None = Field(
        default=None, alias="projectTitle", exclude_if=lambda title: title is None
    )
    kind: Literal["file_change_detected"]
    event_id: str = Field(alias="eventId")
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    change_id: UUID = Field(alias="changeId")
    tool_call_id: str = Field(alias="toolCallId")
    tool_name: FileChangeToolName = Field(alias="toolName")
    relative_path: str = Field(alias="relativePath")
    sequence: int = Field(ge=1)
    status: Literal["pending"]
    revision: Literal[1]
    created_at: int = Field(alias="createdAt", ge=0)

    _validate_relative_path = field_validator("relative_path")(validate_relative_path)

    @model_validator(mode="after")
    def validate_event_id(self) -> FileChangeDetectedEventOut:
        expected = f"{self.run_id}:{self.change_id}:detected:1"
        if self.event_id != expected:
            raise ValueError("file_change_detected eventId 无效。")
        return self


class FileChangeSnapshotEventOut(FileChangeModel):
    kind: Literal["file_change_snapshot"]
    event_id: str = Field(alias="eventId")
    run_id: UUID = Field(alias="runId")
    change_id: UUID = Field(alias="changeId")
    before: AgentFileSnapshotMetaOut
    after: AgentFileSnapshotMetaOut
    diff_available: bool = Field(alias="diffAvailable")
    revision: Literal[1]

    @model_validator(mode="after")
    def validate_event_id(self) -> FileChangeSnapshotEventOut:
        expected = f"{self.run_id}:{self.change_id}:snapshot:1"
        if self.event_id != expected:
            raise ValueError("file_change_snapshot eventId 无效。")
        return self


class FileChangeDecisionRequiredEventOut(FileChangeModel):
    kind: Literal["file_change_decision_required"]
    event_id: str = Field(alias="eventId")
    run_id: UUID = Field(alias="runId")
    change_id: UUID = Field(alias="changeId")
    allowed_decisions: tuple[Literal["accepted"], Literal["rejected"]] = Field(
        alias="allowedDecisions"
    )
    expected_sha256: Sha256 = Field(alias="expectedSha256")
    revision: Literal[1]

    @model_validator(mode="after")
    def validate_event_id(self) -> FileChangeDecisionRequiredEventOut:
        expected = f"{self.run_id}:{self.change_id}:decision-required:1"
        if self.event_id != expected:
            raise ValueError("file_change_decision_required eventId 无效。")
        return self


class ToolStepEventOut(FileChangeModel):
    kind: Literal["tool_step_started", "tool_step_succeeded", "tool_step_failed"]
    event_id: str = Field(alias="eventId")
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    tool_call_id: str = Field(alias="toolCallId")
    tool_name: str = Field(alias="toolName")
    relative_path: str | None = Field(default=None, alias="relativePath")
    error_code: str | None = Field(default=None, alias="errorCode")
    created_at: int = Field(alias="createdAt", ge=0)

    @field_validator("relative_path")
    @classmethod
    def validate_optional_relative_path(cls, value: str | None) -> str | None:
        return validate_relative_path(value) if value is not None else None


PublicFileChangeEvent = Annotated[
    FileChangeDetectedEventOut
    | FileChangeSnapshotEventOut
    | FileChangeDecisionRequiredEventOut,
    Field(discriminator="kind"),
]
PUBLIC_FILE_CHANGE_EVENT_ADAPTER: TypeAdapter[PublicFileChangeEvent] = TypeAdapter(
    PublicFileChangeEvent
)


class StoredFileSnapshotMeta(FileChangeModel):
    exists: bool
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    snapshot_path: str | None

    @model_validator(mode="after")
    def validate_stored_snapshot(self) -> StoredFileSnapshotMeta:
        if self.exists:
            if (
                self.sha256 is None
                or self.encoding != "utf-8"
                or not self.snapshot_path
            ):
                raise ValueError("存在的 ledger 快照必须包含相对快照路径。")
            validate_relative_path(self.snapshot_path)
        elif (
            self.sha256 is not None
            or self.size != 0
            or self.encoding is not None
            or self.snapshot_path is not None
        ):
            raise ValueError("不存在的 ledger 快照字段必须为空。")
        return self


class FileChangeIndexRecord(FileChangeModel):
    id: UUID
    run_id: UUID
    conversation_id: str
    workspace_id: str
    tool_call_id: str
    tool_name: FileChangeToolName
    relative_path: str
    sequence: int = Field(ge=1)
    previous_change_id: UUID | None
    planned_after_sha256: Sha256
    planned_after_size: int = Field(ge=0, le=1_048_576)
    ingest_state: FileChangeIngestState
    status: FileChangeStatus | None
    revision: int = Field(ge=0)
    before: StoredFileSnapshotMeta
    after: StoredFileSnapshotMeta | None
    created_at: int = Field(ge=0)
    updated_at: int = Field(ge=0)
    decided_at: int | None = Field(ge=0)
    decision_id: UUID | None
    error_code: str | None

    _validate_relative_path = field_validator("relative_path")(validate_relative_path)

    @model_validator(mode="after")
    def validate_state(self) -> FileChangeIndexRecord:
        if self.ingest_state == "prepared" and (
            self.after is not None or self.status is not None or self.revision != 0
        ):
            raise ValueError("prepared 记录必须保持 revision=0 且没有 after/status。")
        if self.ingest_state == "complete" and (
            self.after is None
            or not self.after.exists
            or self.status is None
            or self.revision < 1
        ):
            raise ValueError("complete 记录必须包含 after、状态和有效 revision。")
        if (
            self.ingest_state == "complete"
            and self.after is not None
            and (
                self.after.sha256 != self.planned_after_sha256
                or self.after.size != self.planned_after_size
            )
        ):
            raise ValueError("complete after 必须匹配 plannedAfter 元数据。")
        return self


class FileChangeIndexDocument(FileChangeModel):
    schema_version: Literal[1]
    updated_at: int = Field(ge=0)
    items: list[FileChangeIndexRecord]

    @model_validator(mode="after")
    def validate_unique_changes(self) -> FileChangeIndexDocument:
        change_ids = [item.id for item in self.items]
        if len(change_ids) != len(set(change_ids)):
            raise ValueError("文件变更索引不能包含重复 changeId。")
        return self


class FileChangeLedgerEvent(FileChangeModel):
    schema_version: Literal[1]
    event_id: str
    event: FileChangeLedgerEventName
    change_id: UUID
    run_id: UUID
    conversation_id: str
    workspace_id: str
    tool_call_id: str
    tool_name: FileChangeToolName
    relative_path: str
    sequence: int = Field(ge=1)
    previous_change_id: UUID | None = None
    revision: int = Field(ge=0)
    at: int = Field(ge=0)
    planned_after_sha256: Sha256 | None = None
    planned_after_size: int | None = Field(default=None, ge=0, le=1_048_576)
    before: StoredFileSnapshotMeta | None = None
    after: StoredFileSnapshotMeta | None = None
    error_code: str | None = None
    decision: FileChangeDecision | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    expected_sha256: Sha256 | None = None
    resulting_sha256: Sha256 | None = None

    _validate_relative_path = field_validator("relative_path")(validate_relative_path)

    @model_validator(mode="after")
    def validate_event_fields(self) -> FileChangeLedgerEvent:
        if self.event == "prepared" and (
            self.revision != 0
            or self.before is None
            or self.planned_after_sha256 is None
            or self.planned_after_size is None
        ):
            raise ValueError("prepared 事件字段不完整。")
        if self.event in {"committed", "recovered_commit"} and (
            self.revision < 1 or self.after is None or not self.after.exists
        ):
            raise ValueError("commit 事件必须包含完整 after 快照元数据。")
        if self.event == "aborted" and not self.error_code:
            raise ValueError("aborted 事件必须包含 error_code。")
        if self.event in {"decision_applied", "decision_recovered"} and (
            self.decision is None
            or self.idempotency_key is None
            or self.expected_sha256 is None
        ):
            raise ValueError("decision 事件字段不完整。")
        return self


class FileChangeDecisionJournal(FileChangeModel):
    schema_version: Literal[1]
    decision_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=128)
    run_id: UUID
    change_id: UUID
    workspace_id: str
    relative_path: str
    decision: Literal["rejected", "reverted"]
    expected_sha256: Sha256
    target_exists: bool
    target_sha256: Sha256 | None
    target_size: int = Field(ge=0, le=1_048_576)
    state: Literal["prepared", "file_applied"]
    created_at: int = Field(ge=0)
    updated_at: int = Field(ge=0)

    _validate_relative_path = field_validator("relative_path")(validate_relative_path)

    @model_validator(mode="after")
    def validate_target(self) -> FileChangeDecisionJournal:
        if self.target_exists and self.target_sha256 is None:
            raise ValueError("存在的恢复目标必须包含 sha256。")
        if not self.target_exists and (
            self.target_sha256 is not None or self.target_size != 0
        ):
            raise ValueError("不存在的恢复目标不能包含文件元数据。")
        return self


def dump_public_model(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json", by_alias=True, exclude_none=False)
