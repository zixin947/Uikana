from pydantic import BaseModel, ConfigDict, Field

_HEX_COLOR = r"^#[0-9a-fA-F]{6}$"


class CalendarEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = Field(max_length=200)
    group_id: str | None = Field(default=None, alias="groupId", max_length=80)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    all_day: bool = Field(default=False, alias="allDay")
    notes: str = Field(default="", max_length=20_000)


class CalendarEventUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str | None = Field(default=None, max_length=200)
    group_id: str | None = Field(default=None, alias="groupId", max_length=80)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    all_day: bool | None = Field(default=None, alias="allDay")
    notes: str | None = Field(default=None, max_length=20_000)


class CalendarEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    group_id: str | None = Field(alias="groupId")
    start: int
    end: int
    all_day: bool = Field(alias="allDay")
    notes: str
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class CalendarEventsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CalendarEventOut]


class CalendarGroupIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str = Field(max_length=60)
    color: str = Field(pattern=_HEX_COLOR)


class CalendarGroupOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    color: str
    created_at: int = Field(alias="createdAt")


class CalendarGroupsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CalendarGroupOut]
