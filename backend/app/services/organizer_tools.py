import json
from typing import Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request

from app.schemas.automations import AutomationNotify, ScheduleKind
from app.schemas.calendar import EventScope
from app.schemas.organizer import TodoIn, TodoPatch
from app.services.automation_tools import AutomationTools, Weekday
from app.services.calendar_tools import CalendarTools, Repeat
from app.services.extension_installation import install_mcp, install_skill
from app.services.kernel_runtime import KernelTurn, get_kernel_runtime
from app.services.organizer import TodoService
from app.store import JsonObject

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


_READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
_DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)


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


@organizer.tool(annotations=_READ)
async def list_todos(ctx: Context[Any, Any, Request], query: str = "") -> str:
    """查询本机待办事项，返回 id、标题、截止时间和完成状态。"""
    service, _ = _authorize(ctx)
    query = query.strip().casefold()[:200]
    items = [item for item in service.list() if query in item.title.casefold()][:30]
    return json.dumps(
        [item.model_dump(by_alias=True, exclude={"notes"}) for item in items],
        ensure_ascii=False,
    )


@organizer.tool(annotations=_WRITE)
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


@organizer.tool(annotations=_WRITE)
async def install_uikana_skill(ctx: Context[Any, Any, Request], source: str) -> str:
    """从工作区相对路径或 HTTPS 安装包注册 Skill，经用户确认后返回实际记录。"""
    service, turn = _authorize(ctx)
    return await install_skill(service.store, turn, source)


@organizer.tool(annotations=_WRITE)
async def install_uikana_mcp(
    ctx: Context[Any, Any, Request], name: str, slug: str, url: str
) -> str:
    """注册无需凭据的 HTTP MCP 服务。用户确认后返回注册记录，连接状态另行验证。"""
    service, turn = _authorize(ctx)
    return await install_mcp(service.store, turn, name, slug, url)


def _automations(ctx: Context[Any, Any, Request]) -> AutomationTools:
    service, turn = _authorize(ctx)
    return AutomationTools(service.store, turn)


def _calendar(ctx: Context[Any, Any, Request]) -> CalendarTools:
    service, turn = _authorize(ctx)
    return CalendarTools(service.store, turn)


def _reply(value: JsonObject) -> str:
    return json.dumps(value, ensure_ascii=False)


@organizer.tool(annotations=_READ)
async def list_automations(ctx: Context[Any, Any, Request], query: str = "") -> str:
    """查询 Uikana 定时任务，同时返回当前时间，以及可用的项目和模型。"""
    return _reply(await _automations(ctx).search(query))


@organizer.tool(annotations=_READ)
async def get_automation(
    ctx: Context[Any, Any, Request], automation_id: str | None = None
) -> str:
    """读取一个定时任务的描述和最近运行记录。定时任务运行时省略 id 即当前任务。"""
    return _reply(await _automations(ctx).get(automation_id))


@organizer.tool(annotations=_WRITE)
async def create_automation(
    ctx: Context[Any, Any, Request],
    title: str,
    prompt: str,
    frequency: ScheduleKind,
    interval_minutes: int | None = None,
    time: str | None = None,
    weekdays: list[Weekday] | None = None,
    day_of_month: int | None = None,
    run_at: str | None = None,
    active_from: str | None = None,
    active_until: str | None = None,
    max_runs: int | None = None,
    project_id: str | None = None,
    model_id: str | None = None,
    notify: AutomationNotify = "always",
    enabled: bool = True,
) -> str:
    """创建 Uikana 定时任务。到时间后由 Agent 在新会话中无人值守地执行 prompt。

    适合能独立完成且需要反复或在将来执行的工作。
    只是到点提醒用户时，用 create_calendar_event。
    prompt 要写清目标、步骤和输出，执行时看不到当前会话。
    frequency 决定必填参数：interval 用 interval_minutes，daily 用 time，
    weekly 用 time 和 weekdays，monthly 用 time 和 day_of_month，once 用 run_at。
    time、active_from、active_until 为 HH:MM，run_at 为本机时间 YYYY-MM-DD HH:MM。
    interval 和 daily 可用 weekdays 限定运行日，
    interval 可用 active_from 和 active_until 限定时段。
    project_id 省略时使用当前项目，none 表示不归入项目，此时没有工作目录。
    model_id 取自 list_automations，省略时沿用模型设置。max_runs 为 0 或省略时不限次数。
    """
    return _reply(
        await _automations(ctx).create(
            title=title,
            prompt=prompt,
            frequency=frequency,
            interval_minutes=interval_minutes,
            time=time,
            weekdays=weekdays,
            day_of_month=day_of_month,
            run_at=run_at,
            active_from=active_from,
            active_until=active_until,
            max_runs=max_runs,
            project_id=project_id,
            model_id=model_id,
            notify=notify,
            enabled=enabled,
        )
    )


@organizer.tool(annotations=_WRITE)
async def update_automation(
    ctx: Context[Any, Any, Request],
    automation_id: str | None = None,
    title: str | None = None,
    prompt: str | None = None,
    frequency: ScheduleKind | None = None,
    interval_minutes: int | None = None,
    time: str | None = None,
    weekdays: list[Weekday] | None = None,
    day_of_month: int | None = None,
    run_at: str | None = None,
    active_from: str | None = None,
    active_until: str | None = None,
    max_runs: int | None = None,
    project_id: str | None = None,
    model_id: str | None = None,
    notify: AutomationNotify | None = None,
    enabled: bool | None = None,
) -> str:
    """修改定时任务，省略的字段保持原值，参数含义与 create_automation 相同。

    enabled 启用或暂停任务。max_runs 为 0 时取消次数上限，
    model_id 为 follow 时改回沿用模型设置，weekdays 为空列表时取消运行日限制，
    active_from 和 active_until 为空文本时取消时段限制。
    定时任务运行时省略 automation_id 即当前任务。
    """
    return _reply(
        await _automations(ctx).update(
            automation_id,
            title=title,
            prompt=prompt,
            frequency=frequency,
            interval_minutes=interval_minutes,
            time=time,
            weekdays=weekdays,
            day_of_month=day_of_month,
            run_at=run_at,
            active_from=active_from,
            active_until=active_until,
            max_runs=max_runs,
            project_id=project_id,
            model_id=model_id,
            notify=notify,
            enabled=enabled,
        )
    )


@organizer.tool(annotations=_DELETE)
async def delete_automation(ctx: Context[Any, Any, Request], automation_id: str) -> str:
    """删除定时任务及其运行记录，结果会话保留。只在用户明确要求删除时使用。"""
    return _reply(await _automations(ctx).delete(automation_id))


@organizer.tool(annotations=_WRITE)
async def run_automation_now(
    ctx: Context[Any, Any, Request], automation_id: str
) -> str:
    """立即运行一次定时任务。运行在后台进行，返回结果会话的 id。"""
    return _reply(await _automations(ctx).run(automation_id))


@organizer.tool(annotations=_READ)
async def list_calendar_events(
    ctx: Context[Any, Any, Request],
    start: str | None = None,
    end: str | None = None,
    query: str = "",
    limit: int = 50,
) -> str:
    """查询 Uikana 日程，同时返回当前时间和日程分组。

    时间为本机时间 YYYY-MM-DD HH:MM 或 YYYY-MM-DD，默认从今天起 30 天，limit 最大 100。
    重复日程的每一次单独列出，occurrence 用来指明是哪一次。
    """
    return _reply(await _calendar(ctx).search(start, end, query, limit))


@organizer.tool(annotations=_READ)
async def get_calendar_event(ctx: Context[Any, Any, Request], event_id: str) -> str:
    """读取一个日程的完整内容。"""
    return _reply(await _calendar(ctx).get(event_id))


@organizer.tool(annotations=_WRITE)
async def create_calendar_event(
    ctx: Context[Any, Any, Request],
    title: str,
    start: str,
    end: str | None = None,
    all_day: bool = False,
    notes: str = "",
    group: str | None = None,
    reminder_minutes: int | None = None,
    repeat: Repeat | None = None,
    repeat_interval: int | None = None,
    repeat_weekdays: list[Weekday] | None = None,
    repeat_until: str | None = None,
    repeat_count: int | None = None,
) -> str:
    """在 Uikana 日历中创建日程，到点会弹出系统通知。

    时间为本机时间 YYYY-MM-DD HH:MM，end 省略时为一小时。
    全天日程只写日期，end 为最后一天。group 为已有分组的名称。
    reminder_minutes 为提前几分钟提醒，省略时在开始时提醒，-1 表示不提醒。
    全天日程以当天 9 点为准计算提醒。
    repeat 设置重复，repeat_interval 为间隔几天、几周、几月或几年，
    repeat_until（日期）与 repeat_count（总次数）最多给一项，都省略时一直重复。
    """
    return _reply(
        await _calendar(ctx).create(
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            notes=notes,
            group=group,
            reminder_minutes=reminder_minutes,
            repeat=repeat,
            repeat_interval=repeat_interval,
            repeat_weekdays=repeat_weekdays,
            repeat_until=repeat_until,
            repeat_count=repeat_count,
        )
    )


@organizer.tool(annotations=_WRITE)
async def update_calendar_event(
    ctx: Context[Any, Any, Request],
    event_id: str,
    scope: EventScope | None = None,
    occurrence: str | None = None,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    all_day: bool | None = None,
    notes: str | None = None,
    group: str | None = None,
    reminder_minutes: int | None = None,
    repeat: Repeat | Literal["none"] | None = None,
    repeat_interval: int | None = None,
    repeat_weekdays: list[Weekday] | None = None,
    repeat_until: str | None = None,
    repeat_count: int | None = None,
) -> str:
    """修改日程，省略的字段保持原值，参数含义与 create_calendar_event 相同。

    重复日程需要 scope：this 仅此次，future 此次及以后，all 整个系列。
    this 和 future 还需要 occurrence，取自 list_calendar_events。
    只给 start 时保持原有时长。repeat 为 none 时取消重复，group 为 none 时移出分组。
    """
    return _reply(
        await _calendar(ctx).update(
            event_id,
            scope=scope,
            occurrence=occurrence,
            title=title,
            start=start,
            end=end,
            all_day=all_day,
            notes=notes,
            group=group,
            reminder_minutes=reminder_minutes,
            repeat=repeat,
            repeat_interval=repeat_interval,
            repeat_weekdays=repeat_weekdays,
            repeat_until=repeat_until,
            repeat_count=repeat_count,
        )
    )


@organizer.tool(annotations=_DELETE)
async def delete_calendar_event(
    ctx: Context[Any, Any, Request],
    event_id: str,
    scope: EventScope | None = None,
    occurrence: str | None = None,
) -> str:
    """删除日程。只在用户明确要求删除时使用。

    重复日程的 scope 和 occurrence 与 update_calendar_event 相同。
    """
    return _reply(await _calendar(ctx).delete(event_id, scope, occurrence))


organizer_app = organizer.streamable_http_app()
