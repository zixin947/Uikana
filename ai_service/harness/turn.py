"""单轮模型采样。收集正文和工具请求，由运行控制器决定执行与发布。"""

import asyncio
import json
from collections.abc import AsyncGenerator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from langchain_core.messages import BaseMessage

from agent_loop import LoopState
from context_compression.budget import enforce_budget
from errors import RuntimeStateError
from llm.openai_compatible import OpenAICompatibleGateway
from schemas import ChatStreamInternalIn


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class _ToolCallAccumulator:
    id: str | None = None
    name: str | None = None
    arguments: str = ""


@dataclass
class ModelTurn:
    content: str = field(default="", repr=False)
    calls: list[ToolCall] = field(default_factory=list, repr=False)

    async def sample(
        self,
        gateway: OpenAICompatibleGateway,
        request: ChatStreamInternalIn,
        history: Sequence[BaseMessage],
        tools: tuple[dict[str, Any], ...],
        state: LoopState,
        clock: Callable[[], float],
    ) -> AsyncGenerator[str, None]:
        messages = enforce_budget(request, history, tools)
        fragments: dict[int, _ToolCallAccumulator] = {}
        parts: list[str] = []
        started = clock()
        state.model_calls += 1
        try:
            remaining = min(
                state.limits.active_seconds - state.active_ms / 1000,
                state.limits.ttl_seconds - (started - state.created_at),
            )
            async with asyncio.timeout(max(0.001, remaining)):
                async for chunk in gateway.stream_agent(
                    api_key=request.api_key.get_secret_value(),
                    base_url=request.base_url,
                    model=request.model,
                    temperature=request.temperature,
                    messages=messages,
                    tools=tools,
                ):
                    if chunk.thinking:
                        yield chunk.thinking
                    if chunk.content:
                        parts.append(chunk.content)
                    for fragment in chunk.tool_calls:
                        call = fragments.setdefault(
                            fragment.index, _ToolCallAccumulator()
                        )
                        call.id = fragment.id or call.id
                        call.name = fragment.name or call.name
                        call.arguments += fragment.arguments
        finally:
            state.active_ms += max(0, int((clock() - started) * 1000))
        if state.progress == state.last_model_progress:
            state.no_progress += 1
        else:
            state.no_progress = 0
        state.last_model_progress = state.progress
        self.content = "".join(parts)
        self.calls = _parse_tool_calls(fragments)


def _parse_tool_calls(
    accumulators: dict[int, _ToolCallAccumulator],
) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for index in sorted(accumulators):
        item = accumulators[index]
        if not item.name:
            raise RuntimeStateError(
                "invalid_tool_call",
                "模型返回的工具调用缺少名称。",
            )
        try:
            args = json.loads(item.arguments or "{}")
        except json.JSONDecodeError as error:
            raise RuntimeStateError(
                "invalid_tool_arguments",
                "模型返回了无效的工具参数。",
            ) from error
        if not isinstance(args, dict):
            raise RuntimeStateError(
                "invalid_tool_arguments",
                "模型返回的工具参数必须是 JSON 对象。",
            )
        calls.append(
            ToolCall(
                id=item.id or str(uuid4()),
                name=item.name,
                args=args,
            )
        )
    return calls
