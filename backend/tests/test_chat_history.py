import pytest
from httpx import AsyncClient

from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def test_quick_conversation_preserves_active_conversation(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        first = (
            (await client.post("/api/v1/conversations", json={"title": "当前会话"}))
            .raise_for_status()
            .json()
        )
        second = (
            (
                await client.post(
                    "/api/v1/conversations",
                    json={"title": "快速任务", "activate": False},
                )
            )
            .raise_for_status()
            .json()
        )
        listed = (await client.get("/api/v1/conversations")).raise_for_status().json()
        assert listed["activeConversationId"] == first["id"]
        assert second["id"] in {entry["id"] for entry in listed["conversations"]}


async def test_conversation_message_crud_and_restart(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    async with api_client as client:
        created = await client.post(
            "/api/v1/conversations",
            json={"id": "conv_1", "title": "新的会话", "createdAt": 1000},
        )
        message = await client.post(
            "/api/v1/conversations/conv_1/messages",
            json={
                "id": "msg_1",
                "role": "user",
                "content": "正文",
                "attachments": [{"name": "a.txt", "size": 6, "content": "附件正文"}],
            },
        )
        state = await client.put(
            "/api/v1/desktop-state", json={"activeConversationId": "conv_1"}
        )

    assert created.status_code == 200
    assert message.json()["attachments"][0]["content"] == "附件正文"
    assert state.json() == {"activeConversationId": "conv_1"}

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    conversations = await ChatHistoryService(restarted).list_conversations()
    messages = await ChatHistoryService(restarted).list_messages("conv_1")
    assert conversations.active_conversation_id == "conv_1"
    assert messages.messages[0].content == "正文"


async def test_truncate_and_soft_delete(api_client: AsyncClient) -> None:
    async with api_client as client:
        await client.post("/api/v1/conversations", json={"id": "conv", "title": "会话"})
        for message_id in ("m1", "m2", "m3"):
            await client.post(
                "/api/v1/conversations/conv/messages",
                json={"id": message_id, "role": "user", "content": message_id},
            )
        truncated = await client.post(
            "/api/v1/conversations/conv/messages/truncate",
            json={"fromMessageId": "m2", "includeFrom": True},
        )
        deleted = await client.delete("/api/v1/conversations/conv")

    assert [item["id"] for item in truncated.json()["messages"]] == ["m1"]
    assert deleted.json() == {"ok": True}


async def test_empty_store_is_usable(local_store: LocalStore) -> None:
    service = ChatHistoryService(local_store)
    result = await service.list_conversations()
    assert result.conversations == []
    created = await service.create_conversation(
        ConversationCreateIn(id="direct", title="直接创建")
    )
    assert created.id == "direct"
