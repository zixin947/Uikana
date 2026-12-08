"""等待桌面端弹出的系统通知。

Business API 没有窗口，通知先放在内存里，由 Electron 主进程凭宿主令牌定时取走并弹出。
两端随应用一起启停，不需要落盘。
"""

from collections import deque
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.store import LocalStore

_LIMIT = 50


class DesktopNotice(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["automation", "reminder"]
    title: str
    body: str
    conversation_id: str | None = Field(default=None, alias="conversationId")
    at: int | None = None


class DesktopNotices:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        self._items: deque[DesktopNotice] = deque(maxlen=_LIMIT)

    def push(self, notice: DesktopNotice) -> None:
        self._items.append(notice)

    def take(self) -> list[DesktopNotice]:
        items = list(self._items)
        self._items.clear()
        return items


_notices: dict[int, DesktopNotices] = {}


def get_desktop_notices(store: LocalStore) -> DesktopNotices:
    notices = _notices.get(id(store))
    if notices is None or notices.store is not store:
        notices = DesktopNotices(store)
        _notices[id(store)] = notices
    return notices
