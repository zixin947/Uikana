from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.store import JsonObject, LocalStore

_MAX_FRAME = 2 * 1024 * 1024


def _tokens(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 1_000_000_000 else None


@dataclass(frozen=True)
class TokenUsage:
    input: int
    output: int


class ProviderUsageReader:
    """旁路读取供应商用量。原始响应块仍直接下传给内核。"""

    def __init__(self, streaming: bool) -> None:
        self.streaming = streaming
        self.pending = bytearray()
        self.dropping = False
        self.reported: TokenUsage | None = None

    def _capture(self, raw: bytes) -> None:
        if b'"usage"' not in raw:
            return
        try:
            obj = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return
        if not isinstance(obj, dict):
            return
        body = obj.get("response", obj)
        data = body.get("usage") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            return
        prompt = _tokens(data.get("prompt_tokens", data.get("input_tokens")))
        answer = _tokens(data.get("completion_tokens", data.get("output_tokens")))
        if prompt is not None and answer is not None:
            self.reported = TokenUsage(prompt, answer)

    def add(self, chunk: bytes) -> None:
        if not self.streaming:
            if len(self.pending) + len(chunk) > _MAX_FRAME:
                self.pending.clear()
                self.dropping = True
            elif not self.dropping:
                self.pending.extend(chunk)
            return
        for piece in chunk.splitlines(keepends=True):
            ends_line = piece.endswith(b"\n")
            if not self.dropping and len(self.pending) + len(piece) <= _MAX_FRAME:
                self.pending.extend(piece)
            else:
                self.dropping = True
            if ends_line:
                if not self.dropping and self.pending.startswith(b"data:"):
                    self._capture(bytes(self.pending[5:]).strip())
                self.dropping = False
                self.pending.clear()

    def finish(self) -> TokenUsage | None:
        if not self.dropping and self.pending:
            if not self.streaming:
                self._capture(bytes(self.pending))
            elif self.pending.startswith(b"data:"):
                self._capture(bytes(self.pending[5:]).strip())
        return self.reported


async def write_usage(
    store: LocalStore,
    conversation_id: str,
    run_id: UUID,
    model: str,
    channel_id: str,
    reported: TokenUsage | None,
    *,
    interrupted: bool,
) -> None:
    now = datetime.now(UTC)
    async with store.transaction():
        store.append_jsonl(
            f"models/usage/{now.date().isoformat()}.jsonl",
            {
                "conversationId": conversation_id,
                "runId": str(run_id),
                "model": model,
                "channelId": channel_id,
                "at": int(now.timestamp() * 1000),
                "input": reported.input if reported else None,
                "output": reported.output if reported else None,
                "interrupted": interrupted,
            },
        )


async def summarize_usage(
    store: LocalStore, days: int, conversation: str | None
) -> JsonObject:
    now = datetime.now(UTC).date()
    summaries: dict[tuple[str, str], JsonObject] = {}
    conversations: dict[str, int] = defaultdict(int)
    counts = {"requests": 0, "input": 0, "output": 0, "missing": 0, "interrupted": 0}
    by_day = [
        f"models/usage/{(now - timedelta(days=offset)).isoformat()}.jsonl"
        for offset in range(days)
    ]
    async with store.transaction():
        for path in by_day:
            for row in store.read_jsonl(path):
                owner, model, channel = (
                    row.get("conversationId"),
                    row.get("model"),
                    row.get("channelId"),
                )
                if (
                    not isinstance(owner, str)
                    or not isinstance(model, str)
                    or not isinstance(channel, str)
                ):
                    continue
                conversations[owner] += 1
                if conversation and owner != conversation:
                    continue
                series = summaries.setdefault(
                    (model, channel),
                    {"model": model, "channelId": channel, **dict.fromkeys(counts, 0)},
                )
                prompt, answer = _tokens(row.get("input")), _tokens(row.get("output"))
                for target in (counts, series):
                    target["requests"] += 1
                    target["interrupted"] += int(row.get("interrupted") is True)
                    if prompt is None or answer is None:
                        target["missing"] += 1
                    else:
                        target["input"] += prompt
                        target["output"] += answer
    values = sorted(summaries.values(), key=lambda item: item["requests"], reverse=True)
    ids = sorted(conversations, key=conversations.__getitem__, reverse=True)
    return {
        "totals": counts,
        "models": values,
        "conversations": ids[:100],
        "days": days,
    }
