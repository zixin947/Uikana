import hashlib
import io
import json
import logging
from collections.abc import AsyncIterator, Iterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import BaseMessage

from commands import CommandManager, CommandRuntimeError, SandboxUnavailableError
from dependencies import get_agent_runtime
from llm.openai_compatible import (
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from main import app, disable_uvicorn_access_logging
from runtime import AgentRuntime


class ApiGateway:
    def __init__(self, rounds: list[list[AgentModelChunk]]) -> None:
        self.rounds = rounds

    async def stream_agent(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
        tools: Sequence[dict[str, Any]],
    ) -> AsyncIterator[AgentModelChunk]:
        del api_key, base_url, model, temperature, messages, tools
        for chunk in self.rounds.pop(0):
            yield chunk


class ApiCommandManager:
    def __init__(self, preflight_error: CommandRuntimeError | None = None) -> None:
        self.active_job_ids = ["job-active"]
        self.preflight_error = preflight_error

    async def preflight_workspace(self, workspace_path: str) -> None:
        del workspace_path
        if self.preflight_error is not None:
            raise self.preflight_error

    async def kill(self, job_id: str) -> dict[str, Any]:
        self.active_job_ids = []
        return {"jobId": job_id, "status": "killed"}

    async def close(self) -> None:
        return None


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def clear_overrides() -> Iterator[None]:
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def agent_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "apiKey": "secret-api-key",
        "baseUrl": "https://provider.test/v1",
        "model": "test-model",
        "temperature": 0,
        "messages": [{"role": "user", "content": "执行"}],
        "conversationId": "conversation-api",
        "runId": "run-api",
        "workspacePath": "/tmp/workspace",
        "workspacePlatform": "macos",
        "toolApprovalMode": "yolo",
        "permissionRules": [],
    }
    payload.update(overrides)
    return payload


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in text.strip().split("\n\n"):
        lines = frame.splitlines()
        event = next(line for line in lines if line.startswith("event: "))[7:]
        data = next(line for line in lines if line.startswith("data: "))[6:]
        payload = json.loads(data)
        assert isinstance(payload, dict)
        events.append((event, payload))
    return events


@pytest.mark.anyio
async def test_snapshot_routes_disable_uvicorn_access_request_logs() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.disabled = False
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    access_logger.addHandler(handler)
    deterministic_handle = "h" * 43
    try:
        disable_uvicorn_access_logging()
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            fetched = await client.get(
                f"/internal/v1/file-change-snapshots/{deterministic_handle}"
            )
            acknowledged = await client.post(
                f"/internal/v1/file-change-snapshots/{deterministic_handle}/ack",
                json={
                    "runId": "11111111-1111-4111-8111-111111111111",
                    "changeId": "22222222-2222-4222-8222-222222222222",
                    "phase": "before",
                    "persistedSha256": None,
                },
            )
        access_logger.info(
            '127.0.0.1 - "GET /internal/v1/file-change-snapshots/%s HTTP/1.1" 200',
            deterministic_handle,
        )
        access_logger.info(
            '127.0.0.1 - "POST /internal/v1/file-change-snapshots/%s/ack HTTP/1.1" 200',
            deterministic_handle,
        )
    finally:
        access_logger.removeHandler(handler)

    assert access_logger.disabled is True
    assert stream.getvalue() == ""
    assert fetched.status_code == 404
    assert acknowledged.status_code == 404
    paths = app.openapi()["paths"]
    assert "/internal/v1/file-change-snapshots/{handle}" in paths
    assert "/internal/v1/file-change-snapshots/{handle}/ack" in paths


def runtime_for(
    rounds: list[list[AgentModelChunk]],
    *,
    command_manager: ApiCommandManager | None = None,
) -> AgentRuntime:
    gateway = ApiGateway(rounds)
    commands = command_manager or ApiCommandManager()
    return AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, commands),
    )


@pytest.mark.anyio
async def test_agent_chat_and_health_internal_api_shapes() -> None:
    runtime = runtime_for([[AgentModelChunk("完成", ())]])
    app.dependency_overrides[get_agent_runtime] = lambda: runtime

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        health = await client.get("/internal/v1/runtime/health")
        chat = await client.post(
            "/internal/v1/chat/stream",
            json=agent_payload(
                messages=[{"role": "user", "content": "解释 pytest 的作用。"}]
            ),
        )

    health_payload = health.json()
    events = parse_sse(chat.text)
    assert health.status_code == 200
    assert set(health_payload) == {
        "runtimeInstanceId",
        "runtimeEpoch",
        "startedAt",
        "activeRunIds",
        "activeJobIds",
    }
    assert health_payload["activeJobIds"] == ["job-active"]
    assert events[0][1]["kind"] == "assistant_start"
    assert events[-1][0] == "done" and events[-1][1]["status"] == "completed"
    assert events[-1][1]["loop"]["outcome"] == "completed"
    assert "secret-api-key" not in chat.text


@pytest.mark.anyio
async def test_approval_api_and_denied_resume_return_structured_error() -> None:
    arguments = json.dumps({"command": "rm local.txt"})
    runtime = runtime_for(
        [
            [
                AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "call-api",
                            "bash",
                            arguments,
                        ),
                    ),
                )
            ],
            [AgentModelChunk("用户拒绝了该操作，本轮没有执行删除命令。", ())],
        ]
    )
    app.dependency_overrides[get_agent_runtime] = lambda: runtime

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        chat = await client.post(
            "/internal/v1/chat/stream",
            json=agent_payload(toolApprovalMode="ask"),
        )
        approval_id = next(
            payload["approvalId"]
            for event, payload in parse_sse(chat.text)
            if event == "message" and payload.get("kind") == "approval_requested"
        )
        decision = await client.post(
            f"/internal/v1/agent-runs/run-api/approvals/{approval_id}",
            json={
                "decision": "denied",
                "decisionScope": "once",
                "reason": "用户拒绝",
            },
        )
        repeated = await client.post(
            f"/internal/v1/agent-runs/run-api/approvals/{approval_id}",
            json={"decision": "denied", "decisionScope": "once"},
        )
        resume = await client.post("/internal/v1/agent-runs/run-api/resume/stream")
        health = await client.get("/internal/v1/runtime/health")

    assert decision.status_code == 200
    assert decision.json()["status"] == "denied"
    assert decision.json()["detail"]["approvalId"] == approval_id
    assert repeated.status_code == 200
    assert repeated.json()["status"] == "denied"
    assert health.json()["activeRunIds"] == []
    assert resume.status_code == 200
    assert "本轮未完成" in resume.text
    assert '"status":"failed"' in resume.text
    assert '"code":"agent_permission_blocked"' in resume.text


@pytest.mark.anyio
async def test_host_operation_resolve_then_http_resume_continues_same_run() -> None:
    arguments = json.dumps({"path": "/tmp/demo/SKILL.md", "enabled": True})
    runtime = runtime_for(
        [
            [
                AgentModelChunk(
                    "正在安装 Skill。",
                    (
                        ToolCallChunk(
                            0,
                            "install-api",
                            "skill_install_local",
                            arguments,
                        ),
                    ),
                )
            ],
            [AgentModelChunk("Skill 已安装并完成原始任务。", ())],
        ]
    )
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    result = {
        "ok": True,
        "status": "succeeded",
        "message": "Skill 已安装到全局扩展库。",
    }
    encoded = json.dumps(
        {
            "status": "succeeded",
            "result": result,
            "errorCode": None,
            "extensions": None,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        initial = await client.post(
            "/internal/v1/chat/stream",
            json=agent_payload(),
        )
        request_event = next(
            payload
            for event, payload in parse_sse(initial.text)
            if event == "message" and payload.get("kind") == "host_operation_requested"
        )
        resolved = await client.post(
            f'/internal/v1/agent-runs/run-api/operations/{request_event["operationId"]}/resolve',
            json={
                "toolCallId": "install-api",
                "status": "succeeded",
                "result": result,
                "resultSha256": hashlib.sha256(encoded).hexdigest(),
                "extensions": None,
            },
        )
        resumed = await client.post("/internal/v1/agent-runs/run-api/resume/stream")

    assert resolved.status_code == 200
    assert resumed.status_code == 200
    assert "Skill 已安装并完成原始任务。" not in resumed.text
    assert '"status":"failed"' in resumed.text
    assert '"code":"agent_loop_integration_not_ready"' in resumed.text


@pytest.mark.anyio
async def test_kill_api_shape_and_internal_routes_are_registered() -> None:
    runtime = runtime_for([])
    app.dependency_overrides[get_agent_runtime] = lambda: runtime

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        killed = await client.post("/internal/v1/command-jobs/job-active/kill")

    assert killed.json() == {
        "ok": True,
        "status": "killed",
        "detail": {"jobId": "job-active", "status": "killed"},
    }
    paths = app.openapi()["paths"]
    assert "/internal/v1/runtime/health" in paths
    assert "/internal/v1/agent-runs/{run_id}/approvals/{approval_id}" in paths
    assert "/internal/v1/agent-runs/{run_id}/resume/stream" in paths
    assert "/internal/v1/command-jobs/events/stream" in paths
    assert "/internal/v1/command-jobs/{job_id}/kill" in paths
    assert "/internal/v1/workspace/preflight" in paths
    assert "/internal/v1/file-change-snapshots/{handle}" in paths
    assert "/internal/v1/file-change-snapshots/{handle}/ack" in paths


@pytest.mark.anyio
async def test_workspace_preflight_api_ok_and_partial_shapes(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    healthy_runtime = runtime_for([])
    app.dependency_overrides[get_agent_runtime] = lambda: healthy_runtime

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        healthy = await client.post(
            "/internal/v1/workspace/preflight",
            json={
                "workspacePath": str(workspace),
                "workspacePlatform": "macos",
                "checks": ["read", "write", "bash"],
            },
        )

    assert healthy.status_code == 200
    assert healthy.json() == {
        "accessStatus": "ok",
        "runtimeOwner": healthy_runtime.file_tools.runtime_owner,
        "readOk": True,
        "writeOk": True,
        "bashOk": True,
        "errorCode": None,
        "message": None,
    }

    partial_runtime = runtime_for(
        [],
        command_manager=ApiCommandManager(
            SandboxUnavailableError("macOS 沙箱不可用，已禁止执行 Bash。")
        ),
    )
    app.dependency_overrides[get_agent_runtime] = lambda: partial_runtime
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        partial = await client.post(
            "/internal/v1/workspace/preflight",
            json={
                "workspacePath": str(workspace),
                "workspacePlatform": "macos",
                "checks": ["read", "write", "bash"],
            },
        )

    assert partial.status_code == 200
    assert partial.json() == {
        "accessStatus": "partial",
        "runtimeOwner": partial_runtime.file_tools.runtime_owner,
        "readOk": True,
        "writeOk": True,
        "bashOk": False,
        "errorCode": "sandbox_unavailable",
        "message": "macOS 沙箱不可用，已禁止执行 Bash。",
    }


@pytest.mark.anyio
async def test_workspace_preflight_rejects_extra_fields(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime = runtime_for([])
    app.dependency_overrides[get_agent_runtime] = lambda: runtime

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/internal/v1/workspace/preflight",
            json={
                "workspacePath": str(workspace),
                "workspacePlatform": "macos",
                "checks": ["read"],
                "dataDir": "/should-not-be-accepted",
            },
        )

    assert response.status_code == 422
