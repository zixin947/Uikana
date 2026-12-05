from pathlib import Path

import pytest
from httpx import AsyncClient

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore


@pytest.mark.anyio
async def test_kernel_workspace_access_and_missing_are_persisted(
    local_store: LocalStore, tmp_path: Path, api_client: AsyncClient
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="kernel", title="025 access")
    )
    settings = WorkspaceSettingsService(local_store)
    await settings.save_workspace("kernel", WorkspaceIn(workspacePath=str(workspace)))
    route = "/api/v1/conversations/kernel/workspace"
    result = (await api_client.post(f"{route}/check-access")).raise_for_status().json()
    assert result["accessStatus"] == "ok"
    assert result["runtimeOwner"] == "kernel"
    workspace.rmdir()
    result = (await api_client.post(f"{route}/check-access")).raise_for_status().json()
    assert result["accessStatus"] == "missing"
    reread = (await api_client.get(route)).raise_for_status().json()
    assert reread["accessStatus"] == "missing"
    assert reread["accessErrorCode"] == "workspace_missing"
