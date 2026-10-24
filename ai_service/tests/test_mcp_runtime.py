import asyncio
import json
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import BaseMessage, SystemMessage
from test_runtime import project_event

import mcp_runtime as mcp_runtime_module
from dependencies import get_mcp_host
from llm.openai_compatible import (
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from main import app
from mcp_runtime import McpCapability, McpHost, McpRuntimeError
from permissions import decide_mcp_tool_permission
from runtime import AgentRuntime, ToolCall
from schemas import (
    ApprovalDecisionInternalIn,
    ChatStreamInternalIn,
    McpServerManagementInternalIn,
    McpServerRuntimeInternalIn,
    PermissionRuleInternalIn,
)

pytestmark = pytest.mark.anyio
FIXTURE = Path(__file__).with_name("mcp_fixture_server.py").resolve()
SHA = "a" * 64


@asynccontextmanager
async def fake_stdio_session(**_: Any) -> AsyncIterator[Any]:
    yield object()


async def wait_until(predicate: Any) -> None:
    for _ in range(1000):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("异步状态未在期限内收敛。")


def server_payload(
    *,
    server_id: str = "server-one",
    slug: str = "fixture",
    revision: int = 1,
    transport: str = "stdio",
    url: str = "https://mcp.example.test/rpc",
) -> dict[str, Any]:
    payload = {
        "id": server_id,
        "name": "Fixture Server",
        "slug": slug,
        "transport": transport,
        "configRevision": revision,
        "configSha256": SHA if revision == 1 else "b" * 64,
        "stdio": None,
        "http": None,
    }
    if transport == "stdio":
        payload["stdio"] = {
            "command": sys.executable,
            "args": [str(FIXTURE)],
            "env": {"FIXTURE_SECRET": "not-for-public-output"},
            "networkAccess": False,
        }
    else:
        payload["http"] = {"url": url, "headers": {}}
    return payload


def management_payload(workspace: Path, **server: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"server": server_payload(**server)}
    if payload["server"]["transport"] == "stdio":
        payload["workspaceId"] = "workspace-one"
        payload["workspacePath"] = str(workspace)
    return payload


def chat_payload(workspace: Path, **server: Any) -> dict[str, Any]:
    return {
        "apiKey": "provider-secret",
        "baseUrl": "https://provider.invalid/v1",
        "model": "fixture-model",
        "temperature": 0,
        "messages": [{"role": "user", "content": "调用 MCP 查看目录"}],
        "conversationId": "conversation-one",
        "runId": "run-one",
        "workspacePath": str(workspace),
        "workspacePlatform": "macos",
        "toolApprovalMode": "yolo",
        "permissionRules": [],
        "extensions": {
            "schemaVersion": 2,
            "registryRevision": 1,
            "snapshotSha256": "c" * 64,
            "skills": [],
            "mcpServers": [server_payload(**server)],
            "degradedReasons": [],
        },
    }


class McpGateway:
    def __init__(self) -> None:
        self.round = 0
        self.tools: list[Sequence[dict[str, Any]]] = []
        self.messages: list[list[BaseMessage]] = []

    async def stream_agent(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
        tools: Sequence[dict[str, Any]],
    ) -> AsyncIterator[AgentModelChunk]:
        assert api_key == "provider-secret"
        self.tools.append(tools)
        self.messages.append(list(messages))
        self.round += 1
        if self.round == 1:
            yield AgentModelChunk(
                content="",
                tool_calls=(
                    ToolCallChunk(
                        index=0,
                        id="call-mcp",
                        name="mcp__fixture__current_directory",
                        arguments="{}",
                    ),
                ),
            )
        else:
            yield AgentModelChunk(content="done", tool_calls=())


class McpArgsGateway(McpGateway):
    def __init__(self, arguments: dict[str, Any]) -> None:
        super().__init__()
        self.arguments = arguments

    async def stream_agent(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
        tools: Sequence[dict[str, Any]],
    ) -> AsyncIterator[AgentModelChunk]:
        self.tools.append(tools)
        self.messages.append(list(messages))
        self.round += 1
        if self.round == 1:
            yield AgentModelChunk(
                content="",
                tool_calls=(
                    ToolCallChunk(
                        index=0,
                        id="call-mcp-args",
                        name="mcp__fixture__echo",
                        arguments=json.dumps(self.arguments),
                    ),
                ),
            )
        else:
            yield AgentModelChunk(content="done", tool_calls=())


def test_strict_management_and_snapshot_schema_hide_private_fields(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    request = McpServerManagementInternalIn.model_validate(
        management_payload(workspace)
    )
    assert request.workspace_path == str(workspace)
    assert request.workspace_id == "workspace-one"
    rendered = repr(request)
    assert str(workspace) not in rendered
    assert "not-for-public-output" not in rendered

    unknown = management_payload(workspace)
    unknown["unexpected"] = True
    with pytest.raises(ValueError):
        McpServerManagementInternalIn.model_validate(unknown)
    relative = management_payload(workspace)
    relative["workspacePath"] = "relative/workspace"
    model = McpServerManagementInternalIn.model_validate(relative)
    assert model.workspace_path == "relative/workspace"

    chat = ChatStreamInternalIn.model_validate(chat_payload(workspace))
    assert chat.extensions is not None
    assert chat.extensions.mcp_servers[0].stdio is not None
    assert "not-for-public-output" not in repr(chat)

    legacy = chat_payload(workspace)
    legacy["extensions"]["workspaceId"] = "legacy-workspace"
    with pytest.raises(ValueError):
        ChatStreamInternalIn.model_validate(legacy)

    http = McpServerManagementInternalIn.model_validate(
        management_payload(workspace, transport="streamable_http")
    )
    assert http.workspace_id is None
    assert http.workspace_path is None


async def test_first_stdio_probe_uses_exact_canonical_workspace_and_replaces_revision(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    link = tmp_path / "workspace-link"
    link.symlink_to(workspace, target_is_directory=True)
    host = McpHost(timeout_seconds=3)
    first = McpServerRuntimeInternalIn.model_validate(server_payload())
    second = McpServerRuntimeInternalIn.model_validate(server_payload(revision=2))
    try:
        probe = await host.probe(first, str(link.absolute()), "workspace-one")
        assert probe["runtimeStatus"] == "connected"
        assert probe["toolCount"] == 2
        assert probe["resourceCount"] == 1
        assert probe["promptCount"] == 1

        connection = next(iter(host._connections.values()))
        assert connection.workspace == workspace.resolve()
        old_connection = connection
        await host.ensure_connection(
            second,
            str(workspace.resolve()),
            "workspace-one",
        )
        assert next(iter(host._connections.values())) is not old_connection
    finally:
        await host.close()
    assert host._connections == {}


async def test_stdio_registry_call_collision_pagination_and_safe_result(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    host = McpHost(timeout_seconds=3)
    request = ChatStreamInternalIn.model_validate(
        chat_payload(workspace, server_id="server-one", slug="same")
    )
    second_request = ChatStreamInternalIn.model_validate(
        chat_payload(workspace, server_id="server-two", slug="same")
    )
    assert request.extensions is not None
    assert second_request.extensions is not None
    servers = (
        request.extensions.mcp_servers[0],
        second_request.extensions.mcp_servers[0],
    )
    from skills import freeze_extensions

    frozen_one = freeze_extensions(request.extensions)
    frozen_two = freeze_extensions(second_request.extensions)
    assert frozen_one is not None and frozen_two is not None
    try:
        registry, degraded = await host.build_tool_registry(
            (frozen_one.mcp_servers[0], frozen_two.mcp_servers[0]),
            str(workspace),
        )
        assert degraded == []
        cwd_names = [name for name in registry if "current_directory" in name]
        assert len(cwd_names) == 2
        assert all(name.rsplit("__", 1)[-1] != "directory" for name in cwd_names)

        binding = registry[cwd_names[0]]
        server = next(item for item in servers if item.id == binding.server_id)
        frozen_server = (
            frozen_one.mcp_servers[0]
            if frozen_one.mcp_servers[0].id == server.id
            else frozen_two.mcp_servers[0]
        )
        result = await host.call_tool(frozen_server, binding, {}, str(workspace))
        assert result["ok"] is True
        assert str(workspace.resolve()) in json.dumps(result["content"])

        page = await host.capabilities("server-one", "tool", cursor=None, limit=1)
        assert len(page["items"]) == 1
        assert page["nextCursor"] is not None
        next_page = await host.capabilities(
            "server-one", "tool", cursor=page["nextCursor"], limit=1
        )
        assert len(next_page["items"]) == 1
    finally:
        await host.close()


@pytest.mark.parametrize(
    ("mode", "read_only", "destructive", "expected"),
    [
        ("ask", True, False, "ask"),
        ("auto", True, False, "allow"),
        ("auto", False, False, "ask"),
        ("yolo", False, False, "allow"),
        ("yolo", True, True, "ask"),
    ],
)
def test_mcp_permission_matrix(
    mode: str,
    read_only: bool,
    destructive: bool,
    expected: str,
) -> None:
    result = decide_mcp_tool_permission(
        tool_name="mcp__fixture__echo",
        subject="mcp:server-one:echo",
        mode=mode,  # type: ignore[arg-type]
        rules=[],
        read_only=read_only,
        destructive=destructive,
    )
    assert result.decision == expected


def test_mcp_user_deny_precedes_yolo() -> None:
    rule = PermissionRuleInternalIn.model_validate(
        {
            "scope": "workspace",
            "workspacePath": None,
            "toolName": "mcp__fixture__echo",
            "subject": "mcp:server-one:echo",
            "matchType": "literal",
            "decision": "deny",
        }
    )
    result = decide_mcp_tool_permission(
        tool_name="mcp__fixture__echo",
        subject="mcp:server-one:echo",
        mode="yolo",
        rules=[rule],
        read_only=True,
        destructive=False,
    )
    assert result.decision == "deny"


async def test_agent_executes_mcp_and_public_events_are_redacted(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = McpGateway()
    runtime = AgentRuntime(gateway, mcp_host=McpHost(timeout_seconds=3))  # type: ignore[arg-type]
    request = ChatStreamInternalIn.model_validate(chat_payload(workspace))
    events = [event async for event in runtime.stream(request)]
    try:
        payloads = [payload for _, payload in events]
        started = next(
            item for item in payloads if item.get("kind") == "tool_call_started"
        )
        done = next(item for item in payloads if item.get("kind") == "tool_call_done")
        assert started["provider"] == "mcp"
        assert started["mcpServerId"] == "server-one"
        assert done["provider"] == "mcp"
        system_context = "\n".join(
            str(message.content)
            for message in gateway.messages[0]
            if isinstance(message, SystemMessage)
        )
        assert "当前 run 已注入的 MCP 扩展目录" in system_context
        assert "serverName=Fixture Server" in system_context
        assert "tool=mcp__fixture__current_directory" in system_context
        tool_description = next(
            tool["function"]["description"]
            for tool in gateway.tools[0]
            if tool["function"]["name"] == "mcp__fixture__current_directory"
        )
        assert "来源 MCP: Fixture Server" in tool_description
        assert "原始工具名: current_directory" in tool_description
        public = json.dumps(events, ensure_ascii=False)
        assert str(workspace) not in public
        assert "not-for-public-output" not in public
        assert "provider-secret" not in public
        assert project_event(events[-1]) == (
            "done",
            {"status": "failed", "runId": "run-one"},
        )
        assert runtime._sessions == {}
    finally:
        await runtime.close()


async def test_management_api_requires_wrapper_and_supports_stdio_lifecycle(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    host = McpHost(timeout_seconds=3)
    app.dependency_overrides[get_mcp_host] = lambda: host
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            missing = await client.post(
                "/internal/v1/mcp/servers/server-one/probe",
                json=server_payload(),
            )
            assert missing.status_code == 422
            invalid = await client.post(
                "/internal/v1/mcp/servers/server-one/probe",
                json={
                    "server": server_payload(),
                    "workspaceId": "workspace-one",
                    "workspacePath": "relative",
                },
            )
            assert invalid.status_code == 400
            assert invalid.json()["detail"]["code"] == "mcp_workspace_invalid"

            http_no_workspace = await client.post(
                "/internal/v1/mcp/servers/different-server/probe",
                json=management_payload(workspace, transport="streamable_http"),
            )
            assert http_no_workspace.status_code == 400
            assert http_no_workspace.json()["detail"]["code"] == "mcp_protocol_error"

            http_with_workspace = management_payload(
                workspace,
                transport="streamable_http",
            )
            http_with_workspace["workspaceId"] = "workspace-one"
            http_with_workspace["workspacePath"] = str(workspace)
            rejected_http_context = await client.post(
                "/internal/v1/mcp/servers/server-one/probe",
                json=http_with_workspace,
            )
            assert rejected_http_context.status_code == 422

            probe = await client.post(
                "/internal/v1/mcp/servers/server-one/probe",
                json=management_payload(workspace),
            )
            assert probe.status_code == 200
            assert probe.json()["runtimeStatus"] == "connected"
            capabilities = await client.post(
                "/internal/v1/mcp/servers/server-one/capabilities/query",
                params={"type": "tool", "limit": 1},
                json=management_payload(workspace),
            )
            assert capabilities.status_code == 200
            assert len(capabilities.json()["items"]) == 1
            deleted = await client.delete(
                "/internal/v1/mcp/servers/server-one/connection"
            )
            assert deleted.status_code == 204
            assert host._connections == {}
    finally:
        app.dependency_overrides.clear()
        await host.close()


async def test_http_mcp_is_global_without_workspace_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_runtime_module, "http_session", fake_stdio_session)
    server = McpServerRuntimeInternalIn.model_validate(
        server_payload(transport="streamable_http")
    )
    host = McpHost()

    async def fake_list(
        _connection: Any,
        capability_type: str,
        *,
        refresh: bool,
    ) -> tuple[McpCapability, ...]:
        assert capability_type == "tool"
        assert refresh is True
        return (
            McpCapability(
                id="tool-one",
                name="echo",
                description="safe",
                type="tool",
                input_schema={"type": "object"},
                original_name="echo",
                schema_sha256="d" * 64,
            ),
        )

    monkeypatch.setattr(host, "_list", fake_list)
    try:
        first = await host.ensure_connection(server)
        second = await host.ensure_connection(server, "/ignored", "ignored")
        assert first is second
        assert first.workspace is None
        assert first.workspace_id is None

        from skills import freeze_extensions

        request = ChatStreamInternalIn.model_validate(
            chat_payload(Path("/unused"), transport="streamable_http")
        )
        snapshot = freeze_extensions(request.extensions)
        assert snapshot is not None
        registry, degraded = await host.build_tool_registry(
            snapshot.mcp_servers,
            None,
        )
        assert degraded == []
        assert set(registry) == {"mcp__fixture__echo"}
    finally:
        await host.close()


async def test_stdio_connections_are_isolated_by_run_workspace(
    tmp_path: Path,
) -> None:
    workspace_a = tmp_path / "workspace-a"
    workspace_b = tmp_path / "workspace-b"
    workspace_a.mkdir()
    workspace_b.mkdir()
    server = McpServerRuntimeInternalIn.model_validate(server_payload())
    host = McpHost(timeout_seconds=3)
    try:
        connection_a = await host.ensure_connection(
            server,
            str(workspace_a),
            "workspace-a",
        )
        connection_b = await host.ensure_connection(
            server,
            str(workspace_b),
            "workspace-b",
        )

        assert connection_a is not connection_b
        assert connection_a.workspace == workspace_a.resolve()
        assert connection_b.workspace == workspace_b.resolve()
        assert connection_a.workspace_id == "workspace-a"
        assert connection_b.workspace_id == "workspace-b"
        assert len(host._connections) == 2
    finally:
        await host.close()


async def test_stdio_without_workspace_degrades_and_chat_continues(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "unused-workspace"
    request_body = chat_payload(workspace)
    request_body.pop("workspacePath")
    request_body.pop("workspacePlatform")
    request_body["messages"] = [{"role": "user", "content": "解释 pytest 的作用。"}]
    request = ChatStreamInternalIn.model_validate(request_body)
    gateway = McpGateway()
    gateway.round = 1
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        mcp_host=McpHost(timeout_seconds=3),
    )
    try:
        events = [event async for event in runtime.stream(request)]
        degraded = next(
            payload
            for _, payload in events
            if payload.get("kind") == "mcp_server_degraded"
        )
        assert degraded["code"] == "mcp_workspace_required"
        assert degraded["retryable"] is False
        assert project_event(events[-1]) == (
            "done",
            {"status": "completed", "runId": "run-one"},
        )
        assert all(
            not any(tool["function"]["name"].startswith("mcp__") for tool in tools)
            for tools in gateway.tools
        )
    finally:
        await runtime.close()


async def test_schema_change_fails_closed(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    request = ChatStreamInternalIn.model_validate(chat_payload(workspace))
    from skills import freeze_extensions

    snapshot = freeze_extensions(request.extensions)
    assert snapshot is not None
    host = McpHost(timeout_seconds=3)
    try:
        registry, _ = await host.build_tool_registry(
            snapshot.mcp_servers,
            str(workspace),
        )
        binding = next(iter(registry.values()))
        changed = binding.__class__(**{**binding.__dict__, "schema_sha256": "f" * 64})
        with pytest.raises(McpRuntimeError) as captured:
            await host.call_tool(snapshot.mcp_servers[0], changed, {}, str(workspace))
        assert captured.value.code == "mcp_schema_changed"
    finally:
        await host.close()


async def test_concurrent_connection_is_singleton_and_idle_cleanup_closes_it(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    server = McpServerRuntimeInternalIn.model_validate(server_payload())
    host = McpHost(timeout_seconds=3, idle_seconds=60)
    try:
        first, second = await asyncio.gather(
            host.ensure_connection(server, str(workspace)),
            host.ensure_connection(server, str(workspace)),
        )
        assert first is second
        first.last_used = 0
        await host.cleanup_idle()
        assert host._connections == {}
        assert first.task is not None and first.task.done()
    finally:
        await host.close()


async def test_malformed_stdio_is_degraded_without_private_diagnostics(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    payload = server_payload()
    payload["stdio"]["args"] = [
        str(Path(__file__).parents[1] / "mcp_spike.py"),
        "malformed",
    ]
    server = McpServerRuntimeInternalIn.model_validate(payload)
    host = McpHost(timeout_seconds=1)
    try:
        with pytest.raises(McpRuntimeError) as captured:
            await host.probe(server, str(workspace))
        assert captured.value.code in {"mcp_protocol_error", "mcp_runtime_unavailable"}
        assert str(workspace) not in str(captured.value)
        assert "not-for-public-output" not in str(captured.value)
    finally:
        await host.close()


async def test_mcp_stream_aclose_releases_run_snapshot_and_run_id_is_reusable(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    gateway = McpGateway()
    runtime = AgentRuntime(gateway, mcp_host=McpHost(timeout_seconds=3))  # type: ignore[arg-type]
    request = ChatStreamInternalIn.model_validate(chat_payload(workspace))
    stream = runtime.stream(request)
    assert (await anext(stream))[0] == "message"
    assert (await anext(stream))[1]["kind"] == "run_status"
    assert (await anext(stream))[1]["kind"] == "agent_loop_state"
    assert (await anext(stream))[1]["kind"] == "tool_call_started"
    await cast(Any, stream).aclose()
    assert runtime._sessions == {}

    events = [event async for event in runtime.stream(request)]
    try:
        assert events[-1][0] == "done"
        assert runtime._sessions == {}
    finally:
        await runtime.close()


def test_mcp_display_args_only_expose_structure_and_types() -> None:
    class PrivateValue:
        def __str__(self) -> str:
            return "private-object-value"

    secrets = {
        "private-token-value",
        "/Users/private/workspace/secret.txt",
        r"C:\Users\private\secret.txt",
        r"\\server\share\secret.txt",
        "private-object-value",
        "private-bytes-value",
        "x" * 4096,
        "ghp_A1B2C3D4E5F6",
        "ordinaryOpaqueKey",
        "nestedCredentialKey",
    }
    projected = McpHost.safe_display_args(
        {
            "opaqueTopOne": "private-token-value",
            "opaqueTopTwo": "/Users/private/workspace/secret.txt",
            "opaqueTopThree": r"C:\Users\private\secret.txt",
            "opaqueTopFour": r"\\server\share\secret.txt",
            "opaqueTopFive": {
                "opaqueNestedList": [
                    "x" * 4096,
                    {
                        "ghp_A1B2C3D4E5F6": PrivateValue(),
                        "ordinaryOpaqueKey": "hidden",
                    },
                ],
                "nestedCredentialKey": "hidden",
            },
            "opaqueTopSix": b"private-bytes-value",
            "api_key": "private-token-value",
            12345: "non-string-key-value",
        }
    )
    encoded = json.dumps(projected, ensure_ascii=False)
    assert projected["type"] == "object"
    assert projected["count"] == 8
    assert '"type": "string"' in encoded
    assert '"type": "array"' in encoded
    assert '"type": "bytes"' in encoded
    assert "api_key" not in encoded
    assert all(secret not in encoded for secret in secrets)
    assert all(
        original not in encoded
        for original in {
            "opaqueTopOne",
            "opaqueTopTwo",
            "opaqueTopThree",
            "opaqueTopFour",
            "opaqueTopFive",
            "opaqueTopSix",
            "opaqueNestedList",
            "api_key",
        }
    )
    assert {field["name"] for field in projected["fields"]} == {
        f"field{index}" for index in range(1, 9)
    }


@pytest.mark.parametrize("tool_name", ["mcp_read_resource", "mcp_get_prompt"])
def test_mcp_resource_and_prompt_args_never_expose_dynamic_keys(
    tool_name: str,
) -> None:
    secret_key = "ghp_RESOURCE_PROMPT_SECRET"
    projected = AgentRuntime._public_tool_args(
        ToolCall(
            id="call-internal-mcp",
            name=tool_name,
            args={
                secret_key: "hidden",
                "metadata": [{"ordinaryOpaqueKey": "hidden"}],
            },
        )
    )
    encoded = json.dumps(projected, ensure_ascii=False)
    assert secret_key not in encoded
    assert "metadata" not in encoded
    assert "ordinaryOpaqueKey" not in encoded
    assert '"name": "field1"' in encoded


async def test_cancelled_invoker_does_not_cancel_shared_actor_or_queued_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_runtime_module, "stdio_session", fake_stdio_session)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    server = McpServerRuntimeInternalIn.model_validate(server_payload())
    host = McpHost()
    connection = await host.ensure_connection(server, str(workspace))
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow(_: Any) -> str:
        started.set()
        await release.wait()
        return "first"

    async def queued(_: Any) -> str:
        return "second"

    first = asyncio.create_task(connection.invoke(slow))
    await started.wait()
    second = asyncio.create_task(connection.invoke(queued))
    await wait_until(lambda: connection.queue.qsize() == 1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert connection.state == "open"
    assert connection.task is not None and not connection.task.done()

    release.set()
    assert await asyncio.wait_for(second, timeout=1) == "second"
    assert await connection.invoke(queued) == "second"
    await host.close()


@pytest.mark.parametrize("operation", ["delete", "shutdown"])
async def test_close_operations_fail_active_and_queued_requests_without_hanging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    monkeypatch.setattr(mcp_runtime_module, "stdio_session", fake_stdio_session)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    server = McpServerRuntimeInternalIn.model_validate(server_payload())
    host = McpHost()
    connection = await host.ensure_connection(server, str(workspace))
    started = asyncio.Event()
    never_release = asyncio.Event()

    async def slow(_: Any) -> str:
        started.set()
        await never_release.wait()
        return "unreachable"

    async def queued(_: Any) -> str:
        return "unreachable"

    active = asyncio.create_task(connection.invoke(slow))
    await started.wait()
    waiting = asyncio.create_task(connection.invoke(queued))
    await wait_until(lambda: connection.queue.qsize() == 1)
    closer = (
        asyncio.create_task(host.delete(server.id))
        if operation == "delete"
        else asyncio.create_task(host.close())
    )
    await wait_until(lambda: connection.state != "open")
    results = await asyncio.wait_for(
        asyncio.gather(active, waiting, return_exceptions=True),
        timeout=1,
    )
    await closer
    assert all(isinstance(item, McpRuntimeError) for item in results)
    assert connection.state == "closed"
    with pytest.raises(McpRuntimeError):
        await connection.invoke(queued)
    await host.close()


async def test_revision_replacement_fails_old_queue_and_opens_new_actor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_runtime_module, "stdio_session", fake_stdio_session)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    first_server = McpServerRuntimeInternalIn.model_validate(server_payload())
    second_server = McpServerRuntimeInternalIn.model_validate(
        server_payload(revision=2)
    )
    host = McpHost()
    old = await host.ensure_connection(first_server, str(workspace))
    started = asyncio.Event()
    never_release = asyncio.Event()

    async def slow(_: Any) -> str:
        started.set()
        await never_release.wait()
        return "unreachable"

    async def queued(_: Any) -> str:
        return "queued"

    active = asyncio.create_task(old.invoke(slow))
    await started.wait()
    waiting = asyncio.create_task(old.invoke(queued))
    await wait_until(lambda: old.queue.qsize() == 1)
    replacing = asyncio.create_task(
        host.ensure_connection(second_server, str(workspace))
    )
    await wait_until(lambda: old.state != "open")
    results = await asyncio.wait_for(
        asyncio.gather(active, waiting, return_exceptions=True),
        timeout=1,
    )
    new = await replacing
    assert all(isinstance(item, McpRuntimeError) for item in results)
    assert old.state == "closed"
    assert new is not old
    assert new.state == "open"
    assert await new.invoke(queued) == "queued"
    await host.close()


async def test_connection_close_is_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_runtime_module, "stdio_session", fake_stdio_session)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    server = McpServerRuntimeInternalIn.model_validate(server_payload())
    host = McpHost()
    connection = await host.ensure_connection(server, str(workspace))
    await asyncio.gather(*(connection.close() for _ in range(5)))
    await connection.close()
    assert connection.state == "closed"
    assert connection.task is not None and connection.task.done()
    await host.close()


async def test_management_validation_never_echoes_private_input_or_logs(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    secret = "private-management-secret"
    absolute_path = f"/Users/private/Documents/{secret}.txt"
    base = management_payload(workspace)
    invalid_payloads: list[dict[str, Any]] = []

    invalid_env = management_payload(workspace)
    invalid_env["server"]["stdio"]["env"] = {"BAD-NAME": secret}
    invalid_payloads.append(invalid_env)

    invalid_command = management_payload(workspace)
    invalid_command["server"]["stdio"]["command"] = ""
    invalid_command["server"]["stdio"]["args"] = [absolute_path]
    invalid_payloads.append(invalid_command)

    invalid_headers = management_payload(workspace)
    invalid_headers["server"] = {
        **server_payload(),
        "transport": "streamable_http",
        "stdio": None,
        "http": {
            "url": "https://example.invalid/mcp",
            "headers": {"X-Private": [secret]},
        },
    }
    invalid_payloads.append(invalid_headers)

    invalid_url = management_payload(workspace)
    invalid_url["server"] = {
        **server_payload(),
        "transport": "streamable_http",
        "stdio": None,
        "http": {
            "url": f"https://example.invalid/{secret}" + "x" * 8192,
            "headers": {},
        },
    }
    invalid_payloads.append(invalid_url)

    invalid_workspace = management_payload(workspace)
    invalid_workspace["workspacePath"] = {"path": absolute_path}
    invalid_payloads.append(invalid_workspace)

    invalid_extra = {**base, "unexpected": f"{secret}:{absolute_path}"}
    invalid_payloads.append(invalid_extra)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for payload in invalid_payloads:
            response = await client.post(
                "/internal/v1/mcp/servers/server-one/probe",
                json=payload,
            )
            assert response.status_code == 422
            assert response.json() == {
                "detail": {
                    "code": "mcp_protocol_error",
                    "message": "MCP 管理请求参数无效。",
                }
            }
            public = response.text + caplog.text
            assert secret not in public
            assert absolute_path not in public
            assert "BAD-NAME" not in public


async def test_mcp_public_events_never_include_raw_argument_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    secret = "ordinary-provider-secret"
    secret_key = "ghp_PUBLIC_EVENT_SECRET"
    gateway = McpArgsGateway(
        {
            "value": secret,
            secret_key: "hidden",
            "metadata": [{"ordinaryOpaqueKey": "hidden"}],
        }
    )
    runtime = AgentRuntime(gateway, mcp_host=McpHost(timeout_seconds=3))  # type: ignore[arg-type]
    payload = chat_payload(workspace)
    payload["toolApprovalMode"] = "ask"
    request = ChatStreamInternalIn.model_validate(payload)
    initial = [event async for event in runtime.stream(request)]
    approval = next(
        item for _, item in initial if item.get("kind") == "approval_requested"
    )

    async def fail_safely(*_: Any, **__: Any) -> dict[str, Any]:
        raise McpRuntimeError("mcp_timeout", 504)

    monkeypatch.setattr(runtime.mcp, "call_tool", fail_safely)
    runtime.resolve_approval(
        "run-one",
        approval["approvalId"],
        ApprovalDecisionInternalIn.model_validate(
            {"decision": "approved", "decisionScope": "once"}
        ),
    )
    resumed = [event async for event in runtime.resume("run-one")]
    events = [*initial, *resumed]
    public = json.dumps(events, ensure_ascii=False)
    try:
        assert secret not in public
        assert secret_key not in public
        assert "ordinaryOpaqueKey" not in public
        assert "metadata" not in public
        assert '"value": "ordinary-provider-secret"' not in public
        assert '"name": "field1"' in public
        for _, event_payload in events:
            frame = json.dumps(event_payload, ensure_ascii=False)
            assert secret not in frame
            assert secret_key not in frame
            assert "ordinaryOpaqueKey" not in frame
            assert "metadata" not in frame
        kinds = {item.get("kind") for _, item in events if isinstance(item, dict)}
        assert {
            "tool_call_started",
            "approval_requested",
            "approval_resolved",
            "tool_step_failed",
            "tool_call_done",
        }.issubset(kinds)
    finally:
        await runtime.close()
