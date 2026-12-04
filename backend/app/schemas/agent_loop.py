from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class EvidenceInternalOut(StrictModel):
    id: str
    run_id: str = Field(alias="runId")
    tool_call_id: str | None = Field(alias="toolCallId")
    source: Literal[
        "command_manager", "file_executor", "business_receipt", "user_decision"
    ]
    subject_id: str = Field(alias="subjectId")
    kind: Literal[
        "tool_result",
        "command_exit",
        "artifact",
        "host_registration",
        "user_confirmation",
    ]
    status: Literal["passed", "failed", "pending"]
    exit_code: int | None = Field(alias="exitCode")
    effect_revision: int = Field(alias="effectRevision", ge=0)
    observed_at: int = Field(alias="observedAt", ge=0)
    relative_paths: list[str] = Field(
        default_factory=list, alias="relativePaths", max_length=20
    )

    @field_validator("relative_paths")
    @classmethod
    def safe_paths(cls, values: list[str]) -> list[str]:
        for value in values:
            path = PurePosixPath(value)
            if (
                not value
                or path.is_absolute()
                or ".." in path.parts
                or "\\" in value
                or ":" in value
            ):
                raise ValueError("证据路径必须在工作区内。")
        return values


class RequiredCheckInternalOut(StrictModel):
    id: str
    kind: Literal[
        "tool_result",
        "command_exit",
        "artifact",
        "host_registration",
        "user_confirmation",
    ]
    origin: Literal["user", "confirmed_plan", "runtime", "model_proposed", "project"]
    source_id: str = Field(alias="sourceId")
    subject_id: str | None = Field(alias="subjectId")
    expected: int | bool | None
    status: Literal["pending", "passed", "failed"]
    evidence_ids: list[str] = Field(
        default_factory=list, alias="evidenceIds", max_length=128
    )


class AgentLoopSummaryOut(StrictModel):
    revision: int = Field(ge=1)
    phase: Literal[
        "running",
        "waiting_job",
        "waiting_approval",
        "waiting_host",
        "waiting_input",
        "terminal",
    ]
    outcome: (
        Literal[
            "completed",
            "blocked",
            "budget_exhausted",
            "failed",
            "cancelled",
            "interrupted",
        ]
        | None
    )
    code: str | None
    pending_job_ids: list[str] = Field(
        default_factory=list, alias="pendingJobIds", max_length=128
    )
    pending_approval_ids: list[str] = Field(
        default_factory=list, alias="pendingApprovalIds", max_length=128
    )
    pending_operation_ids: list[str] = Field(
        default_factory=list, alias="pendingOperationIds", max_length=128
    )
    pending_change_ids: list[str] = Field(
        default_factory=list, alias="pendingChangeIds", max_length=128
    )
    work_steps: int = Field(alias="workSteps", ge=0)
    model_calls: int = Field(alias="modelCalls", ge=0)
    wait_ms: int = Field(alias="waitMs", ge=0)
    active_ms: int = Field(alias="activeMs", ge=0)
    checkpoint_id: str | None = Field(alias="checkpointId")


class RunReadinessResolveInternalIn(StrictModel):
    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch", ge=1)
    sequence: int = Field(ge=1)
    local_revision: int = Field(alias="localRevision", ge=0)
    business_revision: int = Field(alias="businessRevision", ge=0)
    decision: Literal["ready", "retry", "wait", "blocked"]
    code: str | None = None
    pending_job_ids: list[str] = Field(
        default_factory=list, alias="pendingJobIds", max_length=128
    )
    pending_approval_ids: list[str] = Field(
        default_factory=list, alias="pendingApprovalIds", max_length=128
    )
    pending_operation_ids: list[str] = Field(
        default_factory=list, alias="pendingOperationIds", max_length=128
    )
    pending_change_ids: list[str] = Field(
        default_factory=list, alias="pendingChangeIds", max_length=128
    )
    evidence: list[EvidenceInternalOut] = Field(default_factory=list, max_length=128)


class RunReadinessCommitInternalIn(StrictModel):
    decision: Literal["committed"]
    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch", ge=1, strict=True)
    sequence: int = Field(ge=1, strict=True)
    local_revision: int = Field(alias="localRevision", ge=0, strict=True)
    business_revision: int = Field(alias="businessRevision", ge=0, strict=True)


class RunReadinessResolveInternalOut(StrictModel):
    run_id: str = Field(alias="runId")
    checkpoint_id: str = Field(alias="checkpointId")
    sequence: int = Field(ge=1)
    status: Literal["resolved"] = "resolved"


class ProjectChecksInternal(StrictModel):
    effect_revision: int = Field(alias="effectRevision", ge=0, strict=True)
    keys: dict[str, str] = Field(max_length=12)
    status: Literal["invalid", "observed"]
    seen_manifest: bool = Field(default=False, alias="seenManifest", strict=True)


class ReadinessRequested(StrictModel):
    kind: Literal["_agent_readiness_requested"]
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    checkpoint_id: UUID = Field(alias="checkpointId")
    sequence: int = Field(ge=1, le=32)
    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch", ge=1)
    local_revision: int = Field(alias="localRevision", ge=1)
    required_checks: list[RequiredCheckInternalOut] = Field(
        alias="requiredChecks", max_length=128
    )
    evidence: list[EvidenceInternalOut] = Field(max_length=128)
    project_checks: ProjectChecksInternal | None = Field(
        default=None, alias="projectChecks"
    )
