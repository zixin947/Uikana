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
        items = [
            item
            for item in self._store.read_items(EVENTS_INDEX)
            if (end is None or int(item["start"]) < end)
            and (start is None or int(item["end"]) > start)
        ]
        items.sort(key=lambda item: (int(item["start"]), str(item["id"])))
        return CalendarEventsOut(items=[self._event_out(item) for item in items])

    async def create_event(self, request: CalendarEventIn) -> CalendarEventOut:
        title = self._title(request.title)
        self._check_range(request.start, request.end)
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
                "createdAt": now,
                "updatedAt": now,
            }
            items = self._store.read_items(EVENTS_INDEX)
            items.append(record)
            self._store.write_items(EVENTS_INDEX, items)
        return self._event_out(record)

    async def update_event(
        self, event_id: str, request: CalendarEventUpdateIn
    ) -> CalendarEventOut:
        fields = request.model_fields_set
        async with self._store.transaction():
            items = self._store.read_items(EVENTS_INDEX)
            record = self._find(items, event_id)
            if "title" in fields and request.title is not None:
                record["title"] = self._title(request.title)
            if "group_id" in fields:
                self._check_group(request.group_id)
                record["groupId"] = request.group_id
            if "start" in fields and request.start is not None:
                record["start"] = request.start
            if "end" in fields and request.end is not None:
                record["end"] = request.end
            if "all_day" in fields and request.all_day is not None:
                record["allDay"] = request.all_day
            if "notes" in fields and request.notes is not None:
                record["notes"] = request.notes
            self._check_range(int(record["start"]), int(record["end"]))
            record["updatedAt"] = now_ms()
            self._store.write_items(EVENTS_INDEX, items)
        return self._event_out(record)

    async def delete_event(self, event_id: str) -> None:
        async with self._store.transaction():
            items = self._store.read_items(EVENTS_INDEX)
            self._find(items, event_id)
            self._store.write_items(
                EVENTS_INDEX, [item for item in items if item["id"] != event_id]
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
    def _event_out(record: JsonObject) -> CalendarEventOut:
        return CalendarEventOut.model_validate(record)

    @staticmethod
    def _group_out(record: JsonObject) -> CalendarGroupOut:
        return CalendarGroupOut.model_validate(record)
