from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.schemas.agent_operations import AgentOperationPrivateIn
from app.services.agent_operations import AgentOperationService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def test_operation_ledger_is_idempotent_and_public_projection_is_safe(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    operation_id = uuid4()
    run_id = uuid4()
    conversation_id = "operation-ledger"
    service = AgentOperationService(local_store)
    request = AgentOperationPrivateIn(
        operationId=operation_id,
        idempotencyKey="install-once",
        operationType="skill_install_local",
        runId=run_id,
        conversationId=conversation_id,
        toolCallId="tool-call-1",
        payload={
            "path": str(tmp_path / "private-skill"),
            "apiKey": "must-not-persist",
        },
    )

    first = await service.request(request)
    repeated = await service.request(request)
    await service.transition(operation_id, "running")
    completed = await service.transition(
        operation_id,
        "succeeded",
        public_summary="Skill 已安装。",
    )

    async with api_client as client:
        listed = await client.get(
            f"/api/v1/conversations/{conversation_id}/agent-operations"
        )
        detail = await client.get(f"/api/v1/agent-operations/{operation_id}")

    assert first.id == repeated.id == completed.id == operation_id
    assert listed.status_code == detail.status_code == 200
    assert listed.json()["items"] == [detail.json()]
    assert detail.json()["status"] == "succeeded"
    serialized = str(local_store.read_json("agent/operations/index.json"))
    assert str(tmp_path) not in serialized
    assert "must-not-persist" not in serialized
    assert (
        local_store.read_json(f"agent/operations/private/{operation_id}.json") is None
    )


async def test_operation_recovery_marks_uncertain_side_effect_interrupted(
    local_store: LocalStore,
) -> None:
    operation_id = uuid4()
    service = AgentOperationService(local_store)
    await service.request(
        AgentOperationPrivateIn(
            operationId=operation_id,
            idempotencyKey="recover-once",
            operationType="mcp_register",
            runId=uuid4(),
            conversationId="operation-recovery",
            toolCallId="tool-call-2",
            payload={},
        )
    )
    await service.transition(operation_id, "running")

    await AgentOperationService(local_store).recover()

    recovered = await service.get(operation_id)
    assert recovered.status == "interrupted"
    assert recovered.error_code == "host_operation_interrupted"
    assert recovered.requires_user_action is True
