import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db import get_db_session
from app.main import app
from app.models import conversations, metadata
from app.services.chat_history import ChatHistoryService, import_legacy_chat_data_once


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


@pytest.mark.anyio
async def test_conversation_message_crud_truncate_and_desktop_state(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        conversation_response = await client.post(
            "/api/v1/conversations",
            json={
                "id": "conv_1",
                "title": "新的会话",
                "createdAt": 1_700_000_000_000,
                "updatedAt": 1_700_000_000_000,
            },
        )
        state_response = await client.put(
            "/api/v1/desktop-state",
            json={"activeConversationId": "conv_1"},
        )
        user_response = await client.post(
            "/api/v1/conversations/conv_1/messages",
            json={
                "id": "msg_user",
                "role": "user",
                "content": "请读附件",
                "createdAt": 1_700_000_001_000,
                "attachments": [
                    {
                        "name": "note.txt",
                        "size": 12,
                        "content": "完整附件内容",
                    }
                ],
            },
        )
        assistant_response = await client.post(
            "/api/v1/conversations/conv_1/messages",
            json={
                "id": "msg_assistant",
                "role": "assistant",
                "content": "好的",
                "createdAt": 1_700_000_002_000,
            },
        )
        patch_response = await client.patch(
            "/api/v1/conversations/conv_1/messages/msg_user",
            json={"content": "请重新读附件"},
        )
        truncate_response = await client.post(
            "/api/v1/conversations/conv_1/messages/truncate",
            json={"fromMessageId": "msg_user", "includeFrom": False},
        )
        list_response = await client.get("/api/v1/conversations")
        messages_response = await client.get("/api/v1/conversations/conv_1/messages")
        delete_message_response = await client.delete(
            "/api/v1/conversations/conv_1/messages/msg_user"
        )
        delete_conversation_response = await client.delete(
            "/api/v1/conversations/conv_1"
        )

    assert conversation_response.status_code == 200
    assert conversation_response.json()["id"] == "conv_1"
    assert state_response.json() == {"activeConversationId": "conv_1"}
    assert user_response.status_code == 200
    assert assistant_response.status_code == 200
    assert user_response.json()["attachments"] == [
        {"name": "note.txt", "size": 12, "content": "完整附件内容"}
    ]
    assert patch_response.json()["content"] == "请重新读附件"
    assert truncate_response.json()["messages"] == [
        {
            "id": "msg_user",
            "role": "user",
            "content": "请重新读附件",
            "createdAt": 1_700_000_001_000,
            "attachments": [
                {"name": "note.txt", "size": 12, "content": "完整附件内容"}
            ],
        }
    ]
    assert truncate_response.json()["contextDividers"] == []
    assert list_response.json()["activeConversationId"] == "conv_1"
    assert list_response.json()["conversations"][0]["contextLength"] == "infinite"
    assert messages_response.json()["messages"][0]["content"] == "请重新读附件"
    assert messages_response.json()["contextDividers"] == []
    assert delete_message_response.json() == {"ok": True}
    assert delete_conversation_response.json() == {"ok": True}


@pytest.mark.anyio
async def test_legacy_importer_imports_once_with_attachments(
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    legacy_path = tmp_path / "chat-data.json"
    legacy_path.write_text(
        json.dumps(
            {
                "conversations": [
                    {
                        "id": "conv_legacy",
                        "title": "旧会话",
                        "createdAt": 1_700_000_000_000,
                        "updatedAt": 1_700_000_010_000,
                    }
                ],
                "messages": {
                    "conv_legacy": [
                        {
                            "id": "msg_legacy",
                            "role": "user",
                            "content": "旧消息",
                            "createdAt": 1_700_000_020_000,
                            "attachments": [
                                {
                                    "name": "legacy.txt",
                                    "size": 18,
                                    "content": "旧附件完整内容",
                                }
                            ],
                        }
                    ]
                },
                "activeConversationId": "conv_legacy",
            }
        ),
        encoding="utf-8",
    )

    async with sessionmaker() as session:
        async with session.begin():
            assert await import_legacy_chat_data_once(session, legacy_path) is True
        async with session.begin():
            assert await import_legacy_chat_data_once(session, legacy_path) is False

        service = ChatHistoryService(session)
        conversations_out = await service.list_conversations()
        messages_out = await service.list_messages("conv_legacy")
        count_result = await session.execute(
            select(func.count()).select_from(conversations)
        )

    assert conversations_out.active_conversation_id == "conv_legacy"
    assert len(conversations_out.conversations) == 1
    assert int(count_result.scalar_one()) == 1
    assert [
        attachment.model_dump()
        for attachment in (messages_out.messages[0].attachments or [])
    ] == [{"name": "legacy.txt", "size": 18, "content": "旧附件完整内容"}]


@pytest.mark.anyio
async def test_legacy_importer_skips_empty_and_broken_json(
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    empty_path = tmp_path / "empty-chat-data.json"
    broken_path = tmp_path / "broken-chat-data.json"
    invalid_shape_path = tmp_path / "invalid-shape-chat-data.json"
    empty_path.write_text("", encoding="utf-8")
    broken_path.write_text("{不是 json", encoding="utf-8")
    invalid_shape_path.write_text("[]", encoding="utf-8")

    async with sessionmaker() as session:
        async with session.begin():
            assert await import_legacy_chat_data_once(session, empty_path) is False
            assert await import_legacy_chat_data_once(session, broken_path) is False
            assert (
                await import_legacy_chat_data_once(session, invalid_shape_path) is False
            )
        service = ChatHistoryService(session)
        conversations_out = await service.list_conversations()

    assert conversations_out.conversations == []
    assert conversations_out.active_conversation_id is None
