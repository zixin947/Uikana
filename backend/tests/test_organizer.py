import pytest
from httpx import AsyncClient

from app.schemas.calendar import CalendarEventIn, CalendarGroupIn
from app.schemas.organizer import (
    OrganizerBinding,
    OrganizerFinishIn,
    OrganizerPlanIn,
    TodoIn,
)
from app.services.calendar import CalendarService
from app.services.organizer import OrganizerSync, TodoService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


def native(item_id: str, revision: str, body: dict, marker: str | None = None) -> dict:
    return {"id": item_id, "revision": revision * 64, "marker": marker, "body": body}


def plan(items: list[dict]) -> OrganizerPlanIn:
    return OrganizerPlanIn.model_validate(
        {"calendarId": "selected", "start": 1, "end": 86_400_000, "items": items}
    )


async def test_todo_normal_routes_and_internal_host_boundary(
    api_client: AsyncClient, monkeypatch
) -> None:
    monkeypatch.setenv("UIKANA_ORGANIZER_HOST_TOKEN", "isolated-host-token")
    async with api_client as client:
        row = (
            (await client.post("/api/v1/todos", json={"title": "本地待办"}))
            .raise_for_status()
            .json()
        )
        await client.put(
            "/api/v1/todos/" + row["id"], json={"title": "完成", "completed": True}
        )
        assert (await client.get("/api/v1/todos")).json()[0]["completed"] is True
        endpoint = "/internal/v1/organizer/reminders/binding"
        assert (await client.get(endpoint)).status_code == 403
        auth = {"Authorization": "Bearer isolated-host-token"}
        assert (
            await client.get(
                endpoint, headers={**auth, "Origin": "https://example.test"}
            )
        ).status_code == 403
        reply = await client.post(
            endpoint, headers=auth, json={"calendarId": "selected", "label": "测试列表"}
        )
        assert reply.raise_for_status().json()["label"] == "测试列表"
        assert (await client.get(endpoint, headers=auth)).json()[
            "calendarId"
        ] == "selected"
        await client.delete("/api/v1/todos/" + row["id"])
        assert (await client.get("/api/v1/todos")).json() == []


async def test_two_way_todo_sync_with_conflict_and_idempotent_link(
    local_store: LocalStore,
) -> None:
    sync = OrganizerSync(local_store, "reminders")
    service = TodoService(local_store)
    await sync.configure(OrganizerBinding(calendarId="selected", label="测试列表"))
    local = await service.save(TodoIn(title="待导出"))
    remote_body = {"title": "远端待导入", "notes": "", "completed": False}
    first = await sync.prepare(plan([native("remote-one", "a", remote_body)]))
    assert first["imported"] == 1
    assert first["mutations"] == [
        {
            "localId": local.id,
            "nativeId": None,
            "expected": None,
            "body": {"title": "待导出", "notes": "", "completed": False},
        }
    ]
    pushed = native("remote-two", "b", first["mutations"][0]["body"], local.id)
    assert (
        await sync.finish(
            OrganizerFinishIn.model_validate(
                {
                    "ticket": first["ticket"],
                    "results": [
                        {"localId": local.id, "item": pushed, "conflict": False}
                    ],
                }
            )
        )
    )["exported"] == 1

    remote_body["completed"] = True
    second = await sync.prepare(plan([native("remote-one", "c", remote_body), pushed]))
    assert second["imported"] == 1 and second["mutations"] == []
    assert (
        len(service.list()) == 2
        and next(
            item for item in service.list() if item.title == "远端待导入"
        ).completed
    )
    await sync.finish(OrganizerFinishIn(ticket=second["ticket"], results=[]))

    await service.save(TodoIn(title="本地修改"), local.id)
    conflicting = native(
        "remote-two",
        "d",
        {"title": "远端修改", "notes": "", "completed": True},
        local.id,
    )
    third = await sync.prepare(
        plan([native("remote-one", "c", remote_body), conflicting])
    )
    assert third["conflicts"] == 1 and third["mutations"] == []
    assert (
        next(item for item in service.list() if item.id == local.id).title == "本地修改"
    )
    await sync.finish(OrganizerFinishIn(ticket=third["ticket"], results=[]))


async def test_calendar_sync_limits_scope_to_bound_group_and_range(
    local_store: LocalStore,
) -> None:
    service = CalendarService(local_store)
    group = await service.create_group(
        CalendarGroupIn(name="测试日历", color="#112233")
    )
    sync = OrganizerSync(local_store, "calendar")
    await sync.configure(
        OrganizerBinding(calendarId="selected", label="专用", groupId=group.id)
    )
    ready = await service.create_event(
        CalendarEventIn(title="应同步", groupId=group.id, start=100, end=200)
    )
    await service.create_event(CalendarEventIn(title="其他分组", start=100, end=200))
    await service.create_event(
        CalendarEventIn(
            title="范围外", groupId=group.id, start=90_000_000, end=90_000_100
        )
    )
    remote_body = {
        "title": "系统日程",
        "notes": "",
        "start": 200,
        "end": 300,
        "allDay": False,
    }
    result = await sync.prepare(plan([native("remote-event", "a", remote_body)]))
    assert result["imported"] == 1
    assert [change["localId"] for change in result["mutations"]] == [ready.id]
    remote = next(
        item for item in (await service.list_events()).items if item.title == "系统日程"
    )
    assert remote.group_id == group.id
    await sync.finish(OrganizerFinishIn(ticket=result["ticket"], results=[]))
