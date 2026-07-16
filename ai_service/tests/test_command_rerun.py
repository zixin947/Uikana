import asyncio
from collections.abc import Iterator
from typing import Any, cast
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from commands import (
    CommandJobLimitReachedError,
    CommandJobWorkspaceChangedError,
    CommandManager,
    SandboxUnavailableError,
    WorkspaceSubprocessPermissionMismatchError,
)
from dependencies import get_agent_runtime
from llm.openai_compatible import OpenAICompatibleGateway
from main import app
from runtime import AgentRuntime, RuntimeStateError
from schemas import CommandJobRerunInternalIn


class FakeRerunCommandManager:
    def __init__(self, error: Exception | None = None) -> None:
        self.active_job_ids: list[str] = []
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.block = False

    async def rerun_background(self, **parameters: Any) -> dict[str, Any]:
        self.calls.append(parameters)
        self.started.set()
        if self.block:
            await self.release.wait()
        if self.error is not None:
            raise self.error
        return {
            "jobId": f"job-{len(self.calls)}",
            "status": "running",
            "background": True,
            "requestId": parameters["request_id"],
            "rerunFromJobId": parameters["source_job_id"],
        }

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


def rerun_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "requestId": "11111111-1111-4111-8111-111111111111",
        "sourceJobId": "job-source",
        "runId": "22222222-2222-4222-8222-222222222222",
        "conversationId": "conversation-1",
        "workspacePath": "/tmp/workspace",
        "cwd": ".",
        "command": "printf ok",
        "toolApprovalMode": "yolo",
        "permissionRules": [],
        "confirmed": False,
    }
    payload.update(overrides)
    return payload


def runtime_with(manager: FakeRerunCommandManager) -> AgentRuntime:
    return AgentRuntime(
        cast(OpenAICompatibleGateway, object()),
        command_manager=cast(CommandManager, manager),
    )


def request(**overrides: Any) -> CommandJobRerunInternalIn:
    return CommandJobRerunInternalIn.model_validate(rerun_payload(**overrides))


@pytest.mark.anyio
async def test_rerun_api_shape_aliases_and_success_idempotency() -> None:
    manager = FakeRerunCommandManager()
    runtime = runtime_with(manager)
    app.dependency_overrides[get_agent_runtime] = lambda: runtime

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        first = await client.post(
            "/internal/v1/command-jobs/rerun",
            json=rerun_payload(),
        )
        repeated = await client.post(
            "/internal/v1/command-jobs/rerun",
            json=rerun_payload(),
        )
        invalid = await client.post(
            "/internal/v1/command-jobs/rerun",
            json=rerun_payload(unexpected=True),
        )

    expected = {
        "ok": True,
        "status": "running",
        "detail": {
            "jobId": "job-1",
            "status": "running",
            "background": True,
            "requestId": "11111111-1111-4111-8111-111111111111",
            "rerunFromJobId": "job-source",
        },
    }
    assert first.status_code == 200
    assert first.json() == expected
    assert repeated.json() == expected
    assert invalid.status_code == 422
    assert len(manager.calls) == 1
    assert manager.calls[0]["command"] == "printf ok"
    assert manager.calls[0]["workspace_path"] == "/tmp/workspace"

    schema = app.openapi()
    path = schema["paths"]["/internal/v1/command-jobs/rerun"]["post"]
    body_ref = path["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    body_schema = schema["components"]["schemas"][body_ref.rsplit("/", 1)[-1]]
    assert body_schema["additionalProperties"] is False
    assert set(body_schema["required"]) == {
        "requestId",
        "sourceJobId",
        "runId",
        "conversationId",
        "workspacePath",
        "cwd",
        "command",
        "toolApprovalMode",
        "permissionRules",
        "confirmed",
    }


@pytest.mark.anyio
async def test_rerun_rechecks_deny_and_confirmation_with_same_request_id() -> None:
    manager = FakeRerunCommandManager()
    runtime = runtime_with(manager)

    with pytest.raises(RuntimeStateError) as denied:
        await runtime.rerun_job(
            request(command="sudo true", toolApprovalMode="yolo", confirmed=True)
        )
    assert denied.value.code == "command_job_rerun_denied"
    assert denied.value.status_code == 403

    request_id = str(uuid4())
    with pytest.raises(RuntimeStateError) as confirmation:
        await runtime.rerun_job(
            request(
                requestId=request_id,
                command="rm local.txt",
                toolApprovalMode="yolo",
                confirmed=False,
            )
        )
    assert confirmation.value.code == "command_job_confirmation_required"

    approved = await runtime.rerun_job(
        request(
            requestId=request_id,
            command="rm local.txt",
            toolApprovalMode="yolo",
            confirmed=True,
        )
    )
    assert approved["status"] == "running"
    assert len(manager.calls) == 1


@pytest.mark.anyio
async def test_rerun_applies_current_user_rules_and_auto_mode() -> None:
    manager = FakeRerunCommandManager()
    runtime = runtime_with(manager)
    deny_rule = {
        "scope": "conversation",
        "conversationId": "conversation-1",
        "toolName": "bash",
        "subject": "printf denied",
        "matchType": "literal",
        "decision": "deny",
    }
    allow_rule = {
        **deny_rule,
        "subject": "printf allowed",
        "decision": "allow",
    }

    with pytest.raises(RuntimeStateError) as denied:
        await runtime.rerun_job(
            request(
                requestId=str(uuid4()),
                command="printf denied",
                permissionRules=[deny_rule],
                toolApprovalMode="yolo",
                confirmed=True,
            )
        )
    assert denied.value.code == "command_job_rerun_denied"

    with pytest.raises(RuntimeStateError) as auto_confirmation:
        await runtime.rerun_job(
            request(
                requestId=str(uuid4()),
                command="printf ordinary",
                toolApprovalMode="auto",
                confirmed=False,
            )
        )
    assert auto_confirmation.value.code == "command_job_confirmation_required"

    allowed = await runtime.rerun_job(
        request(
            requestId=str(uuid4()),
            command="printf allowed",
            permissionRules=[allow_rule],
            toolApprovalMode="ask",
            confirmed=False,
        )
    )
    assert allowed["status"] == "running"
    assert len(manager.calls) == 1


@pytest.mark.anyio
async def test_rerun_same_request_is_single_flight_and_payload_bound() -> None:
    manager = FakeRerunCommandManager()
    manager.block = True
    runtime = runtime_with(manager)
    frozen_request = request()

    first = asyncio.create_task(runtime.rerun_job(frozen_request))
    await manager.started.wait()
    second = asyncio.create_task(runtime.rerun_job(frozen_request))
    manager.release.set()
    first_result, second_result = await asyncio.gather(first, second)

    assert first_result == second_result
    assert len(manager.calls) == 1
    with pytest.raises(RuntimeStateError) as mismatch:
        await runtime.rerun_job(request(command="printf changed"))
    assert mismatch.value.code == "invalid_command_job_rerun_request"
    assert mismatch.value.status_code == 400


@pytest.mark.anyio
async def test_rerun_survives_caller_cancellation_without_duplicate_job() -> None:
    manager = FakeRerunCommandManager()
    manager.block = True
    runtime = runtime_with(manager)
    frozen_request = request(requestId=str(uuid4()))

    caller = asyncio.create_task(runtime.rerun_job(frozen_request))
    await manager.started.wait()
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller

    manager.release.set()
    repeated = await runtime.rerun_job(frozen_request)

    assert repeated["jobId"] == "job-1"
    assert len(manager.calls) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "expected_code", "expected_status"),
    [
        (
            SandboxUnavailableError("沙箱不可用。"),
            "sandbox_unavailable",
            503,
        ),
        (
            WorkspaceSubprocessPermissionMismatchError("权限拒绝。"),
            "workspace_tcc_permission_denied",
            403,
        ),
        (
            CommandJobWorkspaceChangedError("工作区已变化。"),
            "command_job_workspace_changed",
            409,
        ),
        (
            CommandJobLimitReachedError("任务已达上限。"),
            "command_job_limit_reached",
            409,
        ),
    ],
)
async def test_rerun_maps_hard_boundary_errors_without_sensitive_payload(
    error: Exception,
    expected_code: str,
    expected_status: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = FakeRerunCommandManager(error)
    runtime = runtime_with(manager)
    sensitive_command = "printf secret-api-key"
    sensitive_workspace = "/Users/private/workspace"

    with pytest.raises(RuntimeStateError) as captured:
        await runtime.rerun_job(
            request(
                command=sensitive_command,
                workspacePath=sensitive_workspace,
                confirmed=True,
            )
        )

    assert captured.value.code == expected_code
    assert captured.value.status_code == expected_status
    visible = f"{captured.value}\n{caplog.text}"
    assert sensitive_command not in visible
    assert sensitive_workspace not in visible
    assert "secret-api-key" not in visible
