from typing import Literal

import pytest
from httpx import AsyncClient

from app.api.chat import trim_messages_for_context
from app.schemas.chat import ChatMessageIn

pytestmark = pytest.mark.anyio


def message(
    message_id: str, role: Literal["system", "user", "assistant"]
) -> ChatMessageIn:
    return ChatMessageIn(id=message_id, role=role, content=message_id)


def test_trim_messages_for_context() -> None:
    messages = [
        message("u1", "user"),
        message("a1", "assistant"),
        message("u2", "user"),
        message("a2", "assistant"),
        message("u3", "user"),
    ]
    assert [item.id for item in trim_messages_for_context(messages, 0, None)] == ["u3"]
    assert [
        item.id for item in trim_messages_for_context(messages, "infinite", "a1")
    ] == ["u2", "a2", "u3"]


async def test_context_length_and_divider_crud(api_client: AsyncClient) -> None:
    async with api_client as client:
        created = await client.post(
            "/api/v1/conversations",
            json={"id": "ctx", "title": "上下文", "contextLength": 5},
        )
        await client.post(
            "/api/v1/conversations/ctx/messages",
            json={"id": "m1", "role": "user", "content": "消息"},
        )
        divider = await client.post(
            "/api/v1/conversations/ctx/context-dividers", json={"messageId": "m1"}
        )
        listed = await client.get("/api/v1/conversations/ctx/messages")
        deleted = await client.delete("/api/v1/conversations/ctx/context-dividers/m1")
        after = await client.get("/api/v1/conversations/ctx/messages")
        invalid = await client.patch(
            "/api/v1/conversations/ctx", json={"contextLength": 3}
        )

    assert created.json()["contextLength"] == 5
    assert divider.status_code == 200
    assert listed.json()["contextDividers"] == ["m1"]
    assert deleted.json() == {"ok": True}
    assert after.json()["contextDividers"] == []
    assert after.json()["messages"][0]["id"] == "m1"
    assert invalid.status_code == 422
