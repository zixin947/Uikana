from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_HEX_COLOR = r"^#[0-9a-fA-F]{6}$"

# 重复日程的修改范围：仅此次、此次及以后、整个系列。
EventScope = Literal["this", "future", "all"]


class CalendarRecurrence(BaseModel):
    """重复规则。weekdays 以 0 表示周一，仅每周重复使用。"""

    model_config = ConfigDict(extra="forbid")

    freq: Literal["daily", "weekly", "monthly", "yearly"]
    interval: int = Field(default=1, ge=1, le=99)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    until: int | None = Field(default=None, ge=0)
    count: int | None = Field(default=None, ge=1, le=999)

    @field_validator("weekdays")
    @classmethod
    def _unique_weekdays(cls, value: list[int]) -> list[int]:
        if any(day not in range(7) for day in value):
            raise ValueError("星期应在 0 到 6 之间。")
        return sorted(set(value))

    @model_validator(mode="after")
    def _single_limit(self) -> "CalendarRecurrence":
        if self.until is not None and self.count is not None:
            raise ValueError("截止日期与重复次数只能设置一项。")
        return self


class CalendarEventIn(BaseModel):
    """reminderMinutes 为提前提醒的分钟数，负数表示开始之后，供全天日程在当天提醒。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = Field(max_length=200)
    group_id: str | None = Field(default=None, alias="groupId", max_length=80)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    all_day: bool = Field(default=False, alias="allDay")
    notes: str = Field(default="", max_length=20_000)
    recurrence: CalendarRecurrence | None = None
    reminder_minutes: int | None = Field(
        default=None, alias="reminderMinutes", ge=-1440, le=40_320
    )


class CalendarEventUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str | None = Field(default=None, max_length=200)
    group_id: str | None = Field(default=None, alias="groupId", max_length=80)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    all_day: bool | None = Field(default=None, alias="allDay")
    notes: str | None = Field(default=None, max_length=20_000)
    recurrence: CalendarRecurrence | None = None
    reminder_minutes: int | None = Field(
        default=None, alias="reminderMinutes", ge=-1440, le=40_320
    )


class CalendarEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    group_id: str | None = Field(alias="groupId")
    start: int
    end: int
    all_day: bool = Field(alias="allDay")
    notes: str
    recurrence: CalendarRecurrence | None = None
    reminder_minutes: int | None = Field(default=None, alias="reminderMinutes")
    # 重复日程按范围查询时，每次单独成为一项，此处为该次的开始时间。
    occurrence: int | None = None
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


class CalendarReminderOut(BaseModel):
    """已到时间且尚未处理的提醒。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    event_id: str = Field(alias="eventId")
    title: str
    start: int
    end: int
    all_day: bool = Field(alias="allDay")


class CalendarRemindersOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CalendarReminderOut]


class CalendarReminderIn(BaseModel):
    """处理一条提醒。start 用来确认处理的是界面上看到的那一次。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    start: int = Field(ge=0)
    snooze_minutes: Literal[5, 10, 30, 60] | None = Field(
        default=None, alias="snoozeMinutes"
    )
