"""单 run 的工具事实、预算与完成检查点；模型正文不产生可信证据。"""

import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from harness.intent import (
    SourceIntent,
    SourceRequirement,
    requirements_from_messages,
    source_requirement,
)
from harness.intent import (
    classify_source_intent as classify_source_intent,
)
from harness.intent import (
    command_identity as command_identity,
)
from harness.project_checks import ProjectCheck
from harness.protocol import SourceInputInternalIn


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


ToolDisposition = Literal[
    "succeeded",
    "failed",
    "denied",
    "cancelled",
    "waiting_job",
    "waiting_approval",
    "waiting_host",
]
ToolEffect = Literal["read", "write", "command", "host", "unknown"]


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


class RunReadinessResolveInternalOut(StrictModel):
    run_id: str = Field(alias="runId")
    checkpoint_id: str = Field(alias="checkpointId")
    sequence: int = Field(ge=1)
    status: Literal["resolved"] = "resolved"


class RunReadinessCommitInternalIn(StrictModel):
    decision: Literal["committed"]
    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch", ge=1, strict=True)
    sequence: int = Field(ge=1, strict=True)
    local_revision: int = Field(alias="localRevision", ge=0, strict=True)
    business_revision: int = Field(alias="businessRevision", ge=0, strict=True)


@dataclass(frozen=True)
class LoopLimits:
    work_steps: int = 24
    model_calls: int = 32
    wait_seconds: float = 300
    active_seconds: float = 600
    ttl_seconds: float = 1800
    no_progress: int = 3
    same_failure: int = 3
    batch: int = 16


@dataclass(frozen=True)
class ToolOutcome:
    run_id: str
    tool_call_id: str
    tool_name: str
    disposition: ToolDisposition
    retryable: bool
    error_code: str | None
    job_id: str | None
    operation_id: str | None
    approval_id: str | None
    change_id: str | None
    exit_code: int | None
    effect: ToolEffect
    result: dict[str, Any] = field(repr=False)
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class Checkpoint:
    id: str
    sequence: int
    revision: int
    candidate: str = field(repr=False)
    resolution: RunReadinessResolveInternalIn | None = field(default=None, repr=False)
    awaiting_commit: bool = False
    recheck_only: bool = False


@dataclass
class LoopState:
    limits: LoopLimits = field(default_factory=LoopLimits)
    created_at: float = field(default_factory=time.monotonic)
    phase: str = "running"
    outcome: str | None = None
    code: str | None = None
    task_kind: str = "answer"
    revision: int = 1
    work_steps: int = 0
    model_calls: int = 0
    wait_ms: int = 0
    active_ms: int = 0
    no_progress: int = 0
    progress: int = 0
    last_model_progress: int = 0
    effect_revision: int = 0
    checkpoints: int = 0
    business_revision: int = 0
    checkpoint: Checkpoint | None = field(default=None, repr=False)
    advancing: bool = False
    resume_claim: str | None = field(default=None, repr=False)
    outcomes: dict[str, ToolOutcome] = field(default_factory=dict, repr=False)
    checks: dict[str, RequiredCheckInternalOut] = field(default_factory=dict)
    check_fingerprints: dict[str, str] = field(default_factory=dict, repr=False)
    evidence: list[EvidenceInternalOut] = field(default_factory=list)
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    failures: dict[str, int] = field(default_factory=dict, repr=False)
    mutations: dict[str, tuple[int, dict[str, Any]]] = field(
        default_factory=dict, repr=False
    )
    keep_running: set[str] = field(default_factory=set)
    keep_running_calls: set[str] = field(default_factory=set)
    approved_calls: set[str] = field(default_factory=set)
    dispatched_calls: set[str] = field(default_factory=set)
    reused_calls: set[str] = field(default_factory=set)
    blocked_code: str | None = None
    last_facts: set[str] = field(default_factory=set, repr=False)
    proposed_todos: set[str] = field(default_factory=set)
    remote_pending: dict[str, list[str]] = field(default_factory=dict)
    successful_effects: set[str] = field(default_factory=set, repr=False)
    approval_by_call: dict[str, str] = field(default_factory=dict)
    source_requirements: tuple[SourceRequirement, ...] = field(default=(), repr=False)
    call_start_revisions: dict[str, int] = field(default_factory=dict, repr=False)
    command_keys: dict[str, str] = field(default_factory=dict, repr=False)
    check_command_keys: dict[str, str] = field(default_factory=dict, repr=False)
    project_check_ids: set[str] = field(default_factory=set)
    confirmation_revisions: dict[str, int] = field(default_factory=dict, repr=False)

    @property
    def source_intent(self) -> SourceIntent:
        intents = {source.intent for source in self.source_requirements}
        if "execution" in intents:
            return "execution"
        if not intents or "unknown" in intents:
            return "unknown"
        return "confirmed_answer"

    @property
    def source_pending(self) -> bool:
        return not self.source_requirements or any(
            source.id not in self.checks or self.checks[source.id].status != "passed"
            for source in self.source_requirements
        )

    def bind_sources(
        self,
        messages: list[tuple[str, str]],
        workspace: str,
        source: SourceInputInternalIn | None = None,
    ) -> None:
        self.source_requirements = requirements_from_messages(
            messages, workspace, source
        )
        if self.source_intent == "execution":
            self.task_kind = "execution"
        self.activate_source_checks()

    def completion_action(
        self, *, has_text: bool, todo_ids: list[str], goal_mode: bool
    ) -> Literal[
        "publish",
        "checkpoint",
        "agent_evidence_missing",
        "agent_acceptance_failed",
        "agent_project_checks_invalid",
    ]:
        """所有推进入口共用的发布决定，正文只能成为候选。"""
        if not has_text and self.task_kind == "execution":
            return "agent_evidence_missing"
        if any(check.status == "failed" for check in self.checks.values()):
            if self.checks.get("project-manifest") is not None:
                return "agent_project_checks_invalid"
            return "agent_acceptance_failed"
        self.proposed_todos.update(todo_ids)
        if goal_mode:
            self.proposed_todos.add("goal-confirmation")
        for todo_id in self.proposed_todos:
            key = "todo:" + todo_id
            if key not in self.checks:
                self.checks[key] = RequiredCheckInternalOut.model_validate(
                    {
                        "id": key,
                        "kind": "user_confirmation",
                        "origin": "model_proposed",
                        "sourceId": todo_id,
                        "subjectId": todo_id,
                        "expected": True,
                        "status": "pending",
                        "evidenceIds": [],
                    }
                )
        if self.task_kind == "execution" or self.proposed_todos:
            return "checkpoint"
        if self.task_kind == "plan":
            return "publish"
        if (
            self.source_intent == "confirmed_answer"
            and not self.source_pending
            and all(check.status == "passed" for check in self.checks.values())
        ):
            return "publish"
        return "checkpoint"

    def activate_source_checks(self) -> None:
        for source in self.source_requirements:
            if source.id in self.checks:
                continue
            self.checks[source.id] = RequiredCheckInternalOut(
                id=source.id,
                kind="user_confirmation",
                origin=source.origin,
                sourceId=source.source_id,
                subjectId=source.id,
                expected=True,
                status=("passed" if source.intent == "confirmed_answer" else "pending"),
            )
            if source.intent == "execution" and source.command_key is not None:
                self.check_command_keys[source.id] = source.command_key

    @property
    def clarification_source(self) -> str | None:
        return next(
            (s.id for s in self.source_requirements if s.intent == "unknown"), None
        )

    def bind_input(
        self, input_id: str, text: str, workspace: str, *, clarifies: str | None
    ) -> None:
        requirement = source_requirement(input_id, "user", text, workspace)
        previous = next(
            (
                s
                for s in self.source_requirements
                if s.id == clarifies and s.intent == "unknown"
            ),
            None,
        )
        if previous is not None and requirement.intent != "unknown":
            resolved = replace(
                previous, intent=requirement.intent, command_key=requirement.command_key
            )
            self.source_requirements = tuple(
                resolved if item.id == previous.id else item
                for item in self.source_requirements
            )
            # 旧来源仍在；仅重新解释这条未知来源，已有执行验收继续生效。
            self.checks.pop(previous.id, None)
        if previous is None or requirement.intent != "unknown":
            self.source_requirements += (requirement,)
        if requirement.intent == "execution":
            self.task_kind = "execution"
        self.activate_source_checks()

    def refresh_command_checks(self) -> None:
        for key, command_key in self.check_command_keys.items():
            check = self.checks[key]
            expected = check.expected if key in self.project_check_ids else 0
            matches = [
                evidence
                for evidence in self.evidence
                if evidence.source == "command_manager"
                and evidence.kind == "command_exit"
                and evidence.effect_revision == self.effect_revision
                and self.command_keys.get(evidence.tool_call_id or "") == command_key
                and evidence.status in {"passed", "failed"}
            ]
            if matches:
                evidence = matches[-1]
                self.checks[key] = check.model_copy(
                    update={
                        "kind": "command_exit",
                        "expected": expected,
                        "status": (
                            "passed"
                            if (
                                evidence.status == "passed"
                                or key in self.project_check_ids
                            )
                            and evidence.exit_code == expected
                            else "failed"
                        ),
                        "subject_id": evidence.subject_id,
                        "evidence_ids": [evidence.id],
                    }
                )
            elif self.confirmation_revisions.get(key) != self.effect_revision:
                self.checks[key] = check.model_copy(
                    update={
                        "kind": (
                            "command_exit"
                            if key in self.project_check_ids
                            else "user_confirmation"
                        ),
                        "expected": expected if key in self.project_check_ids else True,
                        "status": "pending",
                        "subject_id": key,
                        "evidence_ids": [],
                    }
                )

    def finish_job(self, run_id: str, job_id: str, result: dict[str, Any]) -> None:
        job = self.jobs[job_id]
        job.update(
            status=result.get("status", "failed"), exitCode=result.get("exitCode")
        )
        self.evidence.append(
            EvidenceInternalOut(
                id=str(uuid4()),
                runId=run_id,
                toolCallId=job["toolCallId"],
                source="command_manager",
                subjectId=job_id,
                kind="command_exit",
                status=(
                    "passed"
                    if job["status"] == "succeeded" and job["exitCode"] == 0
                    else "failed"
                ),
                exitCode=job["exitCode"],
                effectRevision=job["startEffectRevision"],
                observedAt=int(time.time() * 1000),
            )
        )
        self.refresh_command_checks()

    def install_project_checks(
        self, declared: dict[str, ProjectCheck], invalid: bool
    ) -> None:
        for key, check in declared.items():
            if key not in self.checks:
                self.checks[key] = RequiredCheckInternalOut(
                    id=key,
                    kind="command_exit",
                    origin="project",
                    sourceId=key,
                    subjectId=key,
                    expected=check.expected_exit,
                    status="pending",
                )
                self.check_command_keys[key] = check.command_key
                self.project_check_ids.add(key)
        if invalid:
            self.checks["project-manifest"] = RequiredCheckInternalOut(
                id="project-manifest",
                kind="user_confirmation",
                origin="runtime",
                sourceId="project-manifest",
                subjectId="project-manifest",
                expected=True,
                status="failed",
            )
        else:
            self.checks.pop("project-manifest", None)
        self.refresh_command_checks()

    def budget_code(self, now: float, *, include_model: bool = True) -> str | None:
        if now - self.created_at >= self.limits.ttl_seconds:
            return "agent_budget_exhausted"
        if (
            self.active_ms >= self.limits.active_seconds * 1000
            or self.wait_ms >= self.limits.wait_seconds * 1000
        ):
            return "agent_budget_exhausted"
        if (
            include_model
            and self.model_calls >= self.limits.model_calls
            or self.work_steps >= self.limits.work_steps
        ):
            return "agent_budget_exhausted"
        if self.no_progress >= self.limits.no_progress:
            return "agent_no_progress"
        return None

    def record(self, outcome: ToolOutcome, fingerprint: str) -> None:
        if outcome.tool_call_id in self.outcomes:
            return
        self.outcomes[outcome.tool_call_id] = outcome
        if outcome.effect in {"write", "command", "host", "unknown"}:
            self.task_kind = "execution"
            self.activate_source_checks()
        elif self.task_kind == "answer":
            self.task_kind = "read_only"
        if (
            outcome.effect == "write"
            and outcome.disposition == "succeeded"
            and outcome.tool_call_id not in self.reused_calls
        ):
            self.effect_revision += 1
            for key, check in self.checks.items():
                if check.kind in {"command_exit", "user_confirmation"}:
                    self.checks[key] = check.model_copy(
                        update={
                            "kind": "user_confirmation",
                            "expected": True,
                            "subject_id": key,
                            "status": "pending",
                            "evidence_ids": [],
                        }
                    )
        if outcome.disposition in {"failed", "denied", "cancelled"}:
            failure_key = fingerprint + ":" + (outcome.error_code or "tool_failed")
            self.failures[failure_key] = self.failures.get(failure_key, 0) + 1
        if (
            outcome.tool_name == "bash" or outcome.effect in {"host", "unknown"}
        ) and outcome.disposition == "succeeded":
            self.successful_effects.add(fingerprint)
        if (
            outcome.disposition == "denied"
            or not outcome.retryable
            and outcome.disposition == "failed"
        ):
            self.blocked_code = (
                "agent_permission_blocked"
                if outcome.disposition == "denied"
                else "agent_acceptance_failed"
            )
        if outcome.effect == "host" and outcome.disposition == "cancelled":
            self.blocked_code = "agent_acceptance_failed"
        if outcome.job_id and outcome.effect == "command":
            if outcome.tool_name == "bash" or outcome.job_id not in self.jobs:
                self.jobs[outcome.job_id] = {
                    "status": outcome.result.get("status", outcome.disposition),
                    "toolCallId": outcome.tool_call_id,
                    "exitCode": outcome.exit_code,
                    "startEffectRevision": self.call_start_revisions.get(
                        outcome.tool_call_id, self.effect_revision
                    ),
                }
            else:
                original = self.jobs[outcome.job_id]
                self.call_start_revisions[outcome.tool_call_id] = original[
                    "startEffectRevision"
                ]
                original_key = self.command_keys.get(original["toolCallId"])
                if original_key is not None:
                    self.command_keys[outcome.tool_call_id] = original_key
                original.update(
                    status=outcome.result.get("status", outcome.disposition),
                    exitCode=outcome.exit_code,
                )
            if outcome.tool_call_id in self.keep_running_calls:
                if outcome.disposition == "waiting_job":
                    self.keep_running.add(outcome.job_id)
                else:
                    self.blocked_code = "agent_acceptance_failed"
        # 工具返回任意文本仅证明已返回，不能把 MCP 的 ok 当命令或文件证据。
        source = {
            "command": "command_manager",
            "write": "file_executor",
            "host": "business_receipt",
        }.get(outcome.effect)
        if outcome.effect == "unknown":
            self.checks[outcome.tool_call_id] = RequiredCheckInternalOut.model_validate(
                {
                    "id": outcome.tool_call_id,
                    "kind": "user_confirmation",
                    "origin": "runtime",
                    "sourceId": outcome.tool_call_id,
                    "subjectId": outcome.tool_call_id,
                    "expected": True,
                    "status": (
                        "pending" if outcome.disposition == "succeeded" else "failed"
                    ),
                    "evidenceIds": [],
                }
            )
            self.check_fingerprints[outcome.tool_call_id] = fingerprint
            if outcome.disposition == "succeeded":
                for key, check in tuple(self.checks.items()):
                    if self.check_fingerprints.get(key) == fingerprint:
                        self.checks[key] = check.model_copy(
                            update={"status": "pending"}
                        )
        if source is not None:
            kind = {
                "command": "command_exit",
                "write": "artifact",
                "host": "host_registration",
            }[outcome.effect]
            status = (
                "pending"
                if outcome.disposition.startswith("waiting")
                else "passed" if outcome.disposition == "succeeded" else "failed"
            )
            if (
                outcome.effect == "command"
                and outcome.exit_code is None
                and outcome.disposition in {"succeeded", "waiting_job"}
            ):
                status = "pending"
            elif outcome.effect == "command" and outcome.exit_code != 0:
                status = "failed"
            if (
                outcome.job_id in self.keep_running
                and outcome.disposition == "waiting_job"
            ):
                kind, status = "tool_result", "passed"
            if (
                outcome.tool_name == "kill_shell"
                and outcome.result.get("status") == "killed"
            ):
                kind, status = "tool_result", "passed"
            evidence = EvidenceInternalOut.model_validate(
                {
                    "id": str(uuid4()),
                    "runId": outcome.run_id,
                    "toolCallId": outcome.tool_call_id,
                    "source": source,
                    "subjectId": (
                        outcome.job_id
                        if outcome.effect == "command"
                        else (
                            outcome.change_id
                            if outcome.effect == "write"
                            else outcome.operation_id
                        )
                    )
                    or outcome.tool_call_id,
                    "kind": kind,
                    "status": status,
                    "exitCode": outcome.exit_code,
                    "effectRevision": (
                        self.call_start_revisions.get(
                            outcome.tool_call_id, self.effect_revision
                        )
                        if outcome.effect == "command"
                        else self.effect_revision
                    ),
                    "observedAt": int(time.time() * 1000),
                    "relativePaths": [],
                }
            )
            self.evidence.append(evidence)
            self.checks[outcome.tool_call_id] = RequiredCheckInternalOut.model_validate(
                {
                    "id": outcome.tool_call_id,
                    "kind": kind,
                    "origin": "runtime",
                    "sourceId": outcome.tool_call_id,
                    "subjectId": evidence.subject_id,
                    "expected": 0 if kind == "command_exit" else True,
                    "status": status,
                    "evidenceIds": [evidence.id],
                }
            )
            self.check_fingerprints[outcome.tool_call_id] = fingerprint
            if kind == "command_exit" and outcome.tool_call_id in self.command_keys:
                self.check_command_keys[outcome.tool_call_id] = self.command_keys[
                    outcome.tool_call_id
                ]
            if status == "passed":
                for key, check in tuple(self.checks.items()):
                    if self.check_fingerprints.get(key) == fingerprint:
                        self.checks[key] = check.model_copy(
                            update={"status": "passed", "evidence_ids": [evidence.id]}
                        )
        self.refresh_command_checks()
        cursor = outcome.result.get("cursor")
        fact = fingerprint + ":" + outcome.disposition
        if outcome.tool_name in {"wait", "bash_output"} and outcome.job_id:
            fact = outcome.job_id + ":" + outcome.disposition
        if isinstance(cursor, int) and cursor >= 0:
            fact += ":" + str(cursor)
        if fact not in self.last_facts:
            self.last_facts.add(fact)
            self.progress += 1
        self.revision += 1


def call_fingerprint(name: str, args: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps([name, args], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
