from uuid import uuid4

from app.errors import ApiError
from app.schemas.calendar import (
    CalendarEventIn,
    CalendarEventOut,
    CalendarEventsOut,
    CalendarEventUpdateIn,
    CalendarGroupIn,
    CalendarGroupOut,
    CalendarGroupsOut,
    EventScope,
)
from app.services.calendar_recurrence import (
    occurrences,
    recurrence_of,
    series_starts,
    shift,
    to_local,
)
from app.store import JsonObject, LocalStore, now_ms

EVENTS_INDEX = "calendar/events.json"
GROUPS_INDEX = "calendar/groups.json"


class CalendarService:
    """日程与分组的本地存储，写入统一走 LocalStore 事务。"""

    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def list_events(
        self, start: int | None = None, end: int | None = None
    ) -> CalendarEventsOut:
        """起止都给出时展开重复日程，每次各占一项。否则返回日程记录本身。"""
        items: list[CalendarEventOut] = []
        for record in self._store.read_items(EVENTS_INDEX):
            if start is None or end is None or not record.get("recurrence"):
                if (end is None or int(record["start"]) < end) and (
                    start is None or int(record["end"]) > start
                ):
                    items.append(self._event_out(record))
                continue
            for begins, ends in occurrences(record):
                if begins >= end:
                    break
                if ends > start:
                    items.append(self._event_out(record, (begins, ends)))
        items.sort(key=lambda item: (item.start, item.id))
        return CalendarEventsOut(items=items)

    async def get_event(self, event_id: str) -> CalendarEventOut:
        return self._event_out(
            self._find(self._store.read_items(EVENTS_INDEX), event_id)
        )

    async def create_event(self, request: CalendarEventIn) -> CalendarEventOut:
        title = self._title(request.title)
        async with self._store.transaction():
            self._check_group(request.group_id)
            now = now_ms()
            record: JsonObject = {
                "id": f"evt_{uuid4().hex}",
                "title": title,
                "groupId": request.group_id,
                "start": request.start,
                "end": request.end,
                "allDay": request.all_day,
                "notes": request.notes,
                "recurrence": None,
                "exdates": [],
                "reminderMinutes": request.reminder_minutes,
                "seriesId": None,
                "createdAt": now,
                "updatedAt": now,
            }
            self._reschedule(
                record,
                CalendarEventUpdateIn(
                    start=request.start, end=request.end, recurrence=request.recurrence
                ),
                request.start,
            )
            items = self._store.read_items(EVENTS_INDEX)
            items.append(record)
            self._store.write_items(EVENTS_INDEX, items)
        return self._event_out(record)

    async def update_event(
        self,
        event_id: str,
        request: CalendarEventUpdateIn,
        scope: EventScope = "all",
        occurrence: int | None = None,
    ) -> CalendarEventOut:
        async with self._store.transaction():
            items = self._store.read_items(EVENTS_INDEX)
            record = self._find(items, event_id)
            at, index = self._locate(record, scope, occurrence)
            if record.get("recurrence") and scope == "this":
                if "recurrence" in request.model_fields_set:
                    raise ApiError(
                        400,
                        "calendar_scope_invalid",
                        "仅修改这一次时不能更改重复规则。",
                    )
                changed = self._copy(record, at)
                changed.update(recurrence=None, exdates=[], seriesId=record["id"])
                self._exclude(items, record, at)
                items.append(changed)
            elif record.get("recurrence") and scope == "future" and index > 0:
                changed = self._split(items, record, at, index)
            else:
                changed = record
            self._apply(changed, request, at)
            self._store.write_items(EVENTS_INDEX, items)
        return self._event_out(changed)

    async def delete_event(
        self,
        event_id: str,
        scope: EventScope = "all",
        occurrence: int | None = None,
    ) -> None:
        async with self._store.transaction():
            items = self._store.read_items(EVENTS_INDEX)
            record = self._find(items, event_id)
            at, index = self._locate(record, scope, occurrence)
            if record.get("recurrence") and scope == "this":
                self._exclude(items, record, at)
            elif record.get("recurrence") and scope == "future" and index > 0:
                later = self._split(items, record, at, index)
                self._remove_series(items, later["id"])
            else:
                self._remove_series(items, event_id)
            self._store.write_items(EVENTS_INDEX, items)

    # ---- 重复日程的分次修改 ----

    @staticmethod
    def _locate(
        record: JsonObject, scope: EventScope, occurrence: int | None
    ) -> tuple[int, int]:
        """返回所选那一次的开始时间和序号。"""
        rule = recurrence_of(record)
        if rule is None or (occurrence is None and scope == "all"):
            return int(record["start"]), 0
        if occurrence is not None and occurrence not in (record.get("exdates") or []):
            for index, value in enumerate(series_starts(int(record["start"]), rule)):
                if value == occurrence:
                    return value, index
                if value > occurrence:
                    break
        raise ApiError(
            404, "calendar_occurrence_not_found", "这一次日程已不存在，请刷新日历。"
        )

    @staticmethod
    def _copy(record: JsonObject, at: int) -> JsonObject:
        length = to_local(int(record["end"])) - to_local(int(record["start"]))
        return {
            **record,
            "id": f"evt_{uuid4().hex}",
            "start": at,
            "end": shift(at, length),
            "createdAt": now_ms(),
        }

    @staticmethod
    def _exclude(items: list[JsonObject], record: JsonObject, at: int) -> None:
        record["exdates"] = sorted({*(record.get("exdates") or []), at})
        record["updatedAt"] = now_ms()
        if next(occurrences(record), None) is None:
            items.remove(record)

    def _split(
        self, items: list[JsonObject], record: JsonObject, at: int, index: int
    ) -> JsonObject:
        """把系列从 at 处分成两段，返回后一段。"""
        rule = recurrence_of(record)
        assert rule is not None
        excluded = record.get("exdates") or []
        later = self._copy(record, at)
        later["exdates"] = [value for value in excluded if value >= at]
        if rule.count is not None:
            later["recurrence"] = rule.model_copy(
                update={"count": rule.count - index}
            ).model_dump()
        for item in items:
            if item.get("seriesId") == record["id"] and int(item["start"]) >= at:
                item["seriesId"] = later["id"]
        record["recurrence"] = rule.model_copy(
            update={"until": at - 1, "count": None}
        ).model_dump()
        record["exdates"] = [value for value in excluded if value < at]
        record["updatedAt"] = now_ms()
        items.append(later)
        if next(occurrences(record), None) is None:
            items.remove(record)
        return later

    @staticmethod
    def _remove_series(items: list[JsonObject], event_id: str) -> None:
        items[:] = [
            item
            for item in items
            if item["id"] != event_id and item.get("seriesId") != event_id
        ]

    def _apply(
        self, record: JsonObject, request: CalendarEventUpdateIn, at: int
    ) -> None:
        fields = request.model_fields_set
        if "title" in fields and request.title is not None:
            record["title"] = self._title(request.title)
        if "group_id" in fields:
            self._check_group(request.group_id)
            record["groupId"] = request.group_id
        if "all_day" in fields and request.all_day is not None:
            record["allDay"] = request.all_day
        if "notes" in fields and request.notes is not None:
            record["notes"] = request.notes
        if "reminder_minutes" in fields:
            record["reminderMinutes"] = request.reminder_minutes
        if fields & {"start", "end", "recurrence"}:
            self._reschedule(record, request, at)
        record["updatedAt"] = now_ms()

    def _reschedule(
        self, record: JsonObject, request: CalendarEventUpdateIn, at: int
    ) -> None:
        """按所选那一次的新时间调整整条记录，其余各次随之平移。"""
        previous = recurrence_of(record)
        old_length = to_local(int(record["end"])) - to_local(int(record["start"]))
        start = at if request.start is None else request.start
        end = shift(at, old_length) if request.end is None else request.end
        self._check_range(start, end)
        rule = previous
        if "recurrence" in request.model_fields_set:
            rule = request.recurrence
        if rule is None:
            record.update(start=start, end=end, recurrence=None, exdates=[])
            return
        base = start
        excluded: list[int] = []
        if previous is not None:
            moved = to_local(start) - to_local(at)
            base = shift(int(record["start"]), moved)
            excluded = [shift(value, moved) for value in record.get("exdates") or []]
            if "recurrence" not in request.model_fields_set:
                days = (to_local(start).date() - to_local(at).date()).days
                rule = rule.model_copy(
                    update={"weekdays": sorted((d + days) % 7 for d in rule.weekdays)}
                )
        # 开始日期不在所选星期内时，从第一个符合的日期算起。
        first = next(series_starts(base, rule), None)
        if first is None:
            raise ApiError(
                400, "calendar_recurrence_empty", "重复规则在截止日期前没有可用的日期。"
            )
        record.update(
            start=first,
            end=shift(first, to_local(end) - to_local(start)),
            recurrence=rule.model_dump(),
            exdates=excluded,
        )

    async def list_groups(self) -> CalendarGroupsOut:
        return CalendarGroupsOut(
            items=[
                self._group_out(item) for item in self._store.read_items(GROUPS_INDEX)
            ]
        )

    async def create_group(self, request: CalendarGroupIn) -> CalendarGroupOut:
        name = request.name.strip()
        if not name:
            raise ApiError(400, "calendar_group_name_required", "分组名称不能为空。")
        async with self._store.transaction():
            items = self._store.read_items(GROUPS_INDEX)
            record: JsonObject = {
                "id": f"grp_{uuid4().hex}",
                "name": name,
                "color": request.color.lower(),
                "createdAt": now_ms(),
            }
            items.append(record)
            self._store.write_items(GROUPS_INDEX, items)
        return self._group_out(record)

    async def delete_group(self, group_id: str) -> None:
        async with self._store.transaction():
            groups = self._store.read_items(GROUPS_INDEX)
            if not any(item["id"] == group_id for item in groups):
                raise ApiError(404, "calendar_group_not_found", "日程分组不存在。")
            events = self._store.read_items(EVENTS_INDEX)
            for event in events:
                if event.get("groupId") == group_id:
                    event["groupId"] = None
            self._store.write_items(EVENTS_INDEX, events)
            self._store.write_items(
                GROUPS_INDEX, [item for item in groups if item["id"] != group_id]
            )

    def _check_group(self, group_id: str | None) -> None:
        if group_id is None:
            return
        if not any(
            item["id"] == group_id for item in self._store.read_items(GROUPS_INDEX)
        ):
            raise ApiError(404, "calendar_group_not_found", "日程分组不存在。")

    @staticmethod
    def _title(value: str) -> str:
        title = value.strip()
        if not title:
            raise ApiError(400, "calendar_title_required", "日程标题不能为空。")
        return title

    @staticmethod
    def _check_range(start: int, end: int) -> None:
        if end <= start:
            raise ApiError(400, "calendar_invalid_range", "结束时间必须晚于开始时间。")

    @staticmethod
    def _find(items: list[JsonObject], event_id: str) -> JsonObject:
        for item in items:
            if item["id"] == event_id:
                return item
        raise ApiError(404, "calendar_event_not_found", "日程不存在。")

    @staticmethod
    def _event_out(
        record: JsonObject, span: tuple[int, int] | None = None
    ) -> CalendarEventOut:
        hidden = {"exdates", "seriesId"}
        values = {key: value for key, value in record.items() if key not in hidden}
        if span is not None:
            values.update(start=span[0], end=span[1], occurrence=span[0])
        return CalendarEventOut.model_validate(values)

    @staticmethod
    def _group_out(record: JsonObject) -> CalendarGroupOut:
        return CalendarGroupOut.model_validate(record)
