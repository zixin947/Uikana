"""日程的 Agent 工具：把本机时间文本换算成日程字段，存取仍由 CalendarService 完成。"""

from datetime import timedelta
from typing import Literal

from app.schemas.calendar import (
    CalendarEventIn,
    CalendarEventOut,
    CalendarEventUpdateIn,
    CalendarRecurrence,
    EventScope,
)
from app.services.automation_tools import (
    Weekday,
    require_deletable,
    require_writable,
    weekday_names,
    weekday_numbers,
)
from app.services.calendar import CalendarService
from app.services.calendar_recurrence import shift, to_local
from app.services.kernel_runtime import KernelTurn
from app.services.local_time import format_local, parse_local
from app.store import JsonObject, LocalStore, now_ms

Repeat = Literal["daily", "weekly", "monthly", "yearly"]
NO_GROUP = "none"
NO_REMINDER = -1
_DAY = timedelta(days=1)
_HOUR = timedelta(hours=1)
# 全天日程以当天 9 点为准计算提醒。
_ALL_DAY_MORNING = 9 * 60
_MAX_RANGE = 366 * 86_400_000


def _midnight(value: int) -> int:
    moment = to_local(value)
    return shift(
        value,
        -timedelta(
            hours=moment.hour,
            minutes=moment.minute,
            seconds=moment.second,
            microseconds=moment.microsecond,
        ),
    )


def _end_of(value: str) -> int:
    """只写日期的结束时间包含当天。"""
    stamp = parse_local(value)
    return shift(stamp, _DAY) if ":" not in value else stamp


def _span(start: str, end: str | None, all_day: bool) -> tuple[int, int]:
    begins = parse_local(start)
    if all_day:
        begins = _midnight(begins)
        last = begins if end is None else _midnight(parse_local(end))
        return begins, shift(last, _DAY)
    return begins, shift(begins, _HOUR) if end is None else parse_local(end)


def _reminder(minutes: int | None, all_day: bool) -> int | None:
    if minutes == NO_REMINDER:
        return None
    if minutes is not None and minutes < 0:
        raise ValueError("reminder_minutes 应为 0 或正数，-1 表示不提醒。")
    return (minutes or 0) - (_ALL_DAY_MORNING if all_day else 0)


def _rule(
    base: CalendarRecurrence | None,
    repeat: Repeat | None,
    interval: int | None,
    weekdays: list[Weekday] | None,
    until: str | None,
    count: int | None,
) -> CalendarRecurrence | None:
    freq = repeat or (base.freq if base else None)
    if freq is None:
        if any(value is not None for value in (interval, weekdays, until, count)):
            raise ValueError("设置重复规则时请提供 repeat。")
        return None
    kept = base if base is not None and base.freq == freq else None
    values: JsonObject = kept.model_dump() if kept else {"freq": freq}
    if interval is not None:
        values["interval"] = interval
    if weekdays is not None:
        if freq != "weekly":
            raise ValueError("repeat_weekdays 仅用于每周重复。")
        values["weekdays"] = weekday_numbers(weekdays)
    if until is not None or count is not None:
        values["until"] = _end_of(until) - 1 if until is not None else None
        values["count"] = count
    return CalendarRecurrence.model_validate(values)


class CalendarTools:
    def __init__(self, store: LocalStore, turn: KernelTurn) -> None:
        self.turn = turn
        self.service = CalendarService(store)

    async def _group(self, value: str) -> str | None:
        if value == NO_GROUP:
            return None
        groups = (await self.service.list_groups()).items
        for group in groups:
            if value in (group.id, group.name):
                return group.id
        names = "、".join(group.name for group in groups) or "暂无分组"
        raise ValueError(f"没有名为 {value[:60]} 的日程分组。现有分组：{names}。")

    async def _describe(
        self, event: CalendarEventOut, *, full_notes: bool = True
    ) -> JsonObject:
        groups = {
            item.id: item.name for item in (await self.service.list_groups()).items
        }

        def when(value: int) -> str:
            text = format_local(value)
            return text[:10] + text[16:] if event.all_day else text

        # 全天日程保存到次日零点，对外给出最后一天。
        last = shift(event.end, -_DAY) if event.all_day else event.end
        result: JsonObject = {
            "id": event.id,
            "title": event.title,
            "start": when(event.start),
            "end": when(max(last, event.start)),
            "all_day": event.all_day,
            "group": groups.get(event.group_id or ""),
            "notes": event.notes if full_notes else event.notes[:200],
            "reminder_minutes": (
                None
                if event.reminder_minutes is None
                else event.reminder_minutes + (_ALL_DAY_MORNING if event.all_day else 0)
            ),
        }
        if rule := event.recurrence:
            result["repeat"] = {
                "repeat": rule.freq,
                "repeat_interval": rule.interval,
                "repeat_weekdays": weekday_names(rule.weekdays),
                "repeat_until": (
                    None if rule.until is None else format_local(rule.until)[:10]
                ),
                "repeat_count": rule.count,
            }
            if event.occurrence is not None:
                result["occurrence"] = format_local(event.occurrence)
        return result

    async def search(
        self, start: str | None, end: str | None, query: str, limit: int
    ) -> JsonObject:
        begins = _midnight(now_ms()) if start is None else parse_local(start)
        ends = shift(begins, 30 * _DAY) if end is None else _end_of(end)
        if ends <= begins or ends - begins > _MAX_RANGE:
            raise ValueError("查询范围应在一年以内，且结束晚于开始。")
        needle = query.strip().casefold()[:200]
        matched = [
            event
            for event in (await self.service.list_events(begins, ends)).items
            if needle in event.title.casefold() or needle in event.notes.casefold()
        ]
        limit = max(1, min(limit, 100))
        return {
            "now": format_local(now_ms()),
            "events": [
                await self._describe(event, full_notes=False)
                for event in matched[:limit]
            ],
            "omitted": max(0, len(matched) - limit),
            "groups": [item.name for item in (await self.service.list_groups()).items],
        }

    async def get(self, event_id: str) -> JsonObject:
        return await self._describe(await self.service.get_event(event_id))

    async def create(
        self,
        *,
        title: str,
        start: str,
        end: str | None,
        all_day: bool,
        notes: str,
        group: str | None,
        reminder_minutes: int | None,
        repeat: Repeat | None,
        repeat_interval: int | None,
        repeat_weekdays: list[Weekday] | None,
        repeat_until: str | None,
        repeat_count: int | None,
    ) -> JsonObject:
        require_writable(self.turn, "日程")
        begins, ends = _span(start, end, all_day)
        event = await self.service.create_event(
            CalendarEventIn(
                title=title,
                start=begins,
                end=ends,
                allDay=all_day,
                notes=notes,
                groupId=None if group is None else await self._group(group),
                reminderMinutes=_reminder(reminder_minutes, all_day),
                recurrence=_rule(
                    None,
                    repeat,
                    repeat_interval,
                    repeat_weekdays,
                    repeat_until,
                    repeat_count,
                ),
            )
        )
        return await self._describe(event)

    def _target(
        self,
        event: CalendarEventOut,
        scope: EventScope | None,
        occurrence: str | None,
    ) -> tuple[EventScope, int | None]:
        if event.recurrence is None:
            return "all", None
        if scope is None:
            raise ValueError(
                "这是重复日程，请用 scope 说明范围："
                "this 仅此次，future 此次及以后，all 整个系列。"
            )
        if scope != "all" and occurrence is None:
            raise ValueError("请提供 occurrence，取自 list_calendar_events 的结果。")
        return scope, None if occurrence is None else parse_local(occurrence)

    async def update(
        self,
        event_id: str,
        *,
        scope: EventScope | None,
        occurrence: str | None,
        title: str | None,
        start: str | None,
        end: str | None,
        all_day: bool | None,
        notes: str | None,
        group: str | None,
        reminder_minutes: int | None,
        repeat: Repeat | Literal["none"] | None,
        repeat_interval: int | None,
        repeat_weekdays: list[Weekday] | None,
        repeat_until: str | None,
        repeat_count: int | None,
    ) -> JsonObject:
        require_writable(self.turn, "日程")
        event = await self.service.get_event(event_id)
        scope, at = self._target(event, scope, occurrence)
        patch: JsonObject = {
            name: value
            for name, value in (("title", title), ("notes", notes), ("allDay", all_day))
            if value is not None
        }
        if group is not None:
            patch["groupId"] = await self._group(group)
        is_all_day = event.all_day if all_day is None else all_day
        begins = event.start if at is None else at
        length = to_local(event.end) - to_local(event.start)
        if start is not None or end is not None or is_all_day != event.all_day:
            if is_all_day != event.all_day:
                length = _DAY if is_all_day else _HOUR
            if start is not None:
                begins = parse_local(start)
            if is_all_day:
                begins = _midnight(begins)
            # 只改开始时间时保持原有时长。
            ends = shift(begins, length)
            if end is not None:
                ends = parse_local(end)
                ends = shift(_midnight(ends), _DAY) if is_all_day else ends
            patch.update(start=begins, end=ends)
        if reminder_minutes is not None:
            patch["reminderMinutes"] = _reminder(reminder_minutes, is_all_day)
        elif is_all_day != event.all_day and event.reminder_minutes is not None:
            patch["reminderMinutes"] = _reminder(None, is_all_day)
        timing = (repeat_interval, repeat_weekdays, repeat_until, repeat_count)
        if repeat == "none":
            patch["recurrence"] = None
        elif repeat is not None or any(value is not None for value in timing):
            patch["recurrence"] = _rule(event.recurrence, repeat, *timing)
        if not patch:
            raise ValueError("没有需要修改的内容。")
        return await self._describe(
            await self.service.update_event(
                event_id, CalendarEventUpdateIn.model_validate(patch), scope, at
            )
        )

    async def delete(
        self, event_id: str, scope: EventScope | None, occurrence: str | None
    ) -> JsonObject:
        require_deletable(self.turn, "日程")
        event = await self.service.get_event(event_id)
        scope, at = self._target(event, scope, occurrence)
        await self.service.delete_event(event_id, scope, at)
        return {"deleted": event_id, "title": event.title, "scope": scope}
