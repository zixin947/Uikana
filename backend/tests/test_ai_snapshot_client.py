import hashlib
from typing import Any

import httpx
import pytest

from app.schemas.file_changes import (
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotInternalOut,
)
from app.services.ai_client import AiServiceClient, AiServiceError

pytestmark = pytest.mark.anyio


class FakeAsyncClient:
    responses: list[httpx.Response] = []
    requests: list[tuple[str, str, dict[str, Any] | None]] = []

    def __init__(self, **_kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None

    async def get(self, url: str) -> httpx.Response:
        self.requests.append(("GET", url, None))
        return self.responses.pop(0)

    async def post(self, url: str, *, json: dict[str, Any]) -> httpx.Response:
        self.requests.append(("POST", url, json))
        return self.responses.pop(0)


async def test_snapshot_get_and_ack_use_exact_internal_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    content = "自造快照正文"
    encoded = content.encode("utf-8")
    sha256 = hashlib.sha256(encoded).hexdigest()
    FakeAsyncClient.responses = [
        httpx.Response(
            200,
            json={
                "runId": "11111111-1111-4111-8111-111111111111",
                "changeId": "22222222-2222-4222-8222-222222222222",
                "phase": "before",
                "sha256": sha256,
                "size": len(encoded),
                "encoding": "utf-8",
                "binary": False,
                "truncated": False,
                "content": content,
            },
        ),
        httpx.Response(200, json={"ok": True, "status": "acknowledged"}),
    ]
    FakeAsyncClient.requests = []
    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = AiServiceClient("http://ai.test")

    snapshot = await client.get_file_change_snapshot("a" * 43)
    await client.acknowledge_file_change_snapshot(
        "a" * 43,
        request=snapshot_ack(snapshot),
    )

    assert snapshot.content == content
    assert FakeAsyncClient.requests == [
        (
            "GET",
            f"http://ai.test/internal/v1/file-change-snapshots/{'a' * 43}",
            None,
        ),
        (
            "POST",
            f"http://ai.test/internal/v1/file-change-snapshots/{'a' * 43}/ack",
            {
                "runId": "11111111-1111-4111-8111-111111111111",
                "changeId": "22222222-2222-4222-8222-222222222222",
                "phase": "before",
                "persistedSha256": sha256,
            },
        ),
    ]


async def test_snapshot_client_accepts_missing_before_and_rejects_bad_hash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = {
        "runId": "11111111-1111-4111-8111-111111111111",
        "changeId": "22222222-2222-4222-8222-222222222222",
        "phase": "before",
        "sha256": None,
        "size": 0,
        "encoding": None,
        "binary": False,
        "truncated": False,
        "content": None,
    }
    FakeAsyncClient.responses = [
        httpx.Response(200, json=missing),
        httpx.Response(200, json=missing | {"content": "tampered"}),
    ]
    FakeAsyncClient.requests = []
    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = AiServiceClient("http://ai.test")

    snapshot = await client.get_file_change_snapshot("b" * 43)
    assert snapshot.content is None
    assert snapshot.sha256 is None
    with pytest.raises(AiServiceError) as error:
        await client.get_file_change_snapshot("c" * 43)
    assert error.value.code == "ai_service_invalid_response"


async def test_command_job_rerun_client_uses_frozen_wrapper_and_error_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_id = "11111111-1111-4111-8111-111111111111"
    source_job_id = "source-job"
    FakeAsyncClient.responses = [
        httpx.Response(
            200,
            json={
                "ok": True,
                "status": "running",
                "detail": {
                    "jobId": "new-job",
                    "status": "running",
                    "background": True,
                    "requestId": request_id,
                    "rerunFromJobId": source_job_id,
                },
            },
        ),
        httpx.Response(
            409,
            json={
                "detail": {
                    "code": "command_job_confirmation_required",
                    "message": "需要确认。",
                }
            },
        ),
    ]
    FakeAsyncClient.requests = []
    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = AiServiceClient("http://ai.test")
    arguments: Any = {
        "request_id": request_id,
        "source_job_id": source_job_id,
        "run_id": "22222222-2222-4222-8222-222222222222",
        "conversation_id": "conversation-1",
        "workspace_path": "/private/workspace",
        "cwd": "/private/workspace/subdir",
        "command": "npm test",
        "tool_approval_mode": "ask",
        "permission_rules": [],
        "confirmed": True,
    }

    result = await client.rerun_command_job(**arguments)
    with pytest.raises(AiServiceError) as error:
        await client.rerun_command_job(**arguments)

    assert result == {
        "jobId": "new-job",
        "status": "running",
        "requestId": request_id,
        "rerunFromJobId": source_job_id,
    }
    assert error.value.code == "command_job_confirmation_required"
    assert error.value.status_code == 409
    assert FakeAsyncClient.requests[0] == (
        "POST",
        "http://ai.test/internal/v1/command-jobs/rerun",
        {
            "requestId": request_id,
            "sourceJobId": source_job_id,
            "runId": "22222222-2222-4222-8222-222222222222",
            "conversationId": "conversation-1",
            "workspacePath": "/private/workspace",
            "cwd": "/private/workspace/subdir",
            "command": "npm test",
            "toolApprovalMode": "ask",
            "permissionRules": [],
            "confirmed": True,
        },
    )


async def test_command_job_rerun_client_classifies_connect_failure_as_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ConnectFailingAsyncClient(FakeAsyncClient):
        async def post(self, url: str, *, json: dict[str, Any]) -> httpx.Response:
            del json
            raise httpx.ConnectError(
                "connection refused",
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", ConnectFailingAsyncClient)
    client = AiServiceClient("http://ai.test")

    with pytest.raises(AiServiceError) as captured:
        await client.rerun_command_job(
            request_id="11111111-1111-4111-8111-111111111111",
            source_job_id="source-job",
            run_id="22222222-2222-4222-8222-222222222222",
            conversation_id="conversation-1",
            workspace_path="/private/workspace",
            cwd="/private/workspace",
            command="npm test",
            tool_approval_mode="ask",
            permission_rules=[],
            confirmed=True,
        )

    assert captured.value.code == "ai_service_unavailable"
    assert captured.value.status_code == 503
    assert captured.value.request_not_sent is True


def snapshot_ack(
    snapshot: FileChangeSnapshotInternalOut,
) -> FileChangeSnapshotAckInternalIn:
    return FileChangeSnapshotAckInternalIn(
        runId=snapshot.run_id,
        changeId=snapshot.change_id,
        phase=snapshot.phase,
        persistedSha256=snapshot.sha256,
    )
