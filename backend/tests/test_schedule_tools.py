import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest
from mcp.server.fastmcp import Context

from app.errors import ApiError
from app.schemas.agent_runtime import AgentRunOut
from app.schemas.conversations import ConversationCreateIn, FolderCreateIn
from app.services import organizer_tools as tools
from app.services.automations import AutomationService, _services
from app.services.calendar import CalendarService
from app.services.chat_history import ChatHistoryService
from app.services.kernel_runtime import _ORGANIZER_TOOLS, KernelTurn
from app.services.organizer import TodoService
from app.services.settings import SettingsFile, SettingsService
from app.store import LocalStore, now_ms

pytestmark = pytest.mark.anyio
ctx = cast(Context[Any, Any, Any], None)


class NoSecret:
    async def get(self) -> str | None:
        return None


@pytest.fixture
async def project(local_store: LocalStore) -> str:
    history = ChatHistoryService(local_store)
    folder = await history.create_folder(FolderCreateIn(name="示例项目"))
    await history.create_conversation(
        ConversationCreateIn(id="conv", title="会话", folderId=folder.id)
    )
    return folder.id


@pytest.fixture
def turn(
    local_store: LocalStore, monkeypatch: pytest.MonkeyPatch
) -> Iterator[KernelTurn]:
    stamp = now_ms()
    active = KernelTurn(
        AgentRunOut(
            id=uuid4(),
            conversationId="conv",
            triggerMessageId=None,
            status="running",
            workspacePath="",
            workspacePlatform="macos",
            toolApprovalMode="auto",
            model="test",
            failureReason=None,
            interruptedReason=None,
            createdAt=stamp,
            updatedAt=stamp,
            startedAt=stamp,
            finishedAt=None,
        ),
        mode_ready=True,
    )
    monkeypatch.setattr(
        tools, "_authorize", lambda _ctx: (TodoService(local_store), active)
    )
    settings = SettingsService(
        local_store.data_dir / "settings.json",
        NoSecret(),
        SettingsFile(baseUrl="https://example.test/v1", model="base-model"),
        None,
    )
    monkeypatch.setattr("app.dependencies.get_settings_service", lambda: settings)
    _services[id(local_store)] = AutomationService(local_store)
    yield active
    _services.pop(id(local_store))


def tomorrow(clock: str) -> str:
    return f"{datetime.now() + timedelta(days=1):%Y-%m-%d} {clock}"


async def test_registered_tools_match_permission_names() -> None:
    names = {tool.name for tool in await tools.organizer.list_tools()}
    assert names == _ORGANIZER_TOOLS - {"install_extension"}


async def test_agent_creates_and_updates_automation(
    turn: KernelTurn, project: str, local_store: LocalStore
) -> None:
    created = json.loads(
        await tools.create_automation(
            ctx,
            "日报",
            "汇总今天的提交",
            "weekly",
            time="18:30",
            weekdays=["fri", "mon"],
            # 与所选频率无关的参数不生效。
            day_of_month=3,
            max_runs=0,
        )
    )
    assert created["schedule"] == {
        "frequency": "weekly",
        "time": "18:30",
        "weekdays": ["mon", "fri"],
    }
    assert created["project_id"] == project
    assert created["enabled"] is True and created["next_run"]
    assert created["max_runs"] is None and created["model_id"] is None

    listed = json.loads(await tools.list_automations(ctx))
    assert [item["id"] for item in listed["automations"]] == [created["id"]]
    assert listed["current_project_id"] == project
    assert listed["models"] == [{"id": "default", "model": "base-model"}]

    updated = json.loads(
        await tools.update_automation(
            ctx, created["id"], time="08:00", model_id="default", project_id="none"
        )
    )
    assert updated["schedule"]["time"] == "08:00"
    assert updated["schedule"]["weekdays"] == ["mon", "fri"]
    assert (updated["model_id"], updated["project_id"]) == ("default", None)
    once = json.loads(
        await tools.update_automation(
            ctx,
            created["id"],
            frequency="once",
            run_at=tomorrow("09:30"),
            model_id="follow",
        )
    )
    assert once["next_run"].startswith(tomorrow("09:30"))
    assert once["model_id"] is None
    assert json.loads(await tools.get_automation(ctx, created["id"]))["prompt"]
    await tools.delete_automation(ctx, created["id"])
    assert json.loads(await tools.list_automations(ctx))["automations"] == []


@pytest.mark.parametrize(
    ("timing", "message"),
    [
        ({"frequency": "interval"}, "interval_minutes"),
        ({"frequency": "daily"}, "time"),
        ({"frequency": "weekly", "time": "09:00"}, "weekdays"),
        ({"frequency": "monthly", "time": "09:00"}, "day_of_month"),
        ({"frequency": "once"}, "run_at"),
        ({"frequency": "once", "run_at": "2020-01-01 09:00"}, "晚于当前时间"),
        ({"frequency": "once", "run_at": "明天九点"}, "YYYY-MM-DD"),
        (
            {"frequency": "interval", "interval_minutes": 5, "active_from": "09:00"},
            "active_until",
        ),
    ],
)
async def test_incomplete_schedule_is_rejected(
    turn: KernelTurn, project: str, timing: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        await tools.create_automation(ctx, "任务", "执行", **timing)


@pytest.mark.parametrize(
    ("weekdays", "days", "custom"),
    [
        (["mon", "tue", "wed", "thu", "fri"], "weekdays", []),
        (["sun", "sat"], "weekends", []),
        (["wed"], "custom", [2]),
        ([], "everyday", []),
    ],
)
async def test_run_days_use_the_page_options(
    turn: KernelTurn,
    project: str,
    local_store: LocalStore,
    weekdays: list[Any],
    days: str,
    custom: list[int],
) -> None:
    created = json.loads(
        await tools.create_automation(
            ctx, "任务", "执行", "daily", time="09:00", weekdays=weekdays
        )
    )
    assert created["schedule"].get("weekdays", []) == sorted(
        weekdays, key=["mon", "tue", "wed", "thu", "fri", "sat", "sun"].index
    )
    task = await AutomationService(local_store).get_task(created["id"])
    assert (task.schedule.days, task.schedule.custom_days) == (days, custom)


async def test_unattended_and_read_only_turns_are_limited(
    turn: KernelTurn, project: str
) -> None:
    task = json.loads(
        await tools.create_automation(
            ctx, "巡检", "检查", "interval", interval_minutes=30
        )
    )
    event = json.loads(
        await tools.create_calendar_event(ctx, "评审", tomorrow("10:00"))
    )
    turn.automation_id = task["id"]
    with pytest.raises(ValueError, match="不能再创建"):
        await tools.create_automation(ctx, "递归", "检查", "daily", time="09:00")
    with pytest.raises(ValueError, match="不能再启动"):
        await tools.run_automation_now(ctx, task["id"])
    with pytest.raises(ValueError, match="不能删除定时任务"):
        await tools.delete_automation(ctx, task["id"])
    with pytest.raises(ValueError, match="不能删除日程"):
        await tools.delete_calendar_event(ctx, event["id"])
    # 运行中的任务可以省略 id 调整自己。
    paused = json.loads(await tools.update_automation(ctx, enabled=False))
    assert (paused["id"], paused["enabled"]) == (task["id"], False)

    turn.automation_id = None
    turn.ancestors = ("parent",)
    with pytest.raises(ValueError, match="子会话"):
        await tools.delete_calendar_event(ctx, event["id"])
    turn.ancestors = ()
    turn.collaboration_mode = "plan"
    with pytest.raises(ValueError, match="仅可读取定时任务"):
        await tools.update_automation(ctx, task["id"], enabled=True)
    with pytest.raises(ValueError, match="仅可读取日程"):
        await tools.create_calendar_event(ctx, "新日程", tomorrow("10:00"))
    assert json.loads(await tools.list_calendar_events(ctx))["events"]


async def test_agent_manages_calendar_events(
    turn: KernelTurn, project: str, local_store: LocalStore
) -> None:
    created = json.loads(
        await tools.create_calendar_event(
            ctx, "站会", tomorrow("09:30"), repeat="daily", repeat_count=3
        )
    )
    assert created["end"].startswith(tomorrow("10:30"))
    assert created["reminder_minutes"] == 0
    listed = json.loads(await tools.list_calendar_events(ctx))
    assert len(listed["events"]) == 3
    second = listed["events"][1]["occurrence"]

    with pytest.raises(ValueError, match="scope"):
        await tools.update_calendar_event(ctx, created["id"], title="晨会")
    with pytest.raises(ValueError, match="occurrence"):
        await tools.update_calendar_event(
            ctx, created["id"], scope="this", title="晨会"
        )
    with pytest.raises(ApiError, match="不存在"):
        await tools.update_calendar_event(
            ctx,
            created["id"],
            scope="this",
            occurrence="2020-01-01 09:30",
            title="晨会",
        )
    moved = json.loads(
        await tools.update_calendar_event(
            ctx,
            created["id"],
            scope="this",
            occurrence=second,
            start=second[:10] + " 14:00",
            reminder_minutes=-1,
        )
    )
    assert moved["start"][11:16] == "14:00" and moved["end"][11:16] == "15:00"
    assert moved["reminder_minutes"] is None and "repeat" not in moved
    await tools.delete_calendar_event(ctx, created["id"], scope="all")
    assert json.loads(await tools.list_calendar_events(ctx))["events"] == []


async def test_all_day_events_use_inclusive_dates(
    turn: KernelTurn, project: str, local_store: LocalStore
) -> None:
    created = json.loads(
        await tools.create_calendar_event(
            ctx,
            "出差",
            "2027-03-01",
            end="2027-03-03",
            all_day=True,
            reminder_minutes=1440,
        )
    )
    assert (created["start"], created["end"]) == ("2027-03-01 周一", "2027-03-03 周三")
    assert created["reminder_minutes"] == 1440
    saved = await CalendarService(local_store).get_event(created["id"])
    assert saved.end == int(datetime(2027, 3, 4).timestamp() * 1000)
    # 全天日程以当天 9 点为准，提前一天即前一天 9 点。
    assert saved.reminder_minutes == 900
    timed = json.loads(
        await tools.update_calendar_event(
            ctx, created["id"], all_day=False, start="2027-03-01 13:00"
        )
    )
    assert timed["end"].startswith("2027-03-01 14:00")
    assert timed["reminder_minutes"] == 0
    with pytest.raises(ValueError, match="没有名为"):
        await tools.update_calendar_event(ctx, created["id"], group="不存在")
