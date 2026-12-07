import json
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request

from app.schemas.organizer import TodoIn, TodoPatch
from app.services.extension_installation import install_mcp, install_skill
from app.services.kernel_runtime import KernelTurn, get_kernel_runtime
from app.services.organizer import TodoService

ORGANIZER_MCP_PATH = "/internal/v1/kernel/organizer"
organizer = FastMCP(
    "Uikana Todos",
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=["127.0.0.1:*", "[::1]:*"]
    ),
)


def _authorize(ctx: Context[Any, Any, Request]) -> tuple[TodoService, KernelTurn]:
    from app.dependencies import get_store

    store = get_store()
    runtime = get_kernel_runtime(store)
    request = ctx.request_context.request
    if request is None:
        raise ValueError("缺少本轮本机工具授权。")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    lease = runtime.leases.get(token) if scheme.lower() == "bearer" else None
    turn = (
        runtime.active.get(lease.todo_run_id) if lease and lease.todo_run_id else None
    )
    if (
        turn is None
        or turn.chat_only
        or not turn.mode_ready
        or turn.cancelled.is_set()
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or "origin" in request.headers
    ):
        raise ValueError("本轮没有本机工具的访问权限。")
    return TodoService(store), turn


@organizer.tool(
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True
    )
)
async def list_todos(ctx: Context[Any, Any, Request], query: str = "") -> str:
    """查询本机待办事项，返回 id、标题、截止时间和完成状态。"""
    service, _ = _authorize(ctx)
    query = query.strip().casefold()[:200]
    items = [item for item in service.list() if query in item.title.casefold()][:30]
    return json.dumps(
        [item.model_dump(by_alias=True, exclude={"notes"}) for item in items],
        ensure_ascii=False,
    )


@organizer.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def save_todo(
    ctx: Context[Any, Any, Request],
    title: str | None = None,
    todo_id: str | None = None,
    completed: bool | None = None,
    due_at_ms: int | None = None,
    notes: str | None = None,
) -> str:
    """创建或更新本机待办。更新时传入现有待办 id，省略的字段保持原值。"""
    service, turn = _authorize(ctx)
    if turn.collaboration_mode == "plan" or turn.read_only:
        raise ValueError("本轮仅可读取待办事项。")
    fields = {
        name: value
        for name, value in (
            ("title", title),
            ("completed", completed),
            ("dueAt", due_at_ms),
            ("notes", notes),
        )
        if value is not None
    }
    if todo_id is None and not title:
        raise ValueError("请提供新待办的标题。")
    body = (
        TodoPatch.model_validate(fields) if todo_id else TodoIn.model_validate(fields)
    )
    saved = await service.save(body, todo_id)
    return saved.model_dump_json(by_alias=True)


@organizer.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def install_uikana_skill(ctx: Context[Any, Any, Request], source: str) -> str:
    """从工作区相对路径或 HTTPS 安装包注册 Skill，经用户确认后返回实际记录。"""
    service, turn = _authorize(ctx)
    return await install_skill(service.store, turn, source)


@organizer.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def install_uikana_mcp(
    ctx: Context[Any, Any, Request], name: str, slug: str, url: str
) -> str:
    """注册无需凭据的 HTTP MCP 服务。用户确认后返回注册记录，连接状态另行验证。"""
    service, turn = _authorize(ctx)
    return await install_mcp(service.store, turn, name, slug, url)


organizer_app = organizer.streamable_http_app()
