import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio


async def test_branch_copies_prefix_attachments_divider_and_new_ids(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={"id": "source", "title": "源会话", "contextLength": 5},
        )
        for message_id, role in (("m1", "user"), ("m2", "assistant"), ("m3", "user")):
            request_body: dict[str, object] = {
                "id": message_id,
                "role": role,
                "content": message_id,
            }
            if message_id == "m1":
                request_body["attachments"] = [
                    {"name": "a.txt", "size": 2, "content": "内容"}
                ]
            await client.post(
                "/api/v1/conversations/source/messages", json=request_body
            )
        await client.post(
            "/api/v1/conversations/source/context-dividers", json={"messageId": "m1"}
        )
        branch = await client.post(
            "/api/v1/conversations/source/branches", json={"messageId": "m2"}
        )
        source_messages = await client.get("/api/v1/conversations/source/messages")

    body = branch.json()
    assert [item["content"] for item in body["messages"]] == ["m1", "m2"]
    assert {item["id"] for item in body["messages"]}.isdisjoint({"m1", "m2"})
    assert body["messages"][0]["attachments"][0]["content"] == "内容"
    assert body["contextDividers"] == [body["messages"][0]["id"]]
    assert len(source_messages.json()["messages"]) == 3
    assert body["conversation"]["folderId"] == body["folder"]["id"]
    assert body["sourceConversation"]["folderId"] == body["folder"]["id"]


async def test_branch_rejects_foreign_message(api_client: AsyncClient) -> None:
    async with api_client as client:
        for conversation_id in ("a", "b"):
            await client.post(
                "/api/v1/conversations",
                json={"id": conversation_id, "title": conversation_id},
            )
        await client.post(
            "/api/v1/conversations/b/messages",
            json={"id": "foreign", "role": "user", "content": "消息"},
        )
        response = await client.post(
            "/api/v1/conversations/a/branches", json={"messageId": "foreign"}
        )
    assert response.status_code == 404
    assert response.json()["code"] == "message_not_found"
