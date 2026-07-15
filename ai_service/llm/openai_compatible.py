from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import openai
from langchain_core.messages import AIMessageChunk, BaseMessage, BaseMessageChunk
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from errors import ModelError, NetworkError


class StreamingChatModel(Protocol):
    def astream(
        self,
        input: Sequence[BaseMessage],
    ) -> AsyncIterator[BaseMessageChunk]: ...


class ToolStreamingChatModel(Protocol):
    def bind_tools(self, tools: Sequence[dict[str, Any]]) -> StreamingChatModel: ...


@dataclass(frozen=True)
class ToolCallChunk:
    index: int
    id: str | None
    name: str | None
    arguments: str


@dataclass(frozen=True)
class AgentModelChunk:
    content: str
    tool_calls: tuple[ToolCallChunk, ...]


ChatModelFactory = Callable[..., StreamingChatModel]


def create_chat_model(**parameters: Any) -> StreamingChatModel:
    return ChatOpenAI(**parameters)


class OpenAICompatibleGateway:
    def __init__(
        self,
        chat_model_factory: ChatModelFactory = create_chat_model,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._chat_model_factory = chat_model_factory
        self._transport = transport

    @staticmethod
    def _models_url(base_url: str) -> str:
        return f"{base_url.rstrip('/')}/models"

    async def list_models(self, *, api_key: str, base_url: str) -> list[str]:
        try:
            async with httpx.AsyncClient(
                timeout=15,
                transport=self._transport,
            ) as client:
                response = await client.get(
                    self._models_url(base_url),
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Accept": "application/json",
                    },
                )
                response.raise_for_status()
                data: Any = response.json()
        except httpx.TimeoutException as error:
            raise NetworkError("获取模型列表超时。") from error
        except httpx.RequestError as error:
            raise NetworkError("无法连接模型服务。") from error
        except (httpx.HTTPStatusError, ValueError) as error:
            raise ModelError("模型服务拒绝了模型列表请求。") from error

        items = []
        if isinstance(data, dict):
            candidate = data.get("data", data.get("models", []))
            if isinstance(candidate, list):
                items = candidate

        models: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            value = item.get("id", item.get("name"))
            if isinstance(value, str):
                normalized = value.strip().removeprefix("models/")
                if normalized:
                    models.append(normalized)

        unique_models = sorted(set(models))
        if not unique_models:
            raise ModelError("模型服务没有返回可用模型。")
        return unique_models

    async def stream_chat(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
    ) -> AsyncIterator[str]:
        chat_model = self._chat_model_factory(
            api_key=SecretStr(api_key),
            base_url=base_url,
            model=model,
            temperature=temperature,
            streaming=True,
            timeout=30,
            max_retries=5,
        )
        try:
            async for chunk in chat_model.astream(messages):
                content = chunk.content
                if isinstance(content, str) and content:
                    yield content
        except openai.UnprocessableEntityError as error:
            raise ModelError(
                "模型请求不被上游服务接受（422），请检查模型配置与消息内容。"
            ) from error
        except openai.RateLimitError as error:
            raise ModelError("DeepSeek API 限流（429），请稍后重试。") from error
        except openai.APIStatusError as error:
            raise ModelError(f"模型服务请求失败（{error.status_code}）。") from error
        except openai.APITimeoutError as error:
            raise NetworkError("模型流式请求超时。") from error
        except openai.APIConnectionError as error:
            raise NetworkError("模型流式请求网络异常。") from error
        except httpx.TimeoutException as error:
            raise NetworkError("模型流式请求超时。") from error
        except httpx.RequestError as error:
            raise NetworkError("模型流式请求网络异常。") from error
        except Exception as error:
            raise ModelError("模型流式请求失败。") from error

    async def stream_agent(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
        tools: Sequence[dict[str, Any]],
    ) -> AsyncIterator[AgentModelChunk]:
        chat_model = self._chat_model_factory(
            api_key=SecretStr(api_key),
            base_url=base_url,
            model=model,
            temperature=temperature,
            streaming=True,
            timeout=30,
            max_retries=5,
        )
        bind_tools = getattr(chat_model, "bind_tools", None)
        if not callable(bind_tools):
            raise ModelError("当前模型网关不支持工具调用。")
        bound_model: StreamingChatModel = bind_tools(tools)
        try:
            async for chunk in bound_model.astream(messages):
                content = chunk.content if isinstance(chunk.content, str) else ""
                tool_calls: list[ToolCallChunk] = []
                if isinstance(chunk, AIMessageChunk):
                    for item in chunk.tool_call_chunks:
                        index = item.get("index")
                        if not isinstance(index, int):
                            continue
                        item_id = item.get("id")
                        name = item.get("name")
                        arguments = item.get("args")
                        tool_calls.append(
                            ToolCallChunk(
                                index=index,
                                id=item_id if isinstance(item_id, str) else None,
                                name=name if isinstance(name, str) else None,
                                arguments=(
                                    arguments if isinstance(arguments, str) else ""
                                ),
                            )
                        )
                if content or tool_calls:
                    yield AgentModelChunk(content, tuple(tool_calls))
        except openai.UnprocessableEntityError as error:
            raise ModelError(
                "模型请求不被上游服务接受（422），请检查模型配置与消息内容。"
            ) from error
        except openai.RateLimitError as error:
            raise ModelError("DeepSeek API 限流（429），请稍后重试。") from error
        except openai.APIStatusError as error:
            raise ModelError(f"模型服务请求失败（{error.status_code}）。") from error
        except openai.APITimeoutError as error:
            raise NetworkError("模型流式请求超时。") from error
        except openai.APIConnectionError as error:
            raise NetworkError("模型流式请求网络异常。") from error
        except httpx.TimeoutException as error:
            raise NetworkError("模型流式请求超时。") from error
        except httpx.RequestError as error:
            raise NetworkError("模型流式请求网络异常。") from error
        except (ModelError, NetworkError):
            raise
        except Exception as error:
            raise ModelError("模型工具调用失败。") from error
