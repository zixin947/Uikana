from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client
from app.main import app
from app.schemas.agent_runtime import (
    ApprovalDecisionIn,
    ToolPermissionRuleCreateIn,
    WorkspaceIn,
)
from app.schemas.conversations import ConversationCreateIn
from app.services import agent_runtime as agent_runtime_module
from app.services.agent_runtime import AgentRuntimeService, CommandJobEventSyncer
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.sse import encode_sse
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class FakeAiClient(AiServiceClient):
    def __init__(self) -> None:
        self.health: dict[str, Any] = {"activeRunIds": [], "activeJobIds": []}
        self.approvals: list[str] = []
        self.events: list[tuple[str, dict[str, Any]]] = []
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

    async def get_runtime_health(self) -> dict[str, Any]:
        return self.health

    async def resolve_approval(self, **kwargs: str | None) -> None:
        self.approvals.append(str(kwargs["approval_id"]))

    async def stream_command_job_events(
        self, *, since: str | None = None
    ) -> AsyncIterator[bytes]:
        _ = since
        for event, payload in self.events:
            yield encode_sse(event, payload)

    async def kill_command_job(self, job_id: str) -> None:
        _ = job_id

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


async def seed_workspace(store: LocalStore, workspace: Path) -> AgentRuntimeService:
    history = ChatHistoryService(store)
    await history.create_conversation(ConversationCreateIn(id="conv", title="运行时"))
    service = AgentRuntimeService(store, FakeAiClient())
    await service.save_workspace("conv", WorkspaceIn(workspacePath=str(workspace)))
    return service


async def test_workspace_rules_run_approval_and_output(
    local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    fake = FakeAiClient()
    service = await seed_workspace(local_store, workspace)
    service._ai_client = fake
    workspace_out = await service.get_workspace("conv")
    assert workspace_out.workspace_path == str(workspace.resolve())
    rule = await service.create_tool_permission_rule(
        "conv",
        ToolPermissionRuleCreateIn(
            scope="conversation",
            toolName="bash",
            subject="npm test",
            matchType="literal",
            decision="ask",
        ),
    )
    assert rule.tool_name == "bash"

    run_id = await service.create_agent_run_record("conv", model="model")
    approval_id = uuid4()
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "approval_requested",
            "approvalId": str(approval_id),
            "runId": str(run_id),
            "conversationId": "conv",
            "toolName": "bash",
            "subject": "echo ok",
            "args": {},
        },
    )
    resolved = await service.resolve_approval(
        run_id,
        approval_id,
        ApprovalDecisionIn(decision="approved", decisionScope="conversation"),
    )
    assert resolved.status == "approved"
    rules = await service.runtime_permission_rules("conv")
    assert any(item["createdFrom"] == "approval" for item in rules)

    await service.create_command_job_record(
        "conv", job_id="job", command="echo", cwd=str(workspace), run_id=run_id
    )
    await service.append_command_job_output("job", "abc")
    output = await service.get_command_job_output("job", 0)
    assert output.output == "abc"
    assert output.cursor == 3


async def test_event_syncer_continues_after_bad_event(
    local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    service = await seed_workspace(local_store, workspace)
    await service.create_command_job_record(
        "conv", job_id="job", command="echo", cwd=str(workspace)
    )
    fake = FakeAiClient()
    fake.events = [
        ("message", {"kind": "command_job_output", "jobId": "missing", "output": "x"}),
        (
            "message",
            {
                "kind": "command_job_output",
                "jobId": "job",
                "output": "ok",
                "eventCursor": 2,
            },
        ),
    ]
    await CommandJobEventSyncer(local_store, fake).run_once()
    output = await AgentRuntimeService(local_store).get_command_job_output("job", 0)
    assert output.output == "ok"


async def test_output_ring_uses_utf8_byte_limit(
    local_store: LocalStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace-bytes"
    workspace.mkdir()
    service = await seed_workspace(local_store, workspace)
    await service.create_command_job_record(
        "conv", job_id="byte-job", command="echo", cwd=str(workspace)
    )
    monkeypatch.setattr(agent_runtime_module, "OUTPUT_BUFFER_LIMIT", 8)
    await service.append_command_job_output("byte-job", "你你你")
    output = await service.get_command_job_output("byte-job", 0)
    assert len(output.output.encode("utf-8")) <= 8
    assert output.truncated is True


async def test_agent_http_shapes(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await seed_workspace(local_store, workspace)
    fake = FakeAiClient()
    app.dependency_overrides[get_ai_service_client] = lambda: fake
    async with api_client as client:
        workspace_response = await client.get("/api/v1/conversations/conv/workspace")
        jobs_response = await client.get("/api/v1/conversations/conv/command-jobs")
    assert workspace_response.json()["workspaceId"].startswith("ws_")
    assert workspace_response.json()["workspaceName"] == "workspace"
    assert jobs_response.json() == []
