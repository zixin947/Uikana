from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any, Literal, NoReturn, cast
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.errors import ApiError, FileChangeApiError
from app.schemas.file_changes import (
    PRIVATE_FILE_CHANGE_EVENT_ADAPTER,
    PUBLIC_FILE_CHANGE_EVENT_ADAPTER,
    AgentFileChangeBulkResultOut,
    AgentFileChangeDecisionIn,
    AgentFileChangeDetailOut,
    AgentFileChangeErrorOut,
    AgentFileChangeOut,
    AgentFileChangesBulkDecisionIn,
    AgentFileChangesBulkDecisionOut,
    AgentFileChangesBulkSummaryOut,
    AgentFileChangesOut,
    AgentFileChangeSummaryOut,
    AgentFileSnapshotMetaOut,
    FileChangeCommitEventIn,
    FileChangeDecisionJournal,
    FileChangeIndexDocument,
    FileChangeIndexRecord,
    FileChangeLedgerEvent,
    FileChangePrepareEventIn,
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotInternalOut,
    PrivateFileChangeEvent,
    PrivateFileSnapshotIn,
    StoredFileSnapshotMeta,
    ToolStepEventOut,
    dump_public_model,
    validate_relative_path,
)
from app.services.ai_client import AiServiceClient
from app.services.team_projects import verify_project
from app.services.turn_anchors import RUNS, append_workspace_change
from app.store import FILE_CHANGES_INDEX, JsonObject, LocalStore, now_ms

PRIVATE_FILE_CHANGE_KINDS = {
    "_file_change_prepare",
    "_file_change_commit",
    "_file_change_abort",
}
PUBLIC_FILE_CHANGE_KINDS = {
    "file_change_detected",
    "file_change_snapshot",
    "file_change_decision_required",
}
PUBLIC_TOOL_EVENT_KINDS = {
    "tool_call_started",
    "tool_call_done",
    "tool_step_started",
    "tool_step_succeeded",
    "tool_step_failed",
}
SAFE_TOOL_RESULT_FIELDS = {
    "ok",
    "code",
    "size",
    "sha256",
    "replacements",
    "status",
}


def _record_project(run: JsonObject, workspace_id: str) -> JsonObject | None:
    return next(
        (
            grant
            for grant in run.get("team_projects", [])
            if grant["workspaceId"] == workspace_id
        ),
        None,
    )


def _record_project_title(
    store: LocalStore, record: FileChangeIndexRecord
) -> str | None:
    run = next(
        (row for row in store.read_items(RUNS) if row["id"] == str(record.run_id)),
        {},
    )
    grant = _record_project(run, record.workspace_id)
    return str(grant["title"]) if grant else None


def parse_private_file_change_event(payload: dict[str, Any]) -> PrivateFileChangeEvent:
    return PRIVATE_FILE_CHANGE_EVENT_ADAPTER.validate_python(payload)


def validate_public_file_change_event(payload: dict[str, Any]) -> dict[str, Any]:
    return dump_public_model(PUBLIC_FILE_CHANGE_EVENT_ADAPTER.validate_python(payload))


def strip_public_tool_event(payload: dict[str, Any]) -> dict[str, Any]:
    kind = payload.get("kind")
    if kind in PUBLIC_FILE_CHANGE_KINDS:
        return validate_public_file_change_event(payload)
    if kind in {"tool_step_started", "tool_step_succeeded", "tool_step_failed"}:
        return dump_public_model(ToolStepEventOut.model_validate(payload))
    if kind not in {"tool_call_started", "tool_call_done"}:
        return dict(payload)

    output: dict[str, Any] = {}
    for key in (
        "kind",
        "eventId",
        "runId",
        "conversationId",
        "toolCallId",
        "toolName",
        "status",
        "createdAt",
    ):
        value = payload.get(key)
        if isinstance(value, (str, int)):
            output[key] = value

    args = payload.get("args")
    if isinstance(args, dict):
        relative_path = _safe_relative_path(
            args.get("relativePath") or args.get("path")
        )
        if relative_path is not None:
            output["args"] = {"relativePath": relative_path}

    result = payload.get("result")
    if isinstance(result, dict):
        safe_result = {
            key: value
            for key, value in result.items()
            if key in SAFE_TOOL_RESULT_FIELDS
            and isinstance(value, (str, int, bool, type(None)))
            and not _contains_absolute_path(value)
        }
        if safe_result:
            output["result"] = safe_result
    return output


def require_agent_run(store: LocalStore, run_id: UUID) -> None:
    if not any(
        record.get("id") == str(run_id)
        for record in store.read_items("agent/runs/index.json")
    ):
        raise FileChangeApiError(
            404,
            "agent_run_not_found",
            "Agent 运行记录不存在。",
        )


class FileChangeLedger:
    """文件变更 JSONL ledger 与快照持久化入口。"""

    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def ingest_private_event(
        self,
        payload: dict[str, Any],
        *,
        workspace_id: str,
        ai_client: AiServiceClient,
    ) -> list[dict[str, Any]]:
        event = parse_private_file_change_event(payload)
        async with self._store.file_change_lock(workspace_id):
            return await self._ingest_private_event_unlocked(
                event,
                workspace_id=workspace_id,
                ai_client=ai_client,
            )

    async def _ingest_private_event_unlocked(
        self,
        event: PrivateFileChangeEvent,
        *,
        workspace_id: str,
        ai_client: AiServiceClient,
    ) -> list[dict[str, Any]]:
        if not isinstance(event, (FileChangePrepareEventIn, FileChangeCommitEventIn)):
            await self._record_private_event_unlocked(event, workspace_id)
            return []

        events = self._all_events()
        if self._check_duplicate(event, events, workspace_id):
            await self._ack_private_snapshot(ai_client, event)
            return self._public_events_for_commit(event)

        private_snapshot = (
            event.before if isinstance(event, FileChangePrepareEventIn) else event.after
        )
        phase: Literal["before", "after"] = (
            "before" if isinstance(event, FileChangePrepareEventIn) else "after"
        )
        snapshot = await ai_client.get_file_change_snapshot(
            private_snapshot.snapshot_handle
        )
        self._validate_snapshot_binding(event, snapshot, phase)

        async with self._store.transaction():
            events = self._all_events()
            duplicate = self._check_duplicate(event, events, workspace_id)
            if not duplicate:
                self._check_prepare_sequence(event, events)
                index = self._replay_events(events)
                ledger_event = self._ledger_event(event, workspace_id, index)
                self._check_event_uniqueness(ledger_event, events)
                if snapshot.content is not None:
                    self._store.write_text(
                        self._store.file_change_snapshot_relative(
                            event.change_id,
                            phase,
                        ),
                        snapshot.content,
                    )
                self._store.append_jsonl(
                    self._store.file_change_events_relative(event.run_id),
                    ledger_event.model_dump(mode="json"),
                )
                self._apply_event(index, ledger_event)
                if ledger_event.event == "committed" and ledger_event.after is not None:
                    change = next(
                        item
                        for item in index.items
                        if item.id == ledger_event.change_id
                    )
                    append_workspace_change(
                        self._store,
                        change,
                        ledger_event.event_id,
                        change.before,
                        ledger_event.after,
                    )
                self._write_index(index)

        await self._ack_private_snapshot(ai_client, event)
        return self._public_events_for_commit(event)

    async def _ack_private_snapshot(
        self,
        ai_client: AiServiceClient,
        event: FileChangePrepareEventIn | FileChangeCommitEventIn,
    ) -> None:
        snapshot = (
            event.before if isinstance(event, FileChangePrepareEventIn) else event.after
        )
        await ai_client.acknowledge_file_change_snapshot(
            snapshot.snapshot_handle,
            FileChangeSnapshotAckInternalIn(
                runId=event.run_id,
                changeId=event.change_id,
                phase=(
                    "before" if isinstance(event, FileChangePrepareEventIn) else "after"
                ),
                persistedSha256=snapshot.sha256,
            ),
        )

    @staticmethod
    def _validate_snapshot_binding(
        event: FileChangePrepareEventIn | FileChangeCommitEventIn,
        snapshot: FileChangeSnapshotInternalOut,
        phase: Literal["before", "after"],
    ) -> None:
        expected = (
            event.before if isinstance(event, FileChangePrepareEventIn) else event.after
        )
        if (
            snapshot.run_id != event.run_id
            or snapshot.change_id != event.change_id
            or snapshot.phase != phase
            or snapshot.sha256 != expected.sha256
            or snapshot.size != expected.size
            or snapshot.encoding != expected.encoding
            or snapshot.binary != expected.binary
            or snapshot.truncated != expected.truncated
            or (snapshot.content is not None) != expected.exists
        ):
            raise FileChangeApiError(
                409,
                "file_change_snapshot_mismatch",
                "AI 文件快照与 private 事件绑定信息不一致。",
            )

    def _public_events_for_commit(
        self,
        event: FileChangePrepareEventIn | FileChangeCommitEventIn,
    ) -> list[dict[str, Any]]:
        if not isinstance(event, FileChangeCommitEventIn):
            return []
        record = next(
            (
                item
                for item in self.read_index().items
                if item.id == event.change_id and item.run_id == event.run_id
            ),
            None,
        )
        if record is None or record.ingest_state != "complete" or record.after is None:
            raise FileChangeApiError(
                503,
                "file_change_recovery_required",
                "文件变更提交状态无法生成公开事件。",
            )
        revision = 1
        before = self._public_snapshot(record.before)
        after = self._public_snapshot(record.after)
        project_title = _record_project_title(self._store, record)
        payloads = [
            {
                "kind": "file_change_detected",
                "eventId": f"{record.run_id}:{record.id}:detected:{revision}",
                "runId": str(record.run_id),
                "conversationId": record.conversation_id,
                "changeId": str(record.id),
                "toolCallId": record.tool_call_id,
                "toolName": record.tool_name,
                "relativePath": record.relative_path,
                **({"projectTitle": project_title} if project_title else {}),
                "sequence": record.sequence,
                "status": "pending",
                "revision": revision,
                "createdAt": record.created_at,
            },
            {
                "kind": "file_change_snapshot",
                "eventId": f"{record.run_id}:{record.id}:snapshot:{revision}",
                "runId": str(record.run_id),
                "changeId": str(record.id),
                "before": before,
                "after": after,
                "diffAvailable": (
                    (not before["exists"] or before["contentAvailable"])
                    and after["contentAvailable"]
                ),
                "revision": revision,
            },
            {
                "kind": "file_change_decision_required",
                "eventId": (
                    f"{record.run_id}:{record.id}:decision-required:{revision}"
                ),
                "runId": str(record.run_id),
                "changeId": str(record.id),
                "allowedDecisions": ["accepted", "rejected"],
                "expectedSha256": record.after.sha256,
                "revision": revision,
            },
        ]
        return [validate_public_file_change_event(payload) for payload in payloads]

    @staticmethod
    def _public_snapshot(snapshot: StoredFileSnapshotMeta) -> dict[str, Any]:
        return {
            "exists": snapshot.exists,
            "sha256": snapshot.sha256,
            "size": snapshot.size,
            "encoding": snapshot.encoding,
            "binary": snapshot.binary,
            "truncated": snapshot.truncated,
            "contentAvailable": snapshot.snapshot_path is not None,
        }

    async def record_private_event_skeleton(
        self,
        payload: dict[str, Any],
        *,
        workspace_id: str,
    ) -> Literal["created", "duplicate"]:
        event = parse_private_file_change_event(payload)
        async with self._store.file_change_lock(workspace_id):
            return await self._record_private_event_unlocked(event, workspace_id)

    async def _record_private_event_unlocked(
        self,
        event: PrivateFileChangeEvent,
        workspace_id: str,
    ) -> Literal["created", "duplicate"]:
        async with self._store.transaction():
            events = self._all_events()
            duplicate = self._check_duplicate(event, events, workspace_id)
            if duplicate:
                return "duplicate"
            self._check_prepare_sequence(event, events)
            index = self._replay_events(events)
            ledger_event = self._ledger_event(event, workspace_id, index)
            self._check_event_uniqueness(ledger_event, events)
            self._store.append_jsonl(
                self._store.file_change_events_relative(event.run_id),
                ledger_event.model_dump(mode="json"),
            )
            self._apply_event(index, ledger_event)
            self._write_index(index)
        return "created"

    async def rebuild_index(self) -> FileChangeIndexDocument:
        async with self._store.transaction():
            index = self._replay_events(self._all_events())
            self._write_index(index)
            return index

    def read_index(self) -> FileChangeIndexDocument:
        try:
            return FileChangeIndexDocument.model_validate(
                self._store.read_json(FILE_CHANGES_INDEX)
            )
        except ValidationError as error:
            raise FileChangeApiError(
                503,
                "file_change_recovery_required",
                "文件变更索引损坏，需要从事件日志重建。",
            ) from error

    async def write_decision_journal(self, journal: FileChangeDecisionJournal) -> None:
        async with self._store.transaction():
            self._store.write_json(
                self._store.file_change_decision_relative(journal.decision_id),
                journal.model_dump(mode="json"),
            )

    def read_decision_journals(self) -> list[FileChangeDecisionJournal]:
        directory = self._store.path("agent/file-changes/decisions")
        journals: list[FileChangeDecisionJournal] = []
        for path in sorted(directory.glob("*.json")):
            relative = path.relative_to(self._store.root).as_posix()
            try:
                journals.append(
                    FileChangeDecisionJournal.model_validate(
                        self._store.read_json(relative)
                    )
                )
            except ValidationError as error:
                raise FileChangeApiError(
                    503,
                    "file_change_recovery_required",
                    "文件变更决策恢复日志损坏。",
                ) from error
        return journals

    def _all_events(self) -> list[FileChangeLedgerEvent]:
        directory = self._store.path("agent/file-changes")
        events: list[FileChangeLedgerEvent] = []
        for path in sorted(directory.glob("*.jsonl")):
            relative = path.relative_to(self._store.root).as_posix()
            for raw in self._store.read_jsonl(relative):
                try:
                    events.append(FileChangeLedgerEvent.model_validate(raw))
                except ValidationError as error:
                    raise FileChangeApiError(
                        503,
                        "file_change_recovery_required",
                        "文件变更事件日志包含无效记录。",
                    ) from error
        return events

    def _replay_events(
        self, events: list[FileChangeLedgerEvent]
    ) -> FileChangeIndexDocument:
        index = FileChangeIndexDocument(
            schema_version=1,
            updated_at=0,
            items=[],
        )
        seen_event_ids: dict[str, FileChangeLedgerEvent] = {}
        seen_phases: dict[tuple[UUID, str, int], FileChangeLedgerEvent] = {}
        for event in events:
            existing_id = seen_event_ids.get(event.event_id)
            phase_key = self._phase_key(event)
            existing_phase = seen_phases.get(phase_key)
            if existing_id is not None:
                if existing_id != event:
                    self._raise_event_conflict()
                continue
            if existing_phase is not None:
                self._raise_event_conflict()
            seen_event_ids[event.event_id] = event
            seen_phases[phase_key] = event
            self._apply_event(index, event)
        return index

    def _apply_event(
        self, index: FileChangeIndexDocument, event: FileChangeLedgerEvent
    ) -> None:
        record = next(
            (item for item in index.items if item.id == event.change_id),
            None,
        )
        if event.event == "prepared":
            if record is not None:
                self._raise_event_conflict()
            if (
                event.before is None
                or event.planned_after_sha256 is None
                or event.planned_after_size is None
            ):
                self._raise_event_conflict()
            index.items.append(
                FileChangeIndexRecord(
                    id=event.change_id,
                    run_id=event.run_id,
                    conversation_id=event.conversation_id,
                    workspace_id=event.workspace_id,
                    tool_call_id=event.tool_call_id,
                    tool_name=event.tool_name,
                    relative_path=event.relative_path,
                    sequence=event.sequence,
                    previous_change_id=event.previous_change_id,
                    planned_after_sha256=event.planned_after_sha256,
                    planned_after_size=event.planned_after_size,
                    ingest_state="prepared",
                    status=None,
                    revision=0,
                    before=event.before,
                    after=None,
                    created_at=event.at,
                    updated_at=event.at,
                    decided_at=None,
                    decision_id=None,
                    error_code=None,
                )
            )
        elif event.event in {"committed", "recovered_commit"}:
            if (
                record is None
                or record.ingest_state != "prepared"
                or event.after is None
            ):
                self._raise_event_conflict()
            self._assert_binding(record, event)
            if (
                event.after.sha256 != record.planned_after_sha256
                or event.after.size != record.planned_after_size
            ):
                self._raise_event_conflict()
            record.ingest_state = "complete"
            record.status = "pending"
            record.revision = 1
            record.after = event.after
            record.updated_at = event.at
        elif event.event == "aborted":
            if record is not None:
                self._assert_binding(record, event)
                if record.ingest_state != "prepared":
                    self._raise_event_conflict()
                index.items.remove(record)
        elif event.event in {"decision_applied", "decision_recovered"}:
            if record is None or event.decision is None:
                self._raise_event_conflict()
            self._assert_binding(record, event)
            expected_status = {
                "accepted": "pending",
                "rejected": "pending",
                "reverted": "accepted",
            }[event.decision]
            if (
                record.ingest_state != "complete"
                or record.status != expected_status
                or event.revision != record.revision + 1
            ):
                self._raise_event_conflict()
            record.status = event.decision
            record.revision = event.revision
            record.updated_at = event.at
            record.decided_at = event.at
            record.decision_id = self._decision_id_from_event(event)
        index.updated_at = max(index.updated_at, event.at)

    def _ledger_event(
        self,
        event: PrivateFileChangeEvent,
        workspace_id: str,
        index: FileChangeIndexDocument,
    ) -> FileChangeLedgerEvent:
        record = next(
            (item for item in index.items if item.id == event.change_id),
            None,
        )
        previous_change_id = (
            self._previous_change_id(
                index,
                event.run_id,
                event.relative_path,
                event.sequence,
            )
            if isinstance(event, FileChangePrepareEventIn)
            else record.previous_change_id if record is not None else None
        )
        common: dict[str, Any] = {
            "schema_version": 1,
            "event_id": event.event_id,
            "change_id": event.change_id,
            "run_id": event.run_id,
            "conversation_id": event.conversation_id,
            "workspace_id": workspace_id,
            "tool_call_id": event.tool_call_id,
            "tool_name": event.tool_name,
            "relative_path": event.relative_path,
            "sequence": event.sequence,
            "previous_change_id": previous_change_id,
            "at": event.captured_at,
        }
        if isinstance(event, FileChangePrepareEventIn):
            return FileChangeLedgerEvent(
                **common,
                event="prepared",
                revision=0,
                before=self._stored_snapshot(event.before, event.change_id, "before"),
                planned_after_sha256=event.planned_after_sha256,
                planned_after_size=event.planned_after_size,
            )
        if isinstance(event, FileChangeCommitEventIn):
            return FileChangeLedgerEvent(
                **common,
                event="committed",
                revision=1,
                after=self._stored_snapshot(event.after, event.change_id, "after"),
            )
        return FileChangeLedgerEvent(
            **common,
            event="aborted",
            revision=0,
            error_code=event.error_code,
        )

    def _check_duplicate(
        self,
        private_event: PrivateFileChangeEvent,
        events: list[FileChangeLedgerEvent],
        workspace_id: str,
    ) -> bool:
        existing = next(
            (item for item in events if item.event_id == private_event.event_id),
            None,
        )
        if existing is None:
            return False
        if existing.workspace_id != workspace_id or not self._private_matches_ledger(
            private_event, existing
        ):
            self._raise_event_conflict()
        return True

    def _check_event_uniqueness(
        self,
        event: FileChangeLedgerEvent,
        events: list[FileChangeLedgerEvent],
    ) -> None:
        key = self._phase_key(event)
        if any(self._phase_key(existing) == key for existing in events):
            self._raise_event_conflict()

    def _check_prepare_sequence(
        self,
        event: PrivateFileChangeEvent,
        events: list[FileChangeLedgerEvent],
    ) -> None:
        if not isinstance(event, FileChangePrepareEventIn):
            return
        prepared = [
            item
            for item in events
            if item.run_id == event.run_id and item.event == "prepared"
        ]
        if any(
            item.tool_call_id == event.tool_call_id
            or item.sequence == event.sequence
            or item.change_id == event.change_id
            for item in prepared
        ):
            self._raise_event_conflict()
        expected_sequence = max((item.sequence for item in prepared), default=0) + 1
        if event.sequence != expected_sequence:
            self._raise_event_conflict()

    @staticmethod
    def _private_matches_ledger(
        private: PrivateFileChangeEvent,
        ledger: FileChangeLedgerEvent,
    ) -> bool:
        base_matches = (
            ledger.change_id == private.change_id
            and ledger.run_id == private.run_id
            and ledger.conversation_id == private.conversation_id
            and ledger.tool_call_id == private.tool_call_id
            and ledger.tool_name == private.tool_name
            and ledger.relative_path == private.relative_path
            and ledger.sequence == private.sequence
        )
        if not base_matches:
            return False
        if isinstance(private, FileChangePrepareEventIn):
            return (
                ledger.event == "prepared"
                and ledger.before is not None
                and ledger.before.sha256 == private.before.sha256
                and ledger.before.size == private.before.size
                and ledger.planned_after_sha256 == private.planned_after_sha256
                and ledger.planned_after_size == private.planned_after_size
            )
        if isinstance(private, FileChangeCommitEventIn):
            return (
                ledger.event == "committed"
                and ledger.after is not None
                and ledger.after.sha256 == private.after.sha256
                and ledger.after.size == private.after.size
            )
        return ledger.event == "aborted" and ledger.error_code == private.error_code

    def _stored_snapshot(
        self,
        snapshot: PrivateFileSnapshotIn,
        change_id: UUID,
        phase: str,
    ) -> StoredFileSnapshotMeta:
        return StoredFileSnapshotMeta(
            exists=snapshot.exists,
            sha256=snapshot.sha256,
            size=snapshot.size,
            encoding=snapshot.encoding,
            binary=False,
            truncated=False,
            snapshot_path=(
                self._store.file_change_snapshot_relative(change_id, phase)
                if snapshot.exists
                else None
            ),
        )

    @staticmethod
    def _previous_change_id(
        index: FileChangeIndexDocument,
        run_id: UUID,
        relative_path: str,
        sequence: int,
    ) -> UUID | None:
        candidates = [
            item
            for item in index.items
            if item.run_id == run_id
            and item.relative_path == relative_path
            and item.sequence < sequence
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.sequence).id

    @staticmethod
    def _decision_id_from_event(event: FileChangeLedgerEvent) -> UUID | None:
        if event.event not in {"decision_applied", "decision_recovered"}:
            return None
        try:
            return UUID(event.event_id.rsplit(":", 1)[-1])
        except ValueError:
            return None

    @staticmethod
    def _assert_binding(
        record: FileChangeIndexRecord, event: FileChangeLedgerEvent
    ) -> None:
        if (
            record.run_id != event.run_id
            or record.conversation_id != event.conversation_id
            or record.workspace_id != event.workspace_id
            or record.tool_call_id != event.tool_call_id
            or record.tool_name != event.tool_name
            or record.relative_path != event.relative_path
            or record.sequence != event.sequence
        ):
            FileChangeLedger._raise_event_conflict()

    @staticmethod
    def _phase_key(event: FileChangeLedgerEvent) -> tuple[UUID, str, int]:
        phase = {
            "prepared": "prepare",
            "committed": "commit",
            "recovered_commit": "commit",
            "aborted": "abort",
            "decision_applied": "decision",
            "decision_recovered": "decision",
        }[event.event]
        return event.change_id, phase, event.revision

    def _write_index(self, index: FileChangeIndexDocument) -> None:
        self._store.write_json(
            FILE_CHANGES_INDEX,
            index.model_dump(mode="json"),
        )

    @staticmethod
    def _raise_event_conflict() -> NoReturn:
        raise FileChangeApiError(
            409,
            "file_change_event_conflict",
            "重复文件变更事件与已持久化内容不一致。",
        )


class FileChangeService:
    def __init__(self, store: LocalStore) -> None:
        self._store = store
        self._ledger = FileChangeLedger(store)

    async def list_changes(self, run_id: UUID) -> AgentFileChangesOut:
        run = self._require_run(run_id)
        records = self._run_records(run_id)
        actionability = await asyncio.to_thread(
            self._actionability_sync,
            run,
            records,
        )
        items = [
            self._change_out(record, *actionability[record.id])
            for record in sorted(records, key=lambda item: item.sequence)
        ]
        summary = {
            status: sum(item.status == status for item in items)
            for status in ("pending", "accepted", "rejected", "reverted")
        }
        return AgentFileChangesOut(
            runId=run_id,
            items=items,
            nextCursor=None,
            summary=AgentFileChangeSummaryOut(
                **summary,
                total=len(items),
            ),
        )

    def validate_ingest_path(self, run: JsonObject, relative_path: str) -> None:
        target = self._resolve_target_sync(
            run,
            relative_path,
            allow_missing=True,
        )
        if target.exists() and not target.is_file():
            raise FileChangeApiError(
                422,
                "invalid_relative_path",
                "文件变更目标必须是普通文件。",
            )

    async def get_detail(
        self,
        run_id: UUID,
        change_id: UUID,
    ) -> AgentFileChangeDetailOut:
        run, record = self._require_record(run_id, change_id)
        actionability = await asyncio.to_thread(
            self._actionability_sync,
            run,
            self._run_records(run_id),
        )
        before_content = self._snapshot_content(record.before)
        if record.after is None:
            self._raise_recovery_required(record)
        after_content = self._snapshot_content(record.after)
        base = self._change_out(record, *actionability[record.id])
        return AgentFileChangeDetailOut(
            **base.model_dump(mode="python"),
            beforeContent=before_content,
            afterContent=after_content,
            diffAvailable=(
                after_content is not None
                and (not record.before.exists or before_content is not None)
            ),
        )

    async def decide(
        self,
        run_id: UUID,
        change_id: UUID,
        request: AgentFileChangeDecisionIn,
    ) -> AgentFileChangeOut:
        existing = self._idempotent_event(run_id, change_id, request)
        if existing is not None:
            return await self._idempotent_out(run_id, change_id, existing)
        journal = self._journal_by_key(request.idempotency_key)
        if journal is not None:
            self._validate_journal_request(journal, run_id, change_id, request)
            async with self._store.file_change_lock(journal.workspace_id):
                return await self._decide_unlocked(run_id, change_id, request)

        run, record = self._require_record(run_id, change_id)
        await asyncio.to_thread(
            self._validate_decision_target_sync,
            run,
            record,
            request,
        )
        await self._after_initial_decision_check(record, request)
        async with self._store.file_change_lock(record.workspace_id):
            return await self._decide_unlocked(run_id, change_id, request)

    async def _after_initial_decision_check(
        self,
        _record: FileChangeIndexRecord,
        _request: AgentFileChangeDecisionIn,
    ) -> None:
        """测试接缝：初检完成、进入 workspace 锁前。"""
        return None

    async def _decide_unlocked(
        self,
        run_id: UUID,
        change_id: UUID,
        request: AgentFileChangeDecisionIn,
    ) -> AgentFileChangeOut:
        existing = self._idempotent_event(run_id, change_id, request)
        if existing is not None:
            return await self._idempotent_out(run_id, change_id, existing)
        journal = self._journal_by_key(request.idempotency_key)
        if journal is not None:
            self._validate_journal_request(journal, run_id, change_id, request)
            await self._recover_decision_journal_unlocked(journal)
            existing = self._idempotent_event(run_id, change_id, request)
            if existing is not None:
                return await self._idempotent_out(run_id, change_id, existing)
            raise FileChangeApiError(
                503,
                "file_change_recovery_required",
                "文件变更决策仍需恢复。",
            )

        run, record = self._require_record(run_id, change_id)
        await asyncio.to_thread(
            self._validate_decision_target_sync,
            run,
            record,
            request,
        )
        if request.decision == "accepted":
            return await self._record_accepted(
                run,
                record,
                request,
            )
        return await self._restore_before(
            run,
            record,
            request,
        )

    async def decide_bulk(
        self,
        run_id: UUID,
        request: AgentFileChangesBulkDecisionIn,
    ) -> AgentFileChangesBulkDecisionOut:
        self._require_run(run_id)
        results: list[AgentFileChangeBulkResultOut] = []
        for item in request.items:
            single = AgentFileChangeDecisionIn(
                decision=request.decision,
                expectedSha256=item.expected_sha256,
                idempotencyKey=item.idempotency_key,
            )
            try:
                change = await self.decide(run_id, item.change_id, single)
                results.append(
                    AgentFileChangeBulkResultOut(
                        changeId=item.change_id,
                        ok=True,
                        change=change,
                    )
                )
            except FileChangeApiError as error:
                details = error.detail if isinstance(error.detail, dict) else None
                results.append(
                    AgentFileChangeBulkResultOut(
                        changeId=item.change_id,
                        ok=False,
                        error=AgentFileChangeErrorOut(
                            code=error.code,
                            message=error.message,
                            details=details,
                        ),
                    )
                )
        succeeded = sum(item.ok for item in results)
        return AgentFileChangesBulkDecisionOut(
            runId=run_id,
            decision=cast(Literal["rejected", "reverted"], request.decision),
            atomic=False,
            results=results,
            summary=AgentFileChangesBulkSummaryOut(
                requested=len(results),
                succeeded=succeeded,
                failed=len(results) - succeeded,
            ),
        )

    async def recover(self) -> None:
        index = await self._ledger.rebuild_index()
        for record in list(index.items):
            if record.ingest_state == "prepared":
                async with self._store.file_change_lock(record.workspace_id):
                    current = next(
                        (
                            item
                            for item in self._ledger.read_index().items
                            if item.run_id == record.run_id and item.id == record.id
                        ),
                        None,
                    )
                    if current is not None and current.ingest_state == "prepared":
                        await self._recover_prepared_unlocked(current)
        for journal in self._ledger.read_decision_journals():
            async with self._store.file_change_lock(journal.workspace_id):
                await self._recover_decision_journal_unlocked(journal)

    async def _record_accepted(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
        request: AgentFileChangeDecisionIn,
    ) -> AgentFileChangeOut:
        decision_id = uuid4()
        async with self._store.transaction():
            existing = self._idempotent_event(record.run_id, record.id, request)
            if existing is not None:
                return await self._idempotent_out(record.run_id, record.id, existing)
            index = self._ledger.read_index()
            current = self._index_record(index, record.run_id, record.id)
            current_sha256 = await asyncio.to_thread(
                self._validate_decision_target_sync,
                run,
                current,
                request,
            )
            event = self._decision_event(
                current,
                request,
                decision_id,
                "decision_applied",
                current_sha256,
            )
            self._store.append_jsonl(
                self._store.file_change_events_relative(record.run_id),
                event.model_dump(mode="json"),
            )
            self._ledger._apply_event(index, event)
            self._ledger._write_index(index)
        actionability = await asyncio.to_thread(
            self._actionability_sync,
            run,
            self._run_records(record.run_id),
        )
        updated = self._require_record(record.run_id, record.id)[1]
        return self._change_out(updated, *actionability[record.id])

    async def _restore_before(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
        request: AgentFileChangeDecisionIn,
    ) -> AgentFileChangeOut:
        before_content = self._snapshot_content(record.before)
        decision_id = uuid4()
        timestamp = now_ms()
        async with self._store.transaction():
            index = self._ledger.read_index()
            current = self._index_record(index, record.run_id, record.id)
            await asyncio.to_thread(
                self._validate_decision_target_sync,
                run,
                current,
                request,
            )
            journal = FileChangeDecisionJournal(
                schema_version=1,
                decision_id=decision_id,
                idempotency_key=request.idempotency_key,
                run_id=current.run_id,
                change_id=current.id,
                workspace_id=current.workspace_id,
                relative_path=current.relative_path,
                decision=cast(Literal["rejected", "reverted"], request.decision),
                expected_sha256=request.expected_sha256,
                target_exists=current.before.exists,
                target_sha256=current.before.sha256,
                target_size=current.before.size,
                state="prepared",
                created_at=timestamp,
                updated_at=timestamp,
            )
            self._store.write_json(
                self._store.file_change_decision_relative(journal.decision_id),
                journal.model_dump(mode="json"),
            )
        record = current
        try:
            await asyncio.to_thread(
                self._apply_restore_sync,
                run,
                record,
                journal,
                before_content,
            )
        except FileChangeApiError:
            raise
        except OSError as error:
            raise self._apply_error(error, record) from error
        journal.state = "file_applied"
        journal.updated_at = now_ms()
        await self._ledger.write_decision_journal(journal)
        await self._finalize_journal(journal, recovered=False)
        updated_run, updated = self._require_record(record.run_id, record.id)
        actionability = await asyncio.to_thread(
            self._actionability_sync,
            updated_run,
            self._run_records(record.run_id),
        )
        return self._change_out(updated, *actionability[record.id])

    async def _finalize_journal(
        self,
        journal: FileChangeDecisionJournal,
        *,
        recovered: bool,
    ) -> None:
        async with self._store.transaction():
            index = self._ledger.read_index()
            record = self._index_record(index, journal.run_id, journal.change_id)
            request = AgentFileChangeDecisionIn(
                decision=journal.decision,
                expectedSha256=journal.expected_sha256,
                idempotencyKey=journal.idempotency_key,
            )
            existing = self._idempotent_event(
                journal.run_id,
                journal.change_id,
                request,
            )
            if existing is None:
                run = self._require_run(journal.run_id)
                await asyncio.to_thread(
                    self._validate_journal_finalize_sync,
                    run,
                    record,
                    index.items,
                    journal,
                )
                event = self._decision_event(
                    record,
                    request,
                    journal.decision_id,
                    "decision_recovered" if recovered else "decision_applied",
                    journal.target_sha256,
                )
                self._store.append_jsonl(
                    self._store.file_change_events_relative(journal.run_id),
                    event.model_dump(mode="json"),
                )
                self._ledger._apply_event(index, event)
                if record.after is not None:
                    append_workspace_change(
                        self._store, record, event.event_id, record.after, record.before
                    )
                self._ledger._write_index(index)
            self._store.delete(
                self._store.file_change_decision_relative(journal.decision_id)
            )

    async def _recover_prepared_unlocked(
        self,
        record: FileChangeIndexRecord,
    ) -> None:
        try:
            run = self._require_run(record.run_id)
            state = await asyncio.to_thread(self._workspace_state_sync, run, record)
            if self._state_matches_snapshot(state, record.before):
                await self._append_recovery_abort(record)
                return
            if (
                state[0]
                and state[1] == record.planned_after_sha256
                and state[2] == record.planned_after_size
            ):
                content = await asyncio.to_thread(
                    self._read_workspace_content_sync,
                    run,
                    record,
                )
                await self._append_recovered_commit(record, content)
                return
        except (FileChangeApiError, OSError):
            pass
        await self._mark_recovery_required(record)

    async def _append_recovery_abort(self, record: FileChangeIndexRecord) -> None:
        async with self._store.transaction():
            index = self._ledger.read_index()
            current = self._index_record(index, record.run_id, record.id)
            event = FileChangeLedgerEvent(
                **self._event_common(current),
                event_id=f"{record.run_id}:{record.id}:abort-recovery",
                event="aborted",
                revision=0,
                at=now_ms(),
                error_code="prepared_write_not_applied",
            )
            self._store.append_jsonl(
                self._store.file_change_events_relative(record.run_id),
                event.model_dump(mode="json"),
            )
            self._ledger._apply_event(index, event)
            self._ledger._write_index(index)

    async def _append_recovered_commit(
        self,
        record: FileChangeIndexRecord,
        content: str,
    ) -> None:
        encoded = content.encode("utf-8")
        after = StoredFileSnapshotMeta(
            exists=True,
            sha256=hashlib.sha256(encoded).hexdigest(),
            size=len(encoded),
            encoding="utf-8",
            binary=False,
            truncated=False,
            snapshot_path=self._store.file_change_snapshot_relative(
                record.id,
                "after",
            ),
        )
        async with self._store.transaction():
            index = self._ledger.read_index()
            current = self._index_record(index, record.run_id, record.id)
            event = FileChangeLedgerEvent(
                **self._event_common(current),
                event_id=f"{record.run_id}:{record.id}:recovered-commit",
                event="recovered_commit",
                revision=1,
                at=now_ms(),
                after=after,
            )
            self._store.write_text(after.snapshot_path or "", content)
            self._store.append_jsonl(
                self._store.file_change_events_relative(record.run_id),
                event.model_dump(mode="json"),
            )
            self._ledger._apply_event(index, event)
            append_workspace_change(
                self._store, current, event.event_id, current.before, after
            )
            self._ledger._write_index(index)

    async def _recover_decision_journal_unlocked(
        self,
        journal: FileChangeDecisionJournal,
    ) -> None:
        try:
            run, record = self._require_record(journal.run_id, journal.change_id)
            state = await asyncio.to_thread(self._workspace_state_sync, run, record)
            target_matches = (
                state[0] == journal.target_exists
                and state[1] == journal.target_sha256
                and state[2] == journal.target_size
            )
            if not target_matches:
                if state[1] != journal.expected_sha256:
                    await self._mark_recovery_required(record)
                    return
                before_content = self._snapshot_content(record.before)
                await asyncio.to_thread(
                    self._apply_restore_sync,
                    run,
                    record,
                    journal,
                    before_content,
                )
            journal.state = "file_applied"
            journal.updated_at = now_ms()
            await self._ledger.write_decision_journal(journal)
            await self._finalize_journal(journal, recovered=True)
        except (FileChangeApiError, OSError):
            try:
                record = self._require_record(journal.run_id, journal.change_id)[1]
            except FileChangeApiError:
                return
            await self._mark_recovery_required(record)

    async def _mark_recovery_required(self, record: FileChangeIndexRecord) -> None:
        async with self._store.transaction():
            index = self._ledger.read_index()
            current = self._index_record(index, record.run_id, record.id)
            current.ingest_state = "recovery_required"
            current.error_code = "file_change_recovery_required"
            current.updated_at = now_ms()
            self._ledger._write_index(index)

    def _validate_decision_target_sync(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
        request: AgentFileChangeDecisionIn,
    ) -> str:
        self._validate_transition(record, request.decision)
        if record.after is None or record.after.sha256 is None:
            self._raise_snapshot_unavailable(record)
        if request.expected_sha256 != record.after.sha256:
            self._raise_conflict(record, request.expected_sha256, record.after.sha256)
        actionability = self._actionability_sync(
            run,
            self._run_records(record.run_id),
        )[record.id]
        if not actionability[0]:
            if actionability[1] is not None:
                raise FileChangeApiError(
                    409,
                    "file_change_not_actionable",
                    "同一路径存在更新的文件变更。",
                    {
                        "changeId": str(record.id),
                        "relativePath": record.relative_path,
                        "blockedByChangeId": str(actionability[1]),
                    },
                )
            state = self._workspace_state_sync(run, record)
            self._raise_conflict(record, request.expected_sha256, state[1])
        return request.expected_sha256

    def _validate_journal_finalize_sync(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
        records: list[FileChangeIndexRecord],
        journal: FileChangeDecisionJournal,
    ) -> None:
        if (
            record.workspace_id != journal.workspace_id
            or record.relative_path != journal.relative_path
        ):
            self._raise_recovery_required(record)
        self._validate_transition(record, journal.decision)
        blocker = next(
            (
                item
                for item in sorted(
                    records,
                    key=lambda candidate: candidate.sequence,
                    reverse=True,
                )
                if item.run_id == record.run_id
                and item.relative_path == record.relative_path
                and item.sequence > record.sequence
                and item.ingest_state == "complete"
                and item.status in {"pending", "accepted"}
            ),
            None,
        )
        if blocker is not None:
            raise FileChangeApiError(
                409,
                "file_change_not_actionable",
                "同一路径存在更新的文件变更。",
                {
                    "changeId": str(record.id),
                    "relativePath": record.relative_path,
                    "blockedByChangeId": str(blocker.id),
                },
            )
        state = self._workspace_state_sync(run, record)
        if state != (
            journal.target_exists,
            journal.target_sha256,
            journal.target_size,
        ):
            self._raise_conflict(record, journal.target_sha256, state[1])

    @staticmethod
    def _validate_transition(record: FileChangeIndexRecord, decision: str) -> None:
        expected_status = {
            "accepted": "pending",
            "rejected": "pending",
            "reverted": "accepted",
        }[decision]
        if record.ingest_state == "recovery_required":
            FileChangeService._raise_recovery_required(record)
        if record.ingest_state != "complete" or record.status != expected_status:
            raise FileChangeApiError(
                409,
                "invalid_file_change_transition",
                "文件变更当前状态不允许执行该决策。",
                {"changeId": str(record.id), "relativePath": record.relative_path},
            )

    def _actionability_sync(
        self,
        run: JsonObject,
        records: list[FileChangeIndexRecord],
    ) -> dict[UUID, tuple[bool, UUID | None]]:
        active = [
            item
            for item in records
            if item.ingest_state == "complete"
            and item.status in {"pending", "accepted"}
        ]
        latest_by_path: dict[tuple[str, str], FileChangeIndexRecord] = {}
        for item in active:
            path_key = (item.workspace_id, item.relative_path)
            latest = latest_by_path.get(path_key)
            if latest is None or item.sequence > latest.sequence:
                latest_by_path[path_key] = item
        output: dict[UUID, tuple[bool, UUID | None]] = {}
        for item in records:
            latest = latest_by_path.get((item.workspace_id, item.relative_path))
            blocked = (
                latest.id
                if latest is not None and latest.sequence > item.sequence
                else None
            )
            actionable = False
            if (
                latest is item
                and item.after is not None
                and item.after.sha256 is not None
            ):
                try:
                    state = self._workspace_state_sync(run, item)
                    actionable = state[0] and state[1] == item.after.sha256
                except FileChangeApiError as error:
                    if error.code != "agent_team_project_conflict":
                        raise
            output[item.id] = actionable, blocked
        return output

    def _workspace_state_sync(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
    ) -> tuple[bool, str | None, int]:
        target = self._resolve_target_sync(
            self._record_workspace(run, record),
            record.relative_path,
            allow_missing=True,
        )
        if not target.exists():
            return False, None, 0
        if not target.is_file():
            raise FileChangeApiError(
                409,
                "file_change_conflict",
                "目标路径不再是普通文件。",
                {"changeId": str(record.id), "relativePath": record.relative_path},
            )
        try:
            payload = target.read_bytes()
        except OSError as error:
            raise self._apply_error(error, record) from error
        return True, hashlib.sha256(payload).hexdigest(), len(payload)

    def _read_workspace_content_sync(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
    ) -> str:
        target = self._resolve_target_sync(
            self._record_workspace(run, record), record.relative_path
        )
        try:
            payload = target.read_bytes()
        except OSError as error:
            raise self._apply_error(error, record) from error
        if len(payload) > 1_048_576 or b"\x00" in payload:
            self._raise_snapshot_unavailable(record)
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise FileChangeApiError(
                409,
                "file_change_snapshot_unavailable",
                "恢复文件不是完整 UTF-8 文本。",
                {"changeId": str(record.id), "relativePath": record.relative_path},
            ) from error

    def _apply_restore_sync(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
        journal: FileChangeDecisionJournal,
        before_content: str | None,
    ) -> None:
        target = self._resolve_target_sync(
            self._record_workspace(run, record), record.relative_path
        )
        try:
            payload = target.read_bytes()
        except OSError as error:
            raise self._apply_error(error, record) from error
        current_sha256 = hashlib.sha256(payload).hexdigest()
        if current_sha256 != journal.expected_sha256:
            self._raise_conflict(record, journal.expected_sha256, current_sha256)
        if journal.target_exists:
            if before_content is None:
                self._raise_snapshot_unavailable(record)
            self._atomic_workspace_write(target, before_content.encode("utf-8"))
        else:
            target.unlink()
            self._fsync_directory(target.parent)

    def apply_turn_snapshot(
        self,
        run: JsonObject,
        record: FileChangeIndexRecord,
        target_state: StoredFileSnapshotMeta,
        expected: StoredFileSnapshotMeta,
    ) -> None:
        current = self._workspace_state_sync(run, record)
        if current != (expected.exists, expected.sha256, expected.size):
            self._raise_conflict(record, expected.sha256, current[1])
        target = self._resolve_target_sync(
            self._record_workspace(run, record),
            record.relative_path,
            allow_missing=not expected.exists,
        )
        content = self._snapshot_content(target_state)
        if not target_state.exists:
            target.unlink()
            self._fsync_directory(target.parent)
        elif content is not None and expected.exists:
            self._atomic_workspace_write(target, content.encode("utf-8"))
        elif content is not None:
            with tempfile.NamedTemporaryFile(
                dir=target.parent, prefix=".uikana-restore-", delete=False
            ) as file:
                temporary = Path(file.name)
                try:
                    file.write(content.encode("utf-8"))
                    file.flush()
                    os.fsync(file.fileno())
                    os.link(temporary, target)
                    self._fsync_directory(target.parent)
                finally:
                    temporary.unlink(missing_ok=True)
        observed = self._workspace_state_sync(run, record)
        if observed != (target_state.exists, target_state.sha256, target_state.size):
            self._raise_conflict(record, target_state.sha256, observed[1])

    def _record_workspace(
        self, run: JsonObject, record: FileChangeIndexRecord
    ) -> JsonObject:
        grant = _record_project(run, record.workspace_id)
        if grant is None:
            return run
        try:
            verify_project(self._store, grant, permissions=False)
        except ApiError as error:
            raise FileChangeApiError(
                409, "agent_team_project_conflict", "此改动的目标工作区已变化。"
            ) from error
        return {**run, "workspace_path": grant["workspacePath"]}

    def _resolve_target_sync(
        self,
        run: JsonObject,
        relative_path: str,
        *,
        allow_missing: bool = False,
    ) -> Path:
        try:
            validate_relative_path(relative_path)
        except ValueError as error:
            raise FileChangeApiError(
                422,
                "invalid_relative_path",
                "文件变更路径不是安全的工作区相对路径。",
            ) from error
        parts = relative_path.split("/")
        lowered = [part.casefold() for part in parts]
        if any(part in {".ssh", ".gnupg"} for part in lowered) or any(
            lowered[index : index + 2] == [".git", "hooks"]
            for index in range(max(0, len(lowered) - 1))
        ):
            raise FileChangeApiError(
                422,
                "invalid_relative_path",
                "文件变更路径属于受保护目录。",
            )
        workspace_path = run.get("workspace_path")
        if not isinstance(workspace_path, str) or not workspace_path:
            raise FileChangeApiError(
                503,
                "file_change_recovery_required",
                "Agent 运行缺少工作区路径。",
            )
        target: Path | None = None
        try:
            root = Path(workspace_path).resolve(strict=True)
            if not root.is_dir():
                raise FileNotFoundError(workspace_path)
            data_dir = self._store.data_dir.resolve()
            if os.path.commonpath((str(data_dir), str(root))) == str(data_dir):
                raise FileChangeApiError(
                    422,
                    "invalid_relative_path",
                    "Uikana 业务数据目录不能作为文件变更目标。",
                )
            target = root.joinpath(*parts)
            current = root
            for part in parts[:-1]:
                current = current / part
                if current.is_symlink():
                    raise FileChangeApiError(
                        422,
                        "invalid_relative_path",
                        "文件变更路径不能经过符号链接。",
                    )
                if not current.is_dir():
                    raise FileNotFoundError(str(current))
            if target.is_symlink():
                raise FileChangeApiError(
                    422,
                    "invalid_relative_path",
                    "文件变更目标不能是符号链接。",
                )
            resolved = target.resolve(strict=not allow_missing)
            if os.path.commonpath((str(root), str(resolved))) != str(root):
                raise FileChangeApiError(
                    422,
                    "invalid_relative_path",
                    "文件变更路径越过工作区边界。",
                )
            return target
        except FileChangeApiError:
            raise
        except FileNotFoundError as error:
            if allow_missing and target is not None and target.parent.is_dir():
                return target
            raise FileChangeApiError(
                503,
                "file_change_recovery_required",
                "文件变更工作区或父目录已移动。",
            ) from error
        except OSError as error:
            if isinstance(error, PermissionError) or error.errno in {
                errno.EACCES,
                errno.EPERM,
            }:
                raise FileChangeApiError(
                    500,
                    "file_change_apply_failed",
                    "macOS 未授权访问文件变更工作区。",
                ) from error
            raise

    def _snapshot_content(self, snapshot: StoredFileSnapshotMeta) -> str | None:
        if not snapshot.exists:
            return None
        if snapshot.snapshot_path is None or snapshot.sha256 is None:
            self._raise_snapshot_unavailable(None)
        content = self._store.read_text(snapshot.snapshot_path)
        if content is None:
            self._raise_snapshot_unavailable(None)
        encoded = content.encode("utf-8")
        if (
            len(encoded) != snapshot.size
            or hashlib.sha256(encoded).hexdigest() != snapshot.sha256
        ):
            self._raise_snapshot_unavailable(None)
        return content

    def _run_records(self, run_id: UUID) -> list[FileChangeIndexRecord]:
        records = [
            item for item in self._ledger.read_index().items if item.run_id == run_id
        ]
        if any(item.ingest_state == "recovery_required" for item in records):
            recovery_record = next(
                item for item in records if item.ingest_state == "recovery_required"
            )
            self._raise_recovery_required(recovery_record)
        return [item for item in records if item.ingest_state == "complete"]

    def _require_run(self, run_id: UUID) -> JsonObject:
        run = next(
            (
                item
                for item in self._store.read_items("agent/runs/index.json")
                if item.get("id") == str(run_id)
            ),
            None,
        )
        if run is None:
            raise FileChangeApiError(
                404,
                "agent_run_not_found",
                "Agent 运行记录不存在。",
            )
        return run

    def _require_record(
        self,
        run_id: UUID,
        change_id: UUID,
    ) -> tuple[JsonObject, FileChangeIndexRecord]:
        run = self._require_run(run_id)
        record = next(
            (
                item
                for item in self._ledger.read_index().items
                if item.run_id == run_id and item.id == change_id
            ),
            None,
        )
        if record is None or record.conversation_id != run.get("conversation_id"):
            raise FileChangeApiError(
                404,
                "file_change_not_found",
                "文件变更不存在或不属于该 Agent 运行。",
            )
        if record.ingest_state == "prepared":
            raise FileChangeApiError(
                404,
                "file_change_not_found",
                "文件变更不存在或不属于该 Agent 运行。",
            )
        if record.ingest_state == "recovery_required":
            self._raise_recovery_required(record)
        return run, record

    @staticmethod
    def _index_record(
        index: FileChangeIndexDocument,
        run_id: UUID,
        change_id: UUID,
    ) -> FileChangeIndexRecord:
        record = next(
            (
                item
                for item in index.items
                if item.run_id == run_id and item.id == change_id
            ),
            None,
        )
        if record is None:
            raise FileChangeApiError(
                404,
                "file_change_not_found",
                "文件变更不存在或不属于该 Agent 运行。",
            )
        return record

    def _idempotent_event(
        self,
        run_id: UUID,
        change_id: UUID,
        request: AgentFileChangeDecisionIn,
    ) -> FileChangeLedgerEvent | None:
        matching_key = [
            item
            for item in self._ledger._all_events()
            if item.idempotency_key == request.idempotency_key
        ]
        if not matching_key:
            return None
        event = matching_key[0]
        if (
            event.run_id != run_id
            or event.change_id != change_id
            or event.decision != request.decision
            or event.expected_sha256 != request.expected_sha256
        ):
            raise FileChangeApiError(
                409,
                "idempotency_conflict",
                "idempotencyKey 已用于不同的文件变更决策。",
            )
        return event

    async def _idempotent_out(
        self,
        run_id: UUID,
        change_id: UUID,
        event: FileChangeLedgerEvent,
    ) -> AgentFileChangeOut:
        _run, record = self._require_record(run_id, change_id)
        historical = record.model_copy(deep=True)
        historical.status = event.decision
        historical.revision = event.revision
        historical.updated_at = event.at
        historical.decided_at = event.at
        return self._change_out(
            historical,
            event.decision == "accepted",
            None,
        )

    def _journal_by_key(self, idempotency_key: str) -> FileChangeDecisionJournal | None:
        return next(
            (
                item
                for item in self._ledger.read_decision_journals()
                if item.idempotency_key == idempotency_key
            ),
            None,
        )

    @staticmethod
    def _validate_journal_request(
        journal: FileChangeDecisionJournal,
        run_id: UUID,
        change_id: UUID,
        request: AgentFileChangeDecisionIn,
    ) -> None:
        if (
            journal.run_id != run_id
            or journal.change_id != change_id
            or journal.decision != request.decision
            or journal.expected_sha256 != request.expected_sha256
        ):
            raise FileChangeApiError(
                409,
                "idempotency_conflict",
                "idempotencyKey 已用于不同的文件变更决策。",
            )

    def _decision_event(
        self,
        record: FileChangeIndexRecord,
        request: AgentFileChangeDecisionIn,
        decision_id: UUID,
        event_name: Literal["decision_applied", "decision_recovered"],
        resulting_sha256: str | None,
    ) -> FileChangeLedgerEvent:
        return FileChangeLedgerEvent(
            **self._event_common(record),
            event_id=f"{record.run_id}:{record.id}:decision:{decision_id}",
            event=event_name,
            revision=record.revision + 1,
            at=now_ms(),
            decision=request.decision,
            idempotency_key=request.idempotency_key,
            expected_sha256=request.expected_sha256,
            resulting_sha256=resulting_sha256,
        )

    @staticmethod
    def _event_common(record: FileChangeIndexRecord) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "change_id": record.id,
            "run_id": record.run_id,
            "conversation_id": record.conversation_id,
            "workspace_id": record.workspace_id,
            "tool_call_id": record.tool_call_id,
            "tool_name": record.tool_name,
            "relative_path": record.relative_path,
            "sequence": record.sequence,
            "previous_change_id": record.previous_change_id,
        }

    def _change_out(
        self,
        record: FileChangeIndexRecord,
        actionable: bool,
        blocked_by: UUID | None,
    ) -> AgentFileChangeOut:
        if record.status is None or record.after is None:
            self._raise_recovery_required(record)
        return AgentFileChangeOut(
            id=record.id,
            runId=record.run_id,
            conversationId=record.conversation_id,
            toolCallId=record.tool_call_id,
            toolName=record.tool_name,
            relativePath=record.relative_path,
            projectTitle=_record_project_title(self._store, record),
            sequence=record.sequence,
            previousChangeId=record.previous_change_id,
            status=record.status,
            revision=record.revision,
            actionable=actionable,
            blockedByChangeId=blocked_by,
            before=self._snapshot_out(record.before),
            after=self._snapshot_out(record.after),
            createdAt=record.created_at,
            updatedAt=record.updated_at,
            decidedAt=record.decided_at,
        )

    @staticmethod
    def _snapshot_out(
        snapshot: StoredFileSnapshotMeta,
    ) -> AgentFileSnapshotMetaOut:
        return AgentFileSnapshotMetaOut.model_validate(
            FileChangeLedger._public_snapshot(snapshot)
        )

    @staticmethod
    def _state_matches_snapshot(
        state: tuple[bool, str | None, int],
        snapshot: StoredFileSnapshotMeta,
    ) -> bool:
        return (
            state[0] == snapshot.exists
            and state[1] == snapshot.sha256
            and state[2] == snapshot.size
        )

    @staticmethod
    def _raise_conflict(
        record: FileChangeIndexRecord,
        expected_sha256: str | None,
        current_sha256: str | None,
    ) -> NoReturn:
        raise FileChangeApiError(
            409,
            "file_change_conflict",
            "工作区文件已发生变化，请刷新后重试。",
            {
                "changeId": str(record.id),
                "relativePath": record.relative_path,
                "expectedSha256": expected_sha256,
                "currentSha256": current_sha256,
            },
        )

    @staticmethod
    def _raise_snapshot_unavailable(
        record: FileChangeIndexRecord | None,
    ) -> NoReturn:
        details = (
            {"changeId": str(record.id), "relativePath": record.relative_path}
            if record is not None
            else None
        )
        raise FileChangeApiError(
            409,
            "file_change_snapshot_unavailable",
            "文件变更完整快照不可用。",
            details,
        )

    @staticmethod
    def _raise_recovery_required(record: FileChangeIndexRecord) -> NoReturn:
        raise FileChangeApiError(
            503,
            "file_change_recovery_required",
            "文件变更需要系统恢复后才能继续操作。",
            {"changeId": str(record.id), "relativePath": record.relative_path},
        )

    @staticmethod
    def _apply_error(
        _error: OSError,
        record: FileChangeIndexRecord,
    ) -> FileChangeApiError:
        return FileChangeApiError(
            500,
            "file_change_apply_failed",
            "恢复工作区文件失败，已保留恢复日志。",
            {"changeId": str(record.id), "relativePath": record.relative_path},
        )

    @staticmethod
    def _atomic_workspace_write(target: Path, payload: bytes) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            FileChangeService._fsync_directory(target.parent)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _safe_relative_path(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return validate_relative_path(value)
    except ValueError:
        return None


def contains_forbidden_public_data(value: Any) -> bool:
    forbidden_keys = {
        "handle",
        "snapshothandle",
        "snapshotpath",
        "spoolpath",
        "workspacepath",
        "beforecontent",
        "aftercontent",
        "content",
        "oldtext",
        "newtext",
    }
    if isinstance(value, dict):
        return any(
            str(key).casefold() in forbidden_keys
            or contains_forbidden_public_data(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(contains_forbidden_public_data(item) for item in value)
    return _contains_absolute_path(value)


def _contains_absolute_path(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_contains_absolute_path(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_absolute_path(item) for item in value)
    if isinstance(value, str):
        return Path(value).is_absolute()
    return False
