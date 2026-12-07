"""On-demand MCP metadata inspection, separate from Kernel tool execution."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from app.schemas.mcp import (
    McpCapabilityItemOut,
    McpCapabilityPageOut,
    McpCapabilityType,
    McpProbeOut,
    McpServerManagementInternalIn,
)
from app.services.ai_client import AiServiceError
from app.services.kernel_extensions import mcp_server_spec
from app.services.network_proxy import NetworkProxy


class McpInventory:
    def __init__(self, network: NetworkProxy) -> None:
        self._network = network

    @asynccontextmanager
    async def connect(
        self,
        payload: McpServerManagementInternalIn,
    ) -> AsyncIterator[ClientSession]:
        spec = mcp_server_spec(payload.server)
        async with asyncio.timeout(15):
            if payload.server.http is not None:
                proxy = await self._network.route(payload.server.http.url)
                async with httpx.AsyncClient(
                    headers=payload.server.http.headers,
                    timeout=12,
                    trust_env=False,
                    proxy=proxy,
                    follow_redirects=False,
                ) as client:
                    async with streamable_http_client(
                        payload.server.http.url, http_client=client
                    ) as (read, write, _):
                        async with ClientSession(read, write) as session:
                            yield session
            else:
                assert (
                    payload.server.stdio is not None
                    and payload.workspace_path is not None
                )
                parameters = StdioServerParameters(
                    command=spec["command"],
                    args=spec["args"],
                    env=self._network.extension_environment(payload.server.stdio.env),
                    cwd=Path(payload.workspace_path),
                )
                # 外部 MCP 的 stderr 可能打印凭据或正文，不进入业务服务日志。
                with open("/dev/null", "w", encoding="utf-8") as errors:
                    async with stdio_client(parameters, errlog=errors) as (read, write):
                        async with ClientSession(read, write) as session:
                            yield session

    async def probe(
        self, server_id: str, payload: McpServerManagementInternalIn
    ) -> McpProbeOut:
        try:
            async with self.connect(payload) as session:
                handshake = await session.initialize()
                caps = handshake.capabilities
                return McpProbeOut(
                    serverId=server_id,
                    runtimeStatus="connected",
                    negotiatedProtocolVersion=str(handshake.protocolVersion),
                    toolCount=(
                        len((await session.list_tools()).tools) if caps.tools else 0
                    ),
                    resourceCount=(
                        len((await session.list_resources()).resources)
                        if caps.resources
                        else 0
                    ),
                    promptCount=(
                        len((await session.list_prompts()).prompts)
                        if caps.prompts
                        else 0
                    ),
                )
        except Exception:
            return McpProbeOut(
                serverId=server_id,
                runtimeStatus="degraded",
                errorCode="mcp_runtime_unavailable",
                message="MCP 服务连接失败。",
            )

    async def capabilities(
        self,
        payload: McpServerManagementInternalIn,
        *,
        cursor: str | None,
        limit: int,
        capability_type: McpCapabilityType,
    ) -> McpCapabilityPageOut:
        try:
            async with self.connect(payload) as session:
                caps = (await session.initialize()).capabilities
                rows: list[McpCapabilityItemOut] = []
                next_cursor = None
                if capability_type == "tool" and caps.tools:
                    tools = await session.list_tools(cursor=cursor)
                    next_cursor = tools.nextCursor
                    rows = [
                        McpCapabilityItemOut(
                            id=item.name,
                            name=item.name,
                            description=item.description or "",
                            type="tool",
                            inputSchema=item.inputSchema,
                        )
                        for item in tools.tools
                    ]
                elif capability_type == "resource" and caps.resources:
                    resources = await session.list_resources(cursor=cursor)
                    next_cursor = resources.nextCursor
                    rows = [
                        McpCapabilityItemOut(
                            id=str(item.uri),
                            name=item.name,
                            description=item.description or "",
                            type="resource",
                        )
                        for item in resources.resources
                    ]
                elif capability_type == "prompt" and caps.prompts:
                    prompts = await session.list_prompts(cursor=cursor)
                    next_cursor = prompts.nextCursor
                    rows = [
                        McpCapabilityItemOut(
                            id=item.name,
                            name=item.name,
                            description=item.description or "",
                            type="prompt",
                        )
                        for item in prompts.prompts
                    ]
                if len(rows) > limit:
                    raise AiServiceError(
                        "MCP 单页能力超过读取上限。", code="mcp_result_too_large"
                    )
                return McpCapabilityPageOut(items=rows, nextCursor=next_cursor)
        except AiServiceError:
            raise
        except Exception as error:
            raise AiServiceError(
                "MCP 服务连接失败。", code="mcp_runtime_unavailable"
            ) from error
