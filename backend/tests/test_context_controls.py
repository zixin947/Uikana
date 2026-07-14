from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Literal

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.chat import trim_messages_for_context
from app.db import get_db_session
from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.models import metadata
from app.schemas.chat import ChatMessageIn
from app.services.ai_client import AiServiceClient
from app.services.keychain import ApiKeyStore
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse


class FakeKeychain(ApiKeyStore):
    async def get(self) -> str | None:
        return "saved-key"

    async def set(self, api_key: str) -> None:
        _ = api_key

    async def delete(self) -> None:
        return None


class FakeAiServiceClient(AiServiceClient):
    def __init__(self) -> None:
        self.chat_payloads: list[dict[str, object]] = []

    async def stream_chat(self, payload: dict[str, object]) -> AsyncIterator[bytes]:
        self.chat_payloads.append(payload)
        yield encode_sse("message", {"role": "assistant"})
        yield encode_sse("done", {})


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
def fake_ai_client() -> FakeAiServiceClient:
    return FakeAiServiceClient()


@pytest.fixture
def api_client(
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    fake_ai_client: FakeAiServiceClient,
) -> AsyncClient:
    async def override_db_session() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    settings_service = SettingsService(
        tmp_path / "settings.json",
        FakeKeychain(),
        SettingsFile(
            baseUrl="https://provider.test/v1",
            model="deepseek-chat",
            temperature=0.7,
        ),
    )
    app.dependency_overrides[get_db_session] = override_db_session
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_ai_service_client] = lambda: fake_ai_client
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def message(
    message_id: str,
    role: Literal["system", "user", "assistant"],
    content: str,
) -> ChatMessageIn:
    return ChatMessageIn(id=message_id, role=role, content=content)


def message_ids(messages: list[ChatMessageIn]) -> list[str | None]:
    return [item.id for item in messages]


def test_trim_messages_for_context_helper() -> None:
    messages = [
        message("u1", "user", "u1"),
        message("a1", "assistant", "a1"),
        message("u2", "user", "u2"),
        message("a2", "assistant", "a2"),
        message("u3", "user", "u3"),
        message("a3", "assistant", "a3"),
        message("u4", "user", "u4"),
        message("u5", "user", "u5"),
        message("u6", "user", "u6"),
    ]

    assert message_ids(trim_messages_for_context(messages, "infinite", None)) == [
        "u1",
        "a1",
        "u2",
        "a2",
        "u3",
        "a3",
        "u4",
        "u5",
        "u6",
    ]
    assert message_ids(trim_messages_for_context(messages, "infinite", "a2")) == [
        "u3",
        "a3",
        "u4",
        "u5",
        "u6",
    ]
    assert message_ids(trim_messages_for_context(messages, 0, None)) == ["u6"]
    assert message_ids(trim_messages_for_context(messages, 5, None)) == [
        "u2",
        "a2",
        "u3",
        "a3",
        "u4",
        "u5",
        "u6",
    ]


@pytest.mark.anyio
async def test_context_length_create_patch_and_validation(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        create_response = await client.post(
            "/api/v1/conversations",
            json={"id": "conv_context", "title": "上下文", "contextLength": 5},
        )
        patch_responses = []
        for context_length in [0, 5, 10, 15, 20, "infinite"]:
            patch_responses.append(
                await client.patch(
                    "/api/v1/conversations/conv_context",
                    json={"contextLength": context_length},
                )
            )
        list_response = await client.get("/api/v1/conversations")
        invalid_response = await client.patch(
            "/api/v1/conversations/conv_context",
            json={"contextLength": 7},
        )

    assert create_response.status_code == 200
    assert create_response.json()["contextLength"] == 5
    assert [response.status_code for response in patch_responses] == [200] * 6
    assert [response.json()["contextLength"] for response in patch_responses] == [
        0,
        5,
        10,
        15,
        20,
        "infinite",
    ]
    assert list_response.json()["conversations"][0]["contextLength"] == "infinite"
    assert invalid_response.status_code == 422


@pytest.mark.anyio
async def test_context_divider_create_read_and_message_delete_cleanup(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_divider", "title": "分隔线"},
        )
        await client.post(
            "/api/v1/conversations/conv_divider/messages",
            json={"id": "msg_1", "role": "user", "content": "第一条"},
        )
        await client.post(
            "/api/v1/conversations/conv_divider/messages",
            json={"id": "msg_2", "role": "assistant", "content": "第二条"},
        )
        divider_response = await client.post(
            "/api/v1/conversations/conv_divider/context-dividers",
            json={"messageId": "msg_1"},
        )
        duplicate_response = await client.post(
            "/api/v1/conversations/conv_divider/context-dividers",
            json={"messageId": "msg_1"},
        )
        messages_response = await client.get(
            "/api/v1/conversations/conv_divider/messages"
        )
        delete_response = await client.delete(
            "/api/v1/conversations/conv_divider/messages/msg_1"
        )
        after_delete_response = await client.get(
            "/api/v1/conversations/conv_divider/messages"
        )

    assert divider_response.status_code == 200
    assert divider_response.json()["messageId"] == "msg_1"
    assert isinstance(divider_response.json()["createdAt"], int)
    assert duplicate_response.status_code == 200
    assert duplicate_response.json() == divider_response.json()
    assert messages_response.json()["contextDividers"] == ["msg_1"]
    assert delete_response.json() == {"ok": True}
    assert after_delete_response.json()["contextDividers"] == []


@pytest.mark.anyio
async def test_context_divider_delete_is_idempotent_and_keeps_message(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_delete_divider", "title": "删除分隔线"},
        )
        await client.post(
            "/api/v1/conversations/conv_delete_divider/messages",
            json={"id": "msg_keep", "role": "user", "content": "保留消息"},
        )
        await client.post(
            "/api/v1/conversations/conv_delete_divider/context-dividers",
            json={"messageId": "msg_keep"},
        )
        delete_response = await client.delete(
            "/api/v1/conversations/conv_delete_divider/context-dividers/msg_keep"
        )
        duplicate_delete_response = await client.delete(
            "/api/v1/conversations/conv_delete_divider/context-dividers/msg_keep"
        )
        messages_response = await client.get(
            "/api/v1/conversations/conv_delete_divider/messages"
        )

    assert delete_response.json() == {"ok": True}
    assert duplicate_delete_response.json() == {"ok": True}
    assert messages_response.json()["contextDividers"] == []
    assert len(messages_response.json()["messages"]) == 1
    assert messages_response.json()["messages"][0]["id"] == "msg_keep"
    assert messages_response.json()["messages"][0]["content"] == "保留消息"


@pytest.mark.anyio
async def test_chat_stream_trims_context_and_then_appends_attachment(
    api_client: AsyncClient,
    tmp_path: Path,
    fake_ai_client: FakeAiServiceClient,
) -> None:
    file_path = tmp_path / "note.txt"
    file_path.write_text("附件正文", encoding="utf-8")

    async with api_client as client:
        await client.post(
            "/api/v1/conversations",
            json={"id": "conv_stream", "title": "流式", "contextLength": 0},
        )
        attachment_response = await client.post(
            "/api/v1/attachments",
            json={
                "path": str(file_path),
                "name": "note.txt",
                "size": file_path.stat().st_size,
            },
        )
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv_stream",
                "messages": [
                    {"id": "old_user", "role": "user", "content": "旧问题"},
                    {"id": "old_assistant", "role": "assistant", "content": "旧回答"},
                    {"id": "current_user", "role": "user", "content": "当前问题"},
                ],
                "attachmentIds": [attachment_response.json()["id"]],
            },
        )

    assert response.status_code == 200
    assert "event: done" in response.text
    payload_messages = fake_ai_client.chat_payloads[0]["messages"]
    assert payload_messages == [
        {
            "role": "user",
            "content": (
                "当前问题\n\n"
                "以下内容来自用户主动添加的本地文件快照，请基于它回答问题：\n"
                "--- BEGIN LOCAL FILE: note.txt ---\n"
                "附件正文\n"
                "--- END LOCAL FILE: note.txt ---"
            ),
        }
    ]


@pytest.mark.anyio
async def test_chat_stream_missing_conversation_returns_json_error_event(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "missing",
                "messages": [{"id": "msg", "role": "user", "content": "你好"}],
            },
        )

    assert response.status_code == 200
    assert "event: error" in response.text
    assert '"code":"conversation_not_found"' in response.text
