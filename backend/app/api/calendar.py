from fastapi import APIRouter, Depends, Query

from app.dependencies import get_store
from app.schemas.calendar import (
    CalendarEventIn,
    CalendarEventOut,
    CalendarEventsOut,
    CalendarEventUpdateIn,
    CalendarGroupIn,
    CalendarGroupOut,
    CalendarGroupsOut,
    CalendarReminderIn,
    CalendarRemindersOut,
    EventScope,
)
from app.schemas.conversations import DeleteOut
from app.services.calendar import CalendarService
from app.services.calendar_reminders import CalendarReminders
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/calendar", tags=["calendar"])


def get_calendar_service(store: LocalStore = Depends(get_store)) -> CalendarService:
    return CalendarService(store)


@router.get("/events", response_model=CalendarEventsOut)
async def list_events(
    start: int | None = Query(default=None, ge=0),
    end: int | None = Query(default=None, ge=0),
    service: CalendarService = Depends(get_calendar_service),
) -> CalendarEventsOut:
    return await service.list_events(start, end)


@router.post("/events", response_model=CalendarEventOut)
async def create_event(
    request: CalendarEventIn,
    service: CalendarService = Depends(get_calendar_service),
) -> CalendarEventOut:
    return await service.create_event(request)


@router.patch("/events/{event_id}", response_model=CalendarEventOut)
async def update_event(
    event_id: str,
    request: CalendarEventUpdateIn,
    scope: EventScope = "all",
    occurrence: int | None = Query(default=None, ge=0),
    service: CalendarService = Depends(get_calendar_service),
) -> CalendarEventOut:
    return await service.update_event(event_id, request, scope, occurrence)


@router.delete("/events/{event_id}", response_model=DeleteOut)
async def delete_event(
    event_id: str,
    scope: EventScope = "all",
    occurrence: int | None = Query(default=None, ge=0),
    service: CalendarService = Depends(get_calendar_service),
) -> DeleteOut:
    await service.delete_event(event_id, scope, occurrence)
    return DeleteOut()


@router.get("/reminders", response_model=CalendarRemindersOut)
async def list_reminders(
    store: LocalStore = Depends(get_store),
) -> CalendarRemindersOut:
    return await CalendarReminders(store).active()


@router.post("/reminders/{event_id}", response_model=CalendarRemindersOut)
async def settle_reminder(
    event_id: str,
    request: CalendarReminderIn,
    store: LocalStore = Depends(get_store),
) -> CalendarRemindersOut:
    return await CalendarReminders(store).settle(event_id, request)


@router.get("/groups", response_model=CalendarGroupsOut)
async def list_groups(
    service: CalendarService = Depends(get_calendar_service),
) -> CalendarGroupsOut:
    return await service.list_groups()


@router.post("/groups", response_model=CalendarGroupOut)
async def create_group(
    request: CalendarGroupIn,
    service: CalendarService = Depends(get_calendar_service),
) -> CalendarGroupOut:
    return await service.create_group(request)


@router.delete("/groups/{group_id}", response_model=DeleteOut)
async def delete_group(
    group_id: str,
    service: CalendarService = Depends(get_calendar_service),
) -> DeleteOut:
    await service.delete_group(group_id)
    return DeleteOut()
