"""单 run 的有界输入队列。登记、提取和封口均在当前事件循环内同步完成。"""

from dataclasses import dataclass, field
from typing import Literal

from errors import RuntimeStateError
from harness.protocol import RunInputInternalIn, RunInputInternalOut


@dataclass
class InboxEntry:
    request: RunInputInternalIn = field(repr=False)
    state: Literal["buffered", "consumed", "late"] = "buffered"

    def receipt(self) -> RunInputInternalOut:
        return RunInputInternalOut(
            inputId=self.request.input_id,
            sequence=self.request.sequence,
            state=self.state,
        )


@dataclass
class TurnInbox:
    entries: dict[str, InboxEntry] = field(default_factory=dict, repr=False)
    sealed: bool = False
    question_id: str | None = None
    source_id: str | None = None

    def offer(self, item: RunInputInternalIn) -> RunInputInternalOut:
        key = str(item.input_id)
        earlier = self.entries.get(key)
        if earlier:
            if earlier.request != item:
                raise RuntimeStateError(
                    "agent_input_conflict", "相同输入编号的内容有变。"
                )
            return earlier.receipt()
        if len(self.entries) >= 32:
            raise RuntimeStateError("agent_input_limit", "本轮补充次数已达上限。", 429)
        if (
            self.entries
            and item.sequence <= next(reversed(self.entries.values())).request.sequence
        ):
            raise RuntimeStateError("agent_input_conflict", "补充消息顺序已变化。")
        entry = InboxEntry(item)
        if self.sealed or (
            item.reply_to_checkpoint_id
            and str(item.reply_to_checkpoint_id) != self.question_id
        ):
            entry.state = "late"
        self.entries[key] = entry
        return entry.receipt()

    def has_reply(self) -> bool:
        return self.question_id is not None and any(
            entry.state == "buffered"
            and str(entry.request.reply_to_checkpoint_id) == self.question_id
            for entry in self.entries.values()
        )

    def drain(self) -> tuple[list[RunInputInternalIn], list[str]]:
        consumed = []
        late = []
        for key, entry in self.entries.items():
            if entry.state != "buffered":
                continue
            ticket = entry.request.reply_to_checkpoint_id
            if ticket is not None and str(ticket) != self.question_id:
                entry.state = "late"
                late.append(key)
                continue
            if ticket is not None:
                self.question_id = None
            entry.state = "consumed"
            consumed.append(entry.request)
        return consumed, late

    def seal(self) -> list[str]:
        self.sealed = True
        self.question_id = None
        for entry in self.entries.values():
            if entry.state == "buffered":
                entry.state = "late"
        return [key for key, entry in self.entries.items() if entry.state == "consumed"]
