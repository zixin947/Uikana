import asyncio
import json
import os
import socket
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client, get_settings_service
from app.errors import ApiError
from app.main import app
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.chat import ChatStreamIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.extensions import ConversationExtensionOverridesIn
from app.schemas.skills import SkillCreateIn, SkillUpdateIn
from app.services.agent_runtime import RUNS_INDEX, AgentRuntimeService
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.services.extensions import (
    EXTENSIONS_MANIFEST,
    SKILLS_EVENTS,
    SKILLS_INDEX,
    ExtensionRegistryService,
)
from app.services.keychain import ApiKeyStore
from app.services.settings import SettingsFile, SettingsService
from app.services.skills import RESOURCE_LIMIT, SkillService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class FixedKeychain(ApiKeyStore):
    async def get(self) -> str | None:
        return "test-api-key"

    async def set(self, api_key: str) -> None:
        _ = api_key

    async def delete(self) -> None:
        return None


class CapturingAiClient(AiServiceClient):
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        self.payloads.append(payload)
        yield b'event: message\ndata: {"role":"assistant"}\n\n'
        yield b'event: done\ndata: {"status":"completed"}\n\n'


class ExtensionRequestAiClient(AiServiceClient):
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.payloads: list[dict[str, Any]] = []

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        self.payloads.append(payload)
        body = json.dumps(self.payload, ensure_ascii=False)
        yield f"event: message\ndata: {body}\n\n".encode()
        yield b'event: done\ndata: {"status":"completed"}\n\n'


class UnavailableAiClient(AiServiceClient):
    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        self.payloads.append(payload)
        raise AiServiceError(
            "AI 编排服务不可用。",
            code="ai_service_unavailable",
            status_code=503,
        )
        yield b""


def unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def skill_payload(
    name: str, instructions: str = "按步骤处理当前任务。"
) -> dict[str, Any]:
    return {
        "name": name,
        "description": f"{name} description",
        "instructions": instructions,
        "license": "Proprietary",
        "compatibility": "Uikana",
        "metadata": {"version": "1.0.0"},
        "allowedTools": ["read_file"],
        "enabled": True,
    }


async def create_skill(
    service: SkillService,
    name: str,
    instructions: str = "按步骤处理当前任务。",
) -> str:
    created = await service.create_skill(
        SkillCreateIn.model_validate(skill_payload(name, instructions))
    )
    return created.id


async def test_global_skill_crud_cursor_uniqueness_and_revision(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        alpha = await client.post("/api/v1/skills", json=skill_payload("alpha"))
        beta = await client.post("/api/v1/skills", json=skill_payload("beta"))
        duplicate = await client.post("/api/v1/skills", json=skill_payload("alpha"))
        first = await client.get("/api/v1/skills", params={"limit": 1})
        second = await client.get(
            "/api/v1/skills",
            params={"limit": 1, "cursor": first.json()["nextCursor"]},
        )
        invalid_cursor = await client.get("/api/v1/skills", params={"cursor": "%%%"})

        assert alpha.status_code == beta.status_code == 201
        assert duplicate.status_code == 400
        assert duplicate.json()["code"] == "skill_name_conflict"
        assert first.status_code == second.status_code == 200
        assert first.json()["items"][0]["id"] != second.json()["items"][0]["id"]
        assert invalid_cursor.status_code == 400
        assert invalid_cursor.json()["code"] == "invalid_skill_cursor"

        skill_id = alpha.json()["id"]
        revision = alpha.json()["revision"]
        updated = await client.patch(
            f"/api/v1/skills/{skill_id}",
            json={"description": "updated", "expectedRevision": revision},
        )
        conflict = await client.patch(
            f"/api/v1/skills/{skill_id}",
            json={"description": "stale", "expectedRevision": revision},
        )
        deleted = await client.delete(f"/api/v1/skills/{skill_id}")

    assert updated.status_code == 200
    assert updated.json()["revision"] == revision + 1
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {"currentRevision": revision + 1}
    assert deleted.status_code == 204


async def test_import_local_skill_package_copies_validated_directory(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    package = tmp_path / "local-skill"
    (package / "references").mkdir(parents=True)
    (package / "SKILL.md").write_text(
        "---\n"
        "name: local-import\n"
        "description: 从本地导入的 Skill\n"
        "license: Proprietary\n"
        "metadata:\n"
        "  version: 1.2.3\n"
        "allowed-tools:\n"
        "  - read_file\n"
        "---\n"
        "请优先读取 references/guide.md。\n",
        encoding="utf-8",
    )
    (package / "references" / "guide.md").write_text("本地资源正文", encoding="utf-8")

    async with api_client as client:
        imported = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )
        duplicate = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )

        assert imported.status_code == 201
        body = imported.json()
        assert body["name"] == "local-import"
        assert body["enabled"] is True
        assert body["resourceCount"] == 1
        assert body["validationStatus"] == "valid"
        assert duplicate.status_code == 400
        assert duplicate.json()["code"] == "skill_name_conflict"

        skill_id = body["id"]
        detail = await client.get(f"/api/v1/skills/{skill_id}")
        resource = await client.get(
            f"/api/v1/skills/{skill_id}/resources/references/guide.md"
        )

    assert detail.status_code == 200
    assert "请优先读取" in detail.json()["instructions"]
    assert resource.status_code == 200
    assert resource.json()["content"] == "本地资源正文"


async def test_import_local_skill_rejects_missing_skill_md(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    package = tmp_path / "bad-skill"
    package.mkdir()

    async with api_client as client:
        response = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(package), "enabled": True},
        )

    assert response.status_code == 400
    assert response.json()["code"] == "skill_import_invalid_source"


async def test_import_local_skill_accepts_skill_md_file(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    skill_file = tmp_path / "SKILL.md"
    skill_file.write_text(
        "---\n"
        "name: file-import\n"
        "description: 从单个 SKILL.md 导入\n"
        "---\n"
        "只包含说明正文。\n",
        encoding="utf-8",
    )

    async with api_client as client:
        response = await client.post(
            "/api/v1/skills/import-local",
            json={"path": str(skill_file), "enabled": True},
        )

    assert response.status_code == 201
    assert response.json()["name"] == "file-import"
    assert response.json()["resourceCount"] == 0


async def test_skill_openapi_is_global_and_old_routes_are_removed(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        document = (await client.get("/openapi.json")).json()
        old_list = await client.get("/api/v1/workspaces/ws-old/skills")
        old_import = await client.post(
            "/api/v1/workspaces/ws-old/skills/import", json={}
        )
    assert "/api/v1/skills" in document["paths"]
    assert "/api/v1/skills/import-local" in document["paths"]
    assert "/api/v1/workspaces/{workspaceId}/skills" not in document["paths"]
    assert "/api/v1/workspaces/{workspaceId}/skills/import" not in document["paths"]
    skill_properties = document["components"]["schemas"]["SkillOut"]["properties"]
    assert "workspaceId" not in skill_properties
    assert "sourceWorkspaceId" not in skill_properties
    assert "SkillImportIn" not in document["components"]["schemas"]
    assert old_list.status_code == old_import.status_code == 404


async def test_validation_updates_without_revision_and_snapshot_is_global(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    enabled_id = await create_skill(service, "enabled")
    second_enabled_id = await create_skill(service, "second-enabled")
    disabled_id = await create_skill(service, "disabled")
    disabled = await service.get_skill(disabled_id)
    await service.update_skill(
        disabled_id,
        SkillUpdateIn(enabled=False, expectedRevision=disabled.revision),
    )
    before = await service.get_skill(enabled_id)
    registry_before_validate = local_store.read_json(EXTENSIONS_MANIFEST)[
        "registryRevision"
    ]
    validation = await service.validate_skill(enabled_id)
    after = await service.get_skill(enabled_id)
    assert validation.validation_status == "valid"
    assert after.revision == before.revision
    assert (
        local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
        == registry_before_validate
    )

    automatic = await service.build_snapshot(selected_skill_ids=[])
    assert automatic.schema_version == 2
    assert {item.id for item in automatic.skills} == {
        enabled_id,
        second_enabled_id,
    }
    explicit = await service.build_snapshot(selected_skill_ids=[enabled_id])
    assert {item.id for item in explicit.skills} == {
        enabled_id,
        second_enabled_id,
    }
    selected_flags = {item.id: item.explicitly_selected for item in explicit.skills}
    assert selected_flags == {enabled_id: True, second_enabled_id: False}
    assert automatic.registry_revision >= 1
    assert len(automatic.snapshot_sha256) == 64
    filtered = await service.build_snapshot(
        selected_skill_ids=[], disabled_skill_ids=[enabled_id]
    )
    assert [item.id for item in filtered.skills] == [second_enabled_id]
    with pytest.raises(ApiError) as disabled_error:
        await service.build_snapshot(
            selected_skill_ids=[enabled_id], disabled_skill_ids=[enabled_id]
        )
    assert disabled_error.value.code == "skill_disabled_for_conversation"
    with pytest.raises(ApiError) as missing_error:
        await service.build_snapshot(selected_skill_ids=["skill_missing"])
    assert missing_error.value.code == "skill_invalid"


async def test_invalid_context_remains_editable_but_never_enters_snapshot(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    oversized = "x\n" * 501
    skill_id = await create_skill(service, "too-long", oversized)
    created = await service.get_skill(skill_id)
    assert created.validation_status == "invalid"
    assert created.enabled is False
    assert (await service.build_snapshot(selected_skill_ids=[])).skills == []
    repaired = await service.update_skill(
        skill_id,
        SkillUpdateIn(
            instructions="已精简。",
            enabled=True,
            expectedRevision=created.revision,
        ),
    )
    assert repaired.validation_status == "valid"
    assert repaired.enabled is True


async def test_resource_symlink_hardlink_and_size_are_rejected(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "resource-safe")
    content = local_store.path(f"extensions/skills/content/{skill_id}")
    references = content / "references"
    references.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    (references / "link.txt").symlink_to(outside)
    with pytest.raises(ApiError) as symlink_error:
        await service.validate_skill(skill_id)
    assert symlink_error.value.code == "skill_invalid"
    (references / "link.txt").unlink()
    os.link(outside, references / "hard.txt")
    with pytest.raises(ApiError) as hardlink_error:
        await service.validate_skill(skill_id)
    assert hardlink_error.value.code == "skill_invalid"
    (references / "hard.txt").unlink()
    (references / "large.txt").write_bytes(b"x" * (RESOURCE_LIMIT + 1))
    with pytest.raises(ApiError) as size_error:
        await service.validate_skill(skill_id)
    assert size_error.value.code == "skill_package_too_large"


async def test_skill_event_replay_rebuilds_global_index(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "replay")
    events = local_store.read_jsonl(SKILLS_EVENTS)
    assert events
    async with local_store.transaction():
        local_store.write_json(SKILLS_INDEX, {"broken": True})
    restarted = SkillService(LocalStore(local_store.data_dir))
    await restarted._store.initialize()
    await restarted.initialize()
    detail = await restarted.get_skill(skill_id)
    assert detail.name == "replay"
    assert "workspaceId" not in json.dumps(
        restarted._store.read_json(SKILLS_INDEX), ensure_ascii=False
    )


async def test_snapshot_and_patch_share_consistency_lock(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = SkillService(local_store)
    skill_id = await create_skill(service, "snapshot-race", "旧版本")
    current = await service.get_skill(skill_id)
    snapshot_read = asyncio.Event()
    release = asyncio.Event()

    async def pause() -> None:
        snapshot_read.set()
        await release.wait()

    monkeypatch.setattr(service, "_after_snapshot_index_read", pause)
    snapshot_task = asyncio.create_task(
        service.build_snapshot(selected_skill_ids=[skill_id])
    )
    await snapshot_read.wait()
    patch_task = asyncio.create_task(
        service.update_skill(
            skill_id,
            SkillUpdateIn(instructions="新版本", expectedRevision=current.revision),
        )
    )
    await asyncio.sleep(0)
    assert not patch_task.done()
    release.set()
    snapshot = await snapshot_task
    await patch_task
    assert snapshot.skills[0].instructions == "旧版本"
    latest = await service.build_snapshot(selected_skill_ids=[skill_id])
    assert latest.skills[0].instructions == "新版本"


def test_chat_schema_keeps_skill_ids_strict() -> None:
    request = ChatStreamIn.model_validate(
        {
            "conversationId": "conv-1",
            "messages": [{"role": "user", "content": "hello"}],
            "skillIds": ["skill-1"],
        }
    )
    assert request.skill_ids == ["skill-1"]
    with pytest.raises(Exception):
        ChatStreamIn.model_validate(
            {
                "messages": [{"role": "user", "content": "hello"}],
                "skillIds": [],
                "disabledSkillIds": [],
            }
        )


async def test_g3_chat_sends_v2_extensions_snapshot(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="global-chat", title="Global chat")
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        "global-chat", WorkspaceIn(workspacePath=str(workspace))
    )
    skill_id = await create_skill(SkillService(local_store), "chat-skill")
    ai = CapturingAiClient()
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "global-chat",
                    "messages": [{"id": "user-1", "role": "user", "content": "hello"}],
                    "skillIds": [skill_id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert response.status_code == 200
    assert "event: done" in response.text
    extensions = ai.payloads[0]["extensions"]
    assert extensions["schemaVersion"] == 2
    assert extensions["registryRevision"] >= 1
    assert "workspaceId" not in extensions
    assert [item["id"] for item in extensions["skills"]] == [skill_id]
    assert extensions["skills"][0]["explicitlySelected"] is True
    assert extensions["mcpServers"] == []


async def test_chat_extension_request_imports_local_skill(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    conversation_id = "agent-install-skill"
    await history.create_conversation(
        ConversationCreateIn(id=conversation_id, title="Agent install skill")
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        conversation_id,
        WorkspaceIn(workspacePath=str(workspace)),
    )
    package = tmp_path / "agent-skill"
    package.mkdir()
    (package / "SKILL.md").write_text(
        "---\n"
        "name: agent-imported-skill\n"
        "description: Agent 注册的测试 Skill\n"
        "allowed-tools:\n"
        "  - read_file\n"
        "---\n"
        "按测试流程处理任务。\n",
        encoding="utf-8",
    )
    ai = ExtensionRequestAiClient(
        {
            "kind": "extension_install_requested",
            "schemaVersion": 1,
            "extensionType": "skill",
            "toolCallId": "tool-install-skill",
            "path": str(package),
            "enabled": True,
        }
    )
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": conversation_id,
                    "messages": [{"id": "user-1", "role": "user", "content": "安装 Skill"}],
                },
            )
            listed = await client.get("/api/v1/skills")
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert "extension_install_started" in response.text
    assert "extension_install_succeeded" in response.text
    assert "extension_install_requested" not in response.text
    assert "agent-imported-skill" in response.text
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()["items"]] == ["agent-imported-skill"]


async def test_chat_extension_request_registers_disabled_mcp_server(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    conversation_id = "agent-register-mcp"
    await history.create_conversation(
        ConversationCreateIn(id=conversation_id, title="Agent register MCP")
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        conversation_id,
        WorkspaceIn(workspacePath=str(workspace)),
    )
    ai = ExtensionRequestAiClient(
        {
            "kind": "extension_install_requested",
            "schemaVersion": 1,
            "extensionType": "mcp",
            "toolCallId": "tool-register-mcp",
            "registration": {
                "name": "Agent Local MCP",
                "slug": "agent-local-mcp",
                "transport": "stdio",
                "enabled": True,
                "stdio": {
                    "command": "/usr/bin/env",
                    "args": [],
                    "env": {"PUBLIC_MODE": "safe"},
                    "secretEnvNames": ["ACCESS_TOKEN"],
                    "networkAccess": False,
                },
                "http": None,
                "secretValues": [{"name": "ACCESS_TOKEN", "value": "must-not-use"}],
            },
        }
    )
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": conversation_id,
                    "messages": [{"id": "user-1", "role": "user", "content": "注册 MCP"}],
                },
            )
            listed = await client.get("/api/v1/mcp-servers")
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert "extension_install_succeeded" in response.text
    assert "must-not-use" not in response.text
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    assert items[0]["name"] == "Agent Local MCP"
    assert items[0]["enabled"] is False
    assert items[0]["secretStates"] == [{"name": "ACCESS_TOKEN", "configured": False}]


async def test_g3_chat_snapshot_applies_conversation_disabled_skill_ids(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="global-chat-disabled", title="Global chat")
    )
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        "global-chat-disabled", WorkspaceIn(workspacePath=str(workspace))
    )
    service = SkillService(local_store)
    enabled_id = await create_skill(service, "chat-skill-enabled")
    disabled_id = await create_skill(service, "chat-skill-disabled")
    await ExtensionRegistryService(local_store).put_overrides(
        "global-chat-disabled",
        ConversationExtensionOverridesIn(
            disabledSkillIds=[disabled_id],
            disabledMcpServerIds=[],
            expectedRevision=1,
        ),
    )
    ai = CapturingAiClient()
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "global-chat-disabled",
                    "messages": [{"id": "user-1", "role": "user", "content": "hello"}],
                    "skillIds": [enabled_id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert response.status_code == 200
    extensions = ai.payloads[0]["extensions"]
    assert [item["id"] for item in extensions["skills"]] == [enabled_id]
    assert extensions["skills"][0]["explicitlySelected"] is True
    assert disabled_id not in json.dumps(extensions)


async def test_g3_chat_ai_unavailable_returns_safe_sse_after_snapshot_build(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="global-chat-ai-down", title="Global chat")
    )
    workspace = tmp_path / "workspace-secret"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        "global-chat-ai-down", WorkspaceIn(workspacePath=str(workspace))
    )
    skill_id = await create_skill(
        SkillService(local_store),
        "chat-ai-down-skill",
        "私密 instructions secret-token 不得进入公共 SSE。",
    )
    ai = UnavailableAiClient()
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "global-chat-ai-down",
                    "messages": [{"id": "user-1", "role": "user", "content": "hello"}],
                    "skillIds": [skill_id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert response.status_code == 200
    assert ai.payloads[0]["extensions"]["schemaVersion"] == 2
    assert [item["id"] for item in ai.payloads[0]["extensions"]["skills"]] == [skill_id]
    assert "event: error" in response.text
    assert "ai_service_error" in response.text
    assert "AI 编排服务暂不可用，请稍后重试。" in response.text
    assert "私密 instructions" not in response.text
    assert "secret-token" not in response.text
    assert "snapshotSha256" not in response.text
    assert str(workspace) not in response.text


async def test_g3_real_ai_client_unavailable_does_not_leak_internal_url(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="global-chat-real-ai-down", title="Global chat")
    )
    workspace = tmp_path / "workspace-real-client-secret"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        "global-chat-real-ai-down", WorkspaceIn(workspacePath=str(workspace))
    )
    skill_id = await create_skill(
        SkillService(local_store),
        "chat-real-ai-down-skill",
        "真实客户端私密正文 secret-token 不得进入公共 SSE。",
    )
    port = unused_loopback_port()
    internal_base_url = f"http://127.0.0.1:{port}"
    settings = SettingsService(
        tmp_path / "settings.json",
        FixedKeychain(),
        SettingsFile(model="test-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: AiServiceClient(
        internal_base_url
    )
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "global-chat-real-ai-down",
                    "messages": [{"id": "user-1", "role": "user", "content": "hello"}],
                    "skillIds": [skill_id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert "event: error" in response.text
    assert "AI 编排服务暂不可用，请稍后重试。" in response.text
    forbidden_fragments = [
        "127.0.0.1",
        str(port),
        "http://",
        internal_base_url,
        "真实客户端私密正文",
        "secret-token",
        "snapshotSha256",
        str(workspace),
    ]
    for fragment in forbidden_fragments:
        assert fragment not in response.text

    runs = local_store.read_items(RUNS_INDEX)
    assert len(runs) == 1
    assert runs[0]["status"] == "failed"
    assert runs[0]["failure_reason"] == "AI 编排服务暂不可用，请稍后重试。"
    for fragment in forbidden_fragments:
        assert fragment not in str(runs[0].get("failure_reason"))


async def test_registry_revision_changes_with_desired_skill_state(
    local_store: LocalStore,
) -> None:
    service = SkillService(local_store)
    before = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    skill_id = await create_skill(service, "revision")
    after_create = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    current = await service.get_skill(skill_id)
    await service.update_skill(
        skill_id,
        SkillUpdateIn(enabled=False, expectedRevision=current.revision),
    )
    after_update = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    assert after_create == before + 1
    assert after_update == after_create + 1
