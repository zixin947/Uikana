"""日程到点提醒。

每个日程只保留最近到期的一次提醒：到期后弹一次系统通知，并留在界面上直到用户处理。
推迟后重新计时，到时再弹一次。应用关闭期间到期的提醒在下次启动时补上。
"""

from collections.abc import Callable

from app.schemas.calendar import (
    CalendarReminderIn,
    CalendarReminderOut,
    CalendarRemindersOut,
)
from app.services.calendar import EVENTS_INDEX
from app.services.calendar_recurrence import occurrences, to_local
from app.services.desktop_notices import DesktopNotice
from app.store import JsonObject, LocalStore, now_ms

REMINDERS_INDEX = "calendar/reminders.json"
_MINUTE = 60_000
# 超过这段时间才发现的到期提醒不再补发。
_LOOKBACK = 7 * 24 * 60 * _MINUTE


def _latest_due(record: JsonObject, now: int) -> tuple[int, int, int] | None:
    """返回最近一次已到提醒时间的日程：开始、结束和应提醒时间。"""
    minutes = record.get("reminderMinutes")
    if minutes is None:
        return None
    latest = None
    for start, end in occurrences(record):
        due = start - int(minutes) * _MINUTE
        if due > now:
            break
        latest = (start, end, due)
    return latest


class CalendarReminders:
    def __init__(self, store: LocalStore, clock: Callable[[], int] = now_ms) -> None:
        self._store = store
        self._clock = clock

    async def active(self) -> CalendarRemindersOut:
        async with self._store.transaction():
            return self._out(self._refresh())

    async def settle(
        self, event_id: str, request: CalendarReminderIn
    ) -> CalendarRemindersOut:
        """确认提醒，或推迟若干分钟。"""
        async with self._store.transaction():
            items = self._refresh()
            for item in items:
                if item["eventId"] == event_id and item["start"] == request.start:
                    if request.snooze_minutes is None:
                        item["acknowledged"] = True
                    else:
                        item["remindAt"] = (
                            self._clock() + request.snooze_minutes * _MINUTE
                        )
                        item["notified"] = False
                    self._store.write_items(REMINDERS_INDEX, items)
            return self._out(items)

    async def take_notices(self) -> list[DesktopNotice]:
        """取出需要弹出系统通知的提醒，每次到期只返回一次。"""
        notices: list[DesktopNotice] = []
        async with self._store.transaction():
            items = self._refresh()
            for item in items:
                if not self._is_active(item) or item["notified"]:
                    continue
                item["notified"] = True
                notices.append(
                    DesktopNotice(
                        kind="reminder",
                        title=item["title"],
                        body=self._when(item),
                        at=item["start"],
                    )
                )
            if notices:
                self._store.write_items(REMINDERS_INDEX, items)
        return notices

    def _refresh(self) -> list[JsonObject]:
        now = self._clock()
        saved = self._store.read_items(REMINDERS_INDEX)
        known = {item["eventId"]: item for item in saved}
        items: list[JsonObject] = []
        for record in self._store.read_items(EVENTS_INDEX):
            latest = _latest_due(record, now)
            if latest is None:
                continue
            start, end, due = latest
            item = known.get(record["id"])
            if item is None or (item["start"], item["due"]) != (start, due):
                # 保存日程时提醒时间已过，不再补发。
                if due < int(record["updatedAt"]) or due < now - _LOOKBACK:
                    continue
                item = {
                    "eventId": record["id"],
                    "start": start,
                    "due": due,
                    "remindAt": due,
                    "notified": False,
                    "acknowledged": False,
                }
            items.append(
                {
                    **item,
                    "end": end,
                    "title": record["title"],
                    "allDay": bool(record.get("allDay")),
                }
            )
        if items != saved:
            self._store.write_items(REMINDERS_INDEX, items)
        return items

    def _is_active(self, item: JsonObject) -> bool:
        return not item["acknowledged"] and int(item["remindAt"]) <= self._clock()

    def _out(self, items: list[JsonObject]) -> CalendarRemindersOut:
        active = [item for item in items if self._is_active(item)]
        active.sort(key=lambda item: (int(item["remindAt"]), str(item["eventId"])))
        return CalendarRemindersOut(
            items=[
                CalendarReminderOut(
                    eventId=item["eventId"],
                    title=item["title"],
                    start=item["start"],
                    end=item["end"],
                    allDay=item["allDay"],
                )
                for item in active
            ]
        )

    def _when(self, item: JsonObject) -> str:
        start, end = to_local(item["start"]), to_local(item["end"])
        today = to_local(self._clock()).date()
        gap = (start.date() - today).days
        day = {0: "今天", 1: "明天", -1: "昨天"}.get(
            gap, f"{start.month} 月 {start.day} 日"
        )
        if item["allDay"]:
            return f"{day} 全天"
        return f"{day} {start:%H:%M}–{end:%H:%M}"
