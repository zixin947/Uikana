import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from dependencies import get_chat_graph, get_gateway
from errors import ModelError, NetworkError
from main import app
from schemas import ChatStreamInternalIn


class FakeGateway:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.requests: list[dict[str, str]] = []

    async def list_models(self, *, api_key: str, base_url: str) -> list[str]:
        self.requests.append({"apiKey": api_key, "baseUrl": base_url})
        if self.should_fail:
            raise ModelError("模型列表失败。")
        return ["deepseek-chat", "deepseek-reasoner"]


class FakeChatGraph:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.requests: list[ChatStreamInternalIn] = []

    async def stream(self, request: ChatStreamInternalIn) -> AsyncIterator[str]:
        self.requests.append(request)
        if self.should_fail:
            raise NetworkError("流式请求失败。")
        yield "你"
        yield "好"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def clear_dependency_overrides() -> Iterator[None]:
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def override_gateway(gateway: FakeGateway) -> None:
    app.dependency_overrides[get_gateway] = lambda: gateway


def override_graph(graph: FakeChatGraph) -> None:
    app.dependency_overrides[get_chat_graph] = lambda: graph


async def post_json(path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(path, json=payload)
    data = response.json()
    assert isinstance(data, dict)
    return response.status_code, data


async def post_text(path: str, payload: dict[str, Any]) -> tuple[int, str]:
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.post(path, json=payload)
    return response.status_code, response.text


def parse_sse_events(stream: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []

    for raw_event in stream.strip().split("\n\n"):
        lines = raw_event.splitlines()
        event_line = next(line for line in lines if line.startswith("event:"))
        data_line = next(line for line in lines if line.startswith("data:"))
        payload = json.loads(data_line.removeprefix("data:").strip())
        assert isinstance(payload, dict)
        events.append((event_line.removeprefix("event:").strip(), payload))

    return events


def models_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "apiKey": "test-key",
        "baseUrl": "https://provider.test/v1",
    }
    payload.update(overrides)
    return payload


def chat_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "apiKey": "test-key",
        "baseUrl": "https://provider.test/v1",
        "model": "deepseek-chat",
        "temperature": 0.7,
        "messages": [{"role": "user", "content": "你好"}],
    }
    payload.update(overrides)
    return payload


@pytest.mark.anyio
async def test_models_list_returns_models() -> None:
    gateway = FakeGateway()
    override_gateway(gateway)

    status_code, data = await post_json(
        "/internal/v1/models/list",
        models_payload(),
    )

    assert status_code == 200
    assert data == {"models": ["deepseek-chat", "deepseek-reasoner"]}
    assert gateway.requests == [
        {"apiKey": "test-key", "baseUrl": "https://provider.test/v1"}
    ]


@pytest.mark.anyio
async def test_models_list_failure_returns_http_error_json() -> None:
    override_gateway(FakeGateway(should_fail=True))

    status_code, data = await post_json(
        "/internal/v1/models/list",
        models_payload(),
    )

    assert status_code == 502
    assert data == {"detail": {"code": "model_error", "message": "模型列表失败。"}}
    assert "test-key" not in json.dumps(data, ensure_ascii=False)


@pytest.mark.anyio
async def test_chat_stream_returns_json_sse_events() -> None:
    graph = FakeChatGraph()
    override_graph(graph)

    status_code, text = await post_text(
        "/internal/v1/chat/stream",
        chat_payload(),
    )
    events = parse_sse_events(text)

    assert status_code == 200
    assert events == [
        ("message", {"role": "assistant"}),
        ("delta", {"delta": "你"}),
        ("delta", {"delta": "好"}),
        ("done", {}),
    ]
    assert len(graph.requests) == 1
    assert graph.requests[0].api_key.get_secret_value() == "test-key"


@pytest.mark.anyio
async def test_chat_stream_failure_returns_json_error_event() -> None:
    override_graph(FakeChatGraph(should_fail=True))

    status_code, text = await post_text(
        "/internal/v1/chat/stream",
        chat_payload(),
    )
    events = parse_sse_events(text)

    assert status_code == 200
    assert events == [
        ("message", {"role": "assistant"}),
        (
            "error",
            {"code": "network_error", "message": "流式请求失败。"},
        ),
    ]
    assert "test-key" not in text


@pytest.mark.anyio
async def test_models_list_rejects_extra_fields() -> None:
    status_code, data = await post_json(
        "/internal/v1/models/list",
        models_payload(unexpected=True),
    )

    assert status_code == 422
    assert data["detail"][0]["type"] == "extra_forbidden"


@pytest.mark.anyio
async def test_chat_stream_rejects_invalid_message_and_extra_fields() -> None:
    status_code, data = await post_json(
        "/internal/v1/chat/stream",
        chat_payload(
            unexpected=True,
            messages=[{"role": "invalid", "content": "你好", "extra": "nope"}],
        ),
    )

    assert status_code == 422
    error_types = {item["type"] for item in data["detail"]}
    assert {"extra_forbidden", "literal_error"}.issubset(error_types)
