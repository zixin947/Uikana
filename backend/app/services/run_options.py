"""一次性运行选项与同一目标的有限续轮调度。"""

from __future__ import annotations

import hashlib
import re
import shlex
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.errors import ApiError
from app.services.chat_history import (
    CONVERSATIONS_INDEX,
    GOALS_INDEX,
    PLANS_INDEX,
    ChatHistoryService,
)
from app.services.turn_anchors import workspace_identity
from app.store import JsonObject, LocalStore, now_ms

OPTIONS = "agent/run-options/index.json"
RUNS = "agent/runs/index.json"
LIMITS = {"modelCalls": 32, "workSteps": 24, "waitMs": 300000, "activeMs": 600000}
TTL_MS = 1800000
PLAN_CONFIRMATION = "我确认这个计划，请按计划开始执行。"


class RunOptionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    trigger_message_id: str = Field(
        alias="triggerMessageId", min_length=1, max_length=160
    )
    goal_id: str | None = Field(default=None, alias="goalId")
    auto_continue: bool = Field(default=False, alias="autoContinue", strict=True)
    project_checks: bool = Field(default=False, alias="projectChecks", strict=True)
    read_only_subtasks: bool = Field(
        default=False, alias="readOnlySubtasks", strict=True
    )
    team_mode: Literal["read", "write"] | None = Field(default=None, alias="teamMode")
    team_project_ids: list[str] = Field(
        default_factory=list, alias="teamProjectIds", max_length=4
    )
    continue_subtask_id: UUID | None = Field(default=None, alias="continueSubtaskId")


class GoalRenewalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    conversation_id: str = Field(alias="conversationId", min_length=1, max_length=160)
    request_id: UUID = Field(alias="requestId")
    expected_revision: int = Field(alias="expectedRevision", ge=1, strict=True)


def _conflict(message: str) -> ApiError:
    return ApiError(409, "agent_run_options_conflict", message)


def command_steps(text: str, *, limit: int = 4) -> list[str]:
    commands = []
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(
            r"\s*(?:\d+[.)、]\s*|[-*]\s+)?(?:运行|执行|run|execute)\s+(.+?)\s*",
            line,
            re.I,
        )
        if match is None:
            raise _conflict(
                "持续目标需要每行提供一个可单独验收的命令，例如“运行 pytest -q”。"
            )
        command = match[1].strip()
        if command.startswith("`") and command.endswith("`"):
            command = command[1:-1].strip()
        try:
            argv = shlex.split(command)
        except ValueError:
            argv = []
        if (
            not argv
            or any(c in command for c in "\r\n;|&<>\x60$*?{}")
            or len(command) > 1000
        ):
            raise _conflict("持续目标步骤必须是单条字面命令。")
        commands.append(command)
    if not 1 <= len(commands) <= limit or len(set(commands)) != len(commands):
        raise _conflict(f"持续目标需要 1 至 {limit} 个互不重复的可验证步骤。")
    return commands


def managed_steps(text: str) -> tuple[list[JsonObject], str]:
    """冻结每步允许的动作和路径，规范化用户将确认的文本。"""
    steps: list[JsonObject] = []
    lines: list[str] = []
    subjects: set[tuple[str, str]] = set()
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"\s*写入\s+`([^`]+)`\s+(.+?)\s*", line)
        if match:
            path, description = match.groups()
            if (
                len(path) > 512
                or len(description) > 700
                or "\\" in path
                or ":" in path
                or any(ord(char) < 32 for char in path + description)
                or any(part in {"", ".", ".."} for part in path.split("/"))
            ):
                raise _conflict("计划文件步骤必须绑定工作区相对路径和清晰任务。")
            subject = ("artifact", path)
            steps.append({"kind": subject[0], "path": path, "task": description})
            lines.append(f"写入 `{path}` {description}")
        else:
            command = command_steps(line, limit=1)[0]
            subject = ("command", command)
            steps.append({"kind": subject[0], "command": command})
            lines.append(f"运行 `{command}`")
        if subject in subjects:
            raise _conflict("计划步骤不能重复。")
        subjects.add(subject)
    formatted = "\n".join(lines)
    if not 1 <= len(steps) <= 16 or len(formatted) > 4000:
        raise _conflict("持续目标计划需包含 1 至 16 步，总长度最多 4000 字。")
    return steps, formatted


def execution_step(record: JsonObject, ordinal: int) -> JsonObject:
    step = record["steps"][ordinal - 1]
    return {"kind": "command", "command": step} if isinstance(step, str) else step


def view(record: JsonObject) -> JsonObject:
    return {
        "triggerMessageId": record["trigger_message_id"],
        "goalId": record["goal_id"],
        "autoContinue": record["auto_continue"],
        "projectChecks": record["project_checks"],
        "readOnlySubtasks": record.get("read_only_subtasks", False),
        **({"teamMode": record["team_mode"]} if record.get("team_mode") else {}),
        **(
            {"teamProjectIds": record["team_project_ids"]}
            if record.get("team_project_ids")
            else {}
        ),
        **(
            {"continueSubtaskId": record["continue_subtask_id"]}
            if record.get("continue_subtask_id")
            else {}
        ),
        "state": record["state"],
        "currentRunId": record.get("run_id"),
        "turnsUsed": record["turns_used"],
        "remaining": record.get("remaining"),
        "deadlineAt": record.get("deadline_at"),
        "revision": record["revision"],
        "reason": record.get("reason"),
        **(
            {
                "canRenew": record.get("reason") == "goal_budget_paused",
                "totalSpent": record.get(
                    "total_spent", {**dict.fromkeys(LIMITS, 0), "turns": 0}
                ),
                "totalSteps": len(record["steps"]),
                **(
                    {
                        "pendingRenewal": {
                            "requestId": record["renewal_request"],
                            "expectedRevision": record["renewal_revision"],
                        }
                    }
                    if record["state"] == "armed"
                    and record.get("renewal_request")
                    and record.get("renewal_armed_run") == record.get("reserved_run_id")
                    else {}
                ),
            }
            if record["auto_continue"]
            else {}
        ),
    }


def _find(rows: list[JsonObject], key: str, value: Any) -> JsonObject | None:
    return next((row for row in rows if row.get(key) == value), None)


class RunOptions:
    def __init__(self, store: LocalStore, conversation_id: str) -> None:
        self.store = store
        self.conversation_id = conversation_id

    def _conversation(self) -> JsonObject:
        row = _find(
            self.store.read_items(CONVERSATIONS_INDEX), "id", self.conversation_id
        )
        if not row or row.get("deleted_at"):
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        return row

    def _goal(self, goal_id: str | None) -> JsonObject:
        goal = _find(self.store.read_items(GOALS_INDEX), "id", goal_id)
        if not goal or goal["conversation_id"] != self.conversation_id:
            raise ApiError(404, "goal_not_found", "目标不存在。")
        if goal.get("stopped_at") or goal["status"] not in {
            "running",
            "blocked",
            "waiting_confirmation",
        }:
            raise _conflict("目标已结束或暂停。")
        return goal

    def _rows(self) -> list[JsonObject]:
        return self.store.read_items(OPTIONS)

    async def arm(self, request: RunOptionsIn) -> JsonObject:
        from app.services.agent_runtime import AgentRuntimeService
        from app.services.team_projects import freeze_projects
        from app.services.team_sessions import require_session

        if not (
            request.auto_continue
            or request.project_checks
            or request.read_only_subtasks
            or request.team_mode
        ):
            raise _conflict("请至少选择一项运行选项。")
        if (request.team_project_ids or request.continue_subtask_id) and (
            not request.team_mode or request.auto_continue
        ):
            raise _conflict("跨项目委派和子会话续接需要单独的团队回合。")
        session_id = (
            str(request.continue_subtask_id) if request.continue_subtask_id else None
        )
        async with self.store.transaction():
            conversation = self._conversation()
            rows = self._rows()
            existing = next(
                (
                    r
                    for r in rows
                    if r["conversation_id"] == self.conversation_id
                    and r["trigger_message_id"] == request.trigger_message_id
                ),
                None,
            )
            if existing:
                if (
                    existing["auto_continue"],
                    existing["project_checks"],
                    existing.get("read_only_subtasks", False),
                    existing.get("team_mode"),
                    existing.get("team_project_ids", []),
                    existing.get("continue_subtask_id"),
                    existing["goal_id"],
                ) != (
                    request.auto_continue,
                    request.project_checks,
                    request.read_only_subtasks,
                    request.team_mode,
                    request.team_project_ids,
                    session_id,
                    request.goal_id,
                ):
                    raise _conflict("本条输入已登记其他运行选项。")
                return view(existing)
            if any(
                r["conversation_id"] == self.conversation_id
                and r["state"] in {"armed", "running", "waiting"}
                for r in rows
            ):
                raise _conflict("此会话已有一组运行选项正在使用。")
            workspace = conversation.get("workspace_path")
            if not workspace:
                raise _conflict("请先为会话选择工作区。")
            projects = (
                freeze_projects(
                    AgentRuntimeService(self.store),
                    conversation,
                    request.team_project_ids,
                )
                if request.team_project_ids
                else []
            )
            if session_id:
                saved = require_session(self.store, session_id, self.conversation_id)
                if (
                    saved["project_id"] is not None
                    and saved["project_id"] not in request.team_project_ids
                    or saved["write_paths"]
                    and request.team_mode != "write"
                ):
                    raise _conflict("请允许原项目及子会话所需的隔离编辑范围。")
            goal = self._goal(request.goal_id) if request.auto_continue else None
            goal_text = goal["user_prompt"] if goal else None
            try:
                steps = command_steps(goal_text) if goal_text else []
            except ApiError:
                # 普通目标在消费时需提供可执行步骤。也可使用随后显式提交的已确认计划。
                steps = []
            record: JsonObject = {
                "id": str(uuid4()),
                "conversation_id": self.conversation_id,
                "trigger_message_id": request.trigger_message_id,
                "goal_id": request.goal_id,
                "goal_text": goal_text,
                "steps": steps,
                "auto_continue": request.auto_continue,
                "project_checks": request.project_checks,
                "read_only_subtasks": request.read_only_subtasks,
                "team_mode": request.team_mode,
                "team_project_ids": request.team_project_ids,
                "team_projects": projects,
                "continue_subtask_id": session_id,
                "workspace": workspace,
                "workspace_identity": workspace_identity(workspace),
                "workspace_id": conversation.get("workspace_id"),
                "state": "armed",
                "turns_used": 0,
                "revision": 1,
                "remaining": ({**LIMITS, "turns": 4} if goal else None),
            }
            rows.append(record)
            self.store.write_items(OPTIONS, rows)
            return view(record)

    async def snapshot(self) -> tuple[JsonObject | None, str | None]:
        async with self.store.transaction():
            self._conversation()
            record = next(
                (
                    r
                    for r in reversed(self._rows())
                    if r["conversation_id"] == self.conversation_id
                ),
                None,
            )
            if not record:
                return None, None
            return view(record), self._confirmation_tag(record)

    def _confirmation_tag(self, record: JsonObject) -> str | None:
        if record["state"] not in {"waiting", "paused"}:
            return None
        run = _find(self.store.read_items(RUNS), "id", record.get("run_id"))
        ticket = (run or {}).get("readiness") or {}
        if "goal_confirmation" not in ticket:
            return None
        version = (
            self.store.read_json(self.store.agent_fact_version_path(run["id"]), 0)
            if run
            else 0
        )
        tag = hashlib.sha256(
            f"{record['id']}:{record['goal_id']}:{ticket['checkpoint_id']}:{version}".encode()
        ).hexdigest()
        return '"' + tag + '"'

    async def pause(self, trigger: str) -> JsonObject:
        async with self.store.transaction():
            rows = self._rows()
            row = next(
                (
                    r
                    for r in rows
                    if r["trigger_message_id"] == trigger
                    and r["conversation_id"] == self.conversation_id
                ),
                None,
            )
            if row is None:
                raise ApiError(404, "agent_run_options_not_found", "运行选项不存在。")
            if row["state"] not in {"closed", "paused"}:
                row.update(
                    state="paused", reason="user_paused", revision=row["revision"] + 1
                )
                self.store.write_items(OPTIONS, rows)
            return view(row)

    async def for_trigger(
        self, trigger: str | None, text: str | None, *, plan_id: str | None = None
    ) -> JsonObject | None:
        if trigger is None:
            return None
        async with self.store.transaction():
            rows = self._rows()
            row = next(
                (
                    r
                    for r in rows
                    if r["conversation_id"] == self.conversation_id
                    and r["trigger_message_id"] == trigger
                ),
                None,
            )
            if row is None or (row["state"] == "paused" and row["turns_used"] == 0):
                return None
            if row["state"] != "armed" or row["turns_used"] != 0:
                raise _conflict("这条输入已经进入运行。")
            self._check_binding(row)
            original = ChatHistoryService(self.store).message_record(
                self.conversation_id, trigger
            )
            if (
                not original
                or original["role"] != "user"
                or original["content"] != text
            ):
                raise _conflict("运行选项尚未匹配持久化的用户消息。")
            if row["auto_continue"]:
                raw_text = (text or "").strip()
                if plan_id is not None:
                    plan = self._confirmed_plan(plan_id)
                    plan_text = plan["content_markdown"]
                    if raw_text not in {PLAN_CONFIRMATION, plan_text} or row[
                        "goal_text"
                    ] not in {
                        PLAN_CONFIRMATION,
                        plan_text,
                    }:
                        raise _conflict("计划的命令步骤和本次目标需要重新核对。")
                    sha = hashlib.sha256(plan_text.encode()).hexdigest()
                    if row.get("plan_id") is not None and (
                        row["plan_id"],
                        row.get("plan_sha"),
                    ) != (plan_id, sha):
                        raise _conflict("此输入已经绑定另一版计划。")
                    steps = (
                        managed_steps(plan_text)[0]
                        if plan.get("managed_goal")
                        else command_steps(plan_text)
                    )
                    if not row.get("plan_id"):
                        row.update(
                            plan_id=plan_id,
                            plan_sha=sha,
                            independent_planning=bool(plan.get("managed_goal")),
                            steps=steps,
                            revision=row["revision"] + 1,
                        )
                        self.store.write_items(OPTIONS, rows)
                elif (
                    raw_text != row["goal_text"]
                    or not row["steps"]
                    or row.get("plan_id")
                ):
                    raise _conflict(
                        "持续目标需要与授权一致的可验收步骤，每行一个明确命令。"
                    )
            return row

    def _confirmed_plan(self, plan_id: str) -> JsonObject:
        plan = _find(self.store.read_items(PLANS_INDEX), "id", plan_id)
        if (
            not plan
            or plan["conversation_id"] != self.conversation_id
            or plan["status"] != "confirmed"
        ):
            raise _conflict("需要当前会话中已确认的计划。")
        if plan.get("managed_goal"):
            source = ChatHistoryService(self.store).message_record(
                self.conversation_id, plan.get("source_message_id") or ""
            )
            if (
                source is None
                or source["role"] != "user"
                or hashlib.sha256(source["content"].encode()).hexdigest()
                != plan["source_sha"]
                or workspace_identity(self._conversation().get("workspace_path"))
                != plan["planner_workspace"]
            ):
                raise _conflict("计划的原始目标或工作区已变化，请重新规划。")
        return plan

    def _check_binding(self, record: JsonObject) -> None:
        conversation = self._conversation()
        if (conversation.get("workspace_path"), conversation.get("workspace_id")) != (
            record["workspace"],
            record["workspace_id"],
        ):
            raise _conflict("工作区已变化，请重新选择运行范围。")
        if (
            not record.get("workspace_identity")
            or workspace_identity(record["workspace"]) != record["workspace_identity"]
        ):
            raise _conflict("原工作区目录已变化，请重新确认。")
        if (
            record["auto_continue"]
            and self._goal(record["goal_id"])["user_prompt"] != record["goal_text"]
        ):
            raise _conflict("原目标已变化，请重新确认。")
        if plan_id := record.get("plan_id"):
            plan = self._confirmed_plan(plan_id)
            if (
                hashlib.sha256(plan["content_markdown"].encode()).hexdigest()
                != record["plan_sha"]
            ):
                raise _conflict("原计划已变化，请重新确认。")

    def claim_in_transaction(self, record: JsonObject, run_id: UUID) -> JsonObject:
        rows = self._rows()
        row = _find(rows, "id", record["id"])
        if (
            row is None
            or row["revision"] != record["revision"]
            or row["state"] != "armed"
        ):
            raise _conflict("运行选项已经被消费。")
        self._check_binding(row)
        if row["turns_used"]:
            if row.get("reserved_run_id") != str(run_id) or not self._valid_successor(
                row
            ):
                raise _conflict("后继运行的前驱或保留票据已变化。")
        if any(
            r["conversation_id"] == self.conversation_id
            and r.get("finished_at") is None
            for r in self.store.read_items(RUNS)
        ):
            raise _conflict("会话仍有待处理的运行。")
        if row["remaining"] and (
            not all(row["remaining"].values())
            or now_ms() >= row.get("deadline_at", now_ms() + 1)
        ):
            raise _conflict("持续目标的运行预算已用完。")
        row.setdefault(
            "deadline_at", now_ms() + TTL_MS if row["auto_continue"] else None
        )
        row.update(
            run_id=str(run_id),
            turns_used=row["turns_used"] + 1,
            state="running",
            revision=row["revision"] + 1,
        )
        row.pop("reserved_run_id", None)
        self.store.write_items(OPTIONS, rows)
        return row

    def _valid_successor(self, row: JsonObject) -> bool:
        previous = _find(self.store.read_items(RUNS), "id", row.get("previous_run_id"))
        if (
            not previous
            or previous.get("status") != "completed"
            or previous.get("run_options_id") != row["id"]
        ):
            return False
        anchor = previous.get("turn_anchor") or {}
        message = ChatHistoryService(self.store).message_record(
            self.conversation_id, row.get("last_message_id") or ""
        )
        return bool(
            message
            and message["role"] == "assistant"
            and message["id"] == anchor.get("message_id")
            and hashlib.sha256(message["content"].encode()).hexdigest()
            == anchor.get("digest")
        )

    def prior_project_snapshot(self, row: JsonObject) -> JsonObject | None:
        if not row["project_checks"] or not row.get("previous_run_id"):
            return None
        previous = (
            _find(self.store.read_items(RUNS), "id", row["previous_run_id"]) or {}
        )
        keys, exits = previous.get("project_check_keys", {}), previous.get(
            "project_check_exits", {}
        )
        return {
            "checks": {
                key: {"commandKey": value, "expectedExitCode": exits[key]}
                for key, value in keys.items()
            },
            "seenManifest": previous.get("project_seen_manifest", False),
        }

    async def recovered_successor(self, option_id: str) -> JsonObject | None:
        async with self.store.transaction():
            row = _find(self._rows(), "id", option_id)
            if not row or row["conversation_id"] != self.conversation_id:
                return None
            if row["state"] in {"running", "waiting"}:
                current = _find(self.store.read_items(RUNS), "id", row.get("run_id"))
                if current and current.get("finished_at") is not None:
                    row, _ = self.settle_in_transaction(current["id"])
                    if row is None:
                        return None
            if row["state"] != "armed" or not row.get("reserved_run_id"):
                return None
            try:
                self._check_binding(row)
                if self._valid_successor(row) and now_ms() < row["deadline_at"]:
                    return row
            except ApiError:
                pass
            self.pause_reservation_in_transaction(row["id"], row["revision"])
            return None

    async def renew_goal(self, request: GoalRenewalIn) -> JsonObject:
        async with self.store.transaction():
            rows = self._rows()
            row = next(
                (
                    r
                    for r in reversed(rows)
                    if r["conversation_id"] == self.conversation_id
                ),
                None,
            )
            if row is None or not row["auto_continue"]:
                raise _conflict("当前会话没有可继续的持续目标。")
            self._check_binding(row)
            key = str(request.request_id)
            if row.get("renewal_request") == key:
                if (
                    row.get("renewal_revision") == request.expected_revision
                    and row["state"] == "armed"
                    and row.get("reserved_run_id")
                    and self._valid_successor(row)
                ):
                    return row
                raise _conflict("此额度已经登记，请刷新目标状态。")
            if (
                row["revision"] != request.expected_revision
                or row["state"] != "paused"
                or row.get("reason") != "goal_budget_paused"
            ):
                raise _conflict("目标进度已更新，或缺少可核实的续跑边界。")
            candidate = {**row, "previous_run_id": row.get("last_settled_run")}
            if not self._valid_successor(candidate) or row["turns_used"] >= len(
                row["steps"]
            ):
                raise _conflict("最近一次已验证的步骤已变化。")
            row.update(
                state="armed",
                reason=None,
                previous_run_id=candidate["previous_run_id"],
                reserved_run_id=str(uuid4()),
                remaining={**LIMITS, "turns": 4},
                deadline_at=now_ms() + TTL_MS,
                revision=row["revision"] + 1,
                renewal_request=key,
                renewal_revision=request.expected_revision,
            )
            row["renewal_armed_run"] = row["reserved_run_id"]
            self.store.write_items(OPTIONS, rows)
            return row

    def pause_reservation_in_transaction(self, option_id: str, revision: int) -> None:
        rows = self._rows()
        row = _find(rows, "id", option_id)
        if row and row["state"] == "armed" and row["revision"] == revision:
            row.update(
                state="paused", reason="successor_needs_review", revision=revision + 1
            )
            self.store.write_items(OPTIONS, rows)

    async def settle(
        self, run_id: str, *, expected_record: str | None = None
    ) -> tuple[JsonObject | None, str | None]:
        async with self.store.transaction():
            return self.settle_in_transaction(run_id, expected_record=expected_record)

    def settle_in_transaction(
        self,
        run_id: str,
        *,
        expected_record: str | None = None,
    ) -> tuple[JsonObject | None, str | None]:
        rows = self._rows()
        row = _find(rows, "run_id", run_id)
        if (
            not row
            or row.get("conversation_id") != self.conversation_id
            or (expected_record and row["id"] != expected_record)
        ):
            return None, None
        run = _find(self.store.read_items(RUNS), "id", run_id)
        if not run:
            return None, None
        message_id = (
            (run.get("turn_anchor") or {}).get("message_id")
            if row["auto_continue"]
            else None
        )
        if row.get("last_settled_run") == run_id:
            successor = (
                row
                if row["state"] == "armed" and row.get("previous_run_id") == run_id
                else None
            )
            return successor, row.get("last_message_id")
        if run["status"] in {"waiting_approval", "waiting_host"}:
            if row["state"] not in {"paused", "waiting"}:
                row.update(state="waiting", revision=row["revision"] + 1)
                self.store.write_items(OPTIONS, rows)
            return None, None
        if run.get("finished_at") is None:
            return None, None
        remaining = row["remaining"]
        loop = run.get("loop") or {}
        if remaining:
            total = row.setdefault(
                "total_spent",
                {
                    **{key: limit - remaining[key] for key, limit in LIMITS.items()},
                    "turns": row["turns_used"] - 1,
                },
            )
            for key in LIMITS:
                spent = loop.get(key)
                charged = (
                    min(remaining[key], max(0, spent))
                    if type(spent) is int
                    else remaining[key]
                )
                remaining[key] -= charged
                total[key] += charged
            remaining["turns"] = max(0, remaining["turns"] - 1)
            total["turns"] += 1
        row.update(
            last_settled_run=run_id,
            last_message_id=message_id,
            revision=row["revision"] + 1,
        )
        at_boundary = (
            row["state"] != "paused"
            and remaining
            and run["status"] == "completed"
            and message_id is not None
            and (run.get("readiness") or {}).get("committed") is True
            and run.get("goal_step_proven") is True
            and row["turns_used"] < len(row["steps"])
        )
        if at_boundary:
            try:
                self._check_binding(row)
            except ApiError:
                at_boundary = False
        proceed = (
            at_boundary and all(remaining.values()) and now_ms() < row["deadline_at"]
        )
        if proceed:
            row.update(
                state="armed", previous_run_id=run_id, reserved_run_id=str(uuid4())
            )
        elif row["state"] != "paused":
            closed = run["status"] == "completed" and (
                not row["auto_continue"] or row["turns_used"] == len(row["steps"])
            )
            row.update(
                state="closed" if closed else "paused",
                reason=(
                    None
                    if closed
                    else "goal_budget_paused" if at_boundary else run["status"]
                ),
            )
        self.store.write_items(OPTIONS, rows)
        return (row if proceed else None), message_id

    async def confirm_goal(self, tag: str | None) -> bool:
        async with self.store.transaction():
            options = next(
                (
                    r
                    for r in reversed(self._rows())
                    if r["conversation_id"] == self.conversation_id
                    and r["auto_continue"]
                ),
                None,
            )
            if options is None or options.get("run_id") is None:
                return False
            runs = self.store.read_items(RUNS)
            run = _find(runs, "id", options["run_id"])
            if not run:
                return False
            assert run is not None
            ticket = run.get("readiness") or {}
            if ticket.get("confirmation_tag") and tag == ticket["confirmation_tag"]:
                return True
            if options["state"] == "closed":
                return False
            if tag is None or tag != self._confirmation_tag(options):
                raise _conflict("目标确认已变化，请重新读取当前验收。")
            self._check_binding(options)
            facts_version = self.store.read_json(
                self.store.agent_fact_version_path(run["id"]), 0
            )
            if (
                run.get("status") != "waiting_host"
                or ticket["facts_version"] != facts_version
                or now_ms() >= options["deadline_at"]
            ):
                raise _conflict("目标状态、验收事实或额度已变化。")
            decision = ticket["decision"]
            if decision["decision"] != "wait":
                raise _conflict("当前目标不在最终确认状态。")
            evidence: JsonObject = {
                "id": str(uuid4()),
                "runId": run["id"],
                "toolCallId": None,
                "source": "user_decision",
                "subjectId": "goal-confirmation",
                "kind": "user_confirmation",
                "status": "passed",
                "exitCode": None,
                "effectRevision": ticket["goal_confirmation"],
                "observedAt": now_ms(),
                "relativePaths": [],
            }
            decision.update(decision="ready", evidence=[evidence])
            ticket["confirmation_tag"] = tag
            self.store.write_items(RUNS, runs)
            return True
