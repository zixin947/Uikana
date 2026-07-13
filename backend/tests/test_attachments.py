from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db import get_db_session
from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.models import attachments, metadata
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


@pytest.mark.anyio
async def test_attachments_create_get_and_delete(
    api_client: AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    file_path = tmp_path / "note.txt"
    file_path.write_text("完整附件内容", encoding="utf-8")

    async with api_client as client:
        create_response = await client.post(
            "/api/v1/attachments",
            json={
                "path": str(file_path),
                "name": "note.txt",
                "size": file_path.stat().st_size,
            },
        )
        attachment_id = create_response.json()["id"]
        get_response = await client.get(f"/api/v1/attachments/{attachment_id}")
        delete_response = await client.delete(f"/api/v1/attachments/{attachment_id}")
        get_deleted_response = await client.get(f"/api/v1/attachments/{attachment_id}")

    assert create_response.status_code == 200
    assert create_response.json()["name"] == "note.txt"
    assert create_response.json()["size"] == file_path.stat().st_size
    assert isinstance(create_response.json()["createdAt"], int)
    assert "path" not in create_response.json()
    assert "originalPath" not in create_response.json()
    assert get_response.status_code == 200
    assert get_response.json()["content"] == "完整附件内容"
    assert get_response.json()["mimeType"] == "text/plain"
    assert "path" not in get_response.json()
    assert "originalPath" not in get_response.json()
    assert delete_response.json() == {"ok": True}
    assert get_deleted_response.status_code == 404

    async with sessionmaker() as session:
        row = (
            await session.execute(
                select(attachments).where(attachments.c.id == UUID(attachment_id))
            )
        ).one()
    assert "original_path" not in row._mapping


@pytest.mark.anyio
async def test_attachment_upload_rejects_invalid_files(
    api_client: AsyncClient,
    tmp_path: Path,
) -> None:
    unsupported_path = tmp_path / "note.bin"
    unsupported_path.write_bytes(b"abc")
    binary_path = tmp_path / "bad.txt"
    binary_path.write_bytes(b"abc\x00")

    async with api_client as client:
        unsupported_response = await client.post(
            "/api/v1/attachments",
            json={"path": str(unsupported_path), "name": "note.bin", "size": 3},
        )
        binary_response = await client.post(
            "/api/v1/attachments",
            json={"path": str(binary_path), "name": "bad.txt", "size": 4},
        )
        missing_response = await client.post(
            "/api/v1/attachments",
            json={
                "path": str(tmp_path / "missing.txt"),
                "name": "missing.txt",
                "size": 1,
            },
        )

    assert unsupported_response.status_code == 400
    assert unsupported_response.json()["code"] == "unsupported_attachment_type"
    assert binary_response.status_code == 400
    assert binary_response.json()["code"] == "invalid_attachment_encoding"
    assert missing_response.status_code == 400
    assert missing_response.json()["code"] == "attachment_read_failed"


@pytest.mark.anyio
async def test_chat_stream_appends_attachment_context(
    api_client: AsyncClient,
    tmp_path: Path,
    fake_ai_client: FakeAiServiceClient,
) -> None:
    file_path = tmp_path / "note.txt"
    file_path.write_text("完整附件内容", encoding="utf-8")

    async with api_client as client:
        create_response = await client.post(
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
                "messages": [{"role": "user", "content": "请阅读附件"}],
                "attachmentIds": [create_response.json()["id"]],
            },
        )

    assert response.status_code == 200
    assert "event: message" in response.text
    assert "event: done" in response.text
    payload_messages = fake_ai_client.chat_payloads[0]["messages"]
    assert isinstance(payload_messages, list)
    assert "--- BEGIN LOCAL FILE: note.txt ---" in payload_messages[0]["content"]
    assert "完整附件内容" in payload_messages[0]["content"]


@pytest.mark.anyio
async def test_chat_stream_missing_attachment_returns_error_event(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "messages": [{"role": "user", "content": "请阅读附件"}],
                "attachmentIds": ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"],
            },
        )

    assert response.status_code == 200
    assert "event: error" in response.text
    assert '"code":"attachment_not_found"' in response.text
