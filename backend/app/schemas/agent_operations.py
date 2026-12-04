from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AgentOperationStatus = Literal[
    "requested",
    "waiting_host",
    "waiting_approval",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "interrupted",
]


class AgentOperationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    operation_type: str = Field(alias="operationType")
    executor: Literal["ai_runtime", "business_api"]
    status: AgentOperationStatus
    subject_type: str | None = Field(default=None, alias="subjectType")
    subject_id: str | None = Field(default=None, alias="subjectId")
    child_run_ids: list[UUID] | None = Field(default=None, alias="childRunIds")
    approval_id: UUID | None = Field(default=None, alias="approvalId")
    public_summary: str = Field(alias="publicSummary", max_length=512)
    error_code: str | None = Field(default=None, alias="errorCode")
    requires_user_action: bool = Field(alias="requiresUserAction")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    finished_at: int | None = Field(default=None, alias="finishedAt")


class AgentOperationsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    items: list[AgentOperationOut]


class AgentOperationPrivateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    operation_id: UUID = Field(alias="operationId")
    idempotency_key: str = Field(alias="idempotencyKey", min_length=1, max_length=128)
    operation_type: str = Field(alias="operationType", min_length=1, max_length=128)
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    tool_call_id: str = Field(alias="toolCallId", min_length=1, max_length=256)
    payload: dict[str, Any] = Field(default_factory=dict, repr=False)


class AgentOperationStatusMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["agent_operation_status"] = "agent_operation_status"
    operation: AgentOperationOut
    event_cursor: int | None = Field(default=None, alias="eventCursor")
