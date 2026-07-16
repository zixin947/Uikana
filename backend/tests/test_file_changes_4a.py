import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.errors import FileChangeApiError
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.file_changes import (
    AgentFileChangeDecisionIn,
    AgentFileChangeDetailOut,
    AgentFileChangesBulkDecisionIn,
    FileChangeDecisionJournal,
    FileChangeIndexDocument,
    FileChangeIndexRecord,
    FileChangeLedgerEvent,
    StoredFileSnapshotMeta,
)
from app.services.agent_runtime import AgentRuntimeService
from app.services.chat_history import ChatHistoryService
from app.services.file_changes import (
    FileChangeLedger,
    contains_forbidden_public_data,
    parse_private_file_change_event,
    strip_public_tool_event,
    validate_public_file_change_event,
)
from app.store import FILE_CHANGES_INDEX, LocalStore

pytestmark = pytest.mark.anyio

RUN_ID = UUID("11111111-1111-4111-8111-111111111111")
CHANGE_ID = UUID("22222222-2222-4222-8222-222222222222")
CONVERSATION_ID = "33333333-3333-4333-8333-333333333333"
BEFORE_CONTENT = "自造 before fixture"
AFTER_CONTENT = "自造 after fixture"
BEFORE_SHA = hashlib.sha256(BEFORE_CONTENT.encode()).hexdigest()
AFTER_SHA = hashlib.sha256(AFTER_CONTENT.encode()).hexdigest()


def private_prepare(
    *,
    change_id: UUID = CHANGE_ID,
    event_id: str | None = None,
    relative_path: str = "src/example.txt",
) -> dict[str, Any]:
    return {
        "kind": "_file_change_prepare",
        "schemaVersion": 1,
        "eventId": event_id or f"{RUN_ID}:{change_id}:prepare",
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "changeId": str(change_id),
        "toolCallId": f"tool-{change_id}",
        "toolName": "write_file",
        "relativePath": relative_path,
        "sequence": 1,
        "capturedAt": 100,
        "before": {
            "exists": True,
            "sha256": BEFORE_SHA,
            "size": len(BEFORE_CONTENT.encode()),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "snapshotHandle": "a" * 43,
        },
        "plannedAfterSha256": AFTER_SHA,
        "plannedAfterSize": len(AFTER_CONTENT.encode()),
    }


def private_commit(*, change_id: UUID = CHANGE_ID) -> dict[str, Any]:
    return {
        "kind": "_file_change_commit",
        "schemaVersion": 1,
        "eventId": f"{RUN_ID}:{change_id}:commit",
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "changeId": str(change_id),
        "toolCallId": f"tool-{change_id}",
        "toolName": "write_file",
        "relativePath": "src/example.txt",
        "sequence": 1,
        "capturedAt": 200,
        "after": {
            "exists": True,
            "sha256": AFTER_SHA,
            "size": len(AFTER_CONTENT.encode()),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "snapshotHandle": "b" * 43,
        },
    }


def private_abort(change_id: UUID) -> dict[str, Any]:
    payload = private_prepare(change_id=change_id)
    return {
        key: value
        for key, value in payload.items()
        if key not in {"before", "plannedAfterSha256", "plannedAfterSize"}
    } | {
        "kind": "_file_change_abort",
        "eventId": f"{RUN_ID}:{change_id}:abort",
        "errorCode": "tool_execution_failed",
        "message": "自造失败信息",
    }


def stored_snapshot(
    *, sha256: str = BEFORE_SHA, phase: str = "before"
) -> StoredFileSnapshotMeta:
    size = (
        len(AFTER_CONTENT.encode())
        if sha256 == AFTER_SHA
        else len(BEFORE_CONTENT.encode())
    )
    return StoredFileSnapshotMeta(
        exists=True,
        sha256=sha256,
        size=size,
        encoding="utf-8",
        binary=False,
        truncated=False,
        snapshot_path=f"agent/file-changes/snapshots/{CHANGE_ID}/{phase}.txt",
    )


async def seed_agent_run(store: LocalStore, workspace: Path) -> UUID:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id=CONVERSATION_ID, title="文件变更 4A")
    )
    service = AgentRuntimeService(store)
    await service.save_workspace(
        CONVERSATION_ID,
        WorkspaceIn(workspacePath=str(workspace)),
    )
    return await service.create_agent_run_record(CONVERSATION_ID, model="test-model")


def test_public_models_use_aliases_and_forbid_extra_fields() -> None:
    payload = {
        "id": str(CHANGE_ID),
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "toolCallId": "tool-1",
        "toolName": "write_file",
        "relativePath": "src/example.txt",
        "sequence": 1,
        "previousChangeId": None,
        "status": "pending",
        "revision": 1,
        "actionable": True,
        "blockedByChangeId": None,
        "before": {
            "exists": True,
            "sha256": BEFORE_SHA,
            "size": len(BEFORE_CONTENT.encode()),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "contentAvailable": True,
        },
        "after": {
            "exists": True,
            "sha256": AFTER_SHA,
            "size": len(AFTER_CONTENT.encode()),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "contentAvailable": True,
        },
        "createdAt": 100,
        "updatedAt": 200,
        "decidedAt": None,
        "beforeContent": BEFORE_CONTENT,
        "afterContent": AFTER_CONTENT,
        "diffAvailable": True,
    }
    model = AgentFileChangeDetailOut.model_validate(payload)

    dumped = model.model_dump(mode="json", by_alias=True)
    assert dumped["runId"] == str(RUN_ID)
    assert dumped["relativePath"] == "src/example.txt"
    assert dumped["before"]["contentAvailable"] is True
    assert dumped["beforeContent"] == BEFORE_CONTENT
    with pytest.raises(ValidationError):
        AgentFileChangeDetailOut.model_validate(payload | {"snapshotHandle": "secret"})


def test_decision_models_validate_hash_key_and_bulk_uniqueness() -> None:
    decision = AgentFileChangeDecisionIn.model_validate(
        {
            "decision": "accepted",
            "expectedSha256": AFTER_SHA,
            "idempotencyKey": "decision-1",
        }
    )
    assert decision.expected_sha256 == AFTER_SHA
    with pytest.raises(ValidationError):
        AgentFileChangeDecisionIn.model_validate(
            {
                "decision": "invalid",
                "expectedSha256": "bad",
                "idempotencyKey": "",
            }
        )
    item = {
        "changeId": str(CHANGE_ID),
        "expectedSha256": AFTER_SHA,
        "idempotencyKey": "bulk-1",
    }
    with pytest.raises(ValidationError, match="不能重复"):
        AgentFileChangesBulkDecisionIn.model_validate(
            {"decision": "rejected", "items": [item, item]}
        )


def test_private_schema_rejects_extra_body_path_and_handle_errors() -> None:
    parsed = parse_private_file_change_event(private_prepare())
    assert parsed.change_id == CHANGE_ID
    with pytest.raises(ValidationError):
        parse_private_file_change_event(private_prepare() | {"content": "不得进入事件"})
    with pytest.raises(ValidationError, match="相对路径"):
        parse_private_file_change_event(private_prepare(relative_path="../outside.txt"))
    invalid_handle = private_prepare()
    invalid_handle["before"] = dict(invalid_handle["before"], snapshotHandle="short")
    with pytest.raises(ValidationError):
        parse_private_file_change_event(invalid_handle)


def test_public_event_schema_forbids_private_fields() -> None:
    payload = {
        "kind": "file_change_detected",
        "eventId": f"{RUN_ID}:{CHANGE_ID}:detected:1",
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "changeId": str(CHANGE_ID),
        "toolCallId": "tool-1",
        "toolName": "write_file",
        "relativePath": "src/example.txt",
        "sequence": 1,
        "status": "pending",
        "revision": 1,
        "createdAt": 200,
    }
    assert validate_public_file_change_event(payload) == payload
    with pytest.raises(ValidationError):
        validate_public_file_change_event(payload | {"snapshotHandle": "secret"})


def test_tool_step_schema_is_strict_and_metadata_only() -> None:
    payload = {
        "kind": "tool_step_succeeded",
        "eventId": "tool-step-1",
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "toolCallId": "tool-1",
        "toolName": "write_file",
        "relativePath": "src/example.txt",
        "errorCode": None,
        "createdAt": 200,
    }
    assert strip_public_tool_event(payload) == payload
    with pytest.raises(ValidationError):
        strip_public_tool_event(payload | {"content": "不得公开"})


def test_tool_event_stripper_removes_body_handle_and_absolute_paths() -> None:
    payload = {
        "kind": "tool_call_done",
        "eventId": "tool-event-1",
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "toolCallId": "tool-1",
        "toolName": "edit_file",
        "workspacePath": "/Users/example/workspace",
        "snapshotHandle": "private-handle",
        "args": {
            "path": "src/example.txt",
            "content": "不得公开的正文",
            "oldText": "旧正文",
            "newText": "新正文",
        },
        "result": {
            "ok": True,
            "size": 12,
            "sha256": AFTER_SHA,
            "content": "不得公开的结果正文",
            "snapshotPath": "/private/snapshot.txt",
        },
    }

    stripped = strip_public_tool_event(payload)

    assert stripped == {
        "kind": "tool_call_done",
        "eventId": "tool-event-1",
        "runId": str(RUN_ID),
        "conversationId": CONVERSATION_ID,
        "toolCallId": "tool-1",
        "toolName": "edit_file",
        "args": {"relativePath": "src/example.txt"},
        "result": {"ok": True, "size": 12, "sha256": AFTER_SHA},
    }
    assert contains_forbidden_public_data(stripped) is False
    assert "不得公开" not in json.dumps(stripped, ensure_ascii=False)


async def test_runtime_rejects_private_event_without_persisting_or_forwarding(
    local_store: LocalStore,
) -> None:
    service = AgentRuntimeService(local_store)
    with pytest.raises(FileChangeApiError) as error:
        await service.apply_ai_sse_event("message", private_prepare())

    assert error.value.code == "file_change_persistence_failed"
    assert local_store.read_jsonl(local_store.file_change_events_relative(RUN_ID)) == []


async def test_ledger_deduplicates_conflicts_and_uses_one_store_transaction(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger = FileChangeLedger(local_store)
    batches: list[set[str]] = []
    original_commit = local_store._commit_batch

    def track_commit(writes: dict[str, bytes | None]) -> None:
        batches.append(set(writes))
        original_commit(writes)

    monkeypatch.setattr(local_store, "_commit_batch", track_commit)
    assert (
        await ledger.record_private_event_skeleton(
            private_prepare(), workspace_id="ws-test"
        )
        == "created"
    )
    assert (
        await ledger.record_private_event_skeleton(
            private_prepare(), workspace_id="ws-test"
        )
        == "duplicate"
    )
    events_relative = local_store.file_change_events_relative(RUN_ID)
    assert len(local_store.read_jsonl(events_relative)) == 1
    assert {FILE_CHANGES_INDEX, events_relative} <= batches[-1]

    with pytest.raises(FileChangeApiError) as workspace_conflict:
        await ledger.record_private_event_skeleton(
            private_prepare(), workspace_id="ws-other"
        )
    assert workspace_conflict.value.code == "file_change_event_conflict"

    conflict = private_prepare()
    conflict["plannedAfterSize"] = conflict["plannedAfterSize"] + 1
    with pytest.raises(FileChangeApiError) as error:
        await ledger.record_private_event_skeleton(conflict, workspace_id="ws-test")
    assert error.value.code == "file_change_event_conflict"


async def test_ledger_commit_replay_rebuild_and_sensitive_field_exclusion(
    local_store: LocalStore,
) -> None:
    ledger = FileChangeLedger(local_store)
    await ledger.record_private_event_skeleton(
        private_prepare(), workspace_id="ws-test"
    )
    await ledger.record_private_event_skeleton(private_commit(), workspace_id="ws-test")

    index = ledger.read_index()
    assert len(index.items) == 1
    assert index.items[0].ingest_state == "complete"
    assert index.items[0].status == "pending"
    assert index.items[0].revision == 1
    serialized_events = json.dumps(
        local_store.read_jsonl(local_store.file_change_events_relative(RUN_ID)),
        ensure_ascii=False,
    )
    assert "snapshotHandle" not in serialized_events
    assert BEFORE_CONTENT not in serialized_events
    assert AFTER_CONTENT not in serialized_events

    async with local_store.transaction():
        local_store.write_json(
            FILE_CHANGES_INDEX,
            {"schema_version": 1, "updated_at": 0, "items": []},
        )
    rebuilt = await ledger.rebuild_index()
    assert rebuilt.items[0].id == CHANGE_ID
    assert rebuilt.items[0].ingest_state == "complete"

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    assert FileChangeLedger(restarted).read_index().items[0].status == "pending"


async def test_phase_revision_conflict_is_detected_during_replay(
    local_store: LocalStore,
) -> None:
    ledger = FileChangeLedger(local_store)
    await ledger.record_private_event_skeleton(
        private_prepare(), workspace_id="ws-test"
    )
    raw = local_store.read_jsonl(local_store.file_change_events_relative(RUN_ID))[0]
    conflicting = dict(raw, event_id="different-event-id")
    local_store.append_jsonl(
        local_store.file_change_events_relative(RUN_ID),
        conflicting,
    )

    with pytest.raises(FileChangeApiError) as error:
        await ledger.rebuild_index()
    assert error.value.code == "file_change_event_conflict"


async def test_abort_removes_prepared_index_but_keeps_jsonl_truth(
    local_store: LocalStore,
) -> None:
    change_id = uuid4()
    ledger = FileChangeLedger(local_store)
    await ledger.record_private_event_skeleton(
        private_prepare(change_id=change_id), workspace_id="ws-test"
    )
    await ledger.record_private_event_skeleton(
        private_abort(change_id), workspace_id="ws-test"
    )

    assert ledger.read_index().items == []
    events = local_store.read_jsonl(local_store.file_change_events_relative(RUN_ID))
    assert [event["event"] for event in events] == ["prepared", "aborted"]


def test_index_state_models_validate_prepared_complete_and_recovery_required() -> None:
    common: dict[str, Any] = {
        "id": CHANGE_ID,
        "run_id": RUN_ID,
        "conversation_id": CONVERSATION_ID,
        "workspace_id": "ws-test",
        "tool_call_id": "tool-1",
        "tool_name": "write_file",
        "relative_path": "src/example.txt",
        "sequence": 1,
        "previous_change_id": None,
        "planned_after_sha256": AFTER_SHA,
        "planned_after_size": len(AFTER_CONTENT.encode()),
        "before": stored_snapshot(),
        "created_at": 100,
        "updated_at": 100,
        "decided_at": None,
        "decision_id": None,
        "error_code": None,
    }
    prepared = FileChangeIndexRecord(
        **common,
        ingest_state="prepared",
        status=None,
        revision=0,
        after=None,
    )
    complete = FileChangeIndexRecord(
        **common,
        ingest_state="complete",
        status="pending",
        revision=1,
        after=stored_snapshot(sha256=AFTER_SHA, phase="after"),
    )
    recovery = FileChangeIndexRecord(
        **(common | {"error_code": "file_change_persistence_failed"}),
        ingest_state="recovery_required",
        status=None,
        revision=0,
        after=None,
    )
    states = []
    for item in (prepared, complete, recovery):
        document = FileChangeIndexDocument(
            schema_version=1,
            updated_at=200,
            items=[item],
        )
        states.append(document.items[0].ingest_state)
    assert states == [
        "prepared",
        "complete",
        "recovery_required",
    ]
    with pytest.raises(ValidationError):
        FileChangeIndexRecord(
            **common,
            ingest_state="prepared",
            status="pending",
            revision=1,
            after=stored_snapshot(sha256=AFTER_SHA, phase="after"),
        )


async def test_decision_journal_schema_and_restart_persistence(
    local_store: LocalStore,
) -> None:
    decision_id = uuid4()
    journal = FileChangeDecisionJournal(
        schema_version=1,
        decision_id=decision_id,
        idempotency_key="decision-recovery-1",
        run_id=RUN_ID,
        change_id=CHANGE_ID,
        workspace_id="ws-test",
        relative_path="src/example.txt",
        decision="rejected",
        expected_sha256=AFTER_SHA,
        target_exists=True,
        target_sha256=BEFORE_SHA,
        target_size=len(BEFORE_CONTENT.encode()),
        state="prepared",
        created_at=100,
        updated_at=100,
    )
    ledger = FileChangeLedger(local_store)
    await ledger.write_decision_journal(journal)

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    loaded = FileChangeLedger(restarted).read_decision_journals()
    assert loaded == [journal]
    raw = restarted.read_json(restarted.file_change_decision_relative(decision_id))
    serialized = json.dumps(raw, ensure_ascii=False)
    assert BEFORE_CONTENT not in serialized
    assert AFTER_CONTENT not in serialized
    assert not Path(raw["relative_path"]).is_absolute()


async def test_openapi_routes_and_empty_ledger_error_contract(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "file-change-openapi"
    workspace.mkdir()
    run_id = await seed_agent_run(local_store, workspace)
    change_id = uuid4()
    valid_decision = {
        "decision": "accepted",
        "expectedSha256": AFTER_SHA,
        "idempotencyKey": "decision-1",
    }

    async with api_client as client:
        openapi = await client.get("/openapi.json")
        listing = await client.get(f"/api/v1/agent-runs/{run_id}/file-changes")
        detail = await client.get(
            f"/api/v1/agent-runs/{run_id}/file-changes/{change_id}"
        )
        single = await client.patch(
            f"/api/v1/agent-runs/{run_id}/file-changes/{change_id}",
            json=valid_decision,
        )
        bulk = await client.patch(
            f"/api/v1/agent-runs/{run_id}/file-changes",
            json={
                "decision": "rejected",
                "items": [
                    {
                        "changeId": str(change_id),
                        "expectedSha256": AFTER_SHA,
                        "idempotencyKey": "bulk-1",
                    }
                ],
            },
        )
        invalid = await client.patch(
            f"/api/v1/agent-runs/{run_id}/file-changes/{change_id}",
            json=valid_decision | {"expectedSha256": "bad"},
        )
        unknown = await client.get(f"/api/v1/agent-runs/{uuid4()}/file-changes")

    base = "/api/v1/agent-runs/{run_id}/file-changes"
    paths = openapi.json()["paths"]
    assert set(paths[base]) == {"get", "patch"}
    assert set(paths[f"{base}/{{change_id}}"]) == {"get", "patch"}
    schemas = openapi.json()["components"]["schemas"]
    assert set(schemas["AgentFileChangeDecisionIn"]["properties"]) == {
        "decision",
        "expectedSha256",
        "idempotencyKey",
    }
    assert set(schemas["AgentFileChangeOut"]["properties"]) >= {
        "runId",
        "conversationId",
        "toolCallId",
        "toolName",
        "relativePath",
        "previousChangeId",
        "blockedByChangeId",
        "createdAt",
        "updatedAt",
        "decidedAt",
    }
    assert set(schemas["AgentFileChangeDetailOut"]["properties"]) >= {
        "beforeContent",
        "afterContent",
        "diffAvailable",
    }
    assert set(schemas["AgentFileChangesBulkDecisionIn"]["properties"]) == {
        "decision",
        "items",
    }
    assert listing.status_code == 200
    assert listing.json()["items"] == []
    assert listing.json()["summary"]["total"] == 0
    expected_missing = {
        "code": "file_change_not_found",
        "message": "文件变更不存在或不属于该 Agent 运行。",
        "details": None,
    }
    assert detail.status_code == 404
    assert detail.json() == expected_missing
    assert single.status_code == 404
    assert single.json() == expected_missing
    assert bulk.status_code == 200
    assert bulk.json()["atomic"] is False
    assert bulk.json()["summary"] == {"requested": 1, "succeeded": 0, "failed": 1}
    assert bulk.json()["results"][0]["error"]["code"] == "file_change_not_found"
    assert invalid.status_code == 422
    assert invalid.json() == {
        "code": "invalid_file_change_decision",
        "message": "文件变更决策请求无效。",
        "details": None,
    }
    assert unknown.status_code == 404
    assert unknown.json() == {
        "code": "agent_run_not_found",
        "message": "Agent 运行记录不存在。",
        "details": None,
    }


def test_ledger_event_schema_rejects_body_and_absolute_path() -> None:
    event = {
        "schema_version": 1,
        "event_id": "event-1",
        "event": "prepared",
        "change_id": CHANGE_ID,
        "run_id": RUN_ID,
        "conversation_id": CONVERSATION_ID,
        "workspace_id": "ws-test",
        "tool_call_id": "tool-1",
        "tool_name": "write_file",
        "relative_path": "src/example.txt",
        "sequence": 1,
        "revision": 0,
        "at": 100,
        "planned_after_sha256": AFTER_SHA,
        "planned_after_size": len(AFTER_CONTENT.encode()),
        "before": stored_snapshot().model_dump(mode="json"),
    }
    assert FileChangeLedgerEvent.model_validate(event).event == "prepared"
    with pytest.raises(ValidationError):
        FileChangeLedgerEvent.model_validate(event | {"content": "禁止正文"})
    with pytest.raises(ValidationError, match="相对路径"):
        FileChangeLedgerEvent.model_validate(
            event | {"relative_path": "/Users/example/secret.txt"}
        )
