import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.file_changes import (
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotInternalOut,
)
from app.services.agent_runtime import AgentRuntimeService
from app.services.chat_history import ChatHistoryService
from app.services.keychain import ApiKeyStore
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse
from app.store import LocalStore
from tests.chat_budget_fake import BudgetPassingAiClient

pytestmark = pytest.mark.anyio

CONVERSATION_ID = "93333333-3333-4333-8333-333333333333"
CONTENT = "自造 stream fixture"
CONTENT_SHA = hashlib.sha256(CONTENT.encode("utf-8")).hexdigest()


class FixedKeychain(ApiKeyStore):
    async def get(self) -> str | None:
        return "test-api-key"

    async def set(self, api_key: str) -> None:
        _ = api_key

    async def delete(self) -> None:
        return None


class StreamingSnapshotClient(BudgetPassingAiClient):
    def __init__(self, target: Path, *, mismatched: bool = False) -> None:
        self.target = target
        self.mismatched = mismatched
        self.run_id: UUID | None = None
        self.change_id = UUID("42222222-2222-4222-8222-222222222224")
        self.acks: list[str] = []

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        self.run_id = UUID(str(payload["runId"]))
        common = {
            "schemaVersion": 1,
            "runId": str(self.run_id),
            "conversationId": CONVERSATION_ID,
            "changeId": str(self.change_id),
            "toolCallId": "tool-stream",
            "toolName": "write_file",
            "relativePath": "stream.txt",
            "sequence": 1,
        }
        yield encode_sse(
            "message",
            {
                "kind": "tool_call_started",
                "runId": str(self.run_id),
                "conversationId": CONVERSATION_ID,
                "toolCallId": "tool-stream",
                "toolName": "write_file",
                "workspacePath": str(self.target.parent),
                "args": {
                    "path": "stream.txt",
                    "content": CONTENT,
                },
            },
        )
        yield encode_sse(
            "message",
            {
                "kind": "tool_step_started",
                "eventId": "tool-step-stream-started",
                "runId": str(self.run_id),
                "conversationId": CONVERSATION_ID,
                "toolCallId": "tool-stream",
                "toolName": "write_file",
                "relativePath": "stream.txt",
                "errorCode": None,
                "createdAt": 50,
            },
        )
        yield encode_sse(
            "message",
            {
                "kind": "_file_change_prepare",
                "eventId": f"{self.run_id}:{self.change_id}:prepare",
                "capturedAt": 100,
                **common,
                "before": {
                    "exists": False,
                    "sha256": None,
                    "size": 0,
                    "encoding": None,
                    "binary": False,
                    "truncated": False,
                    "snapshotHandle": "p" * 43,
                },
                "plannedAfterSha256": CONTENT_SHA,
                "plannedAfterSize": len(CONTENT.encode("utf-8")),
            },
        )
        assert self.target.read_text(encoding="utf-8") == CONTENT
        yield encode_sse(
            "message",
            {
                "kind": "_file_change_commit",
                "eventId": f"{self.run_id}:{self.change_id}:commit",
                "capturedAt": 200,
                **common,
                "after": {
                    "exists": True,
                    "sha256": CONTENT_SHA,
                    "size": len(CONTENT.encode("utf-8")),
                    "encoding": "utf-8",
                    "binary": False,
                    "truncated": False,
                    "snapshotHandle": "q" * 43,
                },
            },
        )
        yield encode_sse(
            "message",
            {
                "kind": "tool_step_succeeded",
                "eventId": "tool-step-stream-succeeded",
                "runId": str(self.run_id),
                "conversationId": CONVERSATION_ID,
                "toolCallId": "tool-stream",
                "toolName": "write_file",
                "relativePath": "stream.txt",
                "errorCode": None,
                "createdAt": 250,
            },
        )
        yield encode_sse(
            "message",
            {
                "kind": "tool_call_done",
                "runId": str(self.run_id),
                "conversationId": CONVERSATION_ID,
                "toolCallId": "tool-stream",
                "toolName": "write_file",
                "args": {"relativePath": "stream.txt", "content": CONTENT},
                "result": {
                    "ok": True,
                    "size": len(CONTENT.encode("utf-8")),
                    "sha256": CONTENT_SHA,
                    "content": CONTENT,
                },
            },
        )
        yield encode_sse("done", {"status": "completed", "runId": str(self.run_id)})

    async def get_file_change_snapshot(
        self,
        handle: str,
    ) -> FileChangeSnapshotInternalOut:
        assert self.run_id is not None
        if handle == "p" * 43:
            run_id = (
                UUID("52222222-2222-4222-8222-222222222224")
                if self.mismatched
                else self.run_id
            )
            return FileChangeSnapshotInternalOut(
                runId=run_id,
                changeId=self.change_id,
                phase="before",
                sha256=None,
                size=0,
                encoding=None,
                binary=False,
                truncated=False,
                content=None,
            )
        return FileChangeSnapshotInternalOut(
            runId=self.run_id,
            changeId=self.change_id,
            phase="after",
            sha256=CONTENT_SHA,
            size=len(CONTENT.encode("utf-8")),
            encoding="utf-8",
            binary=False,
            truncated=False,
            content=CONTENT,
        )

    async def acknowledge_file_change_snapshot(
        self,
        handle: str,
        request: FileChangeSnapshotAckInternalIn,
    ) -> None:
        assert self.run_id is not None
        if request.phase == "before":
            assert not self.target.exists()
            self.target.write_text(CONTENT, encoding="utf-8")
        self.acks.append(handle)


async def seed_workspace(store: LocalStore, workspace: Path) -> None:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id=CONVERSATION_ID, title="4B stream")
    )
    await AgentRuntimeService(store).save_workspace(
        CONVERSATION_ID,
        WorkspaceIn(workspacePath=str(workspace)),
    )


async def test_chat_stream_consumes_private_events_and_emits_public_metadata(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-stream"
    workspace.mkdir()
    target = workspace / "stream.txt"
    await seed_workspace(local_store, workspace)
    ai_client = StreamingSnapshotClient(target)
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai_client
    app.dependency_overrides[get_settings_service] = lambda: settings

    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": CONVERSATION_ID,
                    "messages": [
                        {"id": "message-1", "role": "user", "content": "写文件"}
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert ai_client.acks == ["p" * 43, "q" * 43]
    assert "_file_change_prepare" not in response.text
    assert "_file_change_commit" not in response.text
    assert "file_change_detected" in response.text
    assert "file_change_snapshot" in response.text
    assert "file_change_decision_required" in response.text
    assert response.text.index("file_change_decision_required") < response.text.index(
        "tool_step_succeeded"
    )
    assert CONTENT not in response.text
    assert "snapshotHandle" not in response.text
    assert str(workspace.resolve()) not in response.text
    audit = json.dumps(
        local_store.read_jsonl("agent/tool-audit.jsonl"),
        ensure_ascii=False,
    )
    assert CONTENT not in audit
    assert "snapshotHandle" not in audit
    assert str(workspace.resolve()) not in audit


async def test_chat_stream_snapshot_failure_emits_only_recovery_metadata(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-stream-failure"
    workspace.mkdir()
    target = workspace / "stream.txt"
    await seed_workspace(local_store, workspace)
    ai_client = StreamingSnapshotClient(target, mismatched=True)
    settings = SettingsService(
        tmp_path / "settings-failure.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai_client
    app.dependency_overrides[get_settings_service] = lambda: settings

    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": CONVERSATION_ID,
                    "messages": [
                        {"id": "message-1", "role": "user", "content": "写文件"}
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert "service_recovery_required" in response.text
    assert "file_change_persistence_failed" in response.text
    assert "_file_change_prepare" not in response.text
    assert "snapshotHandle" not in response.text
    assert CONTENT not in response.text
    assert ai_client.acks == []
    runs = local_store.read_items("agent/runs/index.json")
    assert runs[-1]["status"] == "failed"
