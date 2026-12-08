from datetime import datetime
from itertools import islice

import pytest
from httpx import AsyncClient

from app.schemas.calendar import (
    CalendarEventIn,
    CalendarEventUpdateIn,
    CalendarRecurrence,
    CalendarReminderIn,
)
from app.schemas.organizer import OrganizerBinding, OrganizerPlanIn
from app.services.calendar import EVENTS_INDEX, CalendarService
from app.services.calendar_recurrence import series_starts, to_local
from app.services.calendar_reminders import CalendarReminders
from app.services.organizer import OrganizerSync
from app.store import LocalStore

pytestmark = pytest.mark.anyio
MINUTE = 60_000


def ms(month: int, day: int, hour: int = 9, minute: int = 0, year: int = 2026) -> int:
    # 2026-12-07 是周一。
    return int(datetime(year, month, day, hour, minute).timestamp() * 1000)


def days(start: int, rule: CalendarRecurrence, limit: int = 6) -> list[str]:
    return [f"{to_local(v):%m-%d}" for v in islice(series_starts(start, rule), limit)]


def test_each_frequency_expands_on_expected_days() -> None:
    weekly = CalendarRecurrence(freq="weekly", interval=2, weekdays=[4, 0])
    assert days(ms(12, 7), weekly) == [
        "12-07",
        "12-11",
        "12-21",
        "12-25",
        "01-04",
        "01-08",
    ]
    assert days(ms(12, 7), CalendarRecurrence(freq="daily", interval=3, count=3)) == [
        "12-07",
        "12-10",
        "12-13",
    ]
    # 没有 31 日的月份取月末，且不会逐月向前漂移。
    assert days(ms(10, 31), CalendarRecurrence(freq="monthly"), 5) == [
        "10-31",
        "11-30",
        "12-31",
        "01-31",
        "02-28",
    ]
    leap = CalendarRecurrence(freq="yearly")
    assert days(ms(2, 29, year=2028), leap, 5) == [
        "02-29",
        "02-28",
        "02-28",
        "02-28",
        "02-29",
    ]
    until = CalendarRecurrence(freq="daily", until=ms(12, 9, 23, 59))
    assert days(ms(12, 7), until) == ["12-07", "12-08", "12-09"]


async def weekly_event(service: CalendarService, **fields: object) -> str:
    event = await service.create_event(
        CalendarEventIn.model_validate(
            {
                "title": "周会",
                "start": ms(12, 7),
                "end": ms(12, 7, 10),
                "recurrence": {"freq": "weekly", "weekdays": [0], "count": 5},
                **fields,
            }
        )
    )
    return event.id


async def listing(service: CalendarService) -> list[tuple[str, str]]:
    items = (await service.list_events(ms(12, 1), ms(2, 1, year=2027))).items
    return [(item.title, f"{to_local(item.start):%m-%d %H:%M}") for item in items]


async def test_range_query_lists_each_occurrence(local_store: LocalStore) -> None:
    service = CalendarService(local_store)
    event_id = await weekly_event(service)
    items = (await service.list_events(ms(12, 14, 0), ms(12, 22, 0))).items
    assert [(item.id, item.start, item.end) for item in items] == [
        (event_id, ms(12, 14), ms(12, 14, 10)),
        (event_id, ms(12, 21), ms(12, 21, 10)),
    ]
    assert [item.occurrence for item in items] == [ms(12, 14), ms(12, 21)]
    raw = (await service.list_events()).items
    assert [(item.start, item.occurrence) for item in raw] == [(ms(12, 7), None)]


async def test_start_moves_to_first_selected_weekday(local_store: LocalStore) -> None:
    service = CalendarService(local_store)
    event_id = await weekly_event(
        service, recurrence={"freq": "weekly", "weekdays": [2], "count": 2}
    )
    assert (await service.get_event(event_id)).start == ms(12, 9)
    assert await listing(service) == [("周会", "12-09 09:00"), ("周会", "12-16 09:00")]


async def test_edit_single_occurrence_then_delete_series(
    local_store: LocalStore,
) -> None:
    service = CalendarService(local_store)
    event_id = await weekly_event(service)
    changed = await service.update_event(
        event_id,
        CalendarEventUpdateIn(
            title="周会（改期）", start=ms(12, 15), end=ms(12, 15, 11)
        ),
        "this",
        ms(12, 14),
    )
    assert changed.id != event_id and changed.recurrence is None
    assert await listing(service) == [
        ("周会", "12-07 09:00"),
        ("周会（改期）", "12-15 09:00"),
        ("周会", "12-21 09:00"),
        ("周会", "12-28 09:00"),
        ("周会", "01-04 09:00"),
    ]
    await service.delete_event(event_id, "this", ms(12, 21))
    assert len(await listing(service)) == 4
    # 删除整个系列时，单独改期的那一次一并删除。
    await service.delete_event(event_id)
    assert await listing(service) == []


async def test_edit_future_occurrences_splits_series(local_store: LocalStore) -> None:
    service = CalendarService(local_store)
    event_id = await weekly_event(service)
    later = await service.update_event(
        event_id,
        CalendarEventUpdateIn(start=ms(12, 22, 14), end=ms(12, 22, 15)),
        "future",
        ms(12, 21),
    )
    assert later.id != event_id
    assert later.recurrence is not None
    assert (later.recurrence.weekdays, later.recurrence.count) == ([1], 3)
    assert await listing(service) == [
        ("周会", "12-07 09:00"),
        ("周会", "12-14 09:00"),
        ("周会", "12-22 14:00"),
        ("周会", "12-29 14:00"),
        ("周会", "01-05 14:00"),
    ]
    await service.delete_event(later.id, "future", ms(12, 29, 14))
    assert len(await listing(service)) == 3


async def test_edit_all_moves_every_occurrence(local_store: LocalStore) -> None:
    service = CalendarService(local_store)
    event_id = await weekly_event(service)
    await service.delete_event(event_id, "this", ms(12, 21))
    await service.update_event(
        event_id,
        CalendarEventUpdateIn(start=ms(12, 15, 10), end=ms(12, 15, 12)),
        "all",
        ms(12, 14),
    )
    assert await listing(service) == [
        ("周会", "12-08 10:00"),
        ("周会", "12-15 10:00"),
        ("周会", "12-29 10:00"),
        ("周会", "01-05 10:00"),
    ]
    # 取消重复时留下所选的那一次。
    await service.update_event(
        event_id, CalendarEventUpdateIn(recurrence=None), "all", ms(12, 29, 10)
    )
    assert await listing(service) == [("周会", "12-29 10:00")]


async def test_scope_validation_and_old_records(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    async with local_store.transaction():
        # 升级前保存的日程没有重复和提醒字段。
        local_store.write_items(
            EVENTS_INDEX,
            [
                {
                    "id": "evt_old",
                    "title": "旧日程",
                    "groupId": None,
                    "start": ms(12, 8),
                    "end": ms(12, 8, 10),
                    "allDay": False,
                    "notes": "",
                    "createdAt": 1,
                    "updatedAt": 1,
                }
            ],
        )
    event_id = await weekly_event(CalendarService(local_store))
    url = f"/api/v1/calendar/events/{event_id}"
    async with api_client as client:
        listed = await client.get(
            "/api/v1/calendar/events",
            params={"start": ms(12, 7, 0), "end": ms(12, 9, 0)},
        )
        old = await client.patch(
            "/api/v1/calendar/events/evt_old", json={"reminderMinutes": 10}
        )
        missing = await client.patch(
            url, params={"scope": "this", "occurrence": ms(12, 8)}, json={"title": "x"}
        )
        no_occurrence = await client.delete(url, params={"scope": "future"})
        rule_on_one = await client.patch(
            url,
            params={"scope": "this", "occurrence": ms(12, 14)},
            json={"recurrence": {"freq": "daily"}},
        )
        both_limits = await client.patch(
            url, json={"recurrence": {"freq": "daily", "count": 2, "until": 5}}
        )
        empty = await client.patch(
            url, json={"recurrence": {"freq": "daily", "until": ms(1, 1)}}
        )
    assert [item["title"] for item in listed.json()["items"]] == ["周会", "旧日程"]
    assert old.json()["reminderMinutes"] == 10
    assert missing.status_code == no_occurrence.status_code == 404
    assert rule_on_one.json()["code"] == "calendar_scope_invalid"
    assert both_limits.status_code == 422
    assert empty.json()["code"] == "calendar_recurrence_empty"


async def test_system_sync_leaves_repeating_events_alone(
    local_store: LocalStore,
) -> None:
    service = CalendarService(local_store)
    sync = OrganizerSync(local_store, "calendar")
    await sync.configure(OrganizerBinding(calendarId="selected", label="专用"))
    event_id = await weekly_event(service)
    await service.update_event(
        event_id, CalendarEventUpdateIn(title="改期"), "this", ms(12, 14)
    )
    single = await service.create_event(
        CalendarEventIn(title="单次", start=ms(12, 8), end=ms(12, 8, 10))
    )
    result = await sync.prepare(
        OrganizerPlanIn(
            calendarId="selected", start=ms(12, 1), end=ms(12, 31), items=[]
        )
    )
    assert [change["localId"] for change in result["mutations"]] == [single.id]


# ---- 提醒 ----


class Clock:
    def __init__(self, now: int) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


async def remind(
    store: LocalStore, saved_at: int, reminder: int | None, **fields: object
) -> str:
    event_id = await weekly_event(
        CalendarService(store), reminderMinutes=reminder, **fields
    )
    async with store.transaction():
        items = store.read_items(EVENTS_INDEX)
        for item in items:
            if item["id"] == event_id:
                item["updatedAt"] = saved_at
        store.write_items(EVENTS_INDEX, items)
    return event_id


async def test_reminder_notifies_once_and_stays_until_settled(
    local_store: LocalStore,
) -> None:
    event_id = await remind(local_store, ms(12, 1), 10)
    clock = Clock(ms(12, 7, 8, 49))
    reminders = CalendarReminders(local_store, clock)
    assert await reminders.take_notices() == []
    clock.now = ms(12, 7, 8, 50)
    notices = await reminders.take_notices()
    assert [(item.title, item.body, item.at) for item in notices] == [
        ("周会", "今天 09:00–10:00", ms(12, 7))
    ]
    assert await reminders.take_notices() == []
    assert [item.event_id for item in (await reminders.active()).items] == [event_id]

    snooze = CalendarReminderIn(start=ms(12, 7), snoozeMinutes=5)
    assert (await reminders.settle(event_id, snooze)).items == []
    clock.now += 5 * MINUTE
    assert len(await reminders.take_notices()) == 1
    assert len((await reminders.active()).items) == 1

    # 针对另一次的操作不影响当前提醒。
    other = CalendarReminderIn(start=ms(12, 14))
    assert len((await reminders.settle(event_id, other)).items) == 1
    done = CalendarReminderIn(start=ms(12, 7))
    assert (await reminders.settle(event_id, done)).items == []
    clock.now = ms(12, 8)
    assert await reminders.take_notices() == []


async def test_repeating_reminder_only_keeps_latest_occurrence(
    local_store: LocalStore,
) -> None:
    await remind(local_store, ms(12, 1), 0)
    clock = Clock(ms(12, 22))
    reminders = CalendarReminders(local_store, clock)
    # 应用关闭三周后重新打开，只补最近一次。
    assert [item.at for item in await reminders.take_notices()] == [ms(12, 21)]
    clock.now = ms(12, 28)
    assert [item.at for item in await reminders.take_notices()] == [ms(12, 28)]
    assert [item.start for item in (await reminders.active()).items] == [ms(12, 28)]


async def test_past_moved_and_deleted_events_do_not_remind(
    local_store: LocalStore,
) -> None:
    service = CalendarService(local_store)
    await remind(local_store, ms(12, 7, 9, 5), 0, recurrence=None)
    await remind(local_store, ms(12, 1), None)
    clock = Clock(ms(12, 7, 9, 6))
    reminders = CalendarReminders(local_store, clock)
    assert await reminders.take_notices() == []

    event_id = await remind(local_store, ms(12, 1), 0, recurrence=None)
    assert len(await reminders.take_notices()) == 1
    await service.delete_event(event_id)
    assert (await reminders.active()).items == []


async def test_notice_route_needs_the_desktop_host(
    api_client: AsyncClient, local_store: LocalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UIKANA_ORGANIZER_HOST_TOKEN", "host-token")
    url = "/internal/v1/desktop/notices"
    async with api_client as client:
        denied = await client.post(url)
        allowed = await client.post(url, headers={"Authorization": "Bearer host-token"})
        listed = await client.get("/api/v1/calendar/reminders")
    assert denied.status_code == 403
    assert allowed.json() == []
    assert listed.json() == {"items": []}
