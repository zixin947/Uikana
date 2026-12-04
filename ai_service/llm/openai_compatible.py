import html
import json
import re
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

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
    thinking: str = ""


@dataclass(frozen=True)
class ChatModelChunk:
    content: str
    thinking: str = ""


_DSML_OPENINGS = (
    "<||DSML||tool_calls>",
    "<｜｜DSML｜｜tool_calls>",
)
_DSML_TOOL_BLOCK = re.compile(
    r"<\|\|DSML\|\|tool_calls\s*>(?P<body>.*?)" r"</\|\|DSML\|\|tool_calls\s*>",
    re.IGNORECASE | re.DOTALL,
)
_DSML_INVOKE = re.compile(
    r"<\|\|DSML\|\|invoke\b(?P<attrs>[^>]*)>(?P<body>.*?)" r"</\|\|DSML\|\|invoke\s*>",
    re.IGNORECASE | re.DOTALL,
)
_DSML_PARAMETER = re.compile(
    r"<\|\|DSML\|\|parameter\b(?P<attrs>[^>]*)>(?P<body>.*?)"
    r"</\|\|DSML\|\|parameter\s*>",
    re.IGNORECASE | re.DOTALL,
)
_DSML_ATTRIBUTE = re.compile(r"([A-Za-z][\w-]*)\s*=\s*([\"'])(.*?)\2", re.DOTALL)


class _DsmlToolCallDecoder:
    """兼容把工具调用错误地放进文本 content 的第三方模型网关。"""

    def __init__(self) -> None:
        self._visible_buffer = ""
        self._dsml_buffer: str | None = None

    def feed(self, content: str) -> str:
        if self._dsml_buffer is not None:
            self._dsml_buffer += content
            return ""

        self._visible_buffer += content
        marker_index = self._marker_index(self._visible_buffer)
        if marker_index is not None:
            visible = self._visible_buffer[:marker_index]
            self._dsml_buffer = self._visible_buffer[marker_index:]
            self._visible_buffer = ""
            return visible

        retained = self._partial_marker_length(self._visible_buffer)
        if retained == 0:
            visible = self._visible_buffer
            self._visible_buffer = ""
            return visible
        visible = self._visible_buffer[:-retained]
        self._visible_buffer = self._visible_buffer[-retained:]
        return visible

    def finish(self) -> tuple[str, tuple[ToolCallChunk, ...]]:
        if self._dsml_buffer is None:
            visible = self._visible_buffer
            self._visible_buffer = ""
            return visible, ()

        normalized = self._dsml_buffer.replace("｜", "|")
        blocks = list(_DSML_TOOL_BLOCK.finditer(normalized))
        if not blocks:
            return (
                "\n\n工具调用未执行：模型返回的工具调用协议不完整，请重试。",
                (),
            )

        calls: list[ToolCallChunk] = []
        for block in blocks:
            for invoke in _DSML_INVOKE.finditer(block.group("body")):
                attributes = self._attributes(invoke.group("attrs"))
                name = attributes.get("name", "").strip()
                if not name:
                    continue
                arguments: dict[str, Any] = {}
                for parameter in _DSML_PARAMETER.finditer(invoke.group("body")):
                    parameter_attributes = self._attributes(parameter.group("attrs"))
                    parameter_name = parameter_attributes.get("name", "").strip()
                    if not parameter_name:
                        continue
                    value = html.unescape(parameter.group("body")).strip()
                    if parameter_attributes.get("string", "true").casefold() == "true":
                        arguments[parameter_name] = value
                    else:
                        arguments[parameter_name] = self._json_scalar(value)
                calls.append(
                    ToolCallChunk(
                        index=len(calls),
                        id=attributes.get("id") or f"dsml-call-{len(calls) + 1}",
                        name=name,
                        arguments=json.dumps(arguments, ensure_ascii=False),
                    )
                )

        if not calls:
            return (
                "\n\n工具调用未执行：模型没有提供可识别的工具名称或参数，请重试。",
                (),
            )

        trailing = normalized[blocks[-1].end() :]
        return trailing, tuple(calls)

    @staticmethod
    def _attributes(source: str) -> dict[str, str]:
        return {
            name: html.unescape(value)
            for name, _quote, value in _DSML_ATTRIBUTE.findall(source)
        }

    @staticmethod
    def _json_scalar(value: str) -> Any:
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value

    @staticmethod
    def _marker_index(content: str) -> int | None:
        folded = content.casefold()
        positions = [
            folded.find(marker.casefold())
            for marker in _DSML_OPENINGS
            if folded.find(marker.casefold()) >= 0
        ]
        return min(positions) if positions else None

    @staticmethod
    def _partial_marker_length(content: str) -> int:
        folded = content.casefold()
        maximum = min(len(content), max(len(marker) for marker in _DSML_OPENINGS) - 1)
        for length in range(maximum, 0, -1):
            suffix = folded[-length:]
            if any(marker.casefold().startswith(suffix) for marker in _DSML_OPENINGS):
                return length
        return 0


ChatModelFactory = Callable[..., StreamingChatModel]


class OpenAICompatibleChatOpenAI(ChatOpenAI):
    """保留 OpenAI-compatible 第三方网关返回的非标准 Thinking 字段。"""

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict[str, Any],
        default_chunk_class: type,
        base_generation_info: dict[str, Any] | None,
    ) -> Any:
        generation = super()._convert_chunk_to_generation_chunk(
            chunk,
            default_chunk_class,
            base_generation_info,
        )
        if generation is None or not isinstance(generation.message, AIMessageChunk):
            return generation
        choices = chunk.get("choices") or chunk.get("chunk", {}).get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return generation
        delta = choices[0].get("delta")
        if not isinstance(delta, dict):
            return generation
        for key in (
            "reasoning_content",
            "reasoning_details",
            "reasoning",
            "thinking",
        ):
            if key in delta and delta[key] is not None:
                generation.message.additional_kwargs[key] = delta[key]
        return generation


def create_chat_model(**parameters: Any) -> StreamingChatModel:
    return OpenAICompatibleChatOpenAI(**parameters)


class OpenAICompatibleGateway:
    def __init__(
        self,
        chat_model_factory: ChatModelFactory = create_chat_model,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._chat_model_factory = chat_model_factory
        self._transport = transport
        self._resolved_root_base_urls: dict[str, str] = {}

    @staticmethod
    def _models_url(base_url: str) -> str:
        return f"{base_url.rstrip('/')}/models"

    @staticmethod
    def _clean_base_url(base_url: str) -> str:
        return base_url.strip().rstrip("/")

    @staticmethod
    def _root_v1_base_url(base_url: str) -> str | None:
        cleaned = OpenAICompatibleGateway._clean_base_url(base_url)
        parsed = urlsplit(cleaned)
        if not parsed.scheme or not parsed.netloc:
            return None
        if parsed.path not in ("", "/"):
            return None
        return urlunsplit((parsed.scheme, parsed.netloc, "/v1", "", ""))

    @staticmethod
    def _model_options(model: str) -> dict[str, Any]:
        if "deepseek" not in model.casefold():
            return {}
        return {"extra_body": {"thinking": {"type": "enabled"}}}

    @staticmethod
    def _has_model_items(data: Any) -> bool:
        if not isinstance(data, dict):
            return False
        candidate = data.get("data", data.get("models", []))
        return isinstance(candidate, list) and len(candidate) > 0

    async def _resolve_chat_base_url(self, *, api_key: str, base_url: str) -> str:
        """为宽松的第三方网关自动补齐 OpenAI-compatible /v1 根路径。

        一些网关会让根路径 /models 返回模型列表，但真正的聊天接口只挂在
        /v1/chat/completions。如果用户在设置里填纯域名根地址，先探测同源
        /v1/models；确认它也是标准模型列表后，聊天和工具调用统一走 /v1。
        """
        cleaned = self._clean_base_url(base_url)
        cached = self._resolved_root_base_urls.get(cleaned)
        if cached is not None:
            return cached

        candidate = self._root_v1_base_url(cleaned)
        if candidate is None:
            return cleaned

        try:
            async with httpx.AsyncClient(
                timeout=8,
                transport=self._transport,
            ) as client:
                response = await client.get(
                    self._models_url(candidate),
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Accept": "application/json",
                    },
                )
                response.raise_for_status()
                if self._has_model_items(response.json()):
                    self._resolved_root_base_urls[cleaned] = candidate
                    return candidate
        except (
            httpx.HTTPError,
            ValueError,
        ):
            return cleaned

        return cleaned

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
        async for chunk in self.stream_chat_with_reasoning(
            api_key=api_key,
            base_url=base_url,
            model=model,
            temperature=temperature,
            messages=messages,
        ):
            if chunk.content:
                yield chunk.content

    @staticmethod
    def _has_images(messages: Sequence[BaseMessage]) -> bool:
        return any(
            message.response_metadata.get("uikana_image_tokens") for message in messages
        )

    @classmethod
    def _invalid_request(
        cls, messages: Sequence[BaseMessage], status: int
    ) -> ModelError:
        if cls._has_images(messages):
            return ModelError(
                f"模型服务拒绝了图文请求（{status}），请确认模型和网关支持图片输入。"
            )
        return ModelError("模型请求不被上游服务接受（422），请检查模型配置与消息内容。")

    async def stream_chat_with_reasoning(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
    ) -> AsyncIterator[ChatModelChunk]:
        chat_model = self._chat_model_factory(
            api_key=SecretStr(api_key),
            base_url=await self._resolve_chat_base_url(
                api_key=api_key,
                base_url=base_url,
            ),
            model=model,
            temperature=temperature,
            streaming=True,
            timeout=30,
            max_retries=5,
            **self._model_options(model),
        )
        try:
            async for chunk in chat_model.astream(messages):
                content, thinking = self._extract_content_and_thinking(chunk)
                if content or thinking:
                    yield ChatModelChunk(content=content, thinking=thinking)
        except openai.UnprocessableEntityError as error:
            raise self._invalid_request(messages, 422) from error
        except openai.RateLimitError as error:
            raise ModelError("DeepSeek API 限流（429），请稍后重试。") from error
        except openai.APIStatusError as error:
            if error.status_code in (400, 415) and self._has_images(messages):
                raise self._invalid_request(messages, error.status_code) from error
            if error.status_code in (502, 503, 504):
                raise ModelError(
                    f"模型网关暂时不可用（{error.status_code}），请换一个可用模型或稍后重试。"
                ) from error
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

    @staticmethod
    def _extract_content_and_thinking(chunk: BaseMessageChunk) -> tuple[str, str]:
        content = chunk.content
        visible = content if isinstance(content, str) else ""
        additional_kwargs = getattr(chunk, "additional_kwargs", {})
        if not isinstance(additional_kwargs, dict):
            additional_kwargs = {}
        response_metadata = getattr(chunk, "response_metadata", {})
        if not isinstance(response_metadata, dict):
            response_metadata = {}
        thinking = additional_kwargs.get("reasoning_content")
        if not isinstance(thinking, str):
            thinking = additional_kwargs.get("thinking")
        if not isinstance(thinking, str):
            thinking = response_metadata.get("reasoning_content")
        if not isinstance(thinking, str):
            thinking = ""
        if not thinking:
            details = additional_kwargs.get("reasoning_details")
            if isinstance(details, list):
                thinking = "".join(
                    item.get("text", "")
                    for item in details
                    if isinstance(item, dict) and isinstance(item.get("text"), str)
                )
        return visible, thinking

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
            base_url=await self._resolve_chat_base_url(
                api_key=api_key,
                base_url=base_url,
            ),
            model=model,
            temperature=temperature,
            streaming=True,
            timeout=30,
            max_retries=5,
            **self._model_options(model),
        )
        bound_model = chat_model
        if tools:
            bind_tools = getattr(chat_model, "bind_tools", None)
            if not callable(bind_tools):
                raise ModelError("当前模型网关不支持工具调用。")
            bound_model = bind_tools(tools)
        dsml_decoder = _DsmlToolCallDecoder()
        saw_structured_tool_calls = False
        try:
            async for chunk in bound_model.astream(messages):
                content = chunk.content if isinstance(chunk.content, str) else ""
                _visible_content, thinking = self._extract_content_and_thinking(chunk)
                visible_content = dsml_decoder.feed(content) if content else ""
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
                if tool_calls:
                    saw_structured_tool_calls = True
                if visible_content or tool_calls or thinking:
                    yield AgentModelChunk(
                        visible_content,
                        tuple(tool_calls),
                        thinking,
                    )
            trailing_content, dsml_tool_calls = dsml_decoder.finish()
            if saw_structured_tool_calls:
                dsml_tool_calls = ()
            if trailing_content or dsml_tool_calls:
                yield AgentModelChunk(trailing_content, dsml_tool_calls)
        except openai.UnprocessableEntityError as error:
            raise self._invalid_request(messages, 422) from error
        except openai.RateLimitError as error:
            raise ModelError("DeepSeek API 限流（429），请稍后重试。") from error
        except openai.APIStatusError as error:
            if error.status_code in (400, 415) and self._has_images(messages):
                raise self._invalid_request(messages, error.status_code) from error
            if error.status_code in (502, 503, 504):
                raise ModelError(
                    f"模型网关暂时不可用（{error.status_code}），请换一个可用模型或稍后重试。"
                ) from error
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
