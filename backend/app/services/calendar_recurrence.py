"""重复日程的展开。全部按本机墙上时间推算，夏令时切换前后仍落在同一钟点。"""

import calendar
from collections.abc import Iterator
from datetime import datetime, timedelta

from app.schemas.calendar import CalendarRecurrence
from app.store import JsonObject

_LAST_YEAR = 9998
_STEPS_PER_YEAR = {"daily": 365, "weekly": 52, "monthly": 12, "yearly": 1}


def to_local(value: int) -> datetime:
    return datetime.fromtimestamp(value // 1000) + timedelta(milliseconds=value % 1000)


def to_ms(value: datetime) -> int:
    return round(value.timestamp() * 1000)


def shift(value: int, delta: timedelta) -> int:
    return to_ms(to_local(value) + delta)


def _month(first: datetime, offset: int) -> datetime:
    # 当月没有对应日期时取月末，与定时任务的每月规则一致。
    index = first.year * 12 + first.month - 1 + offset
    year, month = divmod(index, 12)
    day = min(first.day, calendar.monthrange(year, month + 1)[1])
    return first.replace(year=year, month=month + 1, day=day)


def _candidates(first: datetime, rule: CalendarRecurrence) -> Iterator[datetime]:
    step = 0
    monday = first - timedelta(days=first.weekday())
    weekdays = rule.weekdays or [first.weekday()]
    while True:
        offset = step * rule.interval
        if first.year + offset // _STEPS_PER_YEAR[rule.freq] > _LAST_YEAR:
            return
        if rule.freq == "daily":
            yield first + timedelta(days=offset)
        elif rule.freq == "weekly":
            for weekday in weekdays:
                moment = monday + timedelta(weeks=offset, days=weekday)
                if moment >= first:
                    yield moment
        else:
            yield _month(first, offset * (12 if rule.freq == "yearly" else 1))
        step += 1


def series_starts(start: int, rule: CalendarRecurrence) -> Iterator[int]:
    """依次给出每次的开始时间，包括已被单独排除的那些。"""
    for index, moment in enumerate(_candidates(to_local(start), rule)):
        if rule.count is not None and index >= rule.count:
            return
        value = to_ms(moment)
        if rule.until is not None and value > rule.until:
            return
        yield value


def recurrence_of(record: JsonObject) -> CalendarRecurrence | None:
    value = record.get("recurrence")
    return CalendarRecurrence.model_validate(value) if value else None


def occurrences(record: JsonObject) -> Iterator[tuple[int, int]]:
    """给出日程每次的起止时间。不重复的日程只有一次。"""
    start, end = int(record["start"]), int(record["end"])
    rule = recurrence_of(record)
    if rule is None:
        yield start, end
        return
    excluded = set(record.get("exdates") or [])
    length = to_local(end) - to_local(start)
    for value in series_starts(start, rule):
        if value not in excluded:
            yield value, shift(value, length)
