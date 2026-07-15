import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio


async def test_folder_crud_move_and_dissolve(api_client: AsyncClient) -> None:
    async with api_client as client:
        first = await client.post(
            "/api/v1/conversation-folders", json={"name": " 项目 "}
        )
        duplicate = await client.post(
            "/api/v1/conversation-folders", json={"name": "项目"}
        )
        empty = await client.post("/api/v1/conversation-folders", json={"name": " "})
        folder_id = first.json()["id"]
        await client.post("/api/v1/conversations", json={"id": "conv", "title": "会话"})
        moved = await client.patch(
            "/api/v1/conversations/conv", json={"folderId": folder_id}
        )
        dissolved = await client.delete(f"/api/v1/conversation-folders/{folder_id}")
        listed = await client.get("/api/v1/conversations")

    assert first.json()["name"] == "项目"
    assert duplicate.json()["id"] != folder_id
    assert empty.status_code == 400
    assert moved.json()["folderId"] == folder_id
    assert dissolved.json() == {"ok": True}
    conversation = next(
        item for item in listed.json()["conversations"] if item["id"] == "conv"
    )
    assert conversation["folderId"] is None


async def test_patch_omitted_folder_does_not_move(api_client: AsyncClient) -> None:
    async with api_client as client:
        folder = await client.post("/api/v1/conversation-folders", json={"name": "组"})
        folder_id = folder.json()["id"]
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv", "title": "旧", "folderId": folder_id},
        )
        renamed = await client.patch("/api/v1/conversations/conv", json={"title": "新"})
        ungrouped = await client.patch(
            "/api/v1/conversations/conv", json={"folderId": None}
        )
    assert renamed.json()["folderId"] == folder_id
    assert ungrouped.json()["folderId"] is None
