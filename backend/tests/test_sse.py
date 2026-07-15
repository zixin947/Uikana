from collections.abc import AsyncIterator

import pytest

from app.sse import iter_sse_events


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_iter_sse_events_handles_split_utf8_and_frame() -> None:
    frame = 'event: message\ndata: {"text":"你"}\n\n'.encode()
    first_split = frame.index("你".encode()[:1])
    chunks = [
        frame[:first_split],
        frame[first_split : first_split + 1],
        frame[first_split + 1 : -2],
        frame[-2:],
    ]

    async def chunk_iter() -> AsyncIterator[bytes]:
        for chunk in chunks:
            yield chunk

    events = [event async for event in iter_sse_events(chunk_iter())]

    assert events == [("message", {"text": "你"})]
