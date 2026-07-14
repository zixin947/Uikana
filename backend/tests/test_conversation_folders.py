from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import get_db_session
from app.main import app
from app.models import metadata
from app.models.chat_history import conversation_folders
from app.services.chat_history import source_conversation_for_branch_query


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def clear_dependency_overrides() -> Iterator[None]:
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.fixture
async def sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield maker
    finally:
        await engine.dispose()


@pytest.fixture
def api_client(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncClient:
    async def override_db_session() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db_session] = override_db_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def create_message(
    client: AsyncClient,
    conversation_id: str,
    message_id: str,
    *,
    role: str = "user",
    content: str = "消息",
) -> None:
    await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "id": message_id,
            "role": role,
            "content": content,
            "createdAt": 1_700_000_001_000,
        },
    )


def test_branch_source_query_uses_postgres_row_lock() -> None:
    compiled = source_conversation_for_branch_query("conv_lock").compile(
        dialect=postgresql.dialect()  # type: ignore[no-untyped-call]
    )

    assert "FOR UPDATE" in str(compiled)


@pytest.mark.anyio
async def test_folder_crud_allows_duplicate_names_and_rejects_empty(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        first_response = await client.post(
            "/api/v1/conversation-folders",
            json={"name": " 项目 "},
        )
        duplicate_response = await client.post(
            "/api/v1/conversation-folders",
            json={"name": "项目"},
        )
        empty_response = await client.post(
            "/api/v1/conversation-folders",
            json={"name": "   "},
        )
        rename_response = await client.patch(
            f"/api/v1/conversation-folders/{first_response.json()['id']}",
            json={"name": " 新名称 "},
        )
        missing_patch_response = await client.patch(
            "/api/v1/conversation-folders/missing",
            json={"name": "不存在"},
        )
        missing_delete_response = await client.delete(
            "/api/v1/conversation-folders/missing"
        )

    assert first_response.status_code == 200
    assert first_response.json()["name"] == "项目"
    assert duplicate_response.status_code == 200
    assert duplicate_response.json()["id"] != first_response.json()["id"]
    assert empty_response.status_code == 400
    assert empty_response.json()["code"] == "invalid_folder_name"
    assert rename_response.json()["name"] == "新名称"
    assert missing_patch_response.status_code == 404
    assert missing_patch_response.json()["code"] == "folder_not_found"
    assert missing_delete_response.status_code == 404
    assert missing_delete_response.json()["code"] == "folder_not_found"


@pytest.mark.anyio
async def test_conversation_patch_moves_into_and_out_of_folder(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        folder_response = await client.post(
            "/api/v1/conversation-folders",
            json={"name": "工作"},
        )
        folder_id = folder_response.json()["id"]
        create_response = await client.post(
            "/api/v1/conversations",
            json={
                "id": "conv_move",
                "title": "待整理",
                "createdAt": 1_700_000_000_000,
                "updatedAt": 1_700_000_000_000,
            },
        )
        move_response = await client.patch(
            "/api/v1/conversations/conv_move",
            json={"folderId": folder_id},
        )
        rename_response = await client.patch(
            "/api/v1/conversations/conv_move",
            json={"title": "仍在文件夹"},
        )
        ungroup_response = await client.patch(
            "/api/v1/conversations/conv_move",
            json={"folderId": None},
        )
        missing_folder_response = await client.patch(
            "/api/v1/conversations/conv_move",
            json={"folderId": "missing"},
        )

    assert create_response.json()["folderId"] is None
    assert move_response.status_code == 200
    assert move_response.json()["folderId"] == folder_id
    assert move_response.json()["updatedAt"] == 1_700_000_000_000
    assert rename_response.json()["folderId"] == folder_id
    assert ungroup_response.json()["folderId"] is None
    assert ungroup_response.json()["updatedAt"] == rename_response.json()["updatedAt"]
    assert missing_folder_response.status_code == 404
    assert missing_folder_response.json()["code"] == "folder_not_found"


@pytest.mark.anyio
async def test_delete_non_empty_folder_dissolves_without_deleting_conversation(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        folder_response = await client.post(
            "/api/v1/conversation-folders",
            json={"name": "临时"},
        )
        folder_id = folder_response.json()["id"]
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_keep", "title": "保留", "folderId": folder_id},
        )
        delete_response = await client.delete(
            f"/api/v1/conversation-folders/{folder_id}"
        )
        list_response = await client.get("/api/v1/conversations")

    assert delete_response.json() == {"ok": True}
    assert list_response.json()["folders"] == []
    conversations_out = list_response.json()["conversations"]
    assert len(conversations_out) == 1
    assert conversations_out[0]["id"] == "conv_keep"
    assert conversations_out[0]["folderId"] is None


@pytest.mark.anyio
async def test_conversations_lists_folders_by_effective_activity(
    api_client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    async with api_client as client:
        folder_a = (
            await client.post("/api/v1/conversation-folders", json={"name": "A"})
        ).json()
        folder_b = (
            await client.post("/api/v1/conversation-folders", json={"name": "B"})
        ).json()
        await client.post(
            "/api/v1/conversations",
            json={
                "id": "conv_a",
                "title": "A 会话",
                "folderId": folder_a["id"],
                "updatedAt": 1_800_000_000_000,
            },
        )
        await client.post(
            "/api/v1/conversations",
            json={
                "id": "conv_b",
                "title": "B 会话",
                "folderId": folder_b["id"],
                "updatedAt": 1_700_000_000_000,
            },
        )
        old_time = datetime(2020, 1, 1, tzinfo=UTC)
        async with sessionmaker() as session:
            async with session.begin():
                await session.execute(
                    update(conversation_folders).values(updated_at=old_time)
                )
        response = await client.get("/api/v1/conversations")

    assert [folder["id"] for folder in response.json()["folders"]] == [
        folder_a["id"],
        folder_b["id"],
    ]
    conversation_ids = [
        conversation["id"] for conversation in response.json()["conversations"]
    ]
    assert conversation_ids == [
        "conv_a",
        "conv_b",
    ]


@pytest.mark.anyio
async def test_branch_inherits_existing_folder(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        folder_response = await client.post(
            "/api/v1/conversation-folders",
            json={"name": "分支组"},
        )
        folder_id = folder_response.json()["id"]
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_folder_branch", "title": "源", "folderId": folder_id},
        )
        await create_message(client, "conv_folder_branch", "msg_source")
        response = await client.post(
            "/api/v1/conversations/conv_folder_branch/branches",
            json={"messageId": "msg_source"},
        )

    body = response.json()
    assert response.status_code == 200
    assert body["folder"]["id"] == folder_id
    assert body["sourceConversation"]["folderId"] == folder_id
    assert body["conversation"]["folderId"] == folder_id


@pytest.mark.anyio
async def test_branch_from_ungrouped_conversation_creates_folder_atomically(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={
                "id": "conv_auto_folder",
                "title": "未分组源",
                "updatedAt": 1_700_000_000_000,
            },
        )
        await create_message(client, "conv_auto_folder", "msg_auto")
        before_branch_response = await client.get("/api/v1/conversations")
        source_before = next(
            item
            for item in before_branch_response.json()["conversations"]
            if item["id"] == "conv_auto_folder"
        )
        response = await client.post(
            "/api/v1/conversations/conv_auto_folder/branches",
            json={"messageId": "msg_auto"},
        )
        list_response = await client.get("/api/v1/conversations")

    body = response.json()
    folder_id = body["folder"]["id"]
    assert response.status_code == 200
    assert body["folder"]["name"] == "未分组源"
    assert body["sourceConversation"]["folderId"] == folder_id
    assert body["sourceConversation"]["updatedAt"] == source_before["updatedAt"]
    assert body["conversation"]["folderId"] == folder_id
    assert [folder["id"] for folder in list_response.json()["folders"]] == [folder_id]
    source_after = next(
        item
        for item in list_response.json()["conversations"]
        if item["id"] == "conv_auto_folder"
    )
    assert source_after["folderId"] == folder_id


@pytest.mark.anyio
async def test_repeated_branch_from_originally_ungrouped_source_reuses_auto_folder(
    api_client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_reuse_folder", "title": "并发源"},
        )
        await create_message(client, "conv_reuse_folder", "msg_reuse")
        first_response = await client.post(
            "/api/v1/conversations/conv_reuse_folder/branches",
            json={"messageId": "msg_reuse"},
        )
        second_response = await client.post(
            "/api/v1/conversations/conv_reuse_folder/branches",
            json={"messageId": "msg_reuse"},
        )
        list_response = await client.get("/api/v1/conversations")

    first_folder_id = first_response.json()["folder"]["id"]
    second_folder_id = second_response.json()["folder"]["id"]
    async with sessionmaker() as session:
        folder_count = await session.scalar(
            select(func.count()).select_from(conversation_folders)
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert second_folder_id == first_folder_id
    assert folder_count == 1
    assert {item["folderId"] for item in list_response.json()["conversations"]} == {
        first_folder_id
    }


@pytest.mark.anyio
async def test_failed_branch_does_not_create_auto_folder(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_failed_branch", "title": "失败源"},
        )
        response = await client.post(
            "/api/v1/conversations/conv_failed_branch/branches",
            json={"messageId": "missing"},
        )
        list_response = await client.get("/api/v1/conversations")

    assert response.status_code == 404
    assert response.json()["code"] == "message_not_found"
    assert list_response.json()["folders"] == []
    assert list_response.json()["conversations"][0]["folderId"] is None
