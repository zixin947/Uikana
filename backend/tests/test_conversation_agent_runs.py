import hashlib
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.schemas.agent_runtime import ConversationAgentRunOut
from app.schemas.conversations import ConversationCreateIn
from app.schemas.file_changes import (
    FileChangeIndexDocument,
    FileChangeIndexRecord,
    FileChangeIngestState,
    FileChangeStatus,
    StoredFileSnapshotMeta,
)
from app.services.agent_runtime import AgentRuntimeService
from app.services.chat_history import ChatHistoryService
from app.store import FILE_CHANGES_INDEX, LocalStore

pytestmark = pytest.mark.anyio

CONVERSATION_A = "conversation-discovery-a"
CONVERSATION_B = "conversation-discovery-b"


def run_record(
    run_id: str,
    conversation_id: str,
    *,
    created_at: int,
    status: str = "completed",
) -> dict[str, Any]:
    return {
        "id": run_id,
        "conversation_id": conversation_id,
        "trigger_message_id": f"message-{run_id[-2:]}",
        "status": status,
        "workspace_path": "/private/不得返回/workspace",
        "workspace_id": "ws_sensitive",
        "workspace_platform": "macos",
        "tool_approval_mode": "yolo",
        "model": "不得返回的模型",
        "runtime_instance_id": "runtime-sensitive",
        "runtime_epoch": 99,
        "failure_reason": "不得返回的失败原因",
        "interrupted_reason": "不得返回的中断原因",
        "command": "不得返回的命令",
        "snapshot_handle": "不得返回的句柄",
        "created_at": created_at,
        "updated_at": created_at + 10,
        "started_at": created_at,
        "finished_at": created_at + 20,
    }


def file_change_record(
    *,
    run_id: str,
    conversation_id: str,
    change_id: str,
    sequence: int,
    ingest_state: FileChangeIngestState,
    status: FileChangeStatus | None,
) -> FileChangeIndexRecord:
    digest = hashlib.sha256(change_id.encode("utf-8")).hexdigest()
    before = StoredFileSnapshotMeta(
        exists=False,
        sha256=None,
        size=0,
        encoding=None,
        binary=False,
        truncated=False,
        snapshot_path=None,
    )
    after = (
        StoredFileSnapshotMeta(
            exists=True,
            sha256=digest,
            size=1,
            encoding="utf-8",
            binary=False,
            truncated=False,
            snapshot_path=f"agent/file-changes/snapshots/{change_id}/after.txt",
        )
        if ingest_state == "complete"
        else None
    )
    return FileChangeIndexRecord(
        id=UUID(change_id),
        run_id=UUID(run_id),
        conversation_id=conversation_id,
        workspace_id="ws_test",
        tool_call_id=f"tool-{change_id[-2:]}",
        tool_name="write_file",
        relative_path=f"file-{change_id[-2:]}.txt",
        sequence=sequence,
        previous_change_id=None,
        planned_after_sha256=digest,
        planned_after_size=1,
        ingest_state=ingest_state,
        status=status,
        revision=1 if ingest_state == "complete" else 0,
        before=before,
        after=after,
        created_at=sequence * 100,
        updated_at=sequence * 100,
        decided_at=None,
        decision_id=None,
        error_code=(
            "file_change_recovery_required"
            if ingest_state == "recovery_required"
            else None
        ),
    )


async def seed_conversations(store: LocalStore) -> None:
    history = ChatHistoryService(store)
    await history.create_conversation(
        ConversationCreateIn(id=CONVERSATION_A, title="发现 A")
    )
    await history.create_conversation(
        ConversationCreateIn(id=CONVERSATION_B, title="发现 B")
    )


async def save_runs_and_changes(
    store: LocalStore,
    runs: list[dict[str, Any]],
    changes: list[FileChangeIndexRecord],
) -> None:
    document = FileChangeIndexDocument(
        schema_version=1,
        updated_at=max((item.updated_at for item in changes), default=0),
        items=changes,
    )
    async with store.transaction():
        store.write_items("agent/runs/index.json", runs)
        store.write_json(FILE_CHANGES_INDEX, document.model_dump(mode="json"))


async def test_discovery_isolated_filters_summary_and_minimal_http_shape(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_conversations(local_store)
    run_a1 = "11111111-1111-4111-8111-111111111103"
    run_a2 = "11111111-1111-4111-8111-111111111102"
    run_a3 = "11111111-1111-4111-8111-111111111101"
    run_b1 = "22222222-2222-4222-8222-222222222201"
    runs = [
        run_record(run_a1, CONVERSATION_A, created_at=300),
        run_record(run_a2, CONVERSATION_A, created_at=200, status="failed"),
        run_record(run_a3, CONVERSATION_A, created_at=100),
        run_record(run_b1, CONVERSATION_B, created_at=400),
    ]
    changes = [
        file_change_record(
            run_id=run_a1,
            conversation_id=CONVERSATION_A,
            change_id="31111111-1111-4111-8111-111111111101",
            sequence=1,
            ingest_state="complete",
            status="pending",
        ),
        file_change_record(
            run_id=run_a1,
            conversation_id=CONVERSATION_A,
            change_id="31111111-1111-4111-8111-111111111102",
            sequence=2,
            ingest_state="complete",
            status="accepted",
        ),
        file_change_record(
            run_id=run_a1,
            conversation_id=CONVERSATION_A,
            change_id="31111111-1111-4111-8111-111111111103",
            sequence=3,
            ingest_state="recovery_required",
            status=None,
        ),
        file_change_record(
            run_id=run_a2,
            conversation_id=CONVERSATION_B,
            change_id="31111111-1111-4111-8111-111111111104",
            sequence=1,
            ingest_state="complete",
            status="pending",
        ),
        file_change_record(
            run_id=run_a3,
            conversation_id=CONVERSATION_A,
            change_id="31111111-1111-4111-8111-111111111105",
            sequence=1,
            ingest_state="complete",
            status="rejected",
        ),
        file_change_record(
            run_id=run_a3,
            conversation_id=CONVERSATION_A,
            change_id="31111111-1111-4111-8111-111111111106",
            sequence=2,
            ingest_state="complete",
            status="reverted",
        ),
        file_change_record(
            run_id=run_b1,
            conversation_id=CONVERSATION_B,
            change_id="32222222-2222-4222-8222-222222222201",
            sequence=1,
            ingest_state="complete",
            status="pending",
        ),
    ]
    await save_runs_and_changes(local_store, runs, changes)

    async with api_client as client:
        all_response = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs"
        )
        with_changes = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"hasFileChanges": "true"},
        )
        without_changes = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"hasFileChanges": "false"},
        )

    assert all_response.status_code == 200
    payload = all_response.json()
    assert payload["conversationId"] == CONVERSATION_A
    assert [item["id"] for item in payload["items"]] == [run_a1, run_a2, run_a3]
    assert set(payload["items"][0]) == {
        "loop",
        "id",
        "conversationId",
        "triggerMessageId",
        "status",
        "hasFileChanges",
        "fileChangeSummary",
        "fileChangeRecoveryRequired",
        "createdAt",
        "updatedAt",
        "finishedAt",
    }
    assert payload["items"][0]["fileChangeSummary"] == {
        "pending": 1,
        "accepted": 1,
        "rejected": 0,
        "reverted": 0,
        "total": 2,
    }
    assert payload["items"][0]["fileChangeRecoveryRequired"] is True
    assert payload["items"][0]["hasFileChanges"] is True
    assert payload["items"][1]["fileChangeSummary"]["total"] == 0
    assert payload["items"][1]["hasFileChanges"] is False
    assert payload["items"][2]["fileChangeSummary"] == {
        "pending": 0,
        "accepted": 0,
        "rejected": 1,
        "reverted": 1,
        "total": 2,
    }
    assert [item["id"] for item in with_changes.json()["items"]] == [run_a1, run_a3]
    assert [item["id"] for item in without_changes.json()["items"]] == [run_a2]
    serialized = all_response.text
    for forbidden in (
        "workspacePath",
        "workspaceId",
        "workspacePlatform",
        "toolApprovalMode",
        "model",
        "runtimeInstanceId",
        "runtimeEpoch",
        "failureReason",
        "interruptedReason",
        "command",
        "snapshotHandle",
        "snapshotPath",
        "beforeContent",
        "afterContent",
        "/private/不得返回/workspace",
    ):
        assert forbidden not in serialized


async def test_discovery_stable_cursor_binding_and_validation_errors(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_conversations(local_store)
    run_ids = [
        "41111111-1111-4111-8111-111111111105",
        "41111111-1111-4111-8111-111111111104",
        "41111111-1111-4111-8111-111111111103",
        "41111111-1111-4111-8111-111111111102",
        "41111111-1111-4111-8111-111111111101",
    ]
    created_at = [300, 300, 200, 100, 100]
    await save_runs_and_changes(
        local_store,
        [
            run_record(run_id, CONVERSATION_A, created_at=created)
            for run_id, created in zip(run_ids, created_at, strict=True)
        ],
        [],
    )

    collected: list[str] = []
    cursor: str | None = None
    first_cursor: str | None = None
    inserted_new_run = False
    new_run_id = "41111111-1111-4111-8111-111111111106"
    async with api_client as client:
        while True:
            params: dict[str, str | int] = {"limit": 2, "hasFileChanges": "false"}
            if cursor is not None:
                params["cursor"] = cursor
            response = await client.get(
                f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
                params=params,
            )
            assert response.status_code == 200
            body = response.json()
            collected.extend(item["id"] for item in body["items"])
            cursor = body["nextCursor"]
            first_cursor = first_cursor or cursor
            if not inserted_new_run:
                async with local_store.transaction():
                    stored_runs = local_store.read_items("agent/runs/index.json")
                    stored_runs.append(
                        run_record(new_run_id, CONVERSATION_A, created_at=400)
                    )
                    local_store.write_items("agent/runs/index.json", stored_runs)
                inserted_new_run = True
            if cursor is None:
                break

        assert collected == run_ids
        assert len(collected) == len(set(collected))
        assert first_cursor is not None
        refreshed_first_page = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"limit": 2, "hasFileChanges": "false"},
        )
        assert refreshed_first_page.json()["items"][0]["id"] == new_run_id
        wrong_filter = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"hasFileChanges": "true", "cursor": first_cursor},
        )
        wrong_conversation = await client.get(
            f"/api/v1/conversations/{CONVERSATION_B}/agent-runs",
            params={"hasFileChanges": "false", "cursor": first_cursor},
        )
        invalid_cursor = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"hasFileChanges": "false", "cursor": "not-base64url!"},
        )
        missing = await client.get("/api/v1/conversations/missing/agent-runs")
        invalid_low = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"limit": 0},
        )
        invalid_high = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"limit": 101},
        )
        invalid_bool = await client.get(
            f"/api/v1/conversations/{CONVERSATION_A}/agent-runs",
            params={"hasFileChanges": "not-bool"},
        )

    assert wrong_filter.status_code == 400
    assert wrong_filter.json()["code"] == "invalid_agent_run_cursor"
    assert wrong_conversation.status_code == 400
    assert wrong_conversation.json()["code"] == "invalid_agent_run_cursor"
    assert invalid_cursor.status_code == 400
    assert invalid_cursor.json()["code"] == "invalid_agent_run_cursor"
    assert missing.status_code == 404
    assert missing.json()["code"] == "conversation_not_found"
    assert invalid_low.status_code == 422
    assert invalid_high.status_code == 422
    assert invalid_bool.status_code == 422


async def test_discovery_openapi_aliases_extra_forbid_and_restart(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_conversations(local_store)
    run_id = "51111111-1111-4111-8111-111111111101"
    await save_runs_and_changes(
        local_store,
        [run_record(run_id, CONVERSATION_A, created_at=100)],
        [],
    )
    before = await AgentRuntimeService(local_store).list_conversation_agent_runs(
        CONVERSATION_A,
        has_file_changes=None,
        limit=50,
        cursor=None,
    )

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    after = await AgentRuntimeService(restarted).list_conversation_agent_runs(
        CONVERSATION_A,
        has_file_changes=None,
        limit=50,
        cursor=None,
    )

    assert before.model_dump(mode="json", by_alias=True) == after.model_dump(
        mode="json", by_alias=True
    )
    with pytest.raises(ValidationError):
        ConversationAgentRunOut.model_validate(
            before.items[0].model_dump(mode="python") | {"model": "forbidden"}
        )

    async with api_client as client:
        openapi = await client.get("/openapi.json")
    assert openapi.status_code == 200
    document = openapi.json()
    path = document["paths"]["/api/v1/conversations/{conversation_id}/agent-runs"][
        "get"
    ]
    assert {item["name"] for item in path["parameters"]} == {
        "conversation_id",
        "hasFileChanges",
        "limit",
        "cursor",
    }
    schemas = document["components"]["schemas"]
    assert set(schemas["ConversationAgentRunOut"]["properties"]) == {
        "turnEnd",
        "turnStartMessageId",
        "subtaskProfile",
        "subtaskWritable",
        "parentRunId",
        "teamSessionId",
        "teamProjectId",
        "teamProjectTitle",
        "inputEnabled",
        "loop",
        "id",
        "conversationId",
        "triggerMessageId",
        "status",
        "hasFileChanges",
        "fileChangeSummary",
        "fileChangeRecoveryRequired",
        "createdAt",
        "updatedAt",
        "finishedAt",
    }
    assert {
        "turnEnd",
        "parentRunId",
        "teamSessionId",
        "teamProjectId",
        "teamProjectTitle",
        "inputEnabled",
    }.isdisjoint(schemas["ConversationAgentRunOut"]["required"])
    assert schemas["ConversationAgentRunOut"]["additionalProperties"] is False
    assert set(schemas["ConversationAgentRunsOut"]["properties"]) == {
        "conversationId",
        "items",
        "nextCursor",
    }
    assert schemas["ConversationAgentRunsOut"]["additionalProperties"] is False
