from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx
import openai
import pytest
from langchain_core.messages import BaseMessage, BaseMessageChunk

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
