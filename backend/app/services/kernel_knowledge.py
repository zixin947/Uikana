"""A turn-scoped Streamable HTTP MCP server over the existing local RAG index."""

from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request

from app.dependencies import get_ai_service_client
from app.services.ai_client import AiServiceError
from app.services.kernel_runtime import get_kernel_runtime

knowledge = FastMCP(
    "Uikana 知识库",
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=["127.0.0.1:*", "[::1]:*"],
    ),
)


@knowledge.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
async def search_knowledge(query: str, ctx: Context[Any, Any, Request]) -> str:
    """检索当前会话可访问的本地知识索引，返回带来源的资料片段。"""
    request = ctx.request_context.request
    if request is None:
        raise ValueError("知识库请求缺少会话授权。")
    from app.dependencies import get_store

    runtime = get_kernel_runtime(get_store())
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    lease = runtime.leases.get(token) if scheme.lower() == "bearer" else None
    if (
        lease is None
        or lease.rag is None
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or "origin" in request.headers
    ):
        raise ValueError("知识库请求缺少会话授权。")
    query = query.strip()
    if not query or len(query) > 4096:
        raise ValueError("查询应在 1 至 4096 字符之间。")
    try:
        result = await get_ai_service_client().search_rag({**lease.rag, "query": query})
    except AiServiceError as error:
        raise ValueError("当前知识索引暂不可用。") from error
    context = result.get("context")
    return context if isinstance(context, str) and context else "未找到匹配资料。"


knowledge_app = knowledge.streamable_http_app()
