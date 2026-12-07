import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient

from app.schemas.automations import AutomationIn, AutomationSchedule
from app.services import automations as automations_module
from app.services.automation_schedule import next_run
from app.services.automations import AutomationService, TurnResult
from app.services.chat_history import ChatHistoryService
from app.store import LocalStore

pytestmark = pytest.mark.anyio

CST = timezone(timedelta(hours=8))


def at(day: int, hour: int, minute: int = 0) -> datetime:
    # 2026-12-07 是周一。
    return datetime(2026, 12, day, hour, minute, tzinfo=CST)


# ---- 日程 ----


async def test_calendar_event_crud_and_range(api_client: AsyncClient) -> None:
    start = int(at(8, 9).timestamp() * 1000)
    end = int(at(8, 10).timestamp() * 1000)
    async with api_client as client:
        group = await client.post(
            "/api/v1/calendar/groups", json={"name": " 工作 ", "color": "#3B82F6"}
        )
        created = await client.post(
            "/api/v1/calendar/events",
            json={
                "title": " 周会 ",
                "groupId": group.json()["id"],
                "start": start,
                "end": end,
            },
        )
        bad_range = await client.post(
            "/api/v1/calendar/events",
            json={"title": "错", "start": end, "end": start},
        )
        empty_title = await client.post(
            "/api/v1/calendar/events", json={"title": " ", "start": start, "end": end}
        )
        event_id = created.json()["id"]
        patched = await client.patch(
            f"/api/v1/calendar/events/{event_id}",
            json={"title": "周会（改）", "allDay": True, "notes": "带上周报"},
        )
        in_range = await client.get(
            "/api/v1/calendar/events", params={"start": start, "end": end}
        )
        out_of_range = await client.get(
            "/api/v1/calendar/events", params={"start": end, "end": end + 1000}
        )
        removed_group = await client.delete(
            f"/api/v1/calendar/groups/{group.json()['id']}"
        )
        after_group = await client.get("/api/v1/calendar/events")
        deleted = await client.delete(f"/api/v1/calendar/events/{event_id}")
        missing = await client.delete(f"/api/v1/calendar/events/{event_id}")

    assert group.json()["name"] == "工作"
    assert group.json()["color"] == "#3b82f6"
    assert created.json()["title"] == "周会"
    assert bad_range.status_code == 400
    assert empty_title.status_code == 400
    assert patched.json()["title"] == "周会（改）"
    assert patched.json()["allDay"] is True
    assert patched.json()["notes"] == "带上周报"
    assert [item["id"] for item in in_range.json()["items"]] == [event_id]
    assert out_of_range.json()["items"] == []
    assert removed_group.json() == {"ok": True}
    assert after_group.json()["items"][0]["groupId"] is None
    assert deleted.json() == {"ok": True}
    assert missing.status_code == 404


# ---- 调度时间 ----


def test_interval_respects_window_and_run_days() -> None:
    schedule = AutomationSchedule.model_validate(
        {
            "kind": "interval",
            "intervalMinutes": 30,
            "window": {"start": "09:00", "end": "18:00"},
            "days": "weekdays",
        }
    )
    assert next_run(schedule, at(7, 10)) == at(7, 10, 30)
    assert next_run(schedule, at(7, 7)) == at(7, 9)
    assert next_run(schedule, at(7, 17, 50)) == at(8, 9)
    # 周五傍晚之后跳过周末。
    assert next_run(schedule, at(11, 18)) == at(14, 9)


def test_daily_weekly_monthly_and_once() -> None:
    daily = AutomationSchedule.model_validate(
        {"kind": "daily", "time": "09:00", "days": "weekends"}
    )
    weekly = AutomationSchedule.model_validate(
        {"kind": "weekly", "time": "08:30", "weekdays": [2, 4]}
    )
    monthly = AutomationSchedule.model_validate(
        {"kind": "monthly", "time": "07:00", "dayOfMonth": 31}
    )
    once_at = int(at(9, 12).timestamp() * 1000)
    once = AutomationSchedule.model_validate({"kind": "once", "at": once_at})

    assert next_run(daily, at(7, 8)) == at(12, 9)
    assert next_run(weekly, at(9, 8)) == at(9, 8, 30)
    assert next_run(weekly, at(9, 9)) == at(11, 8, 30)
    assert next_run(monthly, at(7, 8)) == at(31, 7)
    assert next_run(monthly, at(31, 8)) == datetime(2027, 1, 31, 7, tzinfo=CST)
    assert next_run(once, at(7, 8)) == at(9, 12)
    assert next_run(once, at(7, 8), run_count=1) is None


# ---- 定时任务 ----


class FakeRunner:
    def __init__(self, result: TurnResult) -> None:
        self.result = result
        self.calls: list[tuple[str, str]] = []

    async def __call__(
        self,
        conversation_id: str,
        user_message_id: str,
        assistant_message_id: str,
        prompt: str,
    ) -> TurnResult:
        self.calls.append((conversation_id, prompt))
        return self.result


def install(store: LocalStore, runner: FakeRunner) -> AutomationService:
    service = AutomationService(store, runner=runner, clock=lambda: at(7, 10))
    automations_module._services[id(store)] = service
    return service


async def test_automation_crud_and_enable_rules(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    install(local_store, FakeRunner(TurnResult("好", "", "completed")))
    async with api_client as client:
        created = await client.post("/api/v1/automations", json={})
        task_id = created.json()["id"]
        blocked = await client.patch(
            f"/api/v1/automations/{task_id}", json={"enabled": True}
        )
        enabled = await client.patch(
            f"/api/v1/automations/{task_id}",
            json={
                "title": "日报",
                "prompt": "汇总今天的提交",
                "enabled": True,
                "schedule": {"kind": "daily", "time": "18:00"},
            },
        )
        disabled = await client.patch(
            f"/api/v1/automations/{task_id}", json={"enabled": False}
        )
        listed = await client.get("/api/v1/automations")
        deleted = await client.delete(f"/api/v1/automations/{task_id}")
        missing = await client.get(f"/api/v1/automations/{task_id}/runs")

    assert created.json()["enabled"] is False
    assert created.json()["title"] == "定时任务"
    assert blocked.status_code == 400
    assert enabled.json()["enabled"] is True
    assert enabled.json()["nextRunAt"] == int(at(7, 18).timestamp() * 1000)
    assert disabled.json()["nextRunAt"] is None
    assert [item["id"] for item in listed.json()["items"]] == [task_id]
    assert deleted.json() == {"ok": True}
    assert missing.status_code == 404


async def test_run_now_writes_result_conversation(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    runner = FakeRunner(TurnResult("今天有 3 个提交。", "先看 git log", "completed"))
    service = install(local_store, runner)
    async with api_client as client:
        folder = await client.post(
            "/api/v1/conversation-folders", json={"name": "项目"}
        )
        created = await client.post(
            "/api/v1/automations",
            json={
                "title": "日报",
                "prompt": "汇总今天的提交",
                "folderId": folder.json()["id"],
            },
        )
        task_id = created.json()["id"]
        run = await client.post(f"/api/v1/automations/{task_id}/run")
        await service.wait_idle()
        runs = await client.get(f"/api/v1/automations/{task_id}/runs")
        conversation_id = run.json()["conversationId"]
        messages = await client.get(f"/api/v1/conversations/{conversation_id}/messages")
        conversations = await client.get("/api/v1/conversations")
        task = await client.get("/api/v1/automations")

    assert run.json()["status"] == "running"
    assert runner.calls == [(conversation_id, "汇总今天的提交")]
    assert runs.json()["items"][0]["status"] == "completed"
    assert runs.json()["items"][0]["finishedAt"] is not None
    items = messages.json()["messages"]
    assert [(item["role"], item["content"]) for item in items] == [
        ("user", "汇总今天的提交"),
        ("assistant", "今天有 3 个提交。"),
    ]
    assert items[1]["thinking"] == "先看 git log"
    conversation = next(
        item
        for item in conversations.json()["conversations"]
        if item["id"] == conversation_id
    )
    assert conversation["folderId"] == folder.json()["id"]
    assert conversation["title"] == "日报 · 12/07 10:00"
    record = task.json()["items"][0]
    assert record["runCount"] == 1
    assert record["lastStatus"] == "completed"
    assert record["running"] is False


async def test_tick_runs_due_tasks_and_stops_at_limit(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    runner = FakeRunner(TurnResult("", "", "failed", "模型不可用"))
    service = install(local_store, runner)
    async with api_client as client:
        created = await client.post(
            "/api/v1/automations",
            json={
                "title": "巡检",
                "prompt": "检查服务",
                "enabled": True,
                "maxRuns": 1,
                "schedule": {"kind": "interval", "intervalMinutes": 5},
            },
        )
    task_id = created.json()["id"]
    # 到期前不触发。
    assert await service.tick() == []
    async with local_store.transaction():
        items = local_store.read_items(automations_module.TASKS_INDEX)
        items[0]["nextRunAt"] = 0
        local_store.write_items(automations_module.TASKS_INDEX, items)

    started = await service.tick()
    await service.wait_idle()
    history = ChatHistoryService(local_store)
    task = await service.get_task(task_id)
    runs = await service.list_runs(task_id)
    messages = await history.list_messages(started[0].conversation_id)

    assert len(started) == 1
    assert task.enabled is False
    assert task.next_run_at is None
    assert task.last_status == "failed"
    assert runs.items[0].error == "模型不可用"
    assert messages.messages[-1].content == "定时任务未完成：模型不可用"
    assert await service.tick() == []


async def test_run_now_requires_prompt(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    install(local_store, FakeRunner(TurnResult("", "", "completed")))
    async with api_client as client:
        created = await client.post("/api/v1/automations", json={"title": "空"})
        run = await client.post(f"/api/v1/automations/{created.json()['id']}/run")
    assert run.status_code == 400
    assert run.json()["code"] == "automation_prompt_required"


class HangingRunner(FakeRunner):
    """模拟一直没有结束的内核回合。"""

    def __init__(self) -> None:
        super().__init__(TurnResult("", "", "completed"))
        self.entered = asyncio.Event()

    async def __call__(self, *args: str) -> TurnResult:
        self.entered.set()
        await asyncio.Event().wait()
        return self.result


async def test_restart_closes_runs_left_running(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    runner = HangingRunner()
    service = install(local_store, runner)
    async with api_client as client:
        created = await client.post(
            "/api/v1/automations", json={"title": "日报", "prompt": "汇总提交"}
        )
        task_id = created.json()["id"]
        run = (await client.post(f"/api/v1/automations/{task_id}/run")).json()
        await runner.entered.wait()

        # 新进程只看得到磁盘上的记录。
        restarted = install(local_store, FakeRunner(TurnResult("好", "", "completed")))
        await restarted.recover()
        await restarted.recover()
        task = await restarted.get_task(task_id)
        runs = await restarted.list_runs(task_id)
        messages = await ChatHistoryService(local_store).list_messages(
            run["conversationId"]
        )
        assert task.last_status == "cancelled" and task.running is False
        assert [item.status for item in runs.items] == ["cancelled"]
        assert runs.items[0].error == automations_module.INTERRUPTED
        assert runs.items[0].finished_at is not None
        assert [item.content for item in messages.messages] == [
            "汇总提交",
            f"定时任务未完成：{automations_module.INTERRUPTED}",
        ]

        again = await client.post(f"/api/v1/automations/{task_id}/run")
        await restarted.wait_idle()
        assert again.status_code == 200
        assert (await restarted.get_task(task_id)).last_status == "completed"
    await service.close()


@pytest.mark.parametrize("saved", [None, "completed"])
async def test_restart_repairs_task_status_without_a_running_run(
    local_store: LocalStore, saved: str | None
) -> None:
    service = install(local_store, FakeRunner(TurnResult("好", "", "completed")))
    task = await service.create_task(AutomationIn(title="日报", prompt="汇总提交"))
    if saved:
        await service.run_now(task.id)
        await service.wait_idle()
    async with local_store.transaction():
        items = local_store.read_items(automations_module.TASKS_INDEX)
        items[0]["lastStatus"] = "running"
        local_store.write_items(automations_module.TASKS_INDEX, items)

    await service.recover()

    assert (await service.get_task(task.id)).last_status == (saved or "cancelled")


async def test_close_saves_stopped_status(local_store: LocalStore) -> None:
    runner = HangingRunner()
    service = install(local_store, runner)
    task = await service.create_task(AutomationIn(title="日报", prompt="汇总提交"))
    await service.run_now(task.id)
    await runner.entered.wait()

    await service.close()

    saved = await service.get_task(task.id)
    assert saved.last_status == "cancelled" and saved.running is False
    assert (await service.list_runs(task.id)).items[0].status == "cancelled"
