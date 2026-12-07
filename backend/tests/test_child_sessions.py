import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.errors import ApiError
from app.schemas.agent_runtime import AgentRunOut
from app.services.kernel_runtime import KernelTurn, TaskBudget, get_kernel_runtime
from app.store import LocalStore, now_ms

pytestmark = pytest.mark.anyio


async def test_child_history_workspace_and_depth(
    api_client: AsyncClient, tmp_path: Path
) -> None:
    async with api_client as client:
        parent = (
            (await client.post("/api/v1/conversations", json={"title": "父会话"}))
            .raise_for_status()
            .json()
        )
        parent_url = f"/api/v1/conversations/{parent['id']}"
        project = tmp_path / "project"
        project.mkdir()
        await client.put(
            parent_url + "/workspace", json={"workspacePath": str(project)}
        )
        original = {"role": "user", "content": "父会话历史"}
        await client.post(parent_url + "/messages", json=original)
        child = (
            (await client.post(parent_url + "/children", json={"title": "只读探索"}))
            .raise_for_status()
            .json()
        )
        child_url = f"/api/v1/conversations/{child['id']}"
        assert child["depth"] == 1 and child["parentId"] == parent["id"]
        assert child["readOnly"] and child["workspacePath"] == str(project.resolve())
        assert (await client.get(child_url + "/messages")).json()["messages"] == []
        await client.post(
            child_url + "/messages", json={"role": "user", "content": "独立输入"}
        )
        assert [
            item["content"]
            for item in (await client.get(parent_url + "/messages")).json()["messages"]
        ] == ["父会话历史"]
        nested = (
            (
                await client.post(
                    child_url + "/children",
                    json={"title": "下级探索", "readOnly": False},
                )
            )
            .raise_for_status()
            .json()
        )
        assert nested["depth"] == 2 and nested["readOnly"]
        assert (
            await client.post(
                f"/api/v1/conversations/{nested['id']}/children", json={"title": "超限"}
            )
        ).status_code == 409
        assert (
            await client.put(
                child_url + "/workspace", json={"workspacePath": str(tmp_path)}
            )
        ).status_code == 409
        assert (
            await client.patch(child_url, json={"folderId": None})
        ).status_code == 409
        assert (await client.delete(parent_url)).status_code == 409
        assert [
            item["id"] for item in (await client.get(parent_url + "/children")).json()
        ] == [child["id"]]
        assert (
            await client.post(
                f"{parent_url}/children/{nested['id']}/steer",
                json={"runId": str(uuid4()), "text": "指引"},
            )
        ).status_code == 404


async def test_inherited_plan_shared_budget_and_cancellation(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    async with api_client as client:
        parent = (
            (await client.post("/api/v1/conversations", json={"title": "父会话"}))
            .raise_for_status()
            .json()
        )
        parent_url = f"/api/v1/conversations/{parent['id']}"
        parent_mode = parent_url + "/tool-settings"
        first = (
            (await client.post(parent_url + "/children", json={"title": "探索一"}))
            .raise_for_status()
            .json()
        )
        second = (
            (await client.post(parent_url + "/children", json={"title": "探索二"}))
            .raise_for_status()
            .json()
        )
        await client.put(parent_mode, json={"toolApprovalMode": "plan"})
        child_mode = f"/api/v1/conversations/{first['id']}/tool-settings"
        assert (
            await client.put(child_mode, json={"toolApprovalMode": "auto"})
        ).status_code == 409
        await client.put(parent_mode, json={"toolApprovalMode": "auto"})

        def turn(conversation_id: str, ancestors: tuple[str, ...] = ()) -> KernelTurn:
            return KernelTurn(
                AgentRunOut(
                    id=uuid4(),
                    conversationId=conversation_id,
                    triggerMessageId=None,
                    toolApprovalMode="auto",
                    workspacePath="",
                    workspacePlatform="macos",
                    model="测试模型",
                    status="running",
                    failureReason=None,
                    interruptedReason=None,
                    createdAt=now_ms(),
                    updatedAt=now_ms(),
                    startedAt=None,
                    finishedAt=None,
                ),
                ancestors=ancestors,
            )

        runtime = get_kernel_runtime(local_store)
        root = turn(parent["id"])
        a, b = (turn(row["id"], (parent["id"],)) for row in (first, second))
        runtime.active.update({item.run.id: item for item in (root, a, b)})
        timer = asyncio.get_running_loop().call_later(100, lambda: None)
        try:
            runtime.task_budgets[parent["id"]] = TaskBudget(100, 46, timer)
            runtime.reserve_model_call(a.run.id)
            runtime.reserve_model_call(root.run.id)
            with pytest.raises(ApiError, match="模型调用上限"):
                runtime.reserve_model_call(b.run.id)
            runtime.cancel(root.run.id, parent["id"])
            assert all(item.cancelled.is_set() for item in (root, a, b))
        finally:
            timer.cancel()
            runtime.active.clear()
            runtime.task_budgets.clear()
