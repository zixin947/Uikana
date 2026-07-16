import asyncio
import hashlib
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest
from httpx import AsyncClient

from app.errors import FileChangeApiError
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.file_changes import (
    AgentFileChangeDecisionIn,
    AgentFileChangesBulkDecisionIn,
    FileChangeDecisionJournal,
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotInternalOut,
)
from app.services.agent_runtime import AgentRuntimeService
from app.services.ai_client import AiServiceClient
from app.services.chat_history import ChatHistoryService
from app.services.file_changes import FileChangeLedger, FileChangeService
from app.store import LocalStore, now_ms

pytestmark = pytest.mark.anyio

CONVERSATION_ID = "83333333-3333-4333-8333-333333333333"


class SnapshotClient:
    def __init__(self) -> None:
        self.snapshots: dict[str, FileChangeSnapshotInternalOut] = {}

    async def get_file_change_snapshot(
        self,
        handle: str,
    ) -> FileChangeSnapshotInternalOut:
        return self.snapshots[handle]

    async def acknowledge_file_change_snapshot(
        self,
        _handle: str,
        _request: FileChangeSnapshotAckInternalIn,
    ) -> None:
        return None


def digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


async def seed_run(store: LocalStore, workspace: Path) -> UUID:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id=CONVERSATION_ID, title="4B decisions")
    )
    service = AgentRuntimeService(store)
    await service.save_workspace(
        CONVERSATION_ID,
        WorkspaceIn(workspacePath=str(workspace)),
    )
    return await service.create_agent_run_record(CONVERSATION_ID, model="test-model")


async def seed_complete_change(
    store: LocalStore,
    *,
    run_id: UUID,
    change_id: UUID,
    relative_path: str,
    sequence: int,
    before: str | None,
    after: str,
) -> None:
    workspace_id = next(
        item["workspace_id"]
        for item in store.read_items("conversations/index.json")
        if item["id"] == CONVERSATION_ID
    )
    before_bytes = before.encode("utf-8") if before is not None else None
    after_bytes = after.encode("utf-8")
    before_handle = chr(96 + sequence) * 43
    after_handle = chr(64 + sequence) * 43
    prepare = {
        "kind": "_file_change_prepare",
        "schemaVersion": 1,
        "eventId": f"{run_id}:{change_id}:prepare",
        "runId": str(run_id),
        "conversationId": CONVERSATION_ID,
        "changeId": str(change_id),
        "toolCallId": f"tool-{sequence}",
        "toolName": "write_file",
        "relativePath": relative_path,
        "sequence": sequence,
        "capturedAt": sequence * 100,
        "before": {
            "exists": before is not None,
            "sha256": digest(before) if before is not None else None,
            "size": len(before_bytes) if before_bytes is not None else 0,
            "encoding": "utf-8" if before is not None else None,
            "binary": False,
            "truncated": False,
            "snapshotHandle": before_handle,
        },
        "plannedAfterSha256": digest(after),
        "plannedAfterSize": len(after_bytes),
    }
    commit = {
        key: value
        for key, value in prepare.items()
        if key not in {"before", "plannedAfterSha256", "plannedAfterSize"}
    } | {
        "kind": "_file_change_commit",
        "eventId": f"{run_id}:{change_id}:commit",
        "capturedAt": sequence * 100 + 50,
        "after": {
            "exists": True,
            "sha256": digest(after),
            "size": len(after_bytes),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "snapshotHandle": after_handle,
        },
    }
    ledger = FileChangeLedger(store)
    client = SnapshotClient()
    client.snapshots[before_handle] = FileChangeSnapshotInternalOut(
        runId=run_id,
        changeId=change_id,
        phase="before",
        sha256=digest(before) if before is not None else None,
        size=len(before_bytes) if before_bytes is not None else 0,
        encoding="utf-8" if before is not None else None,
        binary=False,
        truncated=False,
        content=before,
    )
    client.snapshots[after_handle] = FileChangeSnapshotInternalOut(
        runId=run_id,
        changeId=change_id,
        phase="after",
        sha256=digest(after),
        size=len(after_bytes),
        encoding="utf-8",
        binary=False,
        truncated=False,
        content=after,
    )
    ai_client = cast(AiServiceClient, client)
    await ledger.ingest_private_event(
        prepare,
        workspace_id=workspace_id,
        ai_client=ai_client,
    )
    await ledger.ingest_private_event(
        commit,
        workspace_id=workspace_id,
        ai_client=ai_client,
    )


def decision(
    value: str,
    expected: str,
    key: str,
) -> AgentFileChangeDecisionIn:
    return AgentFileChangeDecisionIn.model_validate(
        {
            "decision": value,
            "expectedSha256": expected,
            "idempotencyKey": key,
        }
    )


async def test_list_detail_accept_idempotency_and_revert(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-decisions"
    workspace.mkdir()
    target = workspace / "notes.txt"
    target.write_text("after", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("92222222-2222-4222-8222-222222222222")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="notes.txt",
        sequence=1,
        before="before",
        after="after",
    )
    service = FileChangeService(local_store)

    listing = await service.list_changes(run_id)
    detail = await service.get_detail(run_id, change_id)
    accepted_request = decision("accepted", digest("after"), "accept-1")
    accepted = await service.decide(run_id, change_id, accepted_request)
    repeated = await service.decide(run_id, change_id, accepted_request)

    assert listing.items[0].actionable is True
    assert detail.before_content == "before"
    assert detail.after_content == "after"
    assert detail.diff_available is True
    assert accepted.status == repeated.status == "accepted"
    assert accepted.revision == repeated.revision == 2
    assert target.read_text(encoding="utf-8") == "after"
    with pytest.raises(FileChangeApiError) as idempotency_conflict:
        await service.decide(
            run_id,
            change_id,
            decision("reverted", digest("after"), "accept-1"),
        )
    assert idempotency_conflict.value.code == "idempotency_conflict"

    reverted = await service.decide(
        run_id,
        change_id,
        decision("reverted", digest("after"), "revert-1"),
    )
    assert reverted.status == "reverted"
    assert reverted.revision == 3
    assert target.read_text(encoding="utf-8") == "before"


async def test_reject_new_file_deletes_and_external_edit_conflicts(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-new-file"
    workspace.mkdir()
    target = workspace / "created.txt"
    target.write_text("agent", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("a2222222-2222-4222-8222-222222222222")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="created.txt",
        sequence=1,
        before=None,
        after="agent",
    )
    service = FileChangeService(local_store)

    rejected = await service.decide(
        run_id,
        change_id,
        decision("rejected", digest("agent"), "reject-new"),
    )

    assert rejected.status == "rejected"
    assert not target.exists()

    other = workspace / "external.txt"
    other.write_text("after", encoding="utf-8")
    second_id = UUID("b2222222-2222-4222-8222-222222222222")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=second_id,
        relative_path="external.txt",
        sequence=2,
        before="before",
        after="after",
    )
    other.write_text("external", encoding="utf-8")
    with pytest.raises(FileChangeApiError) as conflict:
        await service.decide(
            run_id,
            second_id,
            decision("rejected", digest("after"), "reject-conflict"),
        )
    assert conflict.value.code == "file_change_conflict"
    assert other.read_text(encoding="utf-8") == "external"


async def test_same_path_stack_and_bulk_partial_results(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-stack"
    workspace.mkdir()
    target = workspace / "stack.txt"
    target.write_text("v2", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    first_id = UUID("c2222222-2222-4222-8222-222222222222")
    second_id = UUID("d2222222-2222-4222-8222-222222222222")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=first_id,
        relative_path="stack.txt",
        sequence=1,
        before="v0",
        after="v1",
    )
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=second_id,
        relative_path="stack.txt",
        sequence=2,
        before="v1",
        after="v2",
    )
    service = FileChangeService(local_store)
    listing = await service.list_changes(run_id)

    assert listing.items[0].actionable is False
    assert listing.items[0].blocked_by_change_id == second_id
    assert listing.items[1].actionable is True

    request = AgentFileChangesBulkDecisionIn.model_validate(
        {
            "decision": "rejected",
            "items": [
                {
                    "changeId": str(first_id),
                    "expectedSha256": digest("v1"),
                    "idempotencyKey": "bulk-blocked",
                },
                {
                    "changeId": str(second_id),
                    "expectedSha256": digest("v2"),
                    "idempotencyKey": "bulk-latest",
                },
            ],
        }
    )
    result = await service.decide_bulk(run_id, request)

    assert result.atomic is False
    assert result.summary.succeeded == 1
    assert result.summary.failed == 1
    assert result.results[0].error is not None
    assert result.results[0].error.code == "file_change_not_actionable"
    assert result.results[1].change is not None
    assert result.results[1].change.status == "rejected"
    assert target.read_text(encoding="utf-8") == "v1"
    refreshed = await service.list_changes(run_id)
    assert refreshed.items[0].actionable is True


@pytest.mark.parametrize("decision_value", ["accepted", "rejected"])
async def test_newer_commit_between_decision_checks_blocks_stale_change(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    decision_value: str,
) -> None:
    workspace = tmp_path / f"workspace-race-{decision_value}"
    workspace.mkdir()
    target = workspace / "race.txt"
    target.write_text("v1", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    old_change_id = UUID("d3222222-2222-4222-8222-222222222222")
    new_change_id = UUID("d4222222-2222-4222-8222-222222222222")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=old_change_id,
        relative_path="race.txt",
        sequence=1,
        before="v0",
        after="v1",
    )
    service = FileChangeService(local_store)
    initial_checked = asyncio.Event()
    resume_decision = asyncio.Event()

    async def pause_after_initial_check(*_args: object) -> None:
        initial_checked.set()
        await resume_decision.wait()

    monkeypatch.setattr(
        service,
        "_after_initial_decision_check",
        pause_after_initial_check,
    )
    decision_task = asyncio.create_task(
        service.decide(
            run_id,
            old_change_id,
            decision(decision_value, digest("v1"), f"race-{decision_value}"),
        )
    )
    await initial_checked.wait()

    target.write_text("v2", encoding="utf-8")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=new_change_id,
        relative_path="race.txt",
        sequence=2,
        before="v1",
        after="v2",
    )
    resume_decision.set()

    with pytest.raises(FileChangeApiError) as race_error:
        await decision_task
    assert race_error.value.code == "file_change_not_actionable"
    records = FileChangeLedger(local_store).read_index().items
    old_record = next(item for item in records if item.id == old_change_id)
    new_record = next(item for item in records if item.id == new_change_id)
    assert old_record.status == "pending"
    assert new_record.status == "pending"
    assert target.read_text(encoding="utf-8") == "v2"
    assert FileChangeLedger(local_store).read_decision_journals() == []


async def test_prepared_and_decision_journal_restart_recovery(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-recovery"
    workspace.mkdir()
    target = workspace / "recover.txt"
    target.write_text("after", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("e2222222-2222-4222-8222-222222222222")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="recover.txt",
        sequence=1,
        before="before",
        after="after",
    )
    record = FileChangeLedger(local_store).read_index().items[0]
    journal = FileChangeDecisionJournal(
        schema_version=1,
        decision_id=UUID("f2222222-2222-4222-8222-222222222222"),
        idempotency_key="recover-decision",
        run_id=run_id,
        change_id=change_id,
        workspace_id=record.workspace_id,
        relative_path=record.relative_path,
        decision="rejected",
        expected_sha256=digest("after"),
        target_exists=True,
        target_sha256=digest("before"),
        target_size=len(b"before"),
        state="file_applied",
        created_at=now_ms(),
        updated_at=now_ms(),
    )
    target.write_text("before", encoding="utf-8")
    await FileChangeLedger(local_store).write_decision_journal(journal)

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    service = FileChangeService(restarted)
    await service.recover()

    recovered = await service.list_changes(run_id)
    assert recovered.items[0].status == "rejected"
    assert FileChangeLedger(restarted).read_decision_journals() == []


async def test_prepared_recovery_commits_or_marks_recovery_required(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-prepared-recovery"
    workspace.mkdir()
    target = workspace / "prepared.txt"
    target.write_text("before", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("12222222-2222-4222-8222-222222222223")
    workspace_id = next(
        item["workspace_id"]
        for item in local_store.read_items("conversations/index.json")
        if item["id"] == CONVERSATION_ID
    )
    prepare = {
        "kind": "_file_change_prepare",
        "schemaVersion": 1,
        "eventId": f"{run_id}:{change_id}:prepare",
        "runId": str(run_id),
        "conversationId": CONVERSATION_ID,
        "changeId": str(change_id),
        "toolCallId": "tool-recover",
        "toolName": "write_file",
        "relativePath": "prepared.txt",
        "sequence": 1,
        "capturedAt": 100,
        "before": {
            "exists": True,
            "sha256": digest("before"),
            "size": len(b"before"),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "snapshotHandle": "z" * 43,
        },
        "plannedAfterSha256": digest("after"),
        "plannedAfterSize": len(b"after"),
    }
    ledger = FileChangeLedger(local_store)
    await ledger.record_private_event_skeleton(prepare, workspace_id=workspace_id)
    async with local_store.transaction():
        local_store.write_text(
            local_store.file_change_snapshot_relative(change_id, "before"),
            "before",
        )
    target.write_text("after", encoding="utf-8")

    await FileChangeService(local_store).recover()
    recovered = FileChangeLedger(local_store).read_index().items[0]
    assert recovered.ingest_state == "complete"
    assert recovered.status == "pending"
    assert recovered.after is not None
    assert local_store.read_text(recovered.after.snapshot_path or "") == "after"

    second_store = LocalStore(tmp_path / "mismatch-data")
    await second_store.initialize()
    second_workspace = tmp_path / "workspace-mismatch-recovery"
    second_workspace.mkdir()
    second_target = second_workspace / "prepared.txt"
    second_target.write_text("before", encoding="utf-8")
    second_run = await seed_run(second_store, second_workspace)
    mismatch = dict(prepare)
    mismatch["runId"] = str(second_run)
    mismatch["eventId"] = f"{second_run}:{change_id}:prepare"
    workspace_id = next(
        item["workspace_id"]
        for item in second_store.read_items("conversations/index.json")
        if item["id"] == CONVERSATION_ID
    )
    await FileChangeLedger(second_store).record_private_event_skeleton(
        mismatch,
        workspace_id=workspace_id,
    )
    async with second_store.transaction():
        second_store.write_text(
            second_store.file_change_snapshot_relative(change_id, "before"),
            "before",
        )
    second_target.write_text("external", encoding="utf-8")

    await FileChangeService(second_store).recover()
    mismatch_record = FileChangeLedger(second_store).read_index().items[0]
    assert mismatch_record.ingest_state == "recovery_required"
    with pytest.raises(FileChangeApiError) as error:
        await FileChangeService(second_store).list_changes(second_run)
    assert error.value.code == "file_change_recovery_required"


async def test_file_change_http_list_detail_single_and_bulk_shapes(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-http-decisions"
    workspace.mkdir()
    target = workspace / "http.txt"
    target.write_text("after", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("22222222-2222-4222-8222-222222222224")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="http.txt",
        sequence=1,
        before="before",
        after="after",
    )

    async with api_client as client:
        listing = await client.get(f"/api/v1/agent-runs/{run_id}/file-changes")
        detail = await client.get(
            f"/api/v1/agent-runs/{run_id}/file-changes/{change_id}"
        )
        accepted = await client.patch(
            f"/api/v1/agent-runs/{run_id}/file-changes/{change_id}",
            json={
                "decision": "accepted",
                "expectedSha256": digest("after"),
                "idempotencyKey": "http-accept",
            },
        )
        bulk = await client.patch(
            f"/api/v1/agent-runs/{run_id}/file-changes",
            json={
                "decision": "reverted",
                "items": [
                    {
                        "changeId": str(change_id),
                        "expectedSha256": digest("after"),
                        "idempotencyKey": "http-revert",
                    },
                    {
                        "changeId": "32222222-2222-4222-8222-222222222224",
                        "expectedSha256": digest("after"),
                        "idempotencyKey": "http-missing",
                    },
                ],
            },
        )

    assert listing.status_code == 200
    assert listing.json()["runId"] == str(run_id)
    assert listing.json()["items"][0]["relativePath"] == "http.txt"
    assert detail.status_code == 200
    assert detail.headers["cache-control"] == "no-store"
    assert detail.json()["beforeContent"] == "before"
    assert detail.json()["afterContent"] == "after"
    assert "snapshotPath" not in str(detail.json())
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"
    assert bulk.status_code == 200
    assert bulk.json()["atomic"] is False
    assert bulk.json()["summary"] == {"requested": 2, "succeeded": 1, "failed": 1}
    assert bulk.json()["results"][0]["change"]["status"] == "reverted"
    assert bulk.json()["results"][1]["error"]["code"] == "file_change_not_found"
    assert target.read_text(encoding="utf-8") == "before"


async def test_decision_rejects_symlink_directory_move_and_tcc(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-safety"
    workspace.mkdir()
    target = workspace / "safe.txt"
    target.write_text("after", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("52222222-2222-4222-8222-222222222224")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="safe.txt",
        sequence=1,
        before="before",
        after="after",
    )
    service = FileChangeService(local_store)
    outside = tmp_path / "outside.txt"
    outside.write_text("after", encoding="utf-8")
    target.unlink()
    target.symlink_to(outside)

    with pytest.raises(FileChangeApiError) as symlink_error:
        await service.decide(
            run_id,
            change_id,
            decision("rejected", digest("after"), "safety-symlink"),
        )
    assert symlink_error.value.code == "invalid_relative_path"
    assert outside.read_text(encoding="utf-8") == "after"

    target.unlink()
    target.write_text("after", encoding="utf-8")
    moved_workspace = tmp_path / "workspace-safety-moved"
    workspace.rename(moved_workspace)
    with pytest.raises(FileChangeApiError) as moved_error:
        await service.decide(
            run_id,
            change_id,
            decision("rejected", digest("after"), "safety-moved"),
        )
    assert moved_error.value.code == "file_change_recovery_required"

    moved_workspace.rename(workspace)
    original_read_bytes = Path.read_bytes

    def deny_target_read(path: Path) -> bytes:
        if path == target:
            raise PermissionError("TCC denied")
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", deny_target_read)
    with pytest.raises(FileChangeApiError) as tcc_error:
        await service.decide(
            run_id,
            change_id,
            decision("rejected", digest("after"), "safety-tcc"),
        )
    assert tcc_error.value.code == "file_change_apply_failed"


async def test_apply_failure_keeps_journal_and_restart_finishes_recovery(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-apply-failure"
    workspace.mkdir()
    target = workspace / "failure.txt"
    target.write_text("after", encoding="utf-8")
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("62222222-2222-4222-8222-222222222224")
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="failure.txt",
        sequence=1,
        before="before",
        after="after",
    )
    service = FileChangeService(local_store)

    def fail_write(_target: Path, _payload: bytes) -> None:
        raise OSError("模拟工作区写入失败")

    with monkeypatch.context() as context:
        context.setattr(
            FileChangeService,
            "_atomic_workspace_write",
            staticmethod(fail_write),
        )
        with pytest.raises(FileChangeApiError) as error:
            await service.decide(
                run_id,
                change_id,
                decision("rejected", digest("after"), "recover-after-failure"),
            )
    assert error.value.code == "file_change_apply_failed"
    journals = FileChangeLedger(local_store).read_decision_journals()
    assert len(journals) == 1
    assert journals[0].state == "prepared"
    assert target.read_text(encoding="utf-8") == "after"

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    recovered_service = FileChangeService(restarted)
    await recovered_service.recover()
    recovered = await recovered_service.list_changes(run_id)
    assert recovered.items[0].status == "rejected"
    assert target.read_text(encoding="utf-8") == "before"
    assert FileChangeLedger(restarted).read_decision_journals() == []
