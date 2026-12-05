import asyncio
import os
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore, StoreTransactionCommitError

pytestmark = pytest.mark.anyio


async def create_conversation(client: AsyncClient, conversation_id: str) -> None:
    response = await client.post(
        "/api/v1/conversations",
        json={"id": conversation_id, "title": conversation_id},
    )
    assert response.status_code == 200


async def test_first_bind_creates_workspace_folder_and_rebind_is_idempotent(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "my-project"
    workspace.mkdir()
    async with api_client as client:
        await create_conversation(client, "conv")
        first = await client.put(
            "/api/v1/conversations/conv/workspace",
            json={"workspacePath": str(workspace)},
        )
        second = await client.put(
            "/api/v1/conversations/conv/workspace",
            json={"workspacePath": str(workspace / ".")},
        )
        await create_conversation(client, "conv-second")
        second_conversation = await client.put(
            "/api/v1/conversations/conv-second/workspace",
            json={"workspacePath": str(workspace)},
        )
        listed = await client.get("/api/v1/conversations")

    assert first.status_code == 200
    assert first.json() == second.json()
    assert second_conversation.json()["workspaceId"] == first.json()["workspaceId"]
    assert second_conversation.json()["folderId"] == first.json()["folderId"]
    workspace_id = first.json()["workspaceId"]
    folder_id = f"folder_ws_{workspace_id}"
    assert first.json()["folderId"] == folder_id
    assert first.json()["workspaceName"] == "my-project"
    assert first.json()["missing"] is False

    workspaces = local_store.read_items("workspaces/index.json")
    folders = local_store.read_items("folders/index.json")
    conversations = local_store.read_items("conversations/index.json")
    assert [item["id"] for item in workspaces] == [workspace_id]
    assert [item["id"] for item in folders] == [folder_id]
    assert folders[0]["kind"] == "workspace"
    assert folders[0]["workspace_id"] == workspace_id
    assert {item["folder_id"] for item in conversations} == {folder_id}
    assert {item["workspaceId"] for item in listed.json()["conversations"]} == {
        workspace_id
    }
    assert listed.json()["folders"][0]["workspaceId"] == workspace_id


async def test_same_basename_different_paths_are_isolated(
    api_client: AsyncClient, tmp_path: Path
) -> None:
    first_path = tmp_path / "one" / "project"
    second_path = tmp_path / "two" / "project"
    first_path.mkdir(parents=True)
    second_path.mkdir(parents=True)
    async with api_client as client:
        await create_conversation(client, "first")
        await create_conversation(client, "second")
        first = await client.put(
            "/api/v1/conversations/first/workspace",
            json={"workspacePath": str(first_path)},
        )
        second = await client.put(
            "/api/v1/conversations/second/workspace",
            json={"workspacePath": str(second_path)},
        )

    assert first.json()["workspaceName"] == second.json()["workspaceName"]
    assert first.json()["workspaceId"] != second.json()["workspaceId"]
    assert first.json()["folderId"] != second.json()["folderId"]


async def test_conversation_created_in_workspace_folder_inherits_workspace(
    api_client: AsyncClient, tmp_path: Path
) -> None:
    workspace = tmp_path / "inherited-workspace"
    workspace.mkdir()
    async with api_client as client:
        await create_conversation(client, "source")
        bound = await client.put(
            "/api/v1/conversations/source/workspace",
            json={"workspacePath": str(workspace), "workspacePlatform": "macos"},
        )
        folder_id = bound.json()["folderId"]
        created = await client.post(
            "/api/v1/conversations",
            json={"id": "child", "title": "继承工作区", "folderId": folder_id},
        )
        loaded_workspace = await client.get("/api/v1/conversations/child/workspace")

    assert created.status_code == 200
    assert created.json()["folderId"] == folder_id
    assert created.json()["workspaceId"] == bound.json()["workspaceId"]
    assert created.json()["workspacePath"] == str(workspace.resolve())
    assert loaded_workspace.status_code == 200
    assert loaded_workspace.json()["workspaceId"] == bound.json()["workspaceId"]
    assert loaded_workspace.json()["folderId"] == folder_id
    assert loaded_workspace.json()["workspacePath"] == str(workspace.resolve())


async def test_rebind_preserves_workspace_folder_rename(
    api_client: AsyncClient, tmp_path: Path
) -> None:
    workspace = tmp_path / "original-name"
    workspace.mkdir()
    async with api_client as client:
        await create_conversation(client, "conv")
        bound = await client.put(
            "/api/v1/conversations/conv/workspace",
            json={"workspacePath": str(workspace)},
        )
        folder_id = bound.json()["folderId"]
        renamed = await client.patch(
            f"/api/v1/conversation-folders/{folder_id}",
            json={"name": "用户名称"},
        )
        rebound = await client.put(
            "/api/v1/conversations/conv/workspace",
            json={"workspacePath": str(workspace)},
        )
        listed = await client.get("/api/v1/conversations")

    assert renamed.json()["name"] == "用户名称"
    assert rebound.json()["folderId"] == folder_id
    folder = next(item for item in listed.json()["folders"] if item["id"] == folder_id)
    assert folder["name"] == "用户名称"


async def test_missing_workspace_keeps_history_and_marks_index(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "temporary-project"
    workspace.mkdir()
    async with api_client as client:
        await create_conversation(client, "conv")
        bound = await client.put(
            "/api/v1/conversations/conv/workspace",
            json={"workspacePath": str(workspace)},
        )
        folder_id = bound.json()["folderId"]
        workspace.rmdir()
        missing = await client.get("/api/v1/conversations/conv/workspace")
        listed = await client.get("/api/v1/conversations")

    assert missing.status_code == 200
    assert missing.json()["missing"] is True
    assert any(item["id"] == "conv" for item in listed.json()["conversations"])
    assert any(item["id"] == folder_id for item in listed.json()["folders"])
    workspace_record = local_store.read_items("workspaces/index.json")[0]
    assert workspace_record["missing"] is True


async def test_branch_inherits_workspace_and_auto_folder(
    api_client: AsyncClient, tmp_path: Path
) -> None:
    workspace = tmp_path / "branch-project"
    workspace.mkdir()
    async with api_client as client:
        await create_conversation(client, "source")
        bound = await client.put(
            "/api/v1/conversations/source/workspace",
            json={"workspacePath": str(workspace)},
        )
        await client.post(
            "/api/v1/conversations/source/messages",
            json={"id": "message", "role": "user", "content": "分支"},
        )
        branch = await client.post(
            "/api/v1/conversations/source/branches",
            json={"messageId": "message"},
        )

    body = branch.json()
    assert body["conversation"]["workspaceId"] == bound.json()["workspaceId"]
    assert body["conversation"]["workspacePath"] == str(workspace.resolve())
    assert body["conversation"]["folderId"] == bound.json()["folderId"]
    assert body["folder"]["kind"] == "workspace"
    assert body["sourceConversation"]["folderId"] == bound.json()["folderId"]


@pytest.mark.parametrize("fail_at", [1, 2, 3])
async def test_workspace_binding_recovers_every_partial_replace(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail_at: int,
) -> None:
    workspace = tmp_path / f"failure-{fail_at}"
    workspace.mkdir()
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="failure-conv", title="故障恢复")
    )
    original_replace = os.replace
    target_replaces = 0

    def fail_selected_target(source: str | Path, target: str | Path) -> None:
        nonlocal target_replaces
        if ".transactions" in Path(source).parts:
            target_replaces += 1
            if target_replaces == fail_at:
                raise OSError(f"模拟第 {fail_at} 个目标替换失败")
        original_replace(source, target)

    with monkeypatch.context() as context:
        context.setattr(os, "replace", fail_selected_target)
        with pytest.raises(StoreTransactionCommitError) as captured:
            await WorkspaceSettingsService(local_store).save_workspace(
                "failure-conv", WorkspaceIn(workspacePath=str(workspace))
            )
        assert captured.value.committed is True

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    conversations = restarted.read_items("conversations/index.json")
    workspaces = restarted.read_items("workspaces/index.json")
    folders = restarted.read_items("folders/index.json")
    conversation = next(item for item in conversations if item["id"] == "failure-conv")
    assert len(workspaces) == 1
    assert len(folders) == 1
    assert conversation["workspace_id"] == workspaces[0]["id"]
    assert conversation["folder_id"] == folders[0]["id"]
    assert folders[0]["workspace_id"] == workspaces[0]["id"]


async def test_concurrent_workspace_bindings_reuse_indexes(
    local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "concurrent"
    workspace.mkdir()
    history = ChatHistoryService(local_store)
    await history.create_conversation(ConversationCreateIn(id="one", title="一"))
    await history.create_conversation(ConversationCreateIn(id="two", title="二"))
    service = WorkspaceSettingsService(local_store)
    await asyncio.gather(
        service.save_workspace("one", WorkspaceIn(workspacePath=str(workspace))),
        service.save_workspace("two", WorkspaceIn(workspacePath=str(workspace))),
    )
    workspaces = local_store.read_items("workspaces/index.json")
    folders = local_store.read_items("folders/index.json")
    conversations = local_store.read_items("conversations/index.json")
    assert len(workspaces) == 1
    assert len(folders) == 1
    assert {item["folder_id"] for item in conversations} == {folders[0]["id"]}
