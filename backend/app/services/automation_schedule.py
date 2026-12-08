"""定时任务的下一次触发时间计算。全部按本机时区，weekday 0 表示周一。"""

import calendar
from datetime import date, datetime, time, timedelta

from app.schemas.automations import AutomationSchedule

TASKS_INDEX = "automations/tasks.json"

# 搜索上限：一年内找不到合法触发点即视为没有下一次。
_SEARCH_DAYS = 400


def _clock(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def allowed_day(schedule: AutomationSchedule, day: date) -> bool:
    weekday = day.weekday()
    if schedule.days == "weekdays":
        return weekday < 5
    if schedule.days == "weekends":
        return weekday >= 5
    if schedule.days == "custom":
        return weekday in schedule.custom_days
    return True


def _at(day: date, clock: time, tz: object) -> datetime:
    return datetime.combine(day, clock).replace(tzinfo=tz)  # type: ignore[arg-type]


def _next_interval(schedule: AutomationSchedule, after: datetime) -> datetime | None:
    candidate = after + timedelta(minutes=schedule.interval_minutes)
    tz = candidate.tzinfo
    window = schedule.window
    for offset in range(_SEARCH_DAYS):
        day = candidate.date() + timedelta(days=offset)
        if not allowed_day(schedule, day):
            continue
        if window is None:
            if offset == 0:
                return candidate
            return _at(day, time(0, 0), tz)
        start = _at(day, _clock(window.start), tz)
        end = _at(day, _clock(window.end), tz)
        if end <= start:
            # 结束早于开始视为跨午夜，例如 22:00–06:00。
            end += timedelta(days=1)
        if offset == 0:
            if candidate < start:
                return start
            if candidate < end:
                return candidate
            continue
        return start
    return None


def _next_daily(
    schedule: AutomationSchedule, after: datetime, weekdays: set[int] | None
) -> datetime | None:
    clock = _clock(schedule.time)
    for offset in range(_SEARCH_DAYS):
        day = after.date() + timedelta(days=offset)
        if weekdays is not None and day.weekday() not in weekdays:
            continue
        if weekdays is None and not allowed_day(schedule, day):
            continue
        candidate = _at(day, clock, after.tzinfo)
        if candidate > after:
            return candidate
    return None


def _next_monthly(schedule: AutomationSchedule, after: datetime) -> datetime | None:
    clock = _clock(schedule.time)
    year, month = after.year, after.month
    for _ in range(26):
        last = calendar.monthrange(year, month)[1]
        day = date(year, month, min(schedule.day_of_month, last))
        candidate = _at(day, clock, after.tzinfo)
        if candidate > after:
            return candidate
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return None


def next_run(
    schedule: AutomationSchedule, after: datetime, *, run_count: int = 0
) -> datetime | None:
    """返回严格晚于 after 的下一次触发时间；after 必须带时区。"""
    if schedule.kind == "interval":
        return _next_interval(schedule, after)
    if schedule.kind == "daily":
        return _next_daily(schedule, after, None)
    if schedule.kind == "weekly":
        return _next_daily(schedule, after, set(schedule.weekdays) or {0})
    if schedule.kind == "monthly":
        return _next_monthly(schedule, after)
    if schedule.at is None or run_count > 0:
        return None
    # 一次性任务：错过的时间点在下一次检查时补跑。
    return datetime.fromtimestamp(schedule.at / 1000, tz=after.tzinfo)
