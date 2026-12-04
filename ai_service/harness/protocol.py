"""宿主与 Agent 之间传递的受信用户输入。"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HarnessPayload(BaseModel):
    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, hide_input_in_errors=True
    )


class UserSourceIn(HarnessPayload):
    message_id: str | None = Field(alias="messageId")
    text: str = Field(repr=False)


class ConfirmedPlanSourceIn(HarnessPayload):
    plan_id: str = Field(alias="planId", min_length=1)
    text: str = Field(repr=False)


class SourceInputInternalIn(HarnessPayload):
    user: UserSourceIn | None = Field(repr=False)
    confirmed_plan: ConfirmedPlanSourceIn | None = Field(
        alias="confirmedPlan", repr=False
    )


class RunInputInternalIn(HarnessPayload):
    conversation_id: str = Field(alias="conversationId", min_length=1)
    runtime_instance_id: str = Field(alias="runtimeInstanceId", min_length=1)
    runtime_epoch: int = Field(alias="runtimeEpoch", strict=True, ge=1)
    input_id: UUID = Field(alias="inputId")
    sequence: int = Field(strict=True, ge=1)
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


class RunInputInternalOut(HarnessPayload):
    input_id: UUID = Field(alias="inputId")
    sequence: int
    state: Literal["buffered", "consumed", "late"]


class GoalRemaining(HarnessPayload):
    model_calls: int = Field(alias="modelCalls", strict=True, ge=1, le=32)
    work_steps: int = Field(alias="workSteps", strict=True, ge=1, le=24)
    wait_ms: int = Field(alias="waitMs", strict=True, ge=1, le=300000)
    active_ms: int = Field(alias="activeMs", strict=True, ge=1, le=600000)
    turns: int = Field(strict=True, ge=1, le=4)


class GoalTurnInternalIn(HarnessPayload):
    goal_id: str = Field(alias="goalId", min_length=1)
    ordinal: int = Field(strict=True, ge=1, le=16)
    scope: Literal["step", "final"]
    step_source_ids: list[str] = Field(
        alias="stepSourceIds", min_length=1, max_length=4
    )
    remaining: GoalRemaining
    deadline_at: int = Field(alias="deadlineAt", strict=True, ge=1)
    file_path: str | None = Field(
        default=None, alias="filePath", min_length=1, max_length=512
    )

    @field_validator("file_path")
    @classmethod
    def safe_artifact_path(cls, value: str | None) -> str | None:
        if value is not None and (
            "\\" in value
            or ":" in value
            or any(ord(char) < 32 for char in value)
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            raise ValueError("目标文件必须是工作区相对路径。")
        return value


class SubtaskRequest(HarnessPayload):
    task: str = Field(min_length=1, max_length=2048, repr=False)
    relative_paths: list[str] = Field(
        alias="relativePaths", min_length=1, max_length=16
    )

    @field_validator("relative_paths")
    @classmethod
    def canonical_paths(cls, paths: list[str]) -> list[str]:
        if len(set(paths)) != len(paths) or any(
            len(path) > 512
            or "\\" in path
            or any(ord(char) < 32 for char in path)
            or any(part in {"", ".", ".."} for part in path.split("/"))
            for path in paths
        ):
            raise ValueError("子任务文件路径必须为工作区内的规范相对路径。")
        return paths


class SubtaskLimits(HarnessPayload):
    model_calls: int = Field(alias="modelCalls", strict=True, ge=1, le=6)
    work_steps: int = Field(alias="workSteps", strict=True, ge=0, le=8)
    wait_ms: int = Field(alias="waitMs", strict=True, ge=1, le=60000)
    active_ms: int = Field(alias="activeMs", strict=True, ge=1, le=60000)


MAX_TEAM_DEPTH = 3


class SubtaskInternalIn(HarnessPayload):
    parent_run_id: UUID = Field(alias="parentRunId")
    operation_id: UUID = Field(alias="operationId")
    depth: int = Field(strict=True, ge=1, le=MAX_TEAM_DEPTH)
    relative_paths: list[str] = Field(
        alias="relativePaths", min_length=1, max_length=16
    )
    limits: SubtaskLimits
    deadline_at: int = Field(alias="deadlineAt", strict=True, ge=1)
    team_slot: int | None = Field(
        default=None, alias="teamSlot", ge=0, le=3, strict=True
    )
    session_id: UUID | None = Field(default=None, alias="sessionId")


class CancelRunInternalIn(HarnessPayload):
    conversation_id: str = Field(alias="conversationId", min_length=1)
    runtime_instance_id: str = Field(alias="runtimeInstanceId", min_length=1)
    runtime_epoch: int = Field(alias="runtimeEpoch", strict=True, ge=1)
