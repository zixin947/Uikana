from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import AIMessageChunk, BaseMessage, BaseMessageChunk

from errors import ModelError, NetworkError
from llm.openai_compatible import OpenAICompatibleGateway, StreamingChatModel


class FailingStreamingChatModel:
    def __init__(self, error: Exception) -> None:
        self._error = error

    async def astream(
        self,
        input: Sequence[BaseMessage],
    ) -> AsyncIterator[BaseMessageChunk]:
        del input
        raise self._error
        yield


class EchoStreamingChatModel:
    async def astream(
        self,
        input: Sequence[BaseMessage],
    ) -> AsyncIterator[BaseMessageChunk]:
        del input
        yield AIMessageChunk(content="OK")


class ToolStreamingChatModel:
    def __init__(self) -> None:
        self.tools: Sequence[dict[str, Any]] = []

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any]],
    ) -> "ToolStreamingChatModel":
        self.tools = tools
        return self

    async def astream(
        self,
        input: Sequence[BaseMessage],
    ) -> AsyncIterator[BaseMessageChunk]:
        del input
        yield AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "index": 0,
                    "id": "call-1",
                    "name": "bash",
                    "args": '{"command":"echo ',
                }
            ],
        )
        yield AIMessageChunk(
            content="",
            tool_call_chunks=[
                {
                    "index": 0,
                    "id": None,
                    "name": None,
                    "args": 'ok"}',
                }
            ],
        )


def gateway_raising(error: Exception) -> OpenAICompatibleGateway:
    def create_model(**parameters: Any) -> StreamingChatModel:
        del parameters
        return FailingStreamingChatModel(error)

    return OpenAICompatibleGateway(chat_model_factory=create_model)


async def consume_stream(gateway: OpenAICompatibleGateway) -> list[str]:
    return [
        delta
        async for delta in gateway.stream_chat(
            api_key="test-key",
            base_url="https://models.example/v1",
            model="test-model",
            temperature=0,
            messages=[],
        )
    ]


@pytest.mark.anyio
async def test_stream_chat_auto_resolves_root_base_url_to_v1() -> None:
    seen_model_urls: list[str] = []

    def handle_models(request: httpx.Request) -> httpx.Response:
        seen_model_urls.append(str(request.url))
        return httpx.Response(
            200,
            json={"data": [{"id": "test-model"}]},
            request=request,
        )

    captured_parameters: dict[str, Any] = {}

    def create_model(**parameters: Any) -> StreamingChatModel:
        captured_parameters.update(parameters)
        return EchoStreamingChatModel()

    gateway = OpenAICompatibleGateway(
        chat_model_factory=create_model,
        transport=httpx.MockTransport(handle_models),
    )

    chunks = [
        delta
        async for delta in gateway.stream_chat(
            api_key="test-key",
            base_url="https://models.example",
            model="test-model",
            temperature=0,
            messages=[],
        )
    ]

    assert chunks == ["OK"]
    assert seen_model_urls == ["https://models.example/v1/models"]
    assert captured_parameters["base_url"] == "https://models.example/v1"


@pytest.mark.anyio
async def test_stream_chat_keeps_root_base_url_when_v1_probe_is_not_models() -> None:
    def handle_models(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"}, request=request)

    captured_parameters: dict[str, Any] = {}

    def create_model(**parameters: Any) -> StreamingChatModel:
        captured_parameters.update(parameters)
        return EchoStreamingChatModel()

    gateway = OpenAICompatibleGateway(
        chat_model_factory=create_model,
        transport=httpx.MockTransport(handle_models),
    )

    chunks = [
        delta
        async for delta in gateway.stream_chat(
            api_key="test-key",
            base_url="https://models.example",
            model="test-model",
            temperature=0,
            messages=[],
        )
    ]

    assert chunks == ["OK"]
    assert captured_parameters["base_url"] == "https://models.example"


@pytest.mark.anyio
async def test_stream_chat_maps_unprocessable_entity_without_leaking_body() -> None:
    response = httpx.Response(
        422,
        request=httpx.Request("POST", "https://models.example/v1/chat/completions"),
    )
    upstream_error = openai.UnprocessableEntityError(
        "upstream rejected payload",
        response=response,
        body={"error": {"message": "sensitive upstream detail"}},
    )

    with pytest.raises(ModelError) as captured:
        await consume_stream(gateway_raising(upstream_error))

    assert "422" in str(captured.value)
    assert "sensitive upstream detail" not in str(captured.value)


@pytest.mark.anyio
async def test_stream_chat_preserves_other_upstream_status_codes() -> None:
    response = httpx.Response(
        503,
        request=httpx.Request("POST", "https://models.example/v1/chat/completions"),
    )
    upstream_error = openai.APIStatusError(
        "service unavailable",
        response=response,
        body=None,
    )

    with pytest.raises(ModelError, match="503"):
        await consume_stream(gateway_raising(upstream_error))


@pytest.mark.anyio
async def test_stream_chat_maps_openai_timeout_to_network_error() -> None:
    request = httpx.Request("POST", "https://models.example/v1/chat/completions")

    with pytest.raises(NetworkError, match="超时"):
        await consume_stream(gateway_raising(openai.APITimeoutError(request)))


@pytest.mark.anyio
async def test_stream_chat_maps_openai_connection_error_to_network_error() -> None:
    request = httpx.Request("POST", "https://models.example/v1/chat/completions")
    upstream_error = openai.APIConnectionError(request=request)

    with pytest.raises(NetworkError, match="网络异常"):
        await consume_stream(gateway_raising(upstream_error))


@pytest.mark.anyio
async def test_stream_agent_binds_tools_and_preserves_tool_call_fragments() -> None:
    model = ToolStreamingChatModel()

    def create_model(**parameters: Any) -> StreamingChatModel:
        assert parameters["api_key"].get_secret_value() == "test-key"
        return model

    gateway = OpenAICompatibleGateway(chat_model_factory=create_model)
    tools = [
        {
            "type": "function",
            "function": {"name": "bash", "parameters": {"type": "object"}},
        }
    ]

    chunks = [
        chunk
        async for chunk in gateway.stream_agent(
            api_key="test-key",
            base_url="https://models.example/v1",
            model="test-model",
            temperature=0,
            messages=[],
            tools=tools,
        )
    ]

    assert model.tools == tools
    assert [part.arguments for chunk in chunks for part in chunk.tool_calls] == [
        '{"command":"echo ',
        'ok"}',
    ]
    assert chunks[0].tool_calls[0].id == "call-1"
    assert chunks[1].tool_calls[0].id is None
