"""单 run 的工具事实、预算与完成检查点；模型正文不产生可信证据。"""

import hashlib
import json
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    origin: Literal["user", "confirmed_plan", "runtime", "model_proposed"]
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


CONFIRMED_PLAN_PREFIX = (
    "用户已经确认以下计划。本轮必须按该计划执行；如计划与当前上下文冲突，"
    "先说明冲突并请求用户确认，不要擅自扩大范围。\n\n"
)


SourceIntent = Literal["confirmed_answer", "execution", "unknown"]


def requests_execution(content: str) -> bool:
    """只作正向执行检测；False 不授予答疑豁免，也不解析或授权命令。"""
    chinese = re.compile(
        r"^(?:(?:然后|接着|首先|最后|现在|立即|立刻|马上|先|再|请你|请|你|"
        r"务必|实际|真正|直接|我希望你|我需要你|帮我|帮忙|麻烦你|麻烦|劳驾|"
        r"能否|能不能|可以|可否|可不可以)\s*)*"
        r"(?:运行|执行|启动|安装|修复|修改|写入|删除|构建|编译|部署)\s*(?P<target>.*)$"
    )
    english = re.compile(
        r"^(?:(?:please|kindly|now|first|then|next|also|actually|directly)\s+|"
        r"(?:can|could|would|will)\s+you\s+|"
        r"i\s+(?:want|need)\s+you\s+to\s+|"
        r"i(?:'d|\s+would)?\s+like\s+you\s+to\s+|"
        r"(?:go\s+ahead\s+and|make\s+sure\s+to|help\s+me)\s+)*"
        r"(?:run|execute|start|install|fix|edit|write|delete|build|compile|deploy|test)"
        r"\b\s*(?P<target>.*)$",
        re.IGNORECASE,
    )
    for clause in re.split(r"[\n。！？!?；;，,]|\.(?=\s|$)", content):
        clause = re.sub(r"^\s*(?:[-*]|\d+[.)、])?\s*", "", clause).strip()
        match = chinese.match(clause) or english.match(clause)
        if match is None:
            continue
        target = match["target"].strip()
        if re.match(r"(?:nothing\b|no\s+commands?\b)", target, re.IGNORECASE):
            continue
        # “运行某命令的语法是什么”是答疑，不是请宿主实际执行。
        if re.search(
            r"的(?:语法|含义|作用|用法|方法|步骤)(?:是|有)?(?:什么|哪些)|是什么意思",
            target,
        ):
            continue
        return True
    return False


def _quoted_scope(content: str) -> str | None:
    pairs = {"“": "”", "‘": "’", '"': '"', "'": "'", "`": "`"}
    result: list[str] = []
    index = 0
    while index < len(content):
        char = content[index]
        if char not in pairs or (
            char == "'" and index > 0 and content[index - 1].isalnum()
        ):
            result.append(char)
            index += 1
            continue
        delimiter = "```" if content.startswith("```", index) else char
        closing = "```" if delimiter == "```" else pairs[char]
        end = content.find(closing, index + len(delimiter))
        if end == -1:
            return None
        result.append(" __quoted__ ")
        index = end + len(closing)
    return "".join(result)


def _answer_clause(clause: str) -> bool:
    # 只接受完整的有界信息请求。未覆盖的复杂答疑保留 unknown，而非猜测。
    topic = (
        r"(?:[A-Za-z_][A-Za-z0-9_./:-]*(?:\s+--?[A-Za-z0-9_.=-]+)*|"
        r"这个错误|这段代码|测试错误|输出|代码|测试|命令)"
    )
    english_topic = (
        rf"(?:(?:this|the|that)\s+)?{topic}"
        r"(?:\s+(?:error|errors|options|syntax|usage|meaning))?"
    )
    patterns = (
        r"(?:你好|您好|嗨|谢谢|多谢|再见|早上好|晚上好|hello|hi|thanks|thank you)",
        rf"(?:请)?(?:只)?(?:解释|说明)\s*(?:运行\s*)?{topic}"
        r"\s*(?:(?:的)?(?:作用|含义|用法|语法|选项|错误|报错|测试错误|工作原理))?"
        r"(?:会做什么)?(?:[：:]\s*为什么这个测试失败)?",
        rf"{topic}\s*(?:是|有)(?:什么|哪些)(?:作用|含义|用法)?",
        rf"(?:如何|怎么)(?:运行|使用)\s*{topic}",
        rf"如何把\s*{topic}\s*跑一遍",
        rf"(?:运行|执行)\s*{topic}\s*的(?:语法|含义|用法|作用)是什么",
        rf"(?:请)?(?:只给|只要|给我|提供)(?:我)?\s*(?:运行\s*)?(?:{topic}\s*的?)?命令",
        rf"(?:请)?(?:不要|别|不|无需|不必)(?:真的|实际)?(?:执行|运行|跑)"
        rf"\s*(?:{topic}|任何命令)?",
        rf"(?:please\s+)?(?:just\s+)?(?:explain|describe)\s+"
        rf"(?:{english_topic}|its options)",
        rf"how\s+(?:do|can)\s+i\s+(?:run|use)\s+{topic}",
        rf"(?:please\s+)?explain how to get\s+{topic}\s+passing",
        rf"(?:please\s+)?show me (?:the|a) command to run\s+{topic}",
        r"(?:please\s+)?give me a command(?: without executing it)?",
        rf"(?:please\s+)?(?:do not|don't|never)\s+(?:run|execute)\s+"
        rf"(?:anything|it|any commands?|{topic})",
        r"(?:please\s+)?run nothing",
        r"without (?:running|executing) (?:anything|it|any commands?)",
        rf"(?:请)?翻译(?:这句话)?[：:]?\s*{topic}",
        rf"(?:please\s+)?translate(?: this sentence)?[：:]?\s*{topic}",
    )
    return any(re.fullmatch(pattern, clause, re.IGNORECASE) for pattern in patterns)


def classify_source_intent(
    content: str, origin: Literal["user", "confirmed_plan"]
) -> SourceIntent:
    if origin == "confirmed_plan":
        return "execution"
    scoped = _quoted_scope(content)
    if scoped is None:
        return "unknown"
    clauses = [
        part.strip()
        for part in re.split(
            r"[\n。！？!?；;，,]|\.(?=\s|$)|但是?|\bbut\b|\band\b",
            scoped,
            flags=re.IGNORECASE,
        )
        if part.strip()
    ]
    if clauses and all(_answer_clause(clause) for clause in clauses):
        return "confirmed_answer"
    if requests_execution(scoped):
        return "execution"
    return "unknown"


def command_identity(command: object, workspace: str, cwd: object = None) -> str | None:
    """仅匹配无 shell 组合语义的字面 argv，不推断命令含义或输出文本。"""
    if not isinstance(command, str) or any(c in command for c in "\n\r;|&<>`$*?{}"):
        return None
    try:
        argv = shlex.split(command)
        if not argv or (cwd is not None and not isinstance(cwd, str)):
            return None
        directory = Path(workspace)
        if isinstance(cwd, str):
            directory = directory / cwd
        value = [argv, str(directory.resolve())]
        return hashlib.sha256(
            json.dumps(value, ensure_ascii=False).encode()
        ).hexdigest()
    except (ValueError, OSError, RuntimeError):
        return None


@dataclass(frozen=True)
class SourceRequirement:
    id: str
    origin: Literal["user", "confirmed_plan"]
    source_id: str
    command_key: str | None = field(repr=False)
    intent: SourceIntent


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

    def bind_sources(self, messages: list[tuple[str, str]], workspace: str) -> None:
        sources: list[SourceRequirement] = []
        last_user = max(
            (index for index, (role, _) in enumerate(messages) if role == "user"),
            default=-1,
        )
        for index, (role, text) in enumerate(messages):
            origin: Literal["user", "confirmed_plan"]
            if role == "system" and text.startswith(CONFIRMED_PLAN_PREFIX):
                origin = "confirmed_plan"
                content = text[len(CONFIRMED_PLAN_PREFIX) :].strip()
            elif index == last_user:
                origin, content = "user", text.strip()
            else:
                continue
            digest = hashlib.sha256(text.encode()).hexdigest()
            source_id = f"input:{index}:{digest}"
            intent = classify_source_intent(content, origin)
            match = re.fullmatch(
                r"(?:运行|执行|run|execute)\s*(?:`([^`]+)`|([^，。\n]+))"
                r"(?:[，,]\s*只有真正通过(?:后)?才(?:能)?完成)?[。.]?",
                content,
                flags=re.IGNORECASE,
            )
            literal = (
                match[1] or match[2]
                if match and (match[1] or re.match(r"[A-Za-z0-9_./-]", match[2]))
                else None
            )
            key = (
                command_identity(literal, workspace) if intent == "execution" else None
            )
            requirement = SourceRequirement(
                f"requirement:{index}:{digest[:24]}",
                origin,
                source_id,
                key,
                intent,
            )
            sources.append(requirement)
            # 是否保护与 argv 是否可映射无关，未调用工具也不能降级为普通问答。
            if requirement.intent == "execution":
                self.task_kind = "execution"
        self.source_requirements = tuple(sources) or (
            SourceRequirement(
                "requirement:missing", "user", "input:missing", None, "unknown"
            ),
        )
        self.activate_source_checks()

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

    def refresh_command_checks(self) -> None:
        for key, command_key in self.check_command_keys.items():
            check = self.checks[key]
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
                        "expected": 0,
                        "status": evidence.status,
                        "subject_id": evidence.subject_id,
                        "evidence_ids": [evidence.id],
                    }
                )
            elif self.confirmation_revisions.get(key) != self.effect_revision:
                self.checks[key] = check.model_copy(
                    update={
                        "kind": "user_confirmation",
                        "expected": True,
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
