"""预览并恢复已提交根回合的历史和受控文件。"""

from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.errors import ApiError, FileChangeApiError
from app.schemas.conversations import ConversationBranchCreateIn
from app.schemas.file_changes import (
    AgentFileChangeDecisionIn,
    FileChangeIndexRecord,
    StoredFileSnapshotMeta,
)
from app.services.chat_history import ChatHistoryService
from app.services.file_changes import FileChangeService
from app.services.turn_anchors import (
    CONVERSATIONS,
    RESTORES,
    REWIND_HISTORY_MODES,
    RUNS,
    append_workspace_change,
    workspace_changes,
    workspace_identity,
)
from app.store import JsonObject, LocalStore

Mode = Literal["conversation", "files", "both", "rewind", "rewind_files", "rewind_both"]
START_MODES = REWIND_HISTORY_MODES | {"rewind_files"}
FILE_MODES = {"files", "both", "rewind_files", "rewind_both"}


class RestoreTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    target_run_id: UUID = Field(alias="targetRunId")
    mode: Mode


class RestoreRequest(RestoreTarget):
    preview_token: Annotated[
        str, Field(alias="previewToken", pattern=r"^[a-f0-9]{64}$")
    ]


def _changed() -> ApiError:
    return ApiError(
        409, "turn_restore_conflict", "回合预览、工作区或源文件已变化，请重新核对。"
    )


def _snapshot(value: object) -> StoredFileSnapshotMeta:
    return StoredFileSnapshotMeta.model_validate(value)


def _state(value: StoredFileSnapshotMeta) -> tuple[bool, str | None, int]:
    return value.exists, value.sha256, value.size


def _projection(value: StoredFileSnapshotMeta) -> JsonObject:
    return value.model_dump(include={"exists", "sha256", "size"})


class TurnRestore:
    def __init__(self, store: LocalStore, conversation_id: str) -> None:
        self.store = store
        self.conversation_id = conversation_id
        self.files = FileChangeService(store)
        self.history = ChatHistoryService(store)

    def _target(self, run_id: UUID, mode: Mode) -> tuple[JsonObject, JsonObject]:
        run = next(
            (
                row
                for row in self.store.read_items(RUNS)
                if row["id"] == str(run_id)
                and row["conversation_id"] == self.conversation_id
            ),
            None,
        )
        if run is None:
            raise ApiError(404, "agent_run_not_found", "运行不存在。")
        self.history._require_conversation_record(self.conversation_id)
        at_start = mode in START_MODES
        anchor = run.get("turn_start" if at_start else "turn_anchor") or {}
        if (
            (
                run.get("finished_at") is None
                if at_start
                else run["status"] != "completed"
            )
            or run.get("parent_run_id")
            or not anchor.get("message_id")
        ):
            raise ApiError(
                409, "turn_anchor_unavailable", "此回合没有可恢复的持久锚点。"
            )
        message = self.history.message_record(
            self.conversation_id, anchor["message_id"]
        )
        if (
            message is None
            or message.get("role") != ("user" if at_start else "assistant")
            or hashlib.sha256(message["content"].encode()).hexdigest()
            != anchor["digest"]
        ):
            raise ApiError(409, "turn_anchor_conflict", "回合锚点消息已被修改或删除。")
        return run, anchor

    def _history_version(
        self, anchor: JsonObject, mode: Mode, owner: str | None = None
    ) -> tuple[str | None, int]:
        if mode not in REWIND_HISTORY_MODES:
            return None, 0
        from app.services.run_options import OPTIONS

        if any(
            row["conversation_id"] == self.conversation_id
            and row.get("finished_at") is None
            for row in self.store.read_items(RUNS)
        ) or any(
            row["conversation_id"] == self.conversation_id
            and row["state"] in {"armed", "running", "waiting"}
            for row in self.store.read_items(OPTIONS)
        ):
            raise ApiError(409, "turn_restore_busy", "请先结束当前运行或暂停目标。")
        self.history._require_history_writable(self.conversation_id, owner)
        return self.history.restore_history_version(
            self.conversation_id, anchor["message_id"]
        )

    def _workspace_options(
        self,
        run: JsonObject,
        anchor: JsonObject,
        *,
        owner: str | None = None,
        decision_key: str | None = None,
    ) -> tuple[str, list[FileChangeIndexRecord]]:
        workspace_id = anchor.get("workspace_id")
        workspace_path = run.get("workspace_path")
        current = next(
            (
                r
                for r in self.store.read_items(CONVERSATIONS)
                if r["id"] == self.conversation_id and not r.get("deleted_at")
            ),
            None,
        )
        if (
            not isinstance(workspace_id, str)
            or anchor.get("waterline") is None
            or not current
            or current.get("workspace_id") != workspace_id
            or current.get("workspace_path") != workspace_path
            or anchor.get("workspace") != workspace_identity(workspace_path)
        ):
            raise _changed()
        if any(
            row.get("workspace_path") == workspace_path
            and row.get("finished_at") is None
            for row in self.store.read_items(RUNS)
        ):
            raise ApiError(409, "turn_restore_busy", "该工作区还有执行中的回合。")
        if any(
            row.get("workspace_path") == workspace_path
            and row["id"] != owner
            and row["state"] != "completed"
            for row in self.store.read_items(RESTORES)
        ):
            raise ApiError(409, "turn_restore_busy", "请先处理工作区中尚未完成的恢复。")
        index = self.files._ledger.read_index()
        records = [entry for entry in index.items if entry.workspace_id == workspace_id]
        if any(entry.ingest_state != "complete" for entry in records) or any(
            journal.workspace_id == workspace_id
            and journal.idempotency_key != decision_key
            for journal in self.files._ledger.read_decision_journals()
        ):
            raise ApiError(409, "turn_restore_busy", "工作区仍有待完成的文件事务。")
        return workspace_id, records

    def _plan(
        self, run: JsonObject, anchor: JsonObject, mode: Mode
    ) -> tuple[list[JsonObject], str, str | None, int]:
        steps: list[JsonObject] = []
        waterline = 0
        history_version, removed = self._history_version(anchor, mode)
        if mode in FILE_MODES:
            workspace_id, records = self._workspace_options(run, anchor)
            revisions = workspace_changes(self.store, workspace_id)
            waterline = len(revisions)
            if anchor["waterline"] > waterline:
                raise _changed()
            recent = revisions[anchor["waterline"] :]
            paths = {
                row["relative_path"]
                for row in recent
                if row["conversation_id"] == self.conversation_id
            }
            if any(
                row["conversation_id"] != self.conversation_id
                and row["relative_path"] in paths
                for row in recent
            ):
                raise ApiError(
                    409, "turn_restore_conflict", "同一路径存在其他会话的修改。"
                )
            if sum(row["relative_path"] in paths for row in recent) > 128:
                raise ApiError(
                    409, "turn_restore_limit", "本次恢复包含超过 128 笔文件改动。"
                )
            by_id = {str(item.id): item for item in records}
            states: dict[str, tuple[bool, str | None, int]] = {}
            for row in reversed(recent):
                path = row["relative_path"]
                if path not in paths:
                    continue
                change = by_id.get(row["change_id"])
                if (
                    change is None
                    or change.relative_path != path
                    or str(change.run_id) != row["run_id"]
                ):
                    raise _changed()
                before, after = _snapshot(row["before"]), _snapshot(row["after"])
                self.files._snapshot_content(before)
                self.files._snapshot_content(after)
                if path not in states:
                    states[path] = self.files._workspace_state_sync(run, change)
                if states[path] != _state(after):
                    raise ApiError(
                        409, "turn_restore_conflict", f"文件已变化或快照不连续：{path}"
                    )
                states[path] = _state(before)
                steps.append(row)
        token_fields = [self.conversation_id, run["id"], anchor, mode, waterline, steps]
        if history_version is not None:
            token_fields.append(history_version)
        token = hashlib.sha256(
            json.dumps(
                token_fields,
                ensure_ascii=False,
                sort_keys=True,
            ).encode()
        ).hexdigest()
        return steps, token, history_version, removed

    async def preview(self, target: RestoreTarget) -> JsonObject:
        async with self.store.transaction():
            run, anchor = self._target(target.target_run_id, target.mode)
            removed = 0
            try:
                steps, token, _, removed = self._plan(run, anchor, target.mode)
                blockers = []
            except ApiError as error:
                steps, token = [], None
                blockers = [error.message]
            except (OSError, ValidationError):
                steps, token = [], None
                blockers = ["工作区快照无法核对。"]
            return {
                "targetRunId": run["id"],
                **(
                    {
                        "startMessageId": anchor["message_id"],
                        "removedMessageCount": removed,
                    }
                    if target.mode in START_MODES
                    else {"endMessageId": anchor["message_id"]}
                ),
                "mode": target.mode,
                "previewToken": token,
                "blockers": blockers,
                "changes": [
                    {
                        "runId": step["run_id"],
                        "changeId": step["change_id"],
                        "relativePath": step["relative_path"],
                        "from": _projection(_snapshot(step["after"])),
                        "to": _projection(_snapshot(step["before"])),
                    }
                    for step in steps
                ],
                "uncovered": ["终端命令、后台进程以及快照之外的修改。"],
            }

    def _lookup(self, rows: list[JsonObject], request_id: UUID) -> JsonObject | None:
        row = next((item for item in rows if item["id"] == str(request_id)), None)
        if row is not None and row["conversation_id"] != self.conversation_id:
            raise ApiError(404, "turn_restore_not_found", "回合恢复不存在。")
        return row

    @staticmethod
    def _receipt(row: JsonObject) -> JsonObject:
        return {
            "requestId": row["id"],
            "targetRunId": row["target_run_id"],
            "mode": row["mode"],
            "state": row["state"],
            "appliedCount": row["applied"],
            "totalCount": len(row["steps"]),
            "branchConversationId": (
                row.get("branch_id") if row["state"] == "completed" else None
            ),
            **(
                {"archivedConversationId": row["archive_id"], "draft": row["draft"]}
                if row["state"] == "completed" and row.get("archive_id")
                else {}
            ),
            "reason": row.get("reason"),
        }

    async def receipt(self, request_id: UUID) -> JsonObject:
        async with self.store.transaction():
            row = self._lookup(self.store.read_items(RESTORES), request_id)
            if row is None:
                raise ApiError(404, "turn_restore_not_found", "回合恢复不存在。")
            return self._receipt(row)

    async def apply(self, request_id: UUID, request: RestoreRequest) -> JsonObject:
        # HTTP 断开后仍由同一事务所有者持锁写完和对账。
        task = asyncio.create_task(self._apply_owned(request_id, request))
        self.store.turn_restore_tasks.add(task)

        def release(done: asyncio.Task[JsonObject]) -> None:
            self.store.turn_restore_tasks.discard(done)
            if not done.cancelled():
                done.exception()

        task.add_done_callback(release)
        return await asyncio.shield(task)

    async def _apply_owned(
        self, request_id: UUID, request: RestoreRequest
    ) -> JsonObject:
        async with self.store.transaction():
            existing = self._lookup(self.store.read_items(RESTORES), request_id)
            if existing is None:
                _, anchor = self._target(request.target_run_id, request.mode)
                key = anchor.get("workspace_id")
            else:
                key = existing.get("workspace_id")
        key = (
            key
            if request.mode in FILE_MODES and key
            else f"turn:{self.conversation_id}"
        )
        # 同一工作区串行。每步日志先落稳，下一次同键请求从日志游标对账。
        lock = self.store.file_change_lock(key)
        if lock.locked() and existing and existing["state"] == "applying":
            if (existing["target_run_id"], existing["mode"], existing["token"]) != (
                str(request.target_run_id),
                request.mode,
                request.preview_token,
            ):
                raise _changed()
            return self._receipt(existing)
        async with lock:
            async with self.store.transaction():
                rows = self.store.read_items(RESTORES)
                row = self._lookup(rows, request_id)
                if row:
                    if (row["target_run_id"], row["mode"], row["token"]) != (
                        str(request.target_run_id),
                        request.mode,
                        request.preview_token,
                    ):
                        raise _changed()
                    if row["state"] == "completed":
                        return self._receipt(row)
                else:
                    run, anchor = self._target(request.target_run_id, request.mode)
                    steps, token, version, _ = self._plan(run, anchor, request.mode)
                    if token != request.preview_token:
                        raise _changed()
                    row = {
                        "id": str(request_id),
                        "conversation_id": self.conversation_id,
                        "target_run_id": run["id"],
                        "workspace_id": anchor.get("workspace_id"),
                        "workspace_path": (
                            run.get("workspace_path")
                            if request.mode in FILE_MODES
                            else None
                        ),
                        "mode": request.mode,
                        "token": token,
                        "steps": steps,
                        "applied": 0,
                        "state": "applying",
                        "branch_id": (
                            f"conv_{request_id.hex}"
                            if request.mode in {"conversation", "both"}
                            else None
                        ),
                    }
                    if version is not None:
                        row.update(
                            archive_id=f"conv_{request_id.hex}", history_version=version
                        )
                    rows.append(row)
                row["state"] = "applying"
                self.store.write_items(RESTORES, rows)
            try:
                return await self._run(request_id, request)
            except (ApiError, FileChangeApiError, ValidationError, OSError, ValueError):
                async with self.store.transaction():
                    rows = self.store.read_items(RESTORES)
                    row = self._lookup(rows, request_id)
                    assert row
                    row.update(
                        state="recovery_required", reason="恢复遇到新的文件或历史冲突。"
                    )
                    self.store.write_items(RESTORES, rows)
                    return self._receipt(row)

    async def _run(self, request_id: UUID, request: RestoreRequest) -> JsonObject:
        while True:
            async with self.store.transaction():
                rows = self.store.read_items(RESTORES)
                row = self._lookup(rows, request_id)
                assert row
                run, anchor = self._target(request.target_run_id, request.mode)
                if row.get("history_version"):
                    version, _ = self._history_version(anchor, request.mode, row["id"])
                    if version != row["history_version"]:
                        raise _changed()
                if row["applied"] == len(row["steps"]):
                    if request.mode in FILE_MODES:
                        _, records = self._workspace_options(
                            run, anchor, owner=row["id"]
                        )
                        targets = {step["relative_path"]: step for step in row["steps"]}
                        changes = {str(change.id): change for change in records}
                        for step in targets.values():
                            change = changes.get(step["change_id"])
                            if change is None or self.files._workspace_state_sync(
                                run, change
                            ) != _state(_snapshot(step["before"])):
                                raise _changed()
                    if row["branch_id"] is not None:
                        self.history.branch_in_transaction(
                            self.conversation_id,
                            ConversationBranchCreateIn(messageId=anchor["message_id"]),
                            branch_id=row["branch_id"],
                            restored=True,
                        )
                    if row.get("archive_id"):
                        row["draft"] = self.history.rewind_in_transaction(
                            self.conversation_id,
                            anchor["message_id"],
                            row["archive_id"],
                            row["id"],
                        )
                    row.update(state="completed", reason=None)
                    self.store.write_items(RESTORES, rows)
                    return self._receipt(row)
                decision_key = f"restore:{request_id}:{row['applied']}"
                _, records = self._workspace_options(
                    run,
                    anchor,
                    owner=row["id"],
                    decision_key=decision_key,
                )
                step = row["steps"][row["applied"]]
                change = next(
                    (item for item in records if str(item.id) == step["change_id"]),
                    None,
                )
                if change is None:
                    raise _changed()
                before, after = _snapshot(step["before"]), _snapshot(step["after"])
                if not row.get("prepared"):
                    if self.files._workspace_state_sync(run, change) != _state(after):
                        raise _changed()
                    content = self.files._snapshot_content(before)
                    if content is None and before.exists:
                        raise _changed()
                    if (
                        change.status in {"pending", "accepted"}
                        and change.after is not None
                        and after.sha256 is not None
                        and _state(before) == _state(change.before)
                        and _state(after) == _state(change.after)
                    ):
                        row["decision"] = (
                            "rejected" if change.status == "pending" else "reverted"
                        )
                    row["prepared"] = True
                    self.store.write_items(RESTORES, rows)
                normal_decision = row.get("decision")
            # 有持久准备记录时，仅接受原后像或已恢复的前像。
            current = self.files._workspace_state_sync(run, change)
            if current not in {_state(after), _state(before)}:
                raise _changed()
            if normal_decision:
                if after.sha256 is None:
                    raise _changed()
                await self.files._decide_unlocked(
                    change.run_id,
                    change.id,
                    AgentFileChangeDecisionIn(
                        decision=normal_decision,
                        expectedSha256=after.sha256,
                        idempotencyKey=decision_key,
                    ),
                )
            elif current == _state(after):
                await asyncio.to_thread(
                    self.files.apply_turn_snapshot, run, change, before, after
                )
            async with self.store.transaction():
                rows = self.store.read_items(RESTORES)
                row = self._lookup(rows, request_id)
                assert row
                if not normal_decision:
                    append_workspace_change(
                        self.store,
                        change,
                        decision_key,
                        after,
                        before,
                        conversation=self.conversation_id,
                    )
                row["applied"] += 1
                row.pop("prepared", None)
                row.pop("decision", None)
                self.store.write_items(RESTORES, rows)
            await asyncio.sleep(0)
