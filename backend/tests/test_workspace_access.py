import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client
from app.main import app
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.agent_runtime import AgentRuntimeService
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class FakeAiClient(AiServiceClient):
    def __init__(self) -> None:
        self.preflight_result: dict[str, Any] = {
            "accessStatus": "ok",
            "runtimeOwner": "python-test",
            "readOk": True,
            "writeOk": True,
            "bashOk": True,
            "errorCode": None,
            "message": None,
        }
        self.preflight_error: AiServiceError | None = None
        self.preflight_calls: list[dict[str, str]] = []

    async def preflight_workspace(
        self,
        *,
        workspace_path: str,
        workspace_platform: str = "macos",
    ) -> dict[str, Any]:
        self.preflight_calls.append(
            {
                "workspacePath": workspace_path,
                "workspacePlatform": workspace_platform,
            }
        )
        if self.preflight_error is not None:
            raise self.preflight_error
        return dict(self.preflight_result)


async def bind_workspace(
    store: LocalStore,
    workspace: Path,
    *,
    fake: FakeAiClient | None = None,
) -> tuple[AgentRuntimeService, FakeAiClient]:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id="conv", title="工作区访问")
    )
    client = fake or FakeAiClient()
    service = AgentRuntimeService(store, client)
    await service.save_workspace("conv", WorkspaceIn(workspacePath=str(workspace)))
    return service, client


@pytest.mark.parametrize(
    ("status", "error_code"),
    [
        ("ok", None),
        ("denied", "workspace_tcc_permission_denied"),
        ("partial", "sandbox_unavailable"),
    ],
)
async def test_workspace_access_statuses_are_persisted(
    local_store: LocalStore,
    tmp_path: Path,
    status: str,
    error_code: str | None,
) -> None:
    workspace = tmp_path / f"workspace-{status}"
    workspace.mkdir()
    fake = FakeAiClient()
    fake.preflight_result.update(
        {
            "accessStatus": status,
            "bashOk": status == "ok",
            "errorCode": error_code,
            "message": "测试状态" if error_code else None,
        }
    )
    service, _ = await bind_workspace(local_store, workspace, fake=fake)

    result = await service.check_workspace_access("conv")

    assert result.access_status == status
    assert result.error_code == error_code
    record = local_store.read_items("workspaces/index.json")[0]
    assert record["access_status"] == status
    assert record["access_error_code"] == error_code
    assert record["access_checked_at"] == result.checked_at
    assert record["runtime_owner"] == "python-test"


async def test_workspace_access_api_exact_shape_and_restart_persistence(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-api"
    workspace.mkdir()
    fake = FakeAiClient()
    fake.preflight_result.update(
        {
            "accessStatus": "partial",
            "bashOk": False,
            "errorCode": "sandbox_unavailable",
            "message": "Bash 沙箱不可用，直接文件工具仍可使用。",
        }
    )
    await bind_workspace(local_store, workspace, fake=fake)
    app.dependency_overrides[get_ai_service_client] = lambda: fake

    async with api_client as client:
        checked = await client.post("/api/v1/conversations/conv/workspace/check-access")
        loaded = await client.get("/api/v1/conversations/conv/workspace")

    assert checked.status_code == 200
    body = checked.json()
    assert set(body) == {
        "conversationId",
        "workspaceId",
        "workspacePath",
        "accessStatus",
        "runtimeOwner",
        "checkedAt",
        "errorCode",
        "message",
    }
    assert body == {
        "conversationId": "conv",
        "workspaceId": body["workspaceId"],
        "workspacePath": str(workspace.resolve()),
        "accessStatus": "partial",
        "runtimeOwner": "python-test",
        "checkedAt": body["checkedAt"],
        "errorCode": "sandbox_unavailable",
        "message": "Bash 沙箱不可用，直接文件工具仍可使用。",
    }
    assert loaded.json()["accessStatus"] == "partial"
    assert loaded.json()["runtimeOwner"] == "python-test"
    assert loaded.json()["accessCheckedAt"] == body["checkedAt"]
    assert loaded.json()["accessErrorCode"] == "sandbox_unavailable"

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    reloaded = await AgentRuntimeService(restarted).get_workspace("conv")
    assert reloaded.access_status == "partial"
    assert reloaded.runtime_owner == "python-test"
    assert reloaded.access_checked_at == body["checkedAt"]
    assert reloaded.access_error_code == "sandbox_unavailable"


async def test_missing_workspace_is_persisted_without_calling_ai(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-missing"
    workspace.mkdir()
    service, fake = await bind_workspace(local_store, workspace)
    workspace.rmdir()

    result = await service.check_workspace_access("conv")

    assert result.access_status == "missing"
    assert result.error_code == "workspace_missing"
    assert result.message == "工作区不存在，请重新选择目录。"
    assert fake.preflight_calls == []
    record = local_store.read_items("workspaces/index.json")[0]
    assert record["missing"] is True
    assert record["access_status"] == "missing"


@pytest.mark.parametrize(
    ("code", "status_code", "message"),
    [
        ("ai_service_unavailable", 503, "AI 编排服务不可用，请确认本地服务已启动。"),
        ("ai_service_timeout", 504, "AI 编排服务工作区预检超时，请稍后重试。"),
        ("ai_service_invalid_response", 502, "AI 编排服务返回了无效的工作区预检结果。"),
    ],
)
async def test_workspace_access_ai_failures_are_structured_and_persisted(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    code: str,
    status_code: int,
    message: str,
) -> None:
    workspace = tmp_path / f"workspace-{code}"
    workspace.mkdir()
    fake = FakeAiClient()
    fake.preflight_error = AiServiceError(
        message,
        code=code,
        status_code=status_code,
    )
    await bind_workspace(local_store, workspace, fake=fake)
    app.dependency_overrides[get_ai_service_client] = lambda: fake

    async with api_client as client:
        response = await client.post(
            "/api/v1/conversations/conv/workspace/check-access"
        )

    assert response.status_code == status_code
    assert response.json() == {"code": code, "message": message, "detail": None}
    record = local_store.read_items("workspaces/index.json")[0]
    assert record["access_status"] == "unknown"
    assert record["access_error_code"] == code
    assert isinstance(record["access_checked_at"], int)


async def test_tool_audit_excludes_content_is_idempotent_and_survives_restart(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-audit"
    workspace.mkdir()
    service, _ = await bind_workspace(local_store, workspace)
    run_id = await service.create_agent_run_record("conv", model="test-model")
    started = {
        "kind": "tool_call_started",
        "runId": str(run_id),
        "conversationId": "conv",
        "toolCallId": "tool-write",
        "toolName": "write_file",
        "args": {"path": "src/demo.txt", "content": "不得写入审计的正文"},
    }
    done = {
        "kind": "tool_call_done",
        "runId": str(run_id),
        "conversationId": "conv",
        "toolCallId": "tool-write",
        "toolName": "write_file",
        "args": {"path": "src/demo.txt", "content": "不得写入审计的正文"},
        "result": {
            "ok": True,
            "size": 24,
            "sha256": "sha-test",
            "content": "也不得写入审计",
        },
    }

    public_started = await service.apply_ai_sse_event("message", started)
    public_done = await service.apply_ai_sse_event("message", done)
    assert public_started["args"] == {"relativePath": "src/demo.txt"}
    assert public_done["args"] == {"relativePath": "src/demo.txt"}
    assert public_done["result"] == {
        "ok": True,
        "size": 24,
        "sha256": "sha-test",
    }
    assert "不得写入审计" not in json.dumps(
        {"started": public_started, "done": public_done},
        ensure_ascii=False,
    )
    await service.apply_ai_sse_event("message", done)

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    audit = restarted.read_jsonl("agent/tool-audit.jsonl")
    serialized = json.dumps(audit, ensure_ascii=False)
    assert len(audit) == 2
    assert [item["event"] for item in audit] == ["started", "done"]
    assert audit[1]["relative_path"] == "src/demo.txt"
    assert audit[1]["tool_name"] == "write_file"
    assert audit[1]["decision"] == "allow"
    assert audit[1]["status"] == "succeeded"
    assert audit[1]["byte_count"] == 24
    assert audit[1]["content_sha256"] == "sha-test"
    assert "不得写入审计" not in serialized


class StubHttpClient:
    def __init__(self, mode: str, *_: Any, **__: Any) -> None:
        self.mode = mode

    async def __aenter__(self) -> "StubHttpClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def post(self, url: str, **_: Any) -> httpx.Response:
        request = httpx.Request("POST", url)
        if self.mode == "unavailable":
            raise httpx.ConnectError("secret-upstream-body", request=request)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("secret-upstream-body", request=request)
        return httpx.Response(
            200,
            json={"accessStatus": "ok", "runtimeOwner": "python"},
            request=request,
        )


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("unavailable", "ai_service_unavailable"),
        ("timeout", "ai_service_timeout"),
        ("malformed", "ai_service_invalid_response"),
    ],
)
async def test_ai_client_preflight_normalizes_transport_and_schema_errors(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    code: str,
) -> None:
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: StubHttpClient(mode, *args, **kwargs),
    )

    with pytest.raises(AiServiceError) as captured:
        await AiServiceClient("http://127.0.0.1:8001").preflight_workspace(
            workspace_path="/tmp/workspace"
        )

    assert captured.value.code == code
    assert "secret-upstream-body" not in str(captured.value)
