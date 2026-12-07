from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OrganizerKind = Literal["reminders", "calendar"]


class OrganizerBody(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True, extra="forbid", str_strip_whitespace=True
    )

    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=20_000)
    due_at: int | None = Field(default=None, alias="dueAt", ge=0)
    completed: bool | None = None
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    all_day: bool | None = Field(default=None, alias="allDay")


class TodoIn(BaseModel):
    model_config = ConfigDict(
        populate_by_name=True, extra="forbid", str_strip_whitespace=True
    )

    title: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=20_000)
    due_at: int | None = Field(default=None, alias="dueAt", ge=0)
    completed: bool = False


class TodoOut(TodoIn):
    id: str
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class TodoPatch(BaseModel):
    model_config = TodoIn.model_config

    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=20_000)
    due_at: int | None = Field(default=None, alias="dueAt", ge=0)
    completed: bool | None = None


class OrganizerBinding(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    calendar_id: str = Field(alias="calendarId", min_length=1, max_length=300)
    label: str = Field(min_length=1, max_length=300)
    group_id: str | None = Field(default=None, alias="groupId", max_length=80)


class OrganizerNativeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=300)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    marker: str | None = Field(default=None, max_length=160)
    body: OrganizerBody


class OrganizerPlanIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    calendar_id: str = Field(alias="calendarId", min_length=1, max_length=300)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    items: list[OrganizerNativeItem] = Field(max_length=512)


class OrganizerMutationResult(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    local_id: str = Field(alias="localId", min_length=1, max_length=160)
    item: OrganizerNativeItem | None = None
    conflict: bool


class OrganizerFinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: str = Field(min_length=32, max_length=32)
    results: list[OrganizerMutationResult] = Field(max_length=64)
