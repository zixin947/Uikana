from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.services.keychain import ApiKeyStore
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse
from tests.chat_budget_fake import BudgetPassingAiClient


class FakeKeychain(ApiKeyStore):
    def __init__(self) -> None:
        self.value: str | None = None

    async def get(self) -> str | None:
        return self.value

    async def set(self, api_key: str) -> None:
        self.value = api_key

    async def delete(self) -> None:
        self.value = None


class FakeAiServiceClient(BudgetPassingAiClient):
    def __init__(self) -> None:
        self.model_requests: list[dict[str, str]] = []
        self.chat_payloads: list[dict[str, object]] = []

    async def list_models(
        self,
        *,
        api_key: str,
        base_url: str,
    ) -> list[str]:
        self.model_requests.append({"apiKey": api_key, "baseUrl": base_url})
        return ["deepseek-chat", "deepseek-reasoner"]

    async def stream_chat(self, payload: dict[str, object]) -> AsyncIterator[bytes]:
        self.chat_payloads.append(payload)
        yield encode_sse("message", {"role": "assistant"})
        yield encode_sse("delta", {"delta": "你好"})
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
def fake_keychain() -> FakeKeychain:
    return FakeKeychain()


@pytest.fixture
def fake_ai_client() -> FakeAiServiceClient:
    return FakeAiServiceClient()


@pytest.fixture
def settings_service(tmp_path: Path, fake_keychain: FakeKeychain) -> SettingsService:
    return SettingsService(tmp_path / "settings.json", fake_keychain)


@pytest.fixture
def api_client(
    settings_service: SettingsService,
    fake_ai_client: FakeAiServiceClient,
) -> AsyncClient:
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_ai_service_client] = lambda: fake_ai_client
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.anyio
async def test_settings_can_use_local_environment_defaults(
    tmp_path: Path,
    fake_keychain: FakeKeychain,
    fake_ai_client: FakeAiServiceClient,
) -> None:
    settings_service = SettingsService(
        tmp_path / "settings.json",
        fake_keychain,
        SettingsFile(
            baseUrl="https://env.test/v1",
            model="env-model",
            temperature=0.4,
            availableModels=["env-model", "env-model-pro"],
        ),
        "env-api-key",
    )
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_ai_service_client] = lambda: fake_ai_client

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        settings_response = await client.get("/api/v1/settings")
        models_response = await client.post("/api/v1/models/list", json={})

    assert settings_response.status_code == 200
    assert settings_response.json() == {
        "hasApiKey": True,
        "baseUrl": "https://env.test/v1",
        "model": "env-model",
        "temperature": 0.4,
        "availableModels": ["env-model", "env-model-pro"],
    }
    assert models_response.status_code == 200
    assert fake_ai_client.model_requests == [
        {"apiKey": "env-api-key", "baseUrl": "https://env.test/v1"}
    ]


@pytest.mark.anyio
async def test_settings_never_returns_plain_api_key(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        put_response = await client.put(
            "/api/v1/settings",
            json={
                "apiKey": "secret-key",
                "baseUrl": "https://example.test/v1",
                "model": "deepseek-chat",
                "temperature": 0.2,
                "availableModels": ["deepseek-chat", "deepseek-chat", " custom "],
            },
        )
        get_response = await client.get("/api/v1/settings")

    assert put_response.status_code == 200
    put_payload = put_response.json()
    assert "apiKey" not in put_payload
    assert put_payload == {
        "hasApiKey": True,
        "baseUrl": "https://example.test/v1",
        "model": "deepseek-chat",
        "temperature": 0.2,
        "availableModels": ["deepseek-chat", "custom"],
    }

    assert get_response.status_code == 200
    get_payload = get_response.json()
    assert "apiKey" not in get_payload
    assert get_payload["hasApiKey"] is True


@pytest.mark.anyio
async def test_settings_patch_updates_optional_fields_and_can_clear_api_key(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        await client.put(
            "/api/v1/settings",
            json={
                "apiKey": "secret-key",
                "baseUrl": "https://example.test/v1",
                "model": "deepseek-chat",
                "temperature": 0.7,
                "availableModels": ["deepseek-chat"],
            },
        )
        patch_response = await client.put(
            "/api/v1/settings",
            json={"model": "deepseek-reasoner", "clearApiKey": True},
        )

    assert patch_response.status_code == 200
    assert patch_response.json() == {
        "hasApiKey": False,
        "baseUrl": "https://example.test/v1",
        "model": "deepseek-reasoner",
        "temperature": 0.7,
        "availableModels": ["deepseek-chat"],
    }


@pytest.mark.anyio
async def test_context_windows_are_scoped_by_service_address_and_model(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        response = await client.put(
            "/api/v1/settings",
            json={
                "baseUrl": "https://first.test/v1/",
                "modelContextWindows": {
                    "deepseek-chat": 128000,
                    "deepseek-reasoner": 256000,
                },
            },
        )
        assert response.status_code == 200
        assert response.json()["modelContextWindows"] == {
            "deepseek-chat": 128000,
            "deepseek-reasoner": 256000,
        }
        response = await client.put(
            "/api/v1/settings",
            json={
                "baseUrl": "https://second.test/v1",
                "modelContextWindows": {"deepseek-chat": 16000},
            },
        )
        assert response.json()["modelContextWindows"] == {"deepseek-chat": 16000}
        response = await client.put(
            "/api/v1/settings",
            json={"baseUrl": "https://first.test/v1", "model": "deepseek-reasoner"},
        )
        assert response.json()["modelContextWindows"] == {
            "deepseek-chat": 128000,
            "deepseek-reasoner": 256000,
        }
        response = await client.put(
            "/api/v1/settings", json={"modelContextWindows": {"deepseek-chat": 1.5}}
        )
        assert response.status_code == 422
        response = await client.put(
            "/api/v1/settings", json={"modelContextWindows": {"deepseek-chat": None}}
        )
        assert response.json()["modelContextWindows"] == {"deepseek-reasoner": 256000}
        response = await client.put(
            "/api/v1/settings", json={"baseUrl": "https://second.test/v1/"}
        )
        assert response.json()["modelContextWindows"] == {"deepseek-chat": 16000}


@pytest.mark.anyio
async def test_models_list_uses_saved_credentials_by_default(
    api_client: AsyncClient,
    fake_ai_client: FakeAiServiceClient,
) -> None:
    async with api_client as client:
        await client.put(
            "/api/v1/settings",
            json={
                "apiKey": "saved-key",
                "baseUrl": "https://saved.test/v1",
                "model": "deepseek-chat",
                "temperature": 0.7,
            },
        )
        response = await client.post("/api/v1/models/list", json={})

    assert response.status_code == 200
    assert response.json() == {"models": ["deepseek-chat", "deepseek-reasoner"]}
    assert fake_ai_client.model_requests == [
        {"apiKey": "saved-key", "baseUrl": "https://saved.test/v1"}
    ]


@pytest.mark.anyio
async def test_models_list_request_credentials_override_saved_values(
    api_client: AsyncClient,
    fake_ai_client: FakeAiServiceClient,
) -> None:
    async with api_client as client:
        await client.put(
            "/api/v1/settings",
            json={
                "apiKey": "saved-key",
                "baseUrl": "https://saved.test/v1",
                "model": "deepseek-chat",
                "temperature": 0.7,
            },
        )
        response = await client.post(
            "/api/v1/models/list",
            json={
                "apiKey": "request-key",
                "baseUrl": "https://request.test/v1",
            },
        )

    assert response.status_code == 200
    assert fake_ai_client.model_requests == [
        {"apiKey": "request-key", "baseUrl": "https://request.test/v1"}
    ]


@pytest.mark.anyio
async def test_chat_stream_uses_saved_model_config(
    api_client: AsyncClient,
    fake_ai_client: FakeAiServiceClient,
) -> None:
    async with api_client as client:
        await client.put(
            "/api/v1/settings",
            json={
                "apiKey": "saved-key",
                "baseUrl": "https://saved.test/v1",
                "model": "deepseek-reasoner",
                "temperature": 0.3,
            },
        )
        response = await client.post(
            "/api/v1/chat/stream",
            json={"messages": [{"role": "user", "content": "你好"}]},
        )

    assert response.status_code == 200
    assert 'event: message\ndata: {"role":"assistant"}' in response.text
    assert 'event: delta\ndata: {"delta":"你好"}' in response.text
    assert "event: done\ndata: {}" in response.text
    assert fake_ai_client.chat_payloads == [
        {
            "apiKey": "saved-key",
            "baseUrl": "https://saved.test/v1",
            "model": "deepseek-reasoner",
            "temperature": 0.3,
            "messages": [{"role": "user", "content": "你好"}],
        }
    ]


@pytest.mark.anyio
async def test_chat_stream_rejects_request_model_overrides(
    api_client: AsyncClient,
) -> None:
    async with api_client as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "model": "client-model",
                "temperature": 1,
                "messages": [{"role": "user", "content": "你好"}],
            },
        )

    assert response.status_code == 422
