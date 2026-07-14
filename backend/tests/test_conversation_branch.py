from collections.abc import AsyncIterator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import get_db_session
from app.main import app
from app.models import metadata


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


async def seed_conversation(
    client: AsyncClient,
    conversation_id: str,
    *,
    context_length: int | str = "infinite",
) -> None:
    await client.post(
        "/api/v1/conversations",
        json={
            "id": conversation_id,
            "title": "源会话",
            "contextLength": context_length,
            "createdAt": 1_700_000_000_000,
            "updatedAt": 1_700_000_000_000,
        },
    )
    await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "id": f"{conversation_id}_m1",
            "role": "user",
            "content": "第一条",
            "createdAt": 1_700_000_001_000,
            "attachments": [
                {
                    "name": "first.txt",
                    "size": 12,
                    "content": "第一条附件",
                }
            ],
        },
    )
    await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "id": f"{conversation_id}_m2",
            "role": "assistant",
            "content": "第二条",
            "createdAt": 1_700_000_002_000,
        },
    )
    await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "id": f"{conversation_id}_m3",
            "role": "user",
            "content": "第三条",
            "createdAt": 1_700_000_003_000,
        },
    )
    await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={
            "id": f"{conversation_id}_m4",
            "role": "assistant",
            "content": "第四条",
            "createdAt": 1_700_000_004_000,
        },
    )


@pytest.mark.anyio
async def test_branch_from_first_message_copies_only_prefix_and_sets_active_state(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await seed_conversation(client, "conv_first", context_length=5)
        response = await client.post(
            "/api/v1/conversations/conv_first/branches",
            json={"messageId": "conv_first_m1"},
        )
        original_messages_response = await client.get(
            "/api/v1/conversations/conv_first/messages"
        )
        conversations_response = await client.get("/api/v1/conversations")

    assert response.status_code == 200
    body = response.json()
    branch_conversation_id = body["conversation"]["id"]
    assert body["conversation"]["title"] == "源会话 的分支"
    assert body["conversation"]["contextLength"] == 5
    assert body["sourceConversationId"] == "conv_first"
    assert body["sourceMessageId"] == "conv_first_m1"
    assert [message["content"] for message in body["messages"]] == ["第一条"]
    assert body["messages"][0]["id"] != "conv_first_m1"
    assert body["messages"][0]["attachments"] == [
        {"name": "first.txt", "size": 12, "content": "第一条附件"}
    ]
    assert original_messages_response.status_code == 200
    original_message_ids = [
        message["id"] for message in original_messages_response.json()["messages"]
    ]
    assert original_message_ids == [
        "conv_first_m1",
        "conv_first_m2",
        "conv_first_m3",
        "conv_first_m4",
    ]
    active_conversation_id = conversations_response.json()["activeConversationId"]
    assert active_conversation_id == branch_conversation_id


@pytest.mark.anyio
async def test_branch_from_middle_message_remaps_dividers_and_copies_attachments(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await seed_conversation(client, "conv_middle", context_length=10)
        for message_id in ["conv_middle_m1", "conv_middle_m3", "conv_middle_m4"]:
            await client.post(
                "/api/v1/conversations/conv_middle/context-dividers",
                json={"messageId": message_id},
            )

        response = await client.post(
            "/api/v1/conversations/conv_middle/branches",
            json={"messageId": "conv_middle_m3", "title": "手动标题"},
        )
        original_messages_response = await client.get(
            "/api/v1/conversations/conv_middle/messages"
        )

    assert response.status_code == 200
    body = response.json()
    assert body["conversation"]["title"] == "手动标题"
    assert [message["content"] for message in body["messages"]] == [
        "第一条",
        "第二条",
        "第三条",
    ]
    assert {message["id"] for message in body["messages"]}.isdisjoint(
        {"conv_middle_m1", "conv_middle_m2", "conv_middle_m3"}
    )
    assert body["messages"][0]["attachments"] == [
        {"name": "first.txt", "size": 12, "content": "第一条附件"}
    ]
    assert body["contextDividers"] == [
        body["messages"][0]["id"],
        body["messages"][2]["id"],
    ]
    assert original_messages_response.json()["contextDividers"] == [
        "conv_middle_m1",
        "conv_middle_m3",
        "conv_middle_m4",
    ]


@pytest.mark.anyio
async def test_branch_from_assistant_message_includes_target_assistant(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await seed_conversation(client, "conv_assistant")
        response = await client.post(
            "/api/v1/conversations/conv_assistant/branches",
            json={"messageId": "conv_assistant_m2"},
        )

    assert response.status_code == 200
    assert [message["role"] for message in response.json()["messages"]] == [
        "user",
        "assistant",
    ]
    assert [message["content"] for message in response.json()["messages"]] == [
        "第一条",
        "第二条",
    ]


@pytest.mark.anyio
async def test_branch_rejects_message_from_other_conversation(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await seed_conversation(client, "conv_source")
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_other", "title": "另一个会话"},
        )
        response = await client.post(
            "/api/v1/conversations/conv_other/branches",
            json={"messageId": "conv_source_m1"},
        )

    assert response.status_code == 404
    assert response.json()["code"] == "message_not_found"
