import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from app.errors import ApiError
from app.schemas.conversations import (
    ConversationBranchCreateIn,
    ConversationCreateIn,
    MessageCreateIn,
)
from app.schemas.extensions import ConversationExtensionOverridesIn
from app.schemas.mcp import (
    McpCapabilityPageOut,
    McpCapabilityType,
    McpProbeOut,
    McpServerCreateIn,
)
from app.schemas.skills import SkillCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.extension_snapshot import ExtensionSnapshotService
from app.services.extensions import (
    EXTENSIONS_MANIFEST,
    LEGACY_MCP_INDEX,
    MCP_SERVERS_INDEX,
    SKILLS_INDEX,
    ExtensionRegistryService,
)
from app.services.keychain import KeychainError, McpSecretStore
from app.services.mcp import McpAiClient, McpService
from app.services.skills import SkillService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class MemorySecrets(McpSecretStore):
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.fail_delete = False

    async def get(self, account: str) -> str | None:
        return self.values.get(account)

    async def set(self, account: str, value: str) -> None:
        self.values[account] = value

    async def delete(self, account: str) -> None:
        if self.fail_delete:
            raise KeychainError("keychain-delete-failed")
        self.values.pop(account, None)


class NoopAi(McpAiClient):
    async def probe_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut:
        _ = payload
        return McpProbeOut(serverId=server_id, runtimeStatus="connected")

    async def restart_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut:
        _ = payload
        return McpProbeOut(serverId=server_id, runtimeStatus="starting")

    async def delete_mcp_connection(self, server_id: str) -> None:
        _ = server_id

    async def list_mcp_capabilities(
        self,
        server_id: str,
        payload: dict[str, Any],
        *,
        cursor: str | None,
        limit: int,
        capability_type: McpCapabilityType,
    ) -> McpCapabilityPageOut:
        _ = server_id, payload, cursor, limit, capability_type
        return McpCapabilityPageOut(items=[])


async def resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def secret_account(server_id: str, name: str) -> str:
    digest = hashlib.sha256(name.encode()).hexdigest()
    return f"uikana.mcp.{server_id}.{digest}"


async def fresh_store(tmp_path: Path) -> LocalStore:
    store = LocalStore(tmp_path / "data")
    await store.initialize()
    return store


async def seed_legacy_extensions(store: LocalStore, secrets: MemorySecrets) -> str:
    skill_root = store.path("agent/skills/content/skill_legacy")
    skill_root.mkdir(parents=True)
    (skill_root / "SKILL.md").write_text("legacy body", encoding="utf-8")
    server_id = "mcp_legacy"
    store.write_json(
        LEGACY_MCP_INDEX,
        {
            "schemaVersion": 1,
            "revision": 1,
            "items": {
                server_id: {
                    "id": server_id,
                    "secretStates": [{"name": "ACCESS_TOKEN", "configured": True}],
                }
            },
        },
    )
    account = secret_account(server_id, "ACCESS_TOKEN")
    secrets.values[account] = "legacy-secret"
    return account


async def create_global_skill(store: LocalStore, name: str) -> str:
    created = await SkillService(store).create_skill(
        SkillCreateIn(
            name=name,
            description=f"{name} description",
            instructions=f"{name} instructions",
        )
    )
    return created.id


async def create_global_mcp(
    store: LocalStore, secrets: MemorySecrets, slug: str
) -> str:
    created = await McpService(
        store, NoopAi(), secrets, resolver=resolver
    ).create_server(
        McpServerCreateIn.model_validate(
            {
                "name": slug,
                "slug": slug,
                "transport": "streamable_http",
                "enabled": True,
                "stdio": None,
                "http": {
                    "url": "https://example.com/mcp",
                    "headers": {},
                    "secretHeaderNames": [],
                },
                "secretValues": [],
            }
        )
    )
    return created.id


async def test_destructive_reset_clears_legacy_and_keychain_without_migration(
    tmp_path: Path,
) -> None:
    store = await fresh_store(tmp_path)
    secrets = MemorySecrets()
    account = await seed_legacy_extensions(store, secrets)
    await ExtensionRegistryService(store, secrets).initialize()
    assert account not in secrets.values
    assert not store.path("agent/skills").exists()
    assert not store.path("agent/mcp").exists()
    assert store.read_json(SKILLS_INDEX)["items"] == {}
    assert store.read_json(MCP_SERVERS_INDEX)["items"] == {}
    manifest = store.read_json(EXTENSIONS_MANIFEST)
    assert manifest["registryRevision"] == 1
    assert "legacy" not in json.dumps(
        {
            "skills": store.read_json(SKILLS_INDEX),
            "mcp": store.read_json(MCP_SERVERS_INDEX),
        }
    )
    await ExtensionRegistryService(store, secrets).initialize()


async def test_reset_keychain_failure_keeps_legacy_and_recovers_on_restart(
    tmp_path: Path,
) -> None:
    store = await fresh_store(tmp_path)
    secrets = MemorySecrets()
    account = await seed_legacy_extensions(store, secrets)
    secrets.fail_delete = True
    with pytest.raises(ApiError) as failed:
        await ExtensionRegistryService(store, secrets).initialize()
    assert failed.value.code == "extensions_reset_failed"
    assert store.path("agent/skills").exists()
    assert not store.path(EXTENSIONS_MANIFEST).exists()
    secrets.fail_delete = False
    restarted = LocalStore(store.data_dir)
    await restarted.initialize()
    await ExtensionRegistryService(restarted, secrets).initialize()
    assert account not in secrets.values
    assert not restarted.path("agent/skills").exists()
    assert restarted.path(EXTENSIONS_MANIFEST).exists()


async def test_reset_cleanup_failure_recovers_pending_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = await fresh_store(tmp_path)
    secrets = MemorySecrets()
    await seed_legacy_extensions(store, secrets)
    service = ExtensionRegistryService(store, secrets)
    original = service._cleanup_reset_sync
    monkeypatch.setattr(
        service,
        "_cleanup_reset_sync",
        lambda _journal: (_ for _ in ()).throw(OSError("cleanup-failed")),
    )
    with pytest.raises(ApiError) as failed:
        await service.initialize()
    assert failed.value.code == "extensions_reset_failed"
    assert list(store.path("extensions/journal/pending").glob("reset-*.json"))
    monkeypatch.setattr(service, "_cleanup_reset_sync", original)
    restarted = LocalStore(store.data_dir)
    await restarted.initialize()
    await ExtensionRegistryService(restarted, secrets).initialize()
    assert not list(restarted.path("extensions/journal/pending").glob("reset-*.json"))
    assert restarted.read_json(SKILLS_INDEX)["items"] == {}


async def test_conversation_overrides_revision_stale_filter_and_branch_reset(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="override-source", title="Override source")
    )
    await history.create_message(
        "override-source",
        request=MessageCreateIn(id="override-message", role="user", content="hello"),
    )
    skill_id = await create_global_skill(local_store, "override-skill")
    secrets = MemorySecrets()
    mcp_id = await create_global_mcp(local_store, secrets, "override-mcp")
    async with api_client as client:
        initial = await client.get(
            "/api/v1/conversations/override-source/extension-overrides"
        )
        updated = await client.put(
            "/api/v1/conversations/override-source/extension-overrides",
            json={
                "disabledSkillIds": [skill_id],
                "disabledMcpServerIds": [mcp_id],
                "expectedRevision": 1,
            },
        )
        conflict = await client.put(
            "/api/v1/conversations/override-source/extension-overrides",
            json={
                "disabledSkillIds": [],
                "disabledMcpServerIds": [],
                "expectedRevision": 1,
            },
        )
    assert initial.json()["revision"] == 1
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == {"currentRevision": 2}

    await SkillService(local_store).delete_skill(skill_id)
    filtered = await ExtensionRegistryService(local_store).get_overrides(
        "override-source"
    )
    assert filtered.disabled_skill_ids == []
    with pytest.raises(ApiError) as stale:
        await ExtensionRegistryService(local_store).put_overrides(
            "override-source",
            ConversationExtensionOverridesIn(
                disabledSkillIds=[skill_id],
                disabledMcpServerIds=[],
                expectedRevision=2,
            ),
        )
    assert stale.value.code == "extension_override_invalid"

    branch = await history.branch_conversation(
        "override-source",
        ConversationBranchCreateIn(messageId="override-message"),
    )
    branch_overrides = await ExtensionRegistryService(local_store).get_overrides(
        branch.conversation.id
    )
    assert branch_overrides.disabled_skill_ids == []
    assert branch_overrides.disabled_mcp_server_ids == []
    assert branch_overrides.revision == 1


async def test_chat_rejects_explicit_skill_disabled_for_conversation(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="disabled-chat", title="Disabled chat")
    )
    skill_id = await create_global_skill(local_store, "disabled-chat-skill")
    await ExtensionRegistryService(local_store).put_overrides(
        "disabled-chat",
        ConversationExtensionOverridesIn(
            disabledSkillIds=[skill_id],
            disabledMcpServerIds=[],
            expectedRevision=1,
        ),
    )
    async with api_client as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "disabled-chat",
                "messages": [{"role": "user", "content": "hello"}],
                "skillIds": [skill_id],
            },
        )
    assert response.status_code == 400
    assert response.json()["code"] == "skill_disabled_for_conversation"


async def test_combined_v2_snapshot_filters_conversation_disabled_ids(
    local_store: LocalStore,
) -> None:
    skill_enabled = await create_global_skill(local_store, "snapshot-enabled")
    skill_disabled = await create_global_skill(local_store, "snapshot-disabled")
    secrets = MemorySecrets()
    mcp_enabled = await create_global_mcp(local_store, secrets, "snapshot-mcp-enabled")
    mcp_disabled = await create_global_mcp(
        local_store, secrets, "snapshot-mcp-disabled"
    )
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="snapshot-conversation", title="Snapshot")
    )
    await ExtensionRegistryService(local_store).put_overrides(
        "snapshot-conversation",
        ConversationExtensionOverridesIn(
            disabledSkillIds=[skill_disabled],
            disabledMcpServerIds=[mcp_disabled],
            expectedRevision=1,
        ),
    )
    mcp_service = McpService(local_store, NoopAi(), secrets, resolver=resolver)
    snapshot = await ExtensionSnapshotService(local_store, mcp_service).build_snapshot(
        conversation_id="snapshot-conversation",
        selected_skill_ids=[skill_enabled],
    )
    assert snapshot.schema_version == 2
    assert [item.id for item in snapshot.skills] == [skill_enabled]
    assert [item.id for item in snapshot.mcp_servers] == [mcp_enabled]
    assert snapshot.skills[0].explicitly_selected is True
    assert len(snapshot.snapshot_sha256) == 64
    assert "workspaceId" not in snapshot.model_dump_json(by_alias=True)
