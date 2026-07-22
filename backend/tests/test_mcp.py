import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from app.dependencies import get_mcp_service
from app.errors import ApiError
from app.main import app
from app.schemas.mcp import (
    McpCapabilityItemOut,
    McpCapabilityPageOut,
    McpCapabilityType,
    McpProbeOut,
    McpRuntimeContextIn,
    McpServerCreateIn,
    McpServerUpdateIn,
)
from app.services.ai_client import AiServiceError
from app.services.extensions import (
    EXTENSIONS_MANIFEST,
    MCP_REPAIR_MARKER,
    MCP_RUNTIME_EVENTS,
    MCP_RUNTIME_INDEX,
    MCP_SERVERS_EVENTS,
    MCP_SERVERS_INDEX,
)
from app.services.keychain import KeychainError, McpSecretStore
from app.services.mcp import McpAiClient, McpService
from app.services.skills import SkillService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class MemorySecrets(McpSecretStore):
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.fail_get = False
        self.fail_set = False
        self.fail_delete = False

    async def get(self, account: str) -> str | None:
        if self.fail_get:
            raise KeychainError("secret-read-failure")
        return self.values.get(account)

    async def set(self, account: str, value: str) -> None:
        if self.fail_set:
            raise KeychainError("secret-set-failure")
        self.values[account] = value

    async def delete(self, account: str) -> None:
        if self.fail_delete:
            raise KeychainError("secret-delete-failure")
        self.values.pop(account, None)


class FakeMcpAi(McpAiClient):
    def __init__(self) -> None:
        self.probe_calls: list[tuple[str, dict[str, Any]]] = []
        self.restart_calls: list[tuple[str, dict[str, Any]]] = []
        self.capability_calls: list[tuple[str, dict[str, Any]]] = []
        self.deleted: list[str] = []
        self.error: AiServiceError | None = None

    async def probe_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut:
        if self.error:
            raise self.error
        self.probe_calls.append((server_id, payload))
        return McpProbeOut(
            serverId=server_id,
            runtimeStatus="connected",
            negotiatedProtocolVersion="2025-11-25",
            toolCount=1,
            resourceCount=1,
            promptCount=1,
        )

    async def restart_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut:
        if self.error:
            raise self.error
        self.restart_calls.append((server_id, payload))
        return McpProbeOut(serverId=server_id, runtimeStatus="starting")

    async def delete_mcp_connection(self, server_id: str) -> None:
        if self.error:
            raise self.error
        self.deleted.append(server_id)

    async def list_mcp_capabilities(
        self,
        server_id: str,
        payload: dict[str, Any],
        *,
        cursor: str | None,
        limit: int,
        capability_type: McpCapabilityType,
    ) -> McpCapabilityPageOut:
        _ = cursor, limit
        if self.error:
            raise self.error
        self.capability_calls.append((server_id, payload))
        return McpCapabilityPageOut(
            items=[
                McpCapabilityItemOut(
                    id="cap-1",
                    name="safe_tool",
                    description="安全能力",
                    type=capability_type,
                    inputSchema={"type": "object"},
                )
            ]
        )


async def public_resolver(host: str, _port: int) -> list[str]:
    if host in {"localhost", "127.0.0.1", "::1"}:
        return ["127.0.0.1"]
    return ["93.184.216.34"]


def service(
    store: LocalStore,
    *,
    ai: McpAiClient | None = None,
    secrets: MemorySecrets | None = None,
) -> McpService:
    return McpService(
        store,
        ai or FakeMcpAi(),
        secrets or MemorySecrets(),
        resolver=public_resolver,
    )


def stdio_payload(
    *,
    slug: str = "local-tools",
    enabled: bool = False,
    secret: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": slug,
        "slug": slug,
        "transport": "stdio",
        "enabled": enabled,
        "stdio": {
            "command": "/opt/homebrew/bin/mcp-server",
            "args": ["--safe"],
            "env": {"PUBLIC_MODE": "safe"},
            "secretEnvNames": ["ACCESS_TOKEN"],
            "networkAccess": False,
        },
        "http": None,
        "secretValues": [],
    }
    if secret is not None:
        payload["secretValues"] = [{"name": "ACCESS_TOKEN", "value": secret}]
    return payload


def http_payload(*, slug: str = "remote", enabled: bool = True) -> dict[str, Any]:
    return {
        "name": slug,
        "slug": slug,
        "transport": "streamable_http",
        "enabled": enabled,
        "stdio": None,
        "http": {
            "url": "https://example.com/mcp?private=query",
            "headers": {"X-Mode": "private-header"},
            "secretHeaderNames": [],
        },
        "secretValues": [],
    }


async def seed_workspace(store: LocalStore, path: Path) -> str:
    canonical = os.path.realpath(path)
    workspace_id = "ws_" + hashlib.sha256(canonical.encode()).hexdigest()[:16]
    async with store.transaction():
        store.write_items(
            "workspaces/index.json", [{"id": workspace_id, "path": canonical}]
        )
    return workspace_id


async def test_global_mcp_crud_cursor_unique_and_safe_projection(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    ai = FakeMcpAi()
    secrets = MemorySecrets()
    mcp = service(local_store, ai=ai, secrets=secrets)
    app.dependency_overrides[get_mcp_service] = lambda: mcp
    secret = "do-not-persist-token"
    try:
        async with api_client as client:
            created = await client.post(
                "/api/v1/mcp-servers", json=stdio_payload(secret=secret)
            )
            second = await client.post(
                "/api/v1/mcp-servers", json=stdio_payload(slug="second")
            )
            duplicate = await client.post(
                "/api/v1/mcp-servers", json=stdio_payload(slug="second")
            )
            first_page = await client.get("/api/v1/mcp-servers", params={"limit": 1})
            next_page = await client.get(
                "/api/v1/mcp-servers",
                params={"limit": 1, "cursor": first_page.json()["nextCursor"]},
            )
            old_route = await client.get("/api/v1/workspaces/ws-old/mcp-servers")
    finally:
        app.dependency_overrides.pop(get_mcp_service, None)
    assert created.status_code == second.status_code == 201
    assert duplicate.status_code == 400
    body = created.json()
    assert "workspaceId" not in body
    assert body["stdio"]["command"] == "mcp-server"
    assert body["stdio"]["args"] == []
    assert body["stdio"]["env"] == {"PUBLIC_MODE": "***"}
    assert first_page.json()["items"][0]["id"] != next_page.json()["items"][0]["id"]
    assert old_route.status_code == 404
    persisted = json.dumps(
        {
            "index": local_store.read_json(MCP_SERVERS_INDEX),
            "events": local_store.read_jsonl(MCP_SERVERS_EVENTS),
        },
        ensure_ascii=False,
    )
    assert secret not in persisted
    assert "workspaceId" not in persisted
    assert "private-header" not in persisted


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({**stdio_payload(), "transport": "sse"}, "mcp_transport_unsupported"),
        (
            {
                **stdio_payload(),
                "stdio": {**stdio_payload()["stdio"], "command": "node server.js"},
            },
            "mcp_config_invalid",
        ),
        (
            {**stdio_payload(), "secretValues": [{"name": "BAD", "value": "x"}]},
            "mcp_config_invalid",
        ),
        (
            {
                **http_payload(),
                "http": {**http_payload()["http"], "url": "http://example.com/mcp"},
            },
            "mcp_target_forbidden",
        ),
    ],
)
async def test_transport_and_ssrf_rejections(
    local_store: LocalStore,
    payload: dict[str, Any],
    code: str,
) -> None:
    with pytest.raises(ApiError) as captured:
        await service(local_store).create_server(
            McpServerCreateIn.model_validate(payload)
        )
    assert captured.value.code == code


async def test_secret_keep_replace_clear_delete_and_compensation(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = MemorySecrets()
    mcp = service(local_store, secrets=secrets)
    created = await mcp.create_server(
        McpServerCreateIn.model_validate(stdio_payload(secret="old"))
    )
    account = mcp._account(created.id, "ACCESS_TOKEN")
    assert secrets.values[account] == "old"
    kept = await mcp.update_server(created.id, McpServerUpdateIn(name="kept"))
    assert kept.secret_states[0].configured is True
    assert secrets.values[account] == "old"

    original = mcp._write_server_record

    def fail_record(_record: dict[str, Any]) -> None:
        raise RuntimeError("store-failure")

    monkeypatch.setattr(mcp, "_write_server_record", fail_record)
    with pytest.raises(ApiError) as failed:
        await mcp.update_server(
            created.id,
            McpServerUpdateIn(secretValues=[{"name": "ACCESS_TOKEN", "value": "new"}]),
        )
    assert failed.value.status_code == 503
    assert secrets.values[account] == "old"
    monkeypatch.setattr(mcp, "_write_server_record", original)
    cleared = await mcp.update_server(
        created.id,
        McpServerUpdateIn(clearSecretNames=["ACCESS_TOKEN"]),
    )
    assert cleared.secret_states[0].configured is False
    assert account not in secrets.values


async def test_secret_compensation_double_failure_writes_safe_marker(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secrets = MemorySecrets()
    mcp = service(local_store, secrets=secrets)
    created = await mcp.create_server(
        McpServerCreateIn.model_validate(stdio_payload(secret="old-secret"))
    )
    monkeypatch.setattr(
        mcp,
        "_write_server_record",
        lambda _record: (_ for _ in ()).throw(RuntimeError("store-failure")),
    )
    secrets.fail_set = True
    with pytest.raises(ApiError) as captured:
        await mcp.update_server(
            created.id,
            McpServerUpdateIn(
                secretValues=[{"name": "ACCESS_TOKEN", "value": "new-secret"}]
            ),
        )
    assert captured.value.status_code == 503
    marker = json.dumps(local_store.read_json(MCP_REPAIR_MARKER), ensure_ascii=False)
    assert "old-secret" not in marker
    assert "new-secret" not in marker


async def test_stdio_management_requires_runtime_workspace_and_validates_binding(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    workspace_id = await seed_workspace(local_store, workspace)
    ai = FakeMcpAi()
    mcp = service(local_store, ai=ai)
    server = await mcp.create_server(
        McpServerCreateIn.model_validate(
            stdio_payload(enabled=True, secret="runtime-secret")
        )
    )
    with pytest.raises(ApiError) as missing:
        await mcp.probe_server(server.id, McpRuntimeContextIn())
    assert missing.value.code == "mcp_workspace_required"
    probe = await mcp.probe_server(
        server.id, McpRuntimeContextIn(workspaceId=workspace_id)
    )
    assert probe.runtime_status == "connected"
    wrapper = ai.probe_calls[0][1]
    assert wrapper["workspaceId"] == workspace_id
    assert wrapper["workspacePath"] == str(workspace)
    assert wrapper["server"]["id"] == server.id
    workspace.rename(tmp_path / "moved")
    with pytest.raises(ApiError) as moved:
        await mcp.restart_server(
            server.id, McpRuntimeContextIn(workspaceId=workspace_id)
        )
    assert moved.value.code == "mcp_target_forbidden"


async def test_http_management_uses_null_workspace_context(
    local_store: LocalStore,
) -> None:
    ai = FakeMcpAi()
    mcp = service(local_store, ai=ai)
    server = await mcp.create_server(McpServerCreateIn.model_validate(http_payload()))
    await mcp.probe_server(server.id, McpRuntimeContextIn(workspaceId="ignored"))
    await mcp.list_capabilities(
        server.id,
        cursor=None,
        limit=100,
        capability_type="tool",
        workspace_id=None,
    )
    assert ai.probe_calls[0][1]["workspaceId"] is None
    assert ai.probe_calls[0][1]["workspacePath"] is None
    assert ai.capability_calls[0][1]["workspaceId"] is None


async def test_runtime_replay_resets_connected_to_unknown(
    local_store: LocalStore,
) -> None:
    async with local_store.transaction():
        local_store.append_jsonl(
            MCP_RUNTIME_EVENTS,
            {
                "eventId": "runtime-1",
                "kind": "probe_completed",
                "record": {
                    "serverId": "mcp-active",
                    "configRevision": 1,
                    "runtimeStatus": "connected",
                    "negotiatedProtocolVersion": "2025-11-25",
                    "toolCount": 1,
                    "resourceCount": 0,
                    "promptCount": 0,
                    "lastErrorCode": None,
                    "lastCheckedAt": 1,
                    "lastProbeRevision": 1,
                },
                "createdAt": 1,
            },
        )
        local_store.write_json(MCP_RUNTIME_INDEX, {"broken": True})
    reopened = LocalStore(local_store.data_dir)
    await reopened.initialize()
    await service(reopened).initialize()
    runtime = reopened.read_json(MCP_RUNTIME_INDEX)
    assert runtime["items"]["mcp-active"]["runtimeStatus"] == "unknown"


async def test_global_snapshot_filters_disabled_and_degrades_secret_failure(
    local_store: LocalStore,
) -> None:
    secrets = MemorySecrets()
    mcp = service(local_store, secrets=secrets)
    enabled = await mcp.create_server(
        McpServerCreateIn.model_validate(
            stdio_payload(slug="enabled", enabled=True, secret="snapshot-secret")
        )
    )
    remote = await mcp.create_server(
        McpServerCreateIn.model_validate(http_payload(slug="remote"))
    )
    await mcp.create_server(
        McpServerCreateIn.model_validate(stdio_payload(slug="disabled"))
    )
    runtime = await mcp.build_runtime_snapshot()
    assert {item.id for item in runtime.servers} == {enabled.id, remote.id}
    filtered = await mcp.build_runtime_snapshot([enabled.id])
    assert [item.id for item in filtered.servers] == [remote.id]
    base = await SkillService(local_store).build_snapshot(selected_skill_ids=[])
    extended = await mcp.extend_snapshot(base, [remote.id])
    assert [item.id for item in extended.mcp_servers] == [enabled.id]
    assert extended.registry_revision == base.registry_revision
    secrets.fail_get = True
    degraded = await mcp.build_runtime_snapshot()
    assert [item.id for item in degraded.servers] == [remote.id]
    assert degraded.degraded_reasons[0]["serverId"] == enabled.id


async def test_global_mcp_openapi_and_registry_revision(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    before = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    await service(local_store).create_server(
        McpServerCreateIn.model_validate(http_payload())
    )
    after = local_store.read_json(EXTENSIONS_MANIFEST)["registryRevision"]
    async with api_client as client:
        document = (await client.get("/openapi.json")).json()
    assert after == before + 1
    assert "/api/v1/mcp-servers" in document["paths"]
    assert "/api/v1/workspaces/{workspaceId}/mcp-servers" not in document["paths"]
    properties = document["components"]["schemas"]["McpServerOut"]["properties"]
    assert "workspaceId" not in properties
    assert (
        "workspaceId"
        in document["components"]["schemas"]["McpRuntimeContextIn"]["properties"]
    )
