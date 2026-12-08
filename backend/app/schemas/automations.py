from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

_CLOCK = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"

ScheduleKind = Literal["interval", "daily", "weekly", "monthly", "once"]
RunDays = Literal["everyday", "weekdays", "weekends", "custom"]
AutomationRunStatus = Literal["running", "completed", "failed", "cancelled"]
AutomationNotify = Literal["always", "success", "error", "never"]

# 空值沿用模型设置，default 固定使用默认模型，其余为模型渠道 id。
_CHANNEL = r"^(default|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})$"


class ScheduleWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str = Field(pattern=_CLOCK)
    end: str = Field(pattern=_CLOCK)


class AutomationSchedule(BaseModel):
    """运行频率。weekdays / customDays 以 0 表示周一。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: ScheduleKind = "interval"
    interval_minutes: int = Field(default=60, ge=1, le=10_080, alias="intervalMinutes")
    time: str = Field(default="09:00", pattern=_CLOCK)
    weekdays: list[int] = Field(default_factory=lambda: [0])
    day_of_month: int = Field(default=1, ge=1, le=31, alias="dayOfMonth")
    at: int | None = Field(default=None, ge=0)
    window: ScheduleWindow | None = None
    days: RunDays = "everyday"
    custom_days: list[int] = Field(default_factory=list, alias="customDays")


class AutomationIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = Field(default="定时任务", max_length=120)
    prompt: str = Field(default="", max_length=20_000)
    enabled: bool = False
    schedule: AutomationSchedule = Field(default_factory=AutomationSchedule)
    max_runs: int | None = Field(default=None, ge=1, le=100_000, alias="maxRuns")
    folder_id: str | None = Field(default=None, alias="folderId", max_length=160)
    channel_id: str | None = Field(default=None, alias="channelId", pattern=_CHANNEL)
    notify: AutomationNotify = "always"


class AutomationUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str | None = Field(default=None, max_length=120)
    prompt: str | None = Field(default=None, max_length=20_000)
    enabled: bool | None = None
    schedule: AutomationSchedule | None = None
    max_runs: int | None = Field(default=None, ge=1, le=100_000, alias="maxRuns")
    folder_id: str | None = Field(default=None, alias="folderId", max_length=160)
    channel_id: str | None = Field(default=None, alias="channelId", pattern=_CHANNEL)
    notify: AutomationNotify | None = None


class AutomationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    prompt: str
    enabled: bool
    schedule: AutomationSchedule
    max_runs: int | None = Field(alias="maxRuns")
    folder_id: str | None = Field(alias="folderId")
    channel_id: str | None = Field(default=None, alias="channelId")
    notify: AutomationNotify = "always"
    run_count: int = Field(alias="runCount")
    failure_count: int = Field(default=0, alias="failureCount")
    running: bool
    last_run_at: int | None = Field(alias="lastRunAt")
    next_run_at: int | None = Field(alias="nextRunAt")
    last_status: AutomationRunStatus | None = Field(alias="lastStatus")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class AutomationsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AutomationOut]


class AutomationRunOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    task_id: str = Field(alias="taskId")
    conversation_id: str = Field(alias="conversationId")
    status: AutomationRunStatus
    error: str | None = None
    started_at: int = Field(alias="startedAt")
    finished_at: int | None = Field(default=None, alias="finishedAt")


class AutomationRunsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AutomationRunOut]
