from fastapi import APIRouter, Depends

from app.api.organizer import trusted_organizer_host
from app.dependencies import get_store
from app.services.calendar_reminders import CalendarReminders
from app.services.desktop_notices import DesktopNotice, get_desktop_notices
from app.store import LocalStore

internal = APIRouter(
    prefix="/internal/v1/desktop",
    include_in_schema=False,
    dependencies=[Depends(trusted_organizer_host)],
)


@internal.post("/notices", response_model=list[DesktopNotice])
async def take_notices(store: LocalStore = Depends(get_store)) -> list[DesktopNotice]:
    return [
        *get_desktop_notices(store).take(),
        *await CalendarReminders(store).take_notices(),
    ]
