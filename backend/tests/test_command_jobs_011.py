import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client
from app.errors import ApiError
from app.main import app
from app.schemas.agent_runtime import (
    CommandJobRerunIn,
    ToolPermissionRuleCreateIn,
    WorkspaceIn,
)
from app.schemas.conversations import ConversationCreateIn
from app.services import agent_runtime as runtime_module
from app.services.agent_runtime import (
    JOB_EVENTS,
    JOBS_INDEX,
    AgentRuntimeService,
    CommandJobEventBroker,
    command_job_event_broker,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.store import JsonObject, LocalStore, now_ms

pytestmark = pytest.mark.anyio


class RerunAiClient(AiServiceClient):
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.jobs_by_request: dict[str, str] = {}
        self.fail_before_start_once = False
        self.fail_after_start_once = False
        self.error: AiServiceError | None = None

    async def rerun_command_job(self, **payload: Any) -> dict[str, Any]:
        self.calls.append(dict(payload))
        request_id = str(payload["request_id"])
        if self.fail_before_start_once:
            self.fail_before_start_once = False
            raise AiServiceError(
                "连接未建立。",
                code="ai_service_unavailable",
                status_code=503,
                request_not_sent=True,
            )
        job_id = self.jobs_by_request.setdefault(request_id, f"rerun-{request_id}")
        if self.fail_after_start_once:
            self.fail_after_start_once = False
            raise AiServiceError(
                "响应丢失。",
                code="ai_service_unavailable",
                status_code=503,
            )
        if self.error is not None:
            raise self.error
        return {
            "jobId": job_id,
            "status": "running",
            "requestId": request_id,
            "rerunFromJobId": payload["source_job_id"],
        }

    async def get_runtime_health(self) -> dict[str, Any]:
        return {"activeRunIds": [], "activeJobIds": []}

    async def stream_command_job_events(
        self, *, since: str | None = None
    ) -> AsyncIterator[bytes]:
        del since
        if False:
            yield b""

    async def kill_command_job(self, job_id: str) -> None:
        del job_id


async def seed_terminal_job(
    store: LocalStore,
    workspace: Path,
    *,
    job_id: str = "source-job",
    command: str = "npm test -- --watch",
) -> tuple[AgentRuntimeService, UUID]:
    history = ChatHistoryService(store)
    await history.create_conversation(ConversationCreateIn(id="conv", title="任务"))
    service = AgentRuntimeService(store, RerunAiClient())
    await service.save_workspace("conv", WorkspaceIn(workspacePath=str(workspace)))
    run_id = await service.create_agent_run_record("conv", model="model")
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_started",
            "runId": str(run_id),
            "conversationId": "conv",
            "jobId": job_id,
            "command": command,
            "cwd": str(workspace),
            "pid": 123,
            "processGroupId": 123,
            "status": "running",
            "runInBackground": True,
            "runtimeInstanceId": "runtime-private",
            "runtimeEpoch": 9,
            "eventCursor": 1,
        },
    )
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_status",
            "runId": str(run_id),
            "conversationId": "conv",
            "jobId": job_id,
            "status": "succeeded",
            "exitCode": 0,
            "runtimeInstanceId": "runtime-private",
            "runtimeEpoch": 9,
            "eventCursor": 2,
        },
    )
    return service, run_id


def assert_safe_job(payload: dict[str, Any]) -> None:
    forbidden = {
        "command",
        "cwd",
        "pid",
        "processGroupId",
        "runtimeInstanceId",
        "runtimeEpoch",
        "aiOutputCursor",
        "workspacePath",
        "apiKey",
    }
    assert forbidden.isdisjoint(payload)
    assert payload["displayCommand"] == "npm test …"
    assert payload["commandPreview"] == "npm test -- --watch"
    assert payload["cwdRelative"] == "."


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "OPENAI_API_KEY=sk-123456789012 npm test",
            "'OPENAI_API_KEY=***' npm test",
        ),
        (
            "curl --api-key sk-123456789012 https://example.com/v1",
            "curl --api-key '***' https://example.com/v1",
        ),
        (
            "curl --user=user:pass https://example.com",
            "curl '--user=***' https://example.com",
        ),
        ("curl -uuser:pass https://example.com", "curl '-u***' https://example.com"),
        (
            "curl -H 'Authorization: Bearer private-token' https://example.com",
            "curl -H 'Authorization: ***' https://example.com",
        ),
        (
            "curl 'https://user:pass@example.com/path?token=private'",
            "curl 'https://***@example.com/path?…'",
        ),
        (
            'curl --data \'{"api_key":"sk-123456789012"}\' https://example.com',
            "curl --data '***' https://example.com",
        ),
        ("cat /Users/alice/secret.txt", "受保护的命令"),
        (r"type C:\Users\alice\secret.txt", "受保护的命令"),
        (r"cat \\\\server\share\secret.txt", "受保护的命令"),
        ("open file:///Users/alice/secret.txt", "受保护的命令"),
        ("curl --url file:///Users/alice/secret.txt", "受保护的命令"),
        ("curl --endpoint /Users/alice/secret.txt", "受保护的命令"),
        ("curl --url http:///Users/alice/secret.txt", "受保护的命令"),
        ("curl --url https:/Users/alice/secret.txt", "受保护的命令"),
        ("curl --url example.com/path?token=private-secret", "受保护的命令"),
        ("curl --endpoint example.com/path?api_key=private-secret", "受保护的命令"),
        ("open git+file:/Users/alice/secret.txt", "受保护的命令"),
        ("curl https:/Users/alice/secret.txt", "受保护的命令"),
        ("python -c 'print(1)'", "python -c 'print(1)'"),
        ("echo $(security find-generic-password -w)", "受保护的命令"),
        ("printf 'unterminated", "受保护的命令"),
    ],
)
def test_safe_command_preview_redacts_secrets_and_fails_closed(
    command: str, expected: str
) -> None:
    assert AgentRuntimeService._safe_command_preview(command) == expected


async def test_public_projection_and_delivery_ledger_never_expose_private_fields(
    local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace-private"
    workspace.mkdir()
    service, run_id = await seed_terminal_job(local_store, workspace)

    jobs = await service.list_command_jobs("conv")
    public = jobs[0].model_dump(by_alias=True, mode="json")
    assert_safe_job(public)
    assert public["canStop"] is False
    assert public["canRerun"] is True
    assert public["rerunBlockReason"] is None
    assert public["runId"] == str(run_id)
    assert service._safe_display_command("secret-api-key") == "命令任务"

    duplicate = await service.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_status",
            "conversationId": "conv",
            "jobId": "source-job",
            "command": "private-command-value",
            "cwd": str(workspace),
            "pid": 999,
            "status": "succeeded",
            "eventCursor": 2,
        },
    )
    duplicate_text = json.dumps(duplicate, ensure_ascii=False)
    assert "private-command-value" not in duplicate_text
    assert str(workspace) not in duplicate_text
    assert "pid" not in duplicate

    async with local_store.transaction():
        private = local_store.read_items(JOBS_INDEX)[0]
        deliveries = local_store.read_jsonl(JOB_EVENTS)
    assert private["command"] == "npm test -- --watch"
    assert private["command_preview"] == "npm test -- --watch"
    assert private["command_preview_version"] == 1
    assert private["cwd"] == str(workspace)
    serialized = json.dumps(deliveries, ensure_ascii=False)
    assert str(workspace) not in serialized
    assert "runtime-private" not in serialized
    for delivery in deliveries:
        if isinstance(delivery.get("job"), dict):
            assert "command" not in delivery["job"]
            assert_safe_job(delivery["job"])


async def test_legacy_command_job_lazily_persists_safe_preview(
    local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace-legacy-preview"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    async with local_store.transaction():
        jobs = local_store.read_items(JOBS_INDEX)
        jobs[0].pop("command_preview", None)
        jobs[0].pop("command_preview_version", None)
        jobs[0]["command"] = "OPENAI_API_KEY=sk-123456789012 npm test"
        local_store.write_items(JOBS_INDEX, jobs)

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    public = (await AgentRuntimeService(restarted).list_command_jobs("conv"))[0]
    assert public.command_preview == "'OPENAI_API_KEY=***' npm test"
    async with restarted.transaction():
        persisted = restarted.read_items(JOBS_INDEX)[0]
    assert persisted["command_preview"] == "'OPENAI_API_KEY=***' npm test"
    assert persisted["command_preview_version"] == 1


async def test_delivery_is_committed_before_broadcast(
    local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace-commit"
    workspace.mkdir()
    history = ChatHistoryService(local_store)
    await history.create_conversation(ConversationCreateIn(id="conv", title="任务"))
    service = AgentRuntimeService(local_store, RerunAiClient())
    await service.save_workspace("conv", WorkspaceIn(workspacePath=str(workspace)))
    run_id = await service.create_agent_run_record("conv", model="model")

    class CommitCheckingBroker(CommandJobEventBroker):
        def __init__(self) -> None:
            self.published: list[JsonObject] = []

        def publish(self, payload: JsonObject) -> None:
            persisted = local_store.read_jsonl(JOB_EVENTS)
            assert persisted[-1] == payload
            assert local_store.read_items(JOBS_INDEX)[0]["id"] == "job-commit"
            self.published.append(payload)

    broker = CommitCheckingBroker()
    service._job_broker = broker
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_started",
            "runId": str(run_id),
            "conversationId": "conv",
            "jobId": "job-commit",
            "command": "printf private-value",
            "cwd": str(workspace),
            "eventCursor": 1,
        },
    )
    assert len(broker.published) == 1


async def test_sse_snapshot_replay_heartbeat_overflow_and_missing_ledger_recovery(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-stream"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_output",
            "conversationId": "conv",
            "jobId": "source-job",
            "output": "chunk",
            "outputStartOffset": 0,
            "outputEndOffset": 5,
            "eventCursor": 3,
        },
    )
    async with local_store.transaction():
        records = local_store.read_jsonl(JOB_EVENTS)
    cursors = [int(item["eventCursor"]) for item in records]

    snapshot_stream = service.stream_command_jobs("conv", 0)
    event, snapshot = await anext(snapshot_stream)
    await snapshot_stream.aclose()
    assert event == "message"
    assert snapshot is not None
    assert snapshot["kind"] == "command_jobs_snapshot"
    assert snapshot["reset"] is True
    assert snapshot["eventCursor"] == max(cursors)
    assert_safe_job(snapshot["jobs"][0])

    replay_stream = service.stream_command_jobs("conv", cursors[-2])
    replay_event, replay = await anext(replay_stream)
    await replay_stream.aclose()
    assert replay_event == "message"
    assert replay is not None
    assert replay["eventCursor"] == cursors[-1]
    assert replay["kind"] == "command_job_output"

    monkeypatch.setattr(runtime_module, "JOB_HEARTBEAT_SECONDS", 0.01)
    heartbeat_stream = service.stream_command_jobs("conv", max(cursors))
    heartbeat_event, heartbeat = await anext(heartbeat_stream)
    await heartbeat_stream.aclose()
    assert (heartbeat_event, heartbeat) == ("heartbeat", None)

    overflow_stream = service.stream_command_jobs("conv", max(cursors))
    waiting = asyncio.ensure_future(anext(overflow_stream))
    await asyncio.sleep(0)
    broker = command_job_event_broker(local_store)
    for index in range(runtime_module.JOB_SUBSCRIBER_QUEUE_SIZE + 1):
        broker.publish(
            {
                "kind": "command_job_output",
                "conversationId": "conv",
                "jobId": "source-job",
                "eventCursor": max(cursors) + index + 1,
            }
        )
    overflow_event, overflow = await waiting
    await overflow_stream.aclose()
    assert overflow_event == "error"
    assert overflow == {
        "code": "command_job_stream_overflow",
        "message": "命令任务事件积压过多，请重新获取任务列表和输出。",
    }

    async with local_store.transaction():
        local_store.delete(JOB_EVENTS)
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    recovery_stream = AgentRuntimeService(restarted).stream_command_jobs(
        "conv", max(cursors)
    )
    recovery_event, recovery = await anext(recovery_stream)
    await recovery_stream.aclose()
    assert recovery_event == "message"
    assert recovery is not None
    assert recovery["kind"] == "command_jobs_snapshot"
    assert recovery["jobs"][0]["status"] == "succeeded"

    async with restarted.transaction():
        restarted.write_bytes(JOB_EVENTS, b'{"kind":"broken"')
    repaired = LocalStore(local_store.data_dir)
    await repaired.initialize()
    repaired_stream = AgentRuntimeService(repaired).stream_command_jobs("conv", 99)
    repaired_event, repaired_snapshot = await anext(repaired_stream)
    await repaired_stream.aclose()
    assert repaired_event == "message"
    assert repaired_snapshot is not None
    assert repaired_snapshot["kind"] == "command_jobs_snapshot"


async def test_bounded_delivery_ledger_forces_old_cursor_reset(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_module, "JOB_EVENT_MAX_COUNT", 2)
    workspace = tmp_path / "workspace-bounded"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_output",
            "conversationId": "conv",
            "jobId": "source-job",
            "output": "bounded",
            "outputStartOffset": 0,
            "outputEndOffset": 7,
            "eventCursor": 3,
        },
    )
    async with local_store.transaction():
        records = local_store.read_jsonl(JOB_EVENTS)
    assert len(records) == 2

    stream = service.stream_command_jobs("conv", 1)
    event, payload = await anext(stream)
    await stream.aclose()
    assert event == "message"
    assert payload is not None
    assert payload["kind"] == "command_jobs_snapshot"
    assert payload["reset"] is True


async def test_rerun_response_loss_restart_idempotency_and_private_source(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-rerun"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    await service.create_tool_permission_rule(
        "conv",
        ToolPermissionRuleCreateIn(
            scope="conversation",
            toolName="bash",
            subject="npm test -- --watch",
            matchType="literal",
            decision="allow",
        ),
    )
    fake = RerunAiClient()
    fake.fail_after_start_once = True
    service._ai_client = fake
    request_id = uuid4()
    request = CommandJobRerunIn(requestId=request_id, confirmed=True)

    with pytest.raises(ApiError) as lost:
        await service.rerun_command_job("source-job", request)
    assert (lost.value.status_code, lost.value.code) == (
        503,
        "ai_service_unavailable",
    )
    async with local_store.transaction():
        source = local_store.read_items(JOBS_INDEX)[0]
    assert source["rerun_pending_request_id"] == str(request_id)

    after_loss_store = LocalStore(local_store.data_dir)
    await after_loss_store.initialize()
    service_after_loss = AgentRuntimeService(after_loss_store, fake)
    rerun = await service_after_loss.rerun_command_job("source-job", request)
    assert rerun.id == f"rerun-{request_id}"
    assert rerun.rerun_from_job_id == "source-job"
    assert rerun.status == "running"
    assert rerun.can_rerun is False
    assert len(fake.calls) == 2
    assert fake.calls[-1]["confirmed"] is True
    assert fake.calls[-1]["command"] == "npm test -- --watch"
    assert fake.calls[-1]["workspace_path"] == str(workspace.resolve())
    assert fake.calls[-1]["tool_approval_mode"] == "ask"
    assert fake.calls[-1]["permission_rules"][0]["decision"] == "allow"

    async with after_loss_store.transaction():
        jobs = after_loss_store.read_items(JOBS_INDEX)
    assert len(jobs) == 2
    source_private = next(item for item in jobs if item["id"] == "source-job")
    assert source_private["status"] == "succeeded"
    new_private = next(item for item in jobs if item["id"] == rerun.id)
    assert new_private["rerun_request_id"] == str(request_id)
    assert new_private["rerun_from_job_id"] == "source-job"

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    restarted_fake = RerunAiClient()
    repeated = await AgentRuntimeService(restarted, restarted_fake).rerun_command_job(
        "source-job", request
    )
    assert repeated.id == rerun.id
    assert restarted_fake.calls == []

    different = await AgentRuntimeService(restarted, restarted_fake).rerun_command_job(
        "source-job",
        CommandJobRerunIn(requestId=uuid4(), confirmed=True),
    )
    assert different.id != rerun.id
    assert len(restarted_fake.calls) == 1


async def test_connect_failure_clears_pending_and_restart_accepts_new_request(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-connect-failure"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    fake = RerunAiClient()
    fake.fail_before_start_once = True
    service._ai_client = fake
    failed_request_id = uuid4()

    with pytest.raises(ApiError) as captured:
        await service.rerun_command_job(
            "source-job",
            CommandJobRerunIn(requestId=failed_request_id, confirmed=True),
        )

    assert (captured.value.status_code, captured.value.code) == (
        503,
        "ai_service_unavailable",
    )
    async with local_store.transaction():
        source = local_store.read_items(JOBS_INDEX)[0]
    assert "rerun_pending_request_id" not in source
    assert "rerun_pending_at" not in source

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    next_request_id = uuid4()
    rerun = await AgentRuntimeService(restarted, fake).rerun_command_job(
        "source-job",
        CommandJobRerunIn(requestId=next_request_id, confirmed=True),
    )

    assert rerun.id == f"rerun-{next_request_id}"
    assert rerun.rerun_from_job_id == "source-job"
    assert [call["request_id"] for call in fake.calls] == [
        str(failed_request_id),
        str(next_request_id),
    ]


async def test_rerun_connect_cleanup_does_not_remove_newer_pending_request(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-connect-race"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    fake = RerunAiClient()
    fake.fail_before_start_once = True
    service._ai_client = fake
    failed_request_id = uuid4()
    newer_request_id = uuid4()
    cleanup_started = asyncio.Event()
    continue_cleanup = asyncio.Event()
    original_clear = service._clear_rerun_pending

    async def delayed_clear(job_id: str, request_id: str) -> None:
        cleanup_started.set()
        await continue_cleanup.wait()
        await original_clear(job_id, request_id)

    monkeypatch.setattr(service, "_clear_rerun_pending", delayed_clear)
    failed = asyncio.create_task(
        service.rerun_command_job(
            "source-job",
            CommandJobRerunIn(requestId=failed_request_id, confirmed=True),
        )
    )
    await cleanup_started.wait()
    async with local_store.transaction():
        jobs = local_store.read_items(JOBS_INDEX)
        source = next(item for item in jobs if item["id"] == "source-job")
        source["rerun_pending_request_id"] = str(newer_request_id)
        source["rerun_pending_at"] = now_ms()
        local_store.write_items(JOBS_INDEX, jobs)
    continue_cleanup.set()

    with pytest.raises(ApiError) as captured:
        await failed

    assert captured.value.code == "ai_service_unavailable"
    async with local_store.transaction():
        source = next(
            item
            for item in local_store.read_items(JOBS_INDEX)
            if item["id"] == "source-job"
        )
    assert source["rerun_pending_request_id"] == str(newer_request_id)
    assert "rerun_pending_at" in source


async def test_rerun_http_201_openapi_and_errors(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-http-rerun"
    workspace.mkdir()
    await seed_terminal_job(local_store, workspace)
    fake = RerunAiClient()
    app.dependency_overrides[get_ai_service_client] = lambda: fake
    request_id = str(uuid4())

    async with api_client as client:
        response = await client.post(
            "/api/v1/command-jobs/source-job/rerun",
            json={"requestId": request_id, "confirmed": False},
        )
        invalid = await client.post(
            "/api/v1/command-jobs/source-job/rerun",
            json={"requestId": str(uuid4()), "confirmed": False, "command": "no"},
        )
        missing = await client.get("/api/v1/conversations/missing/command-jobs/stream")
        invalid_output_cursor = await client.get(
            "/api/v1/command-jobs/source-job/output?cursor=-1"
        )
        openapi = await client.get("/openapi.json")

    assert response.status_code == 201
    body = response.json()
    assert_safe_job(body)
    assert body["rerunFromJobId"] == "source-job"
    assert invalid.status_code == 422
    assert missing.status_code == 404
    assert invalid_output_cursor.status_code == 400
    assert invalid_output_cursor.json()["code"] == "invalid_output_cursor"
    schema = openapi.json()
    assert "/api/v1/conversations/{conversationId}/command-jobs" in schema["paths"]
    assert (
        "/api/v1/conversations/{conversationId}/command-jobs/stream" in schema["paths"]
    )
    assert "/api/v1/command-jobs/{jobId}" in schema["paths"]
    assert "/api/v1/command-jobs/{jobId}/output" in schema["paths"]
    assert "/api/v1/command-jobs/{jobId}/kill" in schema["paths"]
    assert "/api/v1/command-jobs/{jobId}/rerun" in schema["paths"]
    command_schema = schema["components"]["schemas"]["CommandJobOut"]
    assert {
        "command",
        "cwd",
        "pid",
        "processGroupId",
        "runtimeInstanceId",
        "runtimeEpoch",
    }.isdisjoint(command_schema["properties"])
    rerun_schema = schema["components"]["schemas"]["CommandJobRerunIn"]
    assert rerun_schema["additionalProperties"] is False
    assert set(rerun_schema["properties"]) == {"requestId", "confirmed"}


async def test_missing_private_fields_and_running_job_are_not_rerunnable(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-not-rerunnable"
    workspace.mkdir()
    history = ChatHistoryService(local_store)
    await history.create_conversation(ConversationCreateIn(id="conv", title="任务"))
    service = AgentRuntimeService(local_store, RerunAiClient())
    await service.save_workspace("conv", WorkspaceIn(workspacePath=str(workspace)))
    await service.create_command_job_record(
        "conv",
        job_id="legacy",
        command="",
        cwd="",
        run_id=None,
    )
    await service.create_command_job_record(
        "conv",
        job_id="running",
        command="printf ok",
        cwd=str(workspace),
        run_id=None,
    )
    async with local_store.transaction():
        jobs = local_store.read_items(JOBS_INDEX)
        legacy = next(item for item in jobs if item["id"] == "legacy")
        legacy["status"] = "failed"
        local_store.write_items(JOBS_INDEX, jobs)

    with pytest.raises(ApiError) as running_error:
        await service.rerun_command_job("running", CommandJobRerunIn(requestId=uuid4()))
    assert running_error.value.code == "command_job_running"
    legacy_out = await service.get_command_job("legacy")
    assert legacy_out.can_rerun is False
    assert legacy_out.rerun_block_reason == "任务缺少原始命令信息。"
    with pytest.raises(ApiError) as legacy_error:
        await service.rerun_command_job("legacy", CommandJobRerunIn(requestId=uuid4()))
    assert legacy_error.value.code == "command_job_not_rerunnable"


async def test_rerun_revalidates_cwd_and_current_workspace(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-current"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    escape = workspace / "escape"
    escape.symlink_to(outside, target_is_directory=True)
    service, _ = await seed_terminal_job(local_store, workspace)
    async with local_store.transaction():
        jobs = local_store.read_items(JOBS_INDEX)
        jobs[0]["cwd"] = str(escape)
        local_store.write_items(JOBS_INDEX, jobs)

    escaped = await service.get_command_job("source-job")
    assert escaped.can_rerun is False
    assert escaped.rerun_block_reason == "命令工作目录已失效。"
    with pytest.raises(ApiError) as cwd_error:
        await service.rerun_command_job(
            "source-job", CommandJobRerunIn(requestId=uuid4())
        )
    assert cwd_error.value.code == "command_job_workspace_changed"

    async with local_store.transaction():
        jobs = local_store.read_items(JOBS_INDEX)
        jobs[0]["cwd"] = str(workspace)
        local_store.write_items(JOBS_INDEX, jobs)
    rebound = tmp_path / "workspace-rebound"
    rebound.mkdir()
    await service.save_workspace("conv", WorkspaceIn(workspacePath=str(rebound)))
    changed = await service.get_command_job("source-job")
    assert changed.can_rerun is False
    assert changed.rerun_block_reason == "会话工作区已发生变化。"
    with pytest.raises(ApiError) as workspace_error:
        await service.rerun_command_job(
            "source-job", CommandJobRerunIn(requestId=uuid4())
        )
    assert workspace_error.value.code == "command_job_workspace_changed"


@pytest.mark.parametrize(
    ("code", "upstream_status", "expected_status"),
    [
        ("command_job_rerun_denied", 403, 403),
        ("workspace_tcc_permission_denied", 403, 403),
        ("command_job_confirmation_required", 409, 409),
        ("command_job_workspace_changed", 409, 409),
        ("command_job_limit_reached", 409, 409),
        ("sandbox_unavailable", 503, 503),
    ],
)
async def test_rerun_preserves_frozen_structured_error_codes(
    local_store: LocalStore,
    tmp_path: Path,
    code: str,
    upstream_status: int,
    expected_status: int,
) -> None:
    workspace = tmp_path / f"workspace-{code}"
    workspace.mkdir()
    service, _ = await seed_terminal_job(local_store, workspace)
    fake = RerunAiClient()
    fake.error = AiServiceError(
        "上游私有详情不得透传。",
        code=code,
        status_code=upstream_status,
    )
    service._ai_client = fake

    with pytest.raises(ApiError) as captured:
        await service.rerun_command_job(
            "source-job",
            CommandJobRerunIn(requestId=uuid4(), confirmed=False),
        )

    assert captured.value.code == code
    assert captured.value.status_code == expected_status
    assert "上游私有详情" not in captured.value.message
