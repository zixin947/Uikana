from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shlex
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from pydantic import ValidationError

from app.errors import ApiError
from app.schemas.agent_loop import (
    AgentLoopSummaryOut,
    EvidenceInternalOut,
    ReadinessRequested,
    RunReadinessCommitInternalIn,
    RunReadinessResolveInternalIn,
)
from app.services.agent_runtime import (
    ACTIVE_RUN_STATUSES,
    RUNS_INDEX,
    AgentRuntimeService,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.turn_anchors import anchor_run
from app.store import FILE_CHANGES_INDEX, JsonObject, LocalStore, now_ms

FACTS = {
    "pendingJobIds": "agent/command-jobs/index.json",
    "pendingApprovalIds": "agent/approvals/index.json",
    "pendingOperationIds": "agent/operations/index.json",
    "pendingChangeIds": FILE_CHANGES_INDEX,
}
MAX_CANDIDATE_BYTES = 64 * 1024
LOOP_CODES = {
    "agent_budget_exhausted",
    "agent_no_progress",
    "agent_repeated_failure",
    "agent_permission_blocked",
    "agent_acceptance_failed",
    "agent_evidence_missing",
    "agent_clarification_required",
    "agent_project_checks_invalid",
    "agent_project_checks_pending",
    "agent_goal_confirmation_required",
    "agent_completion_conflict",
    "agent_loop_integration_not_ready",
    "agent_protocol_invalid",
}


def protocol_error() -> ApiError:
    return ApiError(502, "agent_protocol_invalid", "AI 完成检查点协议无效。")


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def parse_loop(value: object) -> AgentLoopSummaryOut:
    try:
        loop = AgentLoopSummaryOut.model_validate(value)
    except ValidationError:
        raise protocol_error() from None
    ids = [
        *loop.pending_job_ids,
        *loop.pending_approval_ids,
        *loop.pending_operation_ids,
        *loop.pending_change_ids,
        *([loop.checkpoint_id] if loop.checkpoint_id else []),
    ]
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", item) for item in ids):
        raise protocol_error()
    if loop.code is not None and loop.code not in LOOP_CODES:
        raise protocol_error()
    if (loop.phase == "terminal") != (loop.outcome is not None):
        raise protocol_error()
    return loop


class AgentReadiness:
    def __init__(self, store: LocalStore, run_id: str, conversation_id: str) -> None:
        self.store = store
        self.run_id = run_id
        self.conversation_id = conversation_id
        self.ledger = f"agent/runs/{run_id}/evidence.jsonl"

    def scope(self, data: dict[str, Any]) -> None:
        if (
            data.get("runId", self.run_id) != self.run_id
            or data.get("conversationId", self.conversation_id) != self.conversation_id
        ):
            raise protocol_error()

    def _run(self) -> tuple[list[JsonObject], JsonObject]:
        runs = self.store.read_items(RUNS_INDEX)
        run = next((row for row in runs if row.get("id") == self.run_id), None)
        if run is None or run.get("conversation_id") != self.conversation_id:
            raise protocol_error()
        return runs, run

    def _facts(self) -> dict[str, dict[str, JsonObject]]:
        facts: dict[str, dict[str, JsonObject]] = {
            key: {
                str(row["id"]): row
                for row in self.store.read_items(path)
                if (
                    row.get("run_id", row.get("runId")) == self.run_id
                    or key == "pendingJobIds"
                    and any(
                        reference.startswith(self.run_id + ":")
                        for reference in row.get("verification_calls", [])
                    )
                )
                and row.get("conversation_id", row.get("conversationId"))
                == self.conversation_id
            }
            for key, path in FACTS.items()
        }
        for path in self.store.path("agent/file-changes/decisions").glob("*.json"):
            journal = self.store.read_json(path.relative_to(self.store.root).as_posix())
            if isinstance(journal, dict) and journal.get("run_id") == self.run_id:
                change_id = str(journal.get("change_id"))
                facts["pendingChangeIds"].setdefault(change_id, {})[
                    "decision_in_flight"
                ] = True
        return facts

    def _version(self) -> int:
        return cast(
            int,
            self.store.read_json(self.store.agent_fact_version_path(self.run_id), 0),
        )

    @staticmethod
    def _valid_project_evidence(
        item: EvidenceInternalOut,
        expected_key: str,
        expected_exit: int,
        effect_revision: int,
        facts: dict[str, dict[str, JsonObject]],
        run: JsonObject,
    ) -> bool:
        job = facts["pendingJobIds"].get(item.subject_id)
        workspace = run.get("workspace_path")
        if (
            job is None
            or item.source != "command_manager"
            or item.kind != "command_exit"
            or job.get("run_id") != run["id"]
            or not workspace
            or item.effect_revision != effect_revision
            or (job.get("runtime_instance_id"), job.get("runtime_epoch"))
            != (run.get("runtime_instance_id"), run.get("runtime_epoch"))
            or job.get("status") != ("succeeded" if expected_exit == 0 else "failed")
            or job.get("exit_code") != expected_exit
            or item.exit_code != expected_exit
        ):
            return False
        call_hash = hashlib.sha256((item.tool_call_id or "").encode()).hexdigest()
        origin = job.get("project_origin") or {}
        start_call_hash = origin.get("call_hash")
        if (
            origin.get("effect_revision") != effect_revision
            or run.get("project_call_revisions", {}).get(start_call_hash)
            != effect_revision
            or (
                start_call_hash != call_hash
                and f"{run['id']}:{call_hash}" not in job.get("verification_calls", [])
            )
        ):
            return False
        command = job.get("command", "")
        if any(char in command for char in "\n\r;|&<>`$*?{}"):
            return False
        try:
            root = Path(workspace).resolve()
            cwd = (root / job["cwd"]).resolve()
            encoded = json.dumps(
                [shlex.split(command), str(cwd)], ensure_ascii=False
            ).encode()
            return (
                cwd.is_relative_to(root)
                and hashlib.sha256(encoded).hexdigest() == expected_key
            )
        except (KeyError, OSError, ValueError, RuntimeError):
            return False

    def _append(self, events: list[JsonObject]) -> None:
        raw = self.store.read_bytes(self.ledger) or b""
        previous = self.store.read_jsonl(self.ledger)
        if len(previous) != len(raw.splitlines()) or (raw and not raw.endswith(b"\n")):
            raise ApiError(409, "agent_run_interrupted", "完成证据需要恢复。")
        seen = {row["event_id"] for row in previous}
        sequence = len(previous)
        if any(row.get("sequence") != index for index, row in enumerate(previous, 1)):
            raise protocol_error()
        for item in events:
            event_id = digest(item)
            if event_id in seen:
                continue
            sequence += 1
            row = {
                **item,
                "schema_version": 1,
                "event_id": event_id,
                "sequence": sequence,
                "run_id": self.run_id,
                "created_at": now_ms(),
            }
            if (
                sequence > 4096
                or len(json.dumps(row, ensure_ascii=False).encode()) >= 16 * 1024
            ):
                raise protocol_error()
            self.store.append_jsonl(self.ledger, row)
            seen.add(event_id)

    @staticmethod
    def _verified(
        item: EvidenceInternalOut,
        facts: dict[str, dict[str, JsonObject]],
        run: JsonObject,
    ) -> bool:
        if item.status != "passed":
            return False
        if item.source == "command_manager":
            job = facts["pendingJobIds"].get(item.subject_id)
            if job is None or (
                job.get("runtime_instance_id"),
                job.get("runtime_epoch"),
            ) != (run.get("runtime_instance_id"), run.get("runtime_epoch")):
                return False
            call_hash = hashlib.sha256((item.tool_call_id or "").encode()).hexdigest()
            if not (
                job.get("run_id") == item.run_id
                and call_hash == job.get("tool_call_hash")
                or f"{item.run_id}:{call_hash}" in job.get("verification_calls", [])
            ):
                return False
            if item.kind == "command_exit":
                return (
                    job.get("status") == "succeeded"
                    and job.get("exit_code") == item.exit_code == 0
                )
            if item.kind != "tool_result":
                return False
            if job.get("status") == "killed":
                return True
            return (
                job.get("status") == "running"
                and job.get("tool_call_hash") == call_hash
                and any(
                    row.get("status") == "approved"
                    and row.get("decision_scope") == "once"
                    and row.get("tool_call_hash") == call_hash
                    and str(row.get("subject", "")).endswith(
                        "；保持该任务在后台运行，任务答复后不停止"
                    )
                    for row in facts["pendingApprovalIds"].values()
                )
            )
        if item.source == "business_receipt" and item.kind == "host_registration":
            operation = facts["pendingOperationIds"].get(item.subject_id)
            return bool(
                operation
                and operation.get("status") == "succeeded"
                and operation.get("subjectId") == item.tool_call_id
            )
        if item.source == "file_executor" and item.kind == "artifact":
            change = facts["pendingChangeIds"].get(item.subject_id)
            return bool(
                change
                and change.get("ingest_state") == "complete"
                and change.get("status") == "accepted"
                and change.get("decision_id")
                and not change.get("decision_in_flight")
                and change.get("tool_call_id") == item.tool_call_id
            )
        return False

    @staticmethod
    def _pending(
        facts: dict[str, dict[str, JsonObject]], exempt_jobs: set[str]
    ) -> dict[str, list[str]]:
        return {
            "pendingJobIds": [
                key
                for key, row in facts["pendingJobIds"].items()
                if row.get("status") == "running" and key not in exempt_jobs
            ],
            "pendingApprovalIds": [
                key
                for key, row in facts["pendingApprovalIds"].items()
                if row.get("status") == "pending"
            ],
            "pendingOperationIds": [
                key
                for key, row in facts["pendingOperationIds"].items()
                if row.get("status")
                not in {"succeeded", "failed", "cancelled", "interrupted"}
            ],
            "pendingChangeIds": [
                key
                for key, row in facts["pendingChangeIds"].items()
                if row.get("ingest_state") != "complete"
                or row.get("status") == "pending"
                or row.get("decision_in_flight")
            ],
        }

    async def observe_loop(self, data: dict[str, Any]) -> JsonObject | None:
        self.scope(data)
        loop = parse_loop(data.get("loop"))
        safe = loop.model_dump(mode="json", by_alias=True)
        async with self.store.transaction():
            runs, run = self._run()
            old = run.get("loop")
            if run.get("status") not in ACTIVE_RUN_STATUSES:
                return None
            if isinstance(old, dict) and loop.revision <= old["revision"]:
                if loop.revision == old["revision"] and digest(safe) != run.get(
                    "ai_loop_hash", digest(old)
                ):
                    raise protocol_error()
                return None
            run["loop"] = safe
            run["ai_loop_hash"] = digest(safe)
            if loop.phase != "terminal":
                run.update(
                    status={
                        "waiting_approval": "waiting_approval",
                        "waiting_host": "waiting_host",
                        "waiting_input": "waiting_host",
                    }.get(loop.phase, "running"),
                    finished_at=None,
                    updated_at=now_ms(),
                )
            self.store.write_items(RUNS_INDEX, runs)
        return {
            "kind": "agent_loop_state",
            "runId": self.run_id,
            "conversationId": self.conversation_id,
            "loop": safe,
        }

    async def prepare(
        self, request: ReadinessRequested, done: dict[str, Any]
    ) -> RunReadinessResolveInternalIn:
        loop = parse_loop(done.get("loop"))
        if (done.get("status"), loop.checkpoint_id, loop.revision, loop.phase) not in {
            (
                "waiting_host",
                str(request.checkpoint_id),
                request.local_revision,
                "waiting_host",
            ),
            (
                "waiting_host",
                str(request.checkpoint_id),
                request.local_revision,
                "waiting_input",
            ),
        }:
            raise protocol_error()
        self.scope(request.model_dump(mode="json", by_alias=True))
        self.scope(done)
        if done.get("runId") != self.run_id:
            raise protocol_error()
        fingerprint = digest(request.model_dump(mode="json", by_alias=True))
        async with self.store.transaction():
            runs, run = self._run()
            if run.get("status") not in ACTIVE_RUN_STATUSES or (
                request.runtime_instance_id,
                request.runtime_epoch,
            ) != (run.get("runtime_instance_id"), run.get("runtime_epoch")):
                raise protocol_error()
            previous = run.get("readiness")
            if isinstance(previous, dict):
                if previous["request_hash"] == fingerprint:
                    return RunReadinessResolveInternalIn.model_validate(
                        previous["decision"]
                    )
                if request.sequence != previous["decision"]["sequence"] + 1 or (
                    request.local_revision <= previous["decision"]["localRevision"]
                ):
                    raise protocol_error()
            elif request.sequence != 1:
                raise protocol_error()
            if run.get("ai_loop_hash") != digest(
                loop.model_dump(mode="json", by_alias=True)
            ):
                raise protocol_error()
            facts = self._facts()
            evidence = {item.id: item for item in request.evidence}
            if (
                len(evidence) != len(request.evidence)
                or any(item.run_id != self.run_id for item in evidence.values())
                or len({item.id for item in request.required_checks})
                != len(request.required_checks)
            ):
                raise protocol_error()
            verified = {
                key
                for key, item in evidence.items()
                if self._verified(item, facts, run)
            }
            exempt_jobs = {
                item.subject_id
                for key, item in evidence.items()
                if key in verified
                and item.source == "command_manager"
                and item.kind == "tool_result"
            }
            pending = self._pending(facts, exempt_jobs)
            if any(len(ids) > 128 for ids in pending.values()):
                raise protocol_error()
            invalid = False
            project = request.project_checks
            bound_projects = run.get("project_check_keys", {})
            bound_exits = run.get("project_check_exits", {})
            verified_project: dict[str, set[str]] = {}
            if project is None and bound_projects:
                raise protocol_error()
            if project is not None:
                if (
                    not run.get("project_checks_enabled")
                    or (run.get("project_seen_manifest") and not project.seen_manifest)
                    or any(
                        not re.fullmatch(r"project-[0-9a-f]{32}", key)
                        or not re.fullmatch(r"[0-9a-f]{64}", value)
                        for key, value in project.keys.items()
                    )
                    or any(
                        project.keys.get(key) != value
                        for key, value in bound_projects.items()
                    )
                ):
                    raise protocol_error()
                run["project_check_keys"] = project.keys
                run["project_seen_manifest"] = project.seen_manifest
                invalid |= project.status == "invalid"
                by_id = {check.id: check for check in request.required_checks}
                for key, command_key in project.keys.items():
                    check = by_id.get(key)
                    if (
                        check is None
                        or check.origin != "project"
                        or check.kind != "command_exit"
                        or type(check.expected) is not int
                        or not 0 <= check.expected <= 255
                        or bound_exits.get(key, check.expected) != check.expected
                    ):
                        raise protocol_error()
                    bound_exits[key] = check.expected
                    if check.status == "passed":
                        verified_project[key] = {
                            id_
                            for id_ in check.evidence_ids
                            if id_ in evidence
                            and self._valid_project_evidence(
                                evidence[id_],
                                command_key,
                                check.expected,
                                project.effect_revision,
                                facts,
                                run,
                            )
                        }
                        invalid |= not verified_project[key]
                run["project_check_exits"] = bound_exits
            failed_command = False
            for check in request.required_checks:
                if check.status != "passed":
                    continue
                if check.kind == "user_confirmation" and not check.evidence_ids:
                    # AI 已正向确认的纯答疑来源没有工具验收证据。
                    invalid |= check.origin != "user"
                    continue
                linked_ids = verified_project.get(check.id, verified)
                linked = [
                    evidence[key] for key in check.evidence_ids if key in linked_ids
                ]
                invalid |= not any(
                    item.kind == check.kind
                    and item.subject_id == check.subject_id
                    and (
                        check.kind != "command_exit" or item.exit_code == check.expected
                    )
                    for item in linked
                )
                if check.kind == "command_exit" and check.id not in verified_project:
                    job = facts["pendingJobIds"].get(check.subject_id or "")
                    failed_command |= bool(
                        job
                        and job.get("status") == "failed"
                        and job.get("exit_code") not in {None, 0}
                    )
            goal_file = run.get("goal_file_path")
            goal_proven = any(
                check.origin == "user"
                and check.kind == ("artifact" if goal_file else "command_exit")
                and check.status == "passed"
                and any(
                    key in verified
                    and (
                        not goal_file
                        or (
                            (
                                facts["pendingChangeIds"].get(evidence[key].subject_id)
                                or {}
                            ).get("relative_path")
                            == goal_file
                        )
                    )
                    for key in check.evidence_ids
                )
                for check in request.required_checks
            )
            if run.get("managed_goal_scope"):
                run["goal_step_proven"] = goal_proven
                invalid |= not goal_proven
            retry = failed_command and not run.get("readiness_retry_used")
            rechecking = (
                isinstance(previous, dict)
                and previous.get("resolved")
                and not previous.get("committed")
                and previous["decision"]["decision"] == "ready"
            )
            retry = retry and not rechecking
            version = self._version()
            revision = max(version, int(run.get("business_revision", 0))) + 1
            decision = RunReadinessResolveInternalIn.model_validate(
                {
                    "runtimeInstanceId": request.runtime_instance_id,
                    "runtimeEpoch": request.runtime_epoch,
                    "sequence": request.sequence,
                    "localRevision": request.local_revision,
                    "businessRevision": revision,
                    "decision": (
                        "wait"
                        if any(pending.values())
                        or any(
                            check.status == "pending"
                            for check in request.required_checks
                        )
                        else (
                            "retry"
                            if retry
                            else (
                                "blocked"
                                if invalid
                                or any(
                                    check.status == "failed"
                                    for check in request.required_checks
                                )
                                else "ready"
                            )
                        )
                    ),
                    **pending,
                }
            )
            wire = decision.model_dump(mode="json", by_alias=True)
            # ready 之后只能重查缓存候选；即使再次 wait，也不再允许执行重试。
            if decision.decision in {"ready", "retry"} or rechecking:
                run["readiness_retry_used"] = True
            run.update(
                status="waiting_host",
                finished_at=None,
                updated_at=now_ms(),
                business_revision=revision,
                readiness={
                    "checkpoint_id": str(request.checkpoint_id),
                    "request_hash": fingerprint,
                    "decision": wire,
                    "facts_version": version,
                    "resolved": False,
                    "exempt_jobs": sorted(exempt_jobs),
                    "source_pending": (
                        loop.phase == "waiting_input"
                        and loop.code != "agent_goal_confirmation_required"
                    ),
                },
            )
            if loop.code == "agent_goal_confirmation_required" and not (
                goal_file and pending["pendingChangeIds"] and not goal_proven
            ):
                if (
                    run.get("managed_goal_scope") != "final"
                    or not run.get("goal_step_proven")
                    or invalid
                    or any(pending.values())
                    or [
                        check.id
                        for check in request.required_checks
                        if check.status != "passed"
                    ]
                    != ["todo:goal-confirmation"]
                ):
                    raise protocol_error()
                run["readiness"]["goal_confirmation"] = max(
                    (item.effect_revision for item in request.evidence), default=0
                )
            project_checks = [
                (
                    "failed"
                    if check.status == "passed" and not verified_project.get(check.id)
                    else check.status
                )
                for check in request.required_checks
                if check.origin == "project"
            ]
            if project_checks:
                run["project_checks"] = project_checks
            events: list[JsonObject] = []
            for key in verified:
                item = evidence[key]
                events.append(
                    {
                        "event": "evidence",
                        "source": item.source,
                        "subject_id": digest(item.subject_id),
                        "payload": {
                            "id": digest(item.id),
                            "kind": item.kind,
                            "status": item.status,
                            "exit_code": item.exit_code,
                            "effect_revision": item.effect_revision,
                            "observed_at": item.observed_at,
                        },
                    }
                )
            for check in request.required_checks:
                events.append(
                    {
                        "event": "check",
                        "source": check.origin,
                        "subject_id": digest(check.id),
                        "payload": {
                            "kind": check.kind,
                            "status": check.status,
                            "expected": check.expected,
                            "evidence_ids": [
                                digest(key)
                                for key in check.evidence_ids
                                if key in verified
                            ],
                        },
                    }
                )
            events.append(
                {
                    "event": "readiness",
                    "source": "business_api",
                    "subject_id": str(request.checkpoint_id),
                    "payload": {
                        "decision": decision.decision,
                        "hash": digest(wire),
                        "business_revision": revision,
                        "local_revision": request.local_revision,
                        "sequence": request.sequence,
                        "facts_version": version,
                    },
                }
            )
            self._append(events)
            self.store.write_items(RUNS_INDEX, runs)
            return decision

    async def resolve(self, ai_client: AiServiceClient) -> bool:
        async with self.store.transaction():
            _, run = self._run()
            ticket = run.get("readiness")
            if not isinstance(ticket, dict) or ticket.get("resolved"):
                return True
            if run.get("status") not in ACTIVE_RUN_STATUSES:
                return False
        try:
            async with asyncio.timeout(10):
                await ai_client.resolve_agent_checkpoint(
                    self.run_id,
                    ticket["checkpoint_id"],
                    RunReadinessResolveInternalIn.model_validate(ticket["decision"]),
                )
        except (AiServiceError, TimeoutError) as error:
            if isinstance(error, AiServiceError) and error.status_code in {404, 410}:
                raise ApiError(
                    409, "agent_run_interrupted", "AI 运行已中断。"
                ) from None
            return False
        async with self.store.transaction():
            runs, run = self._run()
            if (
                run.get("readiness") != ticket
                or run.get("status") not in ACTIVE_RUN_STATUSES
            ):
                return False
            ticket["resolved"] = True
            run["readiness"] = ticket
            self.store.write_items(RUNS_INDEX, runs)
        return True

    async def ticket(self) -> JsonObject | None:
        async with self.store.transaction():
            _, run = self._run()
            ticket = run.get("readiness")
            return dict(ticket) if isinstance(ticket, dict) else None

    async def waiting(self, code: str | None = None) -> JsonObject:
        async with self.store.transaction():
            runs, run = self._run()
            loop = dict(run.get("loop") or {})
            if run.get("status") not in ACTIVE_RUN_STATUSES or not loop:
                raise ApiError(409, "agent_checkpoint_conflict", "运行已经结束。")
            ticket = run.get("readiness") or {}
            pending = self._pending(self._facts(), set(ticket.get("exempt_jobs", [])))
            if any(len(ids) > 128 for ids in pending.values()):
                raise protocol_error()
            loop.update(phase="waiting_input", outcome=None, **pending)
            if code is not None:
                loop["code"] = code
            run.update(
                status="waiting_host", finished_at=None, loop=loop, updated_at=now_ms()
            )
            self.store.write_items(RUNS_INDEX, runs)
            return {"status": "waiting_host", "runId": self.run_id, "loop": loop}

    async def check_direct_completion(
        self, *, commit: bool, assistant_text: str | None = None
    ) -> None:
        async with self.store.transaction():
            rows, run = self._run()
            facts = self._facts()
            if (
                run.get("readiness")
                or run.get("status") != "running"
                or any(
                    facts[key]
                    for key in (
                        "pendingJobIds",
                        "pendingOperationIds",
                        "pendingChangeIds",
                    )
                )
                or self._pending(facts, set())["pendingApprovalIds"]
            ):
                raise protocol_error()
            if commit:
                if assistant_text:
                    anchor_run(self.store, run, rows, assistant_text)
                    self.store.write_items(RUNS_INDEX, rows)
                AgentRuntimeService(self.store)._finish_run(
                    UUID(self.run_id), "completed"
                )

    async def commit(
        self,
        checkpoint_id: str,
        done: dict[str, Any],
        *,
        assistant_text: str | None = None,
    ) -> tuple[JsonObject, RunReadinessCommitInternalIn] | None:
        self.scope(done)
        if done.get("runId") != self.run_id:
            raise protocol_error()
        loop = parse_loop(done.get("loop"))
        if (done.get("status"), loop.outcome, loop.checkpoint_id) != (
            "completed",
            "completed",
            checkpoint_id,
        ):
            raise protocol_error()
        async with self.store.transaction():
            runs, run = self._run()
            ticket = run.get("readiness")
            if not isinstance(ticket, dict) or ticket["checkpoint_id"] != checkpoint_id:
                raise protocol_error()
            if run.get("status") == "completed" and ticket.get("committed"):
                return None
            decision = ticket["decision"]
            if (
                not ticket.get("resolved")
                or decision["decision"] != "ready"
                or (loop.revision != decision["localRevision"] + 1)
            ):
                raise protocol_error()
            if run.get("status") not in ACTIVE_RUN_STATUSES:
                return None
            if (
                self._version() != ticket["facts_version"]
                or run.get("business_revision") != decision["businessRevision"]
                or (run.get("runtime_instance_id"), run.get("runtime_epoch"))
                != (decision["runtimeInstanceId"], decision["runtimeEpoch"])
                or (run.get("loop") or {}).get("revision") != decision["localRevision"]
                or any(
                    self._pending(self._facts(), set(ticket["exempt_jobs"])).values()
                )
            ):
                return None
            safe = loop.model_dump(mode="json", by_alias=True)
            confirmation = RunReadinessCommitInternalIn(
                decision="committed",
                runtimeInstanceId=decision["runtimeInstanceId"],
                runtimeEpoch=decision["runtimeEpoch"],
                sequence=decision["sequence"],
                localRevision=decision["localRevision"],
                businessRevision=decision["businessRevision"],
            )
            run["loop"] = safe
            if assistant_text:
                anchor_run(self.store, run, runs, assistant_text)
            ticket["committed"] = True
            self._append(
                [
                    {
                        "event": "terminal",
                        "source": "business_api",
                        "subject_id": checkpoint_id,
                        "payload": {
                            "status": "completed",
                            "business_revision": decision["businessRevision"],
                        },
                    }
                ]
            )
            # 唯有此处经过同一事务中的二次事实校验，可从宿主等待提交成功。
            self.store.write_items(RUNS_INDEX, runs)
            AgentRuntimeService(self.store)._finish_run(
                UUID(self.run_id), "completed", completion_verified=True
            )
            if run.get("managed_goal_scope") is not None and assistant_text:
                from app.schemas.conversations import MessageCreateIn
                from app.services.chat_history import ChatHistoryService

                history = ChatHistoryService(self.store)
                history.append_message_in_transaction(
                    self.conversation_id,
                    MessageCreateIn(
                        id=f"goal-{self.run_id}",
                        role="assistant",
                        content=assistant_text,
                        completedRunId=UUID(self.run_id),
                    ),
                )
                if run.get("managed_goal_scope") == "final":
                    history.set_goal_status_in_transaction(
                        self.conversation_id, "completed"
                    )
                from app.services.run_options import RunOptions

                RunOptions(self.store, self.conversation_id).settle_in_transaction(
                    self.run_id
                )
        return {"status": "completed", "runId": self.run_id, "loop": safe}, confirmation

    async def confirm_commit(
        self,
        ai_client: AiServiceClient,
        checkpoint_id: str,
        confirmation: RunReadinessCommitInternalIn,
    ) -> None:
        try:
            async with asyncio.timeout(10):
                await ai_client.resolve_agent_checkpoint(
                    self.run_id, checkpoint_id, confirmation
                )
        except (AiServiceError, TimeoutError):
            # 业务终态已经提交；AI 未清理的会话由原 TTL 回收。
            return
