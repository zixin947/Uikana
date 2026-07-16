import hashlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import pytest

from app.errors import FileChangeApiError
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.file_changes import (
    AgentFileChangeDecisionIn,
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotInternalOut,
)
from app.services.agent_runtime import AgentRuntimeService
from app.services.ai_client import AiServiceClient
from app.services.chat_history import ChatHistoryService
from app.services.file_changes import (
    FileChangeLedger,
    FileChangeService,
    contains_forbidden_public_data,
)
from app.store import LocalStore

pytestmark = pytest.mark.anyio

CONVERSATION_ID = "43333333-3333-4333-8333-333333333333"
AFTER_CONTENT = "自造 4B after fixture"
AFTER_BYTES = AFTER_CONTENT.encode("utf-8")
AFTER_SHA = hashlib.sha256(AFTER_BYTES).hexdigest()


class FakeSnapshotClient:
    def __init__(self) -> None:
        self.snapshots: dict[str, FileChangeSnapshotInternalOut] = {}
        self.acks: list[tuple[str, FileChangeSnapshotAckInternalIn]] = []
        self.on_ack: (
            Callable[[str, FileChangeSnapshotAckInternalIn], Awaitable[None]] | None
        ) = None

    async def get_file_change_snapshot(
        self, handle: str
    ) -> FileChangeSnapshotInternalOut:
        return self.snapshots[handle]

    async def acknowledge_file_change_snapshot(
        self,
        handle: str,
        request: FileChangeSnapshotAckInternalIn,
    ) -> None:
        if self.on_ack is not None:
            await self.on_ack(handle, request)
        self.acks.append((handle, request))


async def seed_run(store: LocalStore, workspace: Path) -> UUID:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id=CONVERSATION_ID, title="4B ingest")
    )
    service = AgentRuntimeService(store)
    await service.save_workspace(
        CONVERSATION_ID,
        WorkspaceIn(workspacePath=str(workspace)),
    )
    return await service.create_agent_run_record(CONVERSATION_ID, model="test-model")


def prepare_event(run_id: UUID, change_id: UUID, handle: str) -> dict[str, Any]:
    return {
        "kind": "_file_change_prepare",
        "schemaVersion": 1,
        "eventId": f"{run_id}:{change_id}:prepare",
        "runId": str(run_id),
        "conversationId": CONVERSATION_ID,
        "changeId": str(change_id),
        "toolCallId": "tool-create",
        "toolName": "write_file",
        "relativePath": "created.txt",
        "sequence": 1,
        "capturedAt": 100,
        "before": {
            "exists": False,
            "sha256": None,
            "size": 0,
            "encoding": None,
            "binary": False,
            "truncated": False,
            "snapshotHandle": handle,
        },
        "plannedAfterSha256": AFTER_SHA,
        "plannedAfterSize": len(AFTER_BYTES),
    }


def commit_event(run_id: UUID, change_id: UUID, handle: str) -> dict[str, Any]:
    return {
        "kind": "_file_change_commit",
        "schemaVersion": 1,
        "eventId": f"{run_id}:{change_id}:commit",
        "runId": str(run_id),
        "conversationId": CONVERSATION_ID,
        "changeId": str(change_id),
        "toolCallId": "tool-create",
        "toolName": "write_file",
        "relativePath": "created.txt",
        "sequence": 1,
        "capturedAt": 200,
        "after": {
            "exists": True,
            "sha256": AFTER_SHA,
            "size": len(AFTER_BYTES),
            "encoding": "utf-8",
            "binary": False,
            "truncated": False,
            "snapshotHandle": handle,
        },
    }


async def test_prepare_ack_precedes_write_and_commit_generates_public_events(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-ingest"
    workspace.mkdir()
    target = workspace / "created.txt"
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("52222222-2222-4222-8222-222222222222")
    before_handle = "a" * 43
    after_handle = "b" * 43
    fake = FakeSnapshotClient()
    fake.snapshots[before_handle] = FileChangeSnapshotInternalOut(
        runId=run_id,
        changeId=change_id,
        phase="before",
        sha256=None,
        size=0,
        encoding=None,
        binary=False,
        truncated=False,
        content=None,
    )
    fake.snapshots[after_handle] = FileChangeSnapshotInternalOut(
        runId=run_id,
        changeId=change_id,
        phase="after",
        sha256=AFTER_SHA,
        size=len(AFTER_BYTES),
        encoding="utf-8",
        binary=False,
        truncated=False,
        content=AFTER_CONTENT,
    )

    async def write_after_prepare_ack(
        _handle: str,
        request: FileChangeSnapshotAckInternalIn,
    ) -> None:
        if request.phase != "before":
            return
        assert not target.exists()
        prepared = FileChangeLedger(local_store).read_index().items[0]
        assert prepared.ingest_state == "prepared"
        assert prepared.before.exists is False
        target.write_text(AFTER_CONTENT, encoding="utf-8")

    fake.on_ack = write_after_prepare_ack
    service = AgentRuntimeService(local_store, cast(AiServiceClient, fake))

    prepare_forwarded = await service.process_ai_sse_event(
        "message", prepare_event(run_id, change_id, before_handle)
    )
    commit_forwarded = await service.process_ai_sse_event(
        "message", commit_event(run_id, change_id, after_handle)
    )

    assert prepare_forwarded == []
    assert [payload[1]["kind"] for payload in commit_forwarded] == [
        "file_change_detected",
        "file_change_snapshot",
        "file_change_decision_required",
    ]
    assert all(event == "message" for event, _ in commit_forwarded)
    assert all(
        not contains_forbidden_public_data(payload) for _, payload in commit_forwarded
    )
    serialized = json.dumps(commit_forwarded, ensure_ascii=False)
    assert before_handle not in serialized
    assert after_handle not in serialized
    assert AFTER_CONTENT not in serialized
    index = FileChangeLedger(local_store).read_index().items[0]
    assert index.status == "pending"
    assert index.after is not None
    assert local_store.read_text(index.after.snapshot_path or "") == AFTER_CONTENT
    assert [request.phase for _, request in fake.acks] == ["before", "after"]

    repeated = await service.process_ai_sse_event(
        "message", commit_event(run_id, change_id, after_handle)
    )
    assert repeated == commit_forwarded
    events = local_store.read_jsonl(local_store.file_change_events_relative(run_id))
    assert [item["event"] for item in events] == ["prepared", "committed"]

    await FileChangeService(local_store).decide(
        run_id,
        change_id,
        AgentFileChangeDecisionIn(
            decision="accepted",
            expectedSha256=AFTER_SHA,
            idempotencyKey="accept-before-duplicate-commit",
        ),
    )
    after_decision = await service.process_ai_sse_event(
        "message", commit_event(run_id, change_id, after_handle)
    )
    assert all(payload["revision"] == 1 for _, payload in after_decision)
    assert after_decision[0][1]["status"] == "pending"


async def test_abort_removes_prepared_without_public_event(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-abort"
    workspace.mkdir()
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("62222222-2222-4222-8222-222222222222")
    handle = "c" * 43
    fake = FakeSnapshotClient()
    fake.snapshots[handle] = FileChangeSnapshotInternalOut(
        runId=run_id,
        changeId=change_id,
        phase="before",
        sha256=None,
        size=0,
        encoding=None,
        binary=False,
        truncated=False,
        content=None,
    )
    service = AgentRuntimeService(local_store, cast(AiServiceClient, fake))
    await service.process_ai_sse_event(
        "message", prepare_event(run_id, change_id, handle)
    )
    abort = {
        key: value
        for key, value in prepare_event(run_id, change_id, handle).items()
        if key not in {"before", "plannedAfterSha256", "plannedAfterSize"}
    } | {
        "kind": "_file_change_abort",
        "eventId": f"{run_id}:{change_id}:abort",
        "errorCode": "file_change_conflict",
        "message": "自造 abort",
    }

    forwarded = await service.process_ai_sse_event("message", abort)

    assert forwarded == []
    assert FileChangeLedger(local_store).read_index().items == []
    events = local_store.read_jsonl(local_store.file_change_events_relative(run_id))
    assert [item["event"] for item in events] == ["prepared", "aborted"]


async def test_snapshot_binding_failure_is_generic_and_never_acked(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-mismatch"
    workspace.mkdir()
    run_id = await seed_run(local_store, workspace)
    change_id = UUID("72222222-2222-4222-8222-222222222222")
    handle = "d" * 43
    fake = FakeSnapshotClient()
    fake.snapshots[handle] = FileChangeSnapshotInternalOut(
        runId=UUID("81111111-1111-4111-8111-111111111111"),
        changeId=change_id,
        phase="before",
        sha256=None,
        size=0,
        encoding=None,
        binary=False,
        truncated=False,
        content=None,
    )
    service = AgentRuntimeService(local_store, cast(AiServiceClient, fake))

    with pytest.raises(FileChangeApiError) as error:
        await service.process_ai_sse_event(
            "message", prepare_event(run_id, change_id, handle)
        )

    assert error.value.code == "file_change_persistence_failed"
    assert fake.acks == []
    assert local_store.read_jsonl(local_store.file_change_events_relative(run_id)) == []
