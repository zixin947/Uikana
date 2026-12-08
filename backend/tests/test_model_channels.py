import asyncio
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.dependencies import get_settings_service
from app.main import app
from app.services.model_channels import ModelChannels
from app.services.model_signin import ChatGPTSignIn
from app.services.model_usage import ProviderUsageReader, TokenUsage, write_usage
from app.services.settings import SettingsFile, SettingsService
from app.store import LocalStore


class LocalSecret:
    async def get(self) -> str | None:
        return None


@pytest.mark.anyio
async def test_routes_pin_endpoint_and_never_return_keys(
    api_client: AsyncClient, local_store: LocalStore, monkeypatch
) -> None:
    settings = SettingsService(
        local_store.data_dir / "settings.json",
        LocalSecret(),
        SettingsFile(baseUrl="https://example.test/v1", model="base-model"),
        "base-test-key",
    )
    app.dependency_overrides[get_settings_service] = lambda: settings
    monkeypatch.setenv("UIKANA_CHANNEL_TEST_KEY", "other-test-key")
    async with api_client as client:
        base = "/api/v1/models/"
        body = {
            "title": "专用渠道",
            "baseUrl": "https://other.test/v1",
            "model": "test-model",
            "credential": "environment",
            "envName": "UIKANA_CHANNEL_TEST_KEY",
        }
        assert (
            await client.post(
                base + "channels",
                json={**body, "credential": "current", "envName": None},
            )
        ).status_code == 400
        bad = await client.post(
            base + "channels", json={"apiKey": ["this-must-not-echo"]}
        )
        assert bad.status_code == 422 and "this-must-not-echo" not in bad.text
        channel = (
            (await client.post(base + "channels", json=body)).raise_for_status().json()
        )
        record_id = channel["id"]
        await client.put(base + "routes", json={"chat": record_id})
        store = ModelChannels(local_store)
        routed, key, ref = await store.select("chat", settings)
        assert (
            routed.base_url == "https://other.test/v1" and routed.model == "test-model"
        )
        assert key == "other-test-key" and ref and str(ref.id) == record_id
        primary, primary_key, ref = await store.select("agent", settings)
        assert (
            primary.model == "base-model"
            and primary_key == "base-test-key"
            and ref is None
        )
        # 定时任务可以越过分流规则，指定渠道或默认模型。
        pinned, key, _ = await store.select("agent", settings, record_id)
        assert pinned.model == "test-model" and key == "other-test-key"
        fixed, _, ref = await store.select("chat", settings, "default")
        assert fixed.model == "base-model" and ref is None
        summary = await client.get(base + "channels")
        assert summary.json()["channels"][0]["hasCredential"] is True
        assert "other-test-key" not in summary.text
        assert (
            "other-test-key" not in local_store.path("models/channels.json").read_text()
        )
        assert (
            await client.put(
                base + "channels/" + record_id,
                json={**body, "baseUrl": "https://third.test"},
            )
        ).status_code == 409
        assert (await client.delete(base + "channels/" + record_id)).status_code == 409


@pytest.mark.anyio
async def test_usage_counts_only_provider_report_and_keeps_models_separate(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    reader = ProviderUsageReader(streaming=True)
    reader.add(
        b'data: {"choices":[{"delta":{"content":"text"}}],"usage":null}\n\ndata:'
    )
    reader.add(b' {"response":{"usage":{"input_tokens":29,"output_tokens":3}}}\r')
    reader.add(b"\n\ndata: [DONE]\n\n")
    result = reader.finish()
    assert result == TokenUsage(29, 3)
    await write_usage(
        local_store,
        "conv_a",
        uuid4(),
        "model-a",
        "channel-a",
        result,
        interrupted=False,
    )
    await write_usage(
        local_store, "conv_a", uuid4(), "model-a", "channel-a", None, interrupted=True
    )
    await write_usage(
        local_store,
        "conv_b",
        uuid4(),
        "model-b",
        "default",
        TokenUsage(5, 1),
        interrupted=False,
    )
    result = (
        (await api_client.get("/api/v1/models/usage?conversationId=conv_a"))
        .raise_for_status()
        .json()
    )
    assert result["totals"] == {
        "requests": 2,
        "input": 29,
        "output": 3,
        "missing": 1,
        "interrupted": 1,
    }
    assert [item["model"] for item in result["models"]] == ["model-a"]
    assert set(result["conversations"]) == {"conv_a", "conv_b"}
    assert (await api_client.get("/api/v1/models/usage?days=32")).status_code == 422


@pytest.mark.anyio
async def test_chatgpt_launch_checks_state_and_can_cancel(
    local_store: LocalStore,
) -> None:
    service = ChatGPTSignIn(local_store)
    service.secrets = LocalSecret()
    try:
        auth = urlsplit(await service.start())
        values = parse_qs(auth.query)
        assert auth.hostname == "auth.openai.com"
        assert values["client_id"] == ["dynamic_agent_client"]
        assert values["code_challenge_method"] == ["S256"]
        assert "chatgpt.tokens.use.direct" in values["scope"][0]
        callback = urlsplit(values["redirect_uri"][0])
        assert callback.hostname == "127.0.0.1"
        reader, writer = await asyncio.open_connection("127.0.0.1", callback.port)
        writer.write(
            b"GET /auth/callback?state=wrong&error=access_denied HTTP/1.1\r\n"
            b"Host: localhost\r\n\r\n"
        )
        await writer.drain()
        assert (await reader.read()).startswith(b"HTTP/1.1 400")
        writer.close()
        assert await service.status() == {"connected": False, "state": "pending"}
    finally:
        await service.forget(logout=False)
    assert await service.status() == {"connected": False, "state": "cancelled"}
