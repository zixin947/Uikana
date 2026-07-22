import asyncio
import base64
import json
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.mcp import (
    McpCapabilityPageOut,
    McpCapabilityType,
    McpProbeOut,
    McpServerCreateIn,
)
from app.schemas.skills import SkillCreateIn
from app.services.agent_runtime import AgentRuntimeService
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.services.keychain import ApiKeyStore, McpSecretStore
from app.services.mcp import McpAiClient, McpService
from app.services.settings import SettingsFile, SettingsService
from app.services.skills import SkillService
from app.store import LocalStore

pytestmark = pytest.mark.anyio

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
STRICT_CONSUMER = Path(__file__).with_name("strict_ai_consumer.py")


def strict_ai_command(
    uv_executable: str,
    *,
    repository_root: Path = REPOSITORY_ROOT,
    consumer: Path = STRICT_CONSUMER,
) -> tuple[str, ...]:
    return (
        uv_executable,
        "run",
        "--project",
        str(repository_root / "ai_service"),
        "--locked",
        "python",
        str(consumer),
    )


class ContractKeychain(ApiKeyStore):
    async def get(self) -> str | None:
        return "contract-api-key"

    async def set(self, api_key: str) -> None:
        _ = api_key

    async def delete(self) -> None:
        return None


class ContractMcpSecrets(McpSecretStore):
    async def get(self, account: str) -> str | None:
        _ = account
        return None

    async def set(self, account: str, value: str) -> None:
        _ = account, value

    async def delete(self, account: str) -> None:
        _ = account


class ContractMcpAi(McpAiClient):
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
        return McpCapabilityPageOut(items=[], nextCursor=None)


async def public_resolver(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


class StrictAiAsgiClient(AiServiceClient):
    def __init__(self, data_dir: Path, *, uv_executable: str | None = None) -> None:
        self._data_dir = data_dir
        self._uv_executable = uv_executable or shutil.which("uv")
        self.status_codes: list[int] = []
        self.payloads: list[dict[str, Any]] = []

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        self.payloads.append(payload)
        if self._uv_executable is None:
            raise AiServiceError("严格 AI 契约消费者启动失败。")
        environment = dict(os.environ)
        environment["UIKANA_DATA_DIR"] = str(self._data_dir)
        environment.setdefault("UV_CACHE_DIR", "/tmp/uikana-uv-cache")
        try:
            process = await asyncio.create_subprocess_exec(
                *strict_ai_command(self._uv_executable),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=environment,
            )
        except OSError as error:
            raise AiServiceError("严格 AI 契约消费者启动失败。") from error
        stdout, _stderr = await process.communicate(
            json.dumps(payload, separators=(",", ":")).encode()
        )
        if process.returncode != 0:
            raise AiServiceError("严格 AI 契约消费者启动失败。")
        try:
            envelope: Any = json.loads(stdout)
            status_code = int(envelope["status"])
            body = base64.b64decode(envelope["body"], validate=True)
        except (ValueError, TypeError, KeyError) as error:
            raise AiServiceError("严格 AI 契约消费者返回无效响应。") from error
        self.status_codes.append(status_code)
        if status_code != 200:
            raise AiServiceError("严格 AI 契约消费者拒绝了请求。")
        yield body


async def test_strict_consumer_command_uses_locked_uv_project_without_fixed_venv() -> (
    None
):
    repository = Path("/tmp/Uikana checkout with spaces")
    consumer = repository / "backend" / "tests" / "strict_ai_consumer.py"
    command = strict_ai_command(
        "/opt/tools/uv", repository_root=repository, consumer=consumer
    )
    assert command[0:4] == (
        "/opt/tools/uv",
        "run",
        "--project",
        "/tmp/Uikana checkout with spaces/ai_service",
    )
    assert all(".venv" not in argument for argument in command)


async def test_g3_bound_chat_sends_v2_extensions_to_strict_ai(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="strict-global", title="Strict global")
    )
    workspace = tmp_path / "strict-workspace"
    workspace.mkdir()
    await AgentRuntimeService(local_store).save_workspace(
        "strict-global", WorkspaceIn(workspacePath=str(workspace))
    )
    skill = await SkillService(local_store).create_skill(
        SkillCreateIn(
            name="strict-global-skill",
            description="严格消费者测试",
            instructions="私密正文不得进入本卡 payload。",
        )
    )
    strict_client = StrictAiAsgiClient(tmp_path / "strict-ai-data")
    settings = SettingsService(
        tmp_path / "settings.json",
        ContractKeychain(),
        SettingsFile(model="strict-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: strict_client
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "strict-global",
                    "messages": [
                        {"id": "user-1", "role": "user", "content": "普通聊天"}
                    ],
                    "skillIds": [skill.id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert response.status_code == 200
    assert strict_client.status_codes == [200]
    assert "event: done" in response.text
    assert "event: error" not in response.text
    extensions = strict_client.payloads[0]["extensions"]
    assert extensions["schemaVersion"] == 2
    assert extensions["registryRevision"] >= 1
    assert len(extensions["snapshotSha256"]) == 64
    assert "workspaceId" not in extensions
    assert [item["id"] for item in extensions["skills"]] == [skill.id]
    assert extensions["skills"][0]["explicitlySelected"] is True
    assert extensions["mcpServers"] == []
    assert "私密正文" not in response.text


async def test_g3_no_workspace_chat_can_send_global_skill_snapshot_to_strict_ai(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="strict-global-no-workspace", title="No workspace")
    )
    skill = await SkillService(local_store).create_skill(
        SkillCreateIn(
            name="strict-global-skill-noworkspace",
            description="无工作区严格消费者测试",
            instructions="无工作区私密正文不得进入公共 SSE。",
        )
    )
    strict_client = StrictAiAsgiClient(tmp_path / "strict-ai-no-workspace")
    settings = SettingsService(
        tmp_path / "settings.json",
        ContractKeychain(),
        SettingsFile(model="strict-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: strict_client
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "strict-global-no-workspace",
                    "messages": [
                        {"id": "user-1", "role": "user", "content": "普通聊天"}
                    ],
                    "skillIds": [skill.id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert response.status_code == 200
    assert strict_client.status_codes == [200]
    payload = strict_client.payloads[0]
    assert payload["runId"]
    assert payload["workspacePath"] is None
    assert payload["extensions"]["schemaVersion"] == 2
    assert [item["id"] for item in payload["extensions"]["skills"]] == [skill.id]
    assert "无工作区私密正文" not in response.text


async def test_g3_no_workspace_strict_ai_accepts_global_http_and_stdio_mcp_snapshot(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="strict-global-mcp-no-workspace", title="MCP")
    )
    skill = await SkillService(local_store).create_skill(
        SkillCreateIn(
            name="strict-global-mcp-skill",
            description="MCP 严格消费者测试",
            instructions="MCP 私密 Skill 正文不得进入公共 SSE。",
        )
    )
    mcp = McpService(
        local_store,
        ContractMcpAi(),
        ContractMcpSecrets(),
        resolver=public_resolver,
    )
    http_server = await mcp.create_server(
        McpServerCreateIn.model_validate(
            {
                "name": "strict-http-mcp",
                "slug": "strict-http-mcp",
                "transport": "streamable_http",
                "enabled": True,
                "stdio": None,
                "http": {
                    "url": "https://example.com/mcp?private=query",
                    "headers": {"X-Safe": "metadata"},
                    "secretHeaderNames": [],
                },
                "secretValues": [],
            }
        )
    )
    stdio_server = await mcp.create_server(
        McpServerCreateIn.model_validate(
            {
                "name": "strict-stdio-mcp",
                "slug": "strict-stdio-mcp",
                "transport": "stdio",
                "enabled": True,
                "stdio": {
                    "command": "/bin/echo",
                    "args": ["ready"],
                    "env": {"PUBLIC_MODE": "safe"},
                    "secretEnvNames": [],
                    "networkAccess": False,
                },
                "http": None,
                "secretValues": [],
            }
        )
    )
    strict_client = StrictAiAsgiClient(tmp_path / "strict-ai-mcp-no-workspace")
    settings = SettingsService(
        tmp_path / "settings.json",
        ContractKeychain(),
        SettingsFile(model="strict-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: strict_client
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "strict-global-mcp-no-workspace",
                    "messages": [
                        {"id": "user-1", "role": "user", "content": "普通聊天"}
                    ],
                    "skillIds": [skill.id],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert response.status_code == 200
    assert strict_client.status_codes == [200]
    extensions = strict_client.payloads[0]["extensions"]
    assert {item["id"] for item in extensions["mcpServers"]} == {
        http_server.id,
        stdio_server.id,
    }
    http_payload = next(
        item for item in extensions["mcpServers"] if item["id"] == http_server.id
    )
    stdio_payload = next(
        item for item in extensions["mcpServers"] if item["id"] == stdio_server.id
    )
    assert http_payload["http"]["url"].startswith("https://example.com/mcp")
    assert http_payload["stdio"] is None
    assert stdio_payload["stdio"]["command"] == "/bin/echo"
    assert "mcp_workspace_required" in response.text
    public = response.text
    assert "private=query" not in public
    assert "MCP 私密 Skill 正文" not in public
