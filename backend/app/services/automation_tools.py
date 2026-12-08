"""定时任务的 Agent 工具：参数整理与权限判断，存取仍由 AutomationService 完成。"""

from typing import Any, Literal

from app.schemas.automations import (
    AutomationIn,
    AutomationNotify,
    AutomationOut,
    AutomationSchedule,
    AutomationUpdateIn,
    ScheduleKind,
)
from app.services.automations import get_automation_service
from app.services.chat_history import FOLDERS_INDEX, ChatHistoryService
from app.services.kernel_runtime import KernelTurn
from app.services.local_time import format_local, format_optional, parse_local
from app.services.model_channels import ModelChannels
from app.store import JsonObject, LocalStore, now_ms

Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAYS: tuple[Weekday, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# 与定时任务页的“工作日”“周末”选项对应。
NAMED_DAYS = {"weekdays": [0, 1, 2, 3, 4], "weekends": [5, 6]}
NO_PROJECT = "none"


def weekday_numbers(names: list[Weekday]) -> list[int]:
    return sorted({WEEKDAYS.index(name) for name in names})


def weekday_names(numbers: list[int]) -> list[Weekday]:
    return [WEEKDAYS[number] for number in numbers]


def require_writable(turn: KernelTurn, subject: str) -> None:
    if turn.collaboration_mode == "plan" or turn.read_only:
        raise ValueError(f"本轮仅可读取{subject}。")


def require_deletable(turn: KernelTurn, subject: str) -> None:
    require_writable(turn, subject)
    if turn.automation_id is not None or turn.ancestors:
        raise ValueError(f"定时任务和子会话中不能删除{subject}，请在普通会话中操作。")


def build_schedule(
    base: AutomationSchedule | None,
    *,
    frequency: ScheduleKind | None,
    interval_minutes: int | None,
    time: str | None,
    weekdays: list[Weekday] | None,
    day_of_month: int | None,
    run_at: str | None,
    active_from: str | None,
    active_until: str | None,
) -> AutomationSchedule:
    """合并工具参数与现有频率。更换频率类型时，新类型需要的参数必须给全。"""
    kind = frequency or (base.kind if base else None)
    if kind is None:
        raise ValueError("请提供 frequency。")
    kept = base if base is not None and base.kind == kind else None
    values: JsonObject = kept.model_dump(by_alias=True) if kept else {"kind": kind}

    def need(value: object, name: str) -> None:
        if value is None and kept is None:
            raise ValueError(f"frequency={kind} 时请提供 {name}。")

    if kind == "interval":
        need(interval_minutes, "interval_minutes")
        if interval_minutes is not None:
            values["intervalMinutes"] = interval_minutes
        if (active_from is None) != (active_until is None):
            raise ValueError("active_from 与 active_until 需要同时提供。")
        if active_from is not None:
            values["window"] = (
                {"start": active_from, "end": active_until} if active_from else None
            )
    elif kind == "once":
        need(run_at, "run_at")
        if run_at is not None:
            values["at"] = parse_local(run_at)
            if values["at"] <= now_ms():
                raise ValueError("run_at 必须晚于当前时间。")
    else:
        need(time, "time")
        if time is not None:
            values["time"] = time
    if kind == "weekly":
        need(weekdays or None, "weekdays")
        if weekdays:
            values["weekdays"] = weekday_numbers(weekdays)
    elif kind == "monthly":
        need(day_of_month, "day_of_month")
        if day_of_month is not None:
            values["dayOfMonth"] = day_of_month
    elif kind in {"interval", "daily"} and weekdays is not None:
        numbers = weekday_numbers(weekdays)
        if len(numbers) in {0, 7}:
            values["days"] = "everyday"
        else:
            values["days"] = next(
                (name for name, days in NAMED_DAYS.items() if days == numbers), "custom"
            )
        values["customDays"] = numbers if values["days"] == "custom" else []
    return AutomationSchedule.model_validate(values)


def describe_schedule(schedule: AutomationSchedule) -> JsonObject:
    result: JsonObject = {"frequency": schedule.kind}
    if schedule.kind == "interval":
        result["interval_minutes"] = schedule.interval_minutes
        if schedule.window:
            result["active_from"] = schedule.window.start
            result["active_until"] = schedule.window.end
    elif schedule.kind == "once":
        result["run_at"] = format_optional(schedule.at)
    else:
        result["time"] = schedule.time
    if schedule.kind == "weekly":
        result["weekdays"] = weekday_names(schedule.weekdays)
    elif schedule.kind == "monthly":
        result["day_of_month"] = schedule.day_of_month
    elif schedule.kind in {"interval", "daily"} and schedule.days != "everyday":
        result["weekdays"] = weekday_names(
            NAMED_DAYS.get(schedule.days, schedule.custom_days)
        )
    return result


def describe_automation(task: AutomationOut) -> JsonObject:
    return {
        "id": task.id,
        "title": task.title,
        "enabled": task.enabled,
        "schedule": describe_schedule(task.schedule),
        "next_run": format_optional(task.next_run_at),
        "last_run": format_optional(task.last_run_at),
        "last_status": task.last_status,
        "run_count": task.run_count,
        "max_runs": task.max_runs,
        "project_id": task.folder_id,
        "model_id": task.channel_id,
        "notify": task.notify,
    }


class AutomationTools:
    def __init__(self, store: LocalStore, turn: KernelTurn) -> None:
        self.store = store
        self.turn = turn
        self.service = get_automation_service(store)

    async def _project(self, project_id: str | None) -> str | None:
        if project_id == NO_PROJECT:
            return None
        if project_id is not None:
            return project_id
        conversation = await ChatHistoryService(self.store).get_conversation(
            self.turn.run.conversation_id
        )
        return conversation.folder_id

    def _task_id(self, automation_id: str | None) -> str:
        task_id = automation_id or self.turn.automation_id
        if task_id is None:
            raise ValueError("请提供 automation_id。")
        return task_id

    async def search(self, query: str) -> JsonObject:
        from app.dependencies import get_settings_service

        needle = query.strip().casefold()[:200]
        tasks = (await self.service.list_tasks()).items
        settings = get_settings_service()
        channels = await ModelChannels(self.store).summary(settings)
        return {
            "now": format_local(now_ms()),
            "automations": [
                describe_automation(task)
                for task in tasks
                if needle in task.title.casefold()
            ][:50],
            "current_project_id": await self._project(None),
            "projects": [
                {"id": item["id"], "name": item["name"]}
                for item in self.store.read_items(FOLDERS_INDEX)
                if item.get("deleted_at") is None
            ],
            "models": [
                {"id": "default", "model": (await settings.load_file()).model},
                *(
                    {"id": str(item.id), "title": item.title, "model": item.model}
                    for item in channels.channels
                    if item.has_credential
                ),
            ],
        }

    async def get(self, automation_id: str | None) -> JsonObject:
        task = await self.service.get_task(self._task_id(automation_id))
        runs = (await self.service.list_runs(task.id)).items[:5]
        return {
            **describe_automation(task),
            "prompt": task.prompt,
            "recent_runs": [
                {
                    "status": run.status,
                    "error": run.error,
                    "started": format_local(run.started_at),
                    "conversation_id": run.conversation_id,
                }
                for run in runs
            ],
        }

    async def create(
        self,
        *,
        title: str,
        prompt: str,
        max_runs: int | None,
        project_id: str | None,
        model_id: str | None,
        notify: AutomationNotify,
        enabled: bool,
        **timing: Any,
    ) -> JsonObject:
        require_writable(self.turn, "定时任务")
        if self.turn.automation_id is not None:
            raise ValueError("定时任务运行时不能再创建定时任务。")
        if not title.strip() or not prompt.strip():
            raise ValueError("请提供任务名称和任务描述。")
        task = await self.service.create_task(
            AutomationIn(
                title=title,
                prompt=prompt,
                schedule=build_schedule(None, **timing),
                maxRuns=max_runs or None,
                folderId=await self._project(project_id),
                channelId=model_id,
                notify=notify,
                enabled=enabled,
            )
        )
        return describe_automation(task)

    async def update(
        self,
        automation_id: str | None,
        *,
        title: str | None,
        prompt: str | None,
        max_runs: int | None,
        project_id: str | None,
        model_id: str | None,
        notify: AutomationNotify | None,
        enabled: bool | None,
        **timing: Any,
    ) -> JsonObject:
        require_writable(self.turn, "定时任务")
        current = await self.service.get_task(self._task_id(automation_id))
        patch: JsonObject = {
            name: value
            for name, value in (
                ("title", title),
                ("prompt", prompt),
                ("notify", notify),
                ("enabled", enabled),
            )
            if value is not None
        }
        if any(
            isinstance(value, str) and not value.strip() for value in patch.values()
        ):
            raise ValueError("任务名称和任务描述不能为空。")
        if max_runs is not None:
            patch["maxRuns"] = max_runs or None
        if project_id is not None:
            patch["folderId"] = await self._project(project_id)
        if model_id is not None:
            patch["channelId"] = None if model_id == "follow" else model_id
        if any(value is not None for value in timing.values()):
            patch["schedule"] = build_schedule(current.schedule, **timing)
        if not patch:
            raise ValueError("没有需要修改的内容。")
        return describe_automation(
            await self.service.update_task(
                current.id, AutomationUpdateIn.model_validate(patch)
            )
        )

    async def delete(self, automation_id: str) -> JsonObject:
        require_deletable(self.turn, "定时任务")
        task = await self.service.get_task(automation_id)
        await self.service.delete_task(task.id)
        return {"deleted": task.id, "title": task.title}

    async def run(self, automation_id: str) -> JsonObject:
        require_writable(self.turn, "定时任务")
        if self.turn.automation_id is not None:
            raise ValueError("定时任务运行时不能再启动定时任务。")
        run = await self.service.run_now(automation_id)
        return {"status": run.status, "conversation_id": run.conversation_id}
