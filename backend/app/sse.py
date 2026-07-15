import codecs
import json
from collections.abc import AsyncIterator
from typing import Any


def encode_sse(event: str, payload: dict[str, Any]) -> bytes:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {data}\n\n".encode()


async def iter_sse_events(
    chunks: AsyncIterator[bytes],
    *,
    skip_invalid: bool = False,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    decoder = codecs.getincrementaldecoder("utf-8")()
    buffer = ""
    async for chunk in chunks:
        buffer += decoder.decode(chunk)
        while "\n\n" in buffer:
            raw_event, buffer = buffer.split("\n\n", 1)
            try:
                parsed = parse_sse_event(raw_event)
            except (json.JSONDecodeError, ValueError):
                if skip_invalid:
                    continue
                raise
            if parsed is not None:
                yield parsed

    buffer += decoder.decode(b"", final=True)
    if buffer.strip():
        try:
            parsed = parse_sse_event(buffer)
        except (json.JSONDecodeError, ValueError):
            if skip_invalid:
                return
            raise
        if parsed is not None:
            yield parsed


def parse_sse_event(raw_event: str) -> tuple[str, dict[str, Any]] | None:
    event = "message"
    data_lines: list[str] = []
    for line in raw_event.splitlines():
        if line.startswith("event:"):
            event = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            data_lines.append(line.removeprefix("data:").strip())

    if not data_lines:
        return None

    data = "\n".join(data_lines)
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError("SSE payload must be a JSON object")
    return event, payload
