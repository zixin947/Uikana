"""对实际模型消息和工具定义执行最终预算，不依赖历史 usage。"""

import json
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from pydantic import BaseModel, ConfigDict, Field

from context_compression.models import (
    ContextEstimateInternalIn,
    ContextEstimateInternalOut,
    ContextSegmentInternalIn,
)
from context_compression.service import TokenBudgetEstimator
from errors import OrchestrationError
from schemas import ChatStreamInternalIn


class ContextBudgetError(OrchestrationError):
    code = "context_protected_budget_exceeded"

    def __init__(self) -> None:
        super().__init__(
            "关键上下文超过模型容量，请减少附件或输入，或选择更大上下文模型后重试。"
        )


class ContextBudgetInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    chat: ChatStreamInternalIn = Field(repr=False)


class ContextBudgetInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    estimate: ContextEstimateInternalOut
    protected_tokens: int = Field(alias="protectedTokens", ge=0)
    output_reserve_tokens: int = Field(alias="outputReserveTokens", ge=0)
    fits: bool


def estimate_messages(
    request: ChatStreamInternalIn,
    messages: Sequence[BaseMessage],
    tools: Sequence[dict[str, Any]],
) -> ContextEstimateInternalOut:
    segments = []
    image_tokens = 0
    for message in messages:
        content = message.content
        if isinstance(content, list) and (
            budget := message.response_metadata.get("uikana_image_tokens")
        ):
            image_tokens += int(budget)
            content = [
                item
                for item in content
                if not isinstance(item, dict) or item.get("type") != "image_url"
            ]
        value: dict[str, Any] = {"role": message.type, "content": content}
        if isinstance(message, AIMessage):
            value["tool_calls"] = message.tool_calls
        if isinstance(message, ToolMessage):
            value.update(tool_call_id=message.tool_call_id, name=message.name)
        segments.append(
            ContextSegmentInternalIn(
                kind="message",
                content=json.dumps(value, ensure_ascii=False, default=str),
            )
        )
    # JSON 本身计入保守文本估算，避免巨大 schema 只按四字节一 token 低估。
    segments.append(
        ContextSegmentInternalIn(
            kind="system",
            content=json.dumps(list(tools), ensure_ascii=False, default=str),
        )
    )
    estimate = TokenBudgetEstimator().estimate(
        ContextEstimateInternalIn(
            conversationId=request.conversation_id or "preflight",
            model=request.model,
            contextWindowTokens=request.context_window_tokens,
            segments=segments,
            toolSchemaBytes=0,
            extensionSchemaBytes=0,
        )
    )
    if not image_tokens:
        return estimate
    total = estimate.input_tokens + image_tokens
    return estimate.model_copy(
        update={
            "input_tokens": total,
            "usage_ratio": total / estimate.context_window_tokens,
            "count_method": "estimated",
        }
    )


def protected_indexes(messages: Sequence[BaseMessage]) -> set[int]:
    protected = {
        i
        for i, message in enumerate(messages)
        if (
            isinstance(message, SystemMessage)
            and not message.response_metadata.get("uikana_retrieval")
        )
        or message.response_metadata.get("uikana_protected")
    }
    current = next(
        (
            i
            for i in range(len(messages) - 1, -1, -1)
            if isinstance(messages[i], HumanMessage)
        ),
        None,
    )
    if current is not None:
        protected.add(current)
    calls = {
        str(call["id"]): i
        for i, message in enumerate(messages)
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    results = {
        message.tool_call_id: i
        for i, message in enumerate(messages)
        if isinstance(message, ToolMessage)
    }
    for call_id, index in calls.items():
        result = results.get(call_id)
        if result is None:
            protected.add(index)
    # 任一结果受保护时，同一 assistant 的全部调用与结果均形成保护闭包。
    changed = True
    while changed:
        before = len(protected)
        for call_id, index in calls.items():
            result = results.get(call_id)
            if result is not None and (index in protected or result in protected):
                protected.update((index, result))
        changed = len(protected) != before
    for call_id, index in results.items():
        if call_id not in calls:
            protected.add(index)
    return protected


def reserve_tokens(window: int) -> int:
    # 当前 gateway 没有请求级输出上限字段，使用冻结的默认 reserve。
    return min(4096, window // 10)


def enforce_budget(
    request: ChatStreamInternalIn,
    messages: Sequence[BaseMessage],
    tools: Sequence[dict[str, Any]],
) -> list[BaseMessage]:
    output = list(messages)

    def fits() -> bool:
        estimate = estimate_messages(request, output, tools)
        return (
            estimate.input_tokens + reserve_tokens(estimate.context_window_tokens)
            <= estimate.context_window_tokens
        )

    if fits():
        return output
    protected = protected_indexes(output)
    output = [
        message
        for i, message in enumerate(output)
        if not message.response_metadata.get("uikana_retrieval") or i in protected
    ]
    if fits():
        return output
    # 只按完整旧轮删除，工具调用和结果作为同一组，不裁切关键原文。
    while True:
        protected = protected_indexes(output)
        starts = [
            i for i, message in enumerate(output) if isinstance(message, HumanMessage)
        ]
        removed = False
        for start, end in zip(starts, starts[1:]):
            indexes = set(range(start, end))
            group = output[start:end]
            calls = {
                call["id"]
                for message in group
                if isinstance(message, AIMessage)
                for call in message.tool_calls
            }
            results = {
                message.tool_call_id
                for message in group
                if isinstance(message, ToolMessage)
            }
            if (
                not indexes & protected
                and calls == results
                and any(isinstance(message, AIMessage) for message in group)
            ):
                del output[start:end]
                removed = True
                break
        if fits():
            return output
        if not removed:
            break
    protected = protected_indexes(output)
    for index, message in enumerate(output):
        if isinstance(message, ToolMessage) and index not in protected:
            facts = message.response_metadata.get("uikana_tool_facts", {})
            replacement = json.dumps(
                {"summary": "已完成工具输出已按预算缩减。", **facts},
                ensure_ascii=False,
            )
            if len(replacement) < len(str(message.content)):
                output[index] = message.model_copy(update={"content": replacement})
            if fits():
                return output
    raise ContextBudgetError()


def preflight_budget(request: ChatStreamInternalIn) -> ContextBudgetInternalOut:
    from graphs.chat import build_chat_messages, to_langchain_messages

    tools: Sequence[dict[str, Any]] = ()
    if request.run_id is not None or request.tool_approval_mode is not None:
        from agent_prompt import build_agent_system_prompt
        from runtime import AgentRuntime, AgentSession
        from skills import freeze_extensions

        extensions = freeze_extensions(request.extensions)
        messages = [
            SystemMessage(
                content=build_agent_system_prompt(
                    request, extensions, request.context_compression
                )
            ),
            *to_langchain_messages(request),
        ]
        session = AgentSession(
            request=request, messages=messages, extensions=extensions
        )
        tools = AgentRuntime._session_tools(session)
    else:
        messages = build_chat_messages(request)
    estimate = estimate_messages(request, messages, tools)
    protected = protected_indexes(messages)
    protected_estimate = estimate_messages(
        request,
        [message for i, message in enumerate(messages) if i in protected],
        tools,
    )
    try:
        enforce_budget(request, messages, tools)
        fits = True
    except ContextBudgetError:
        fits = False
    return ContextBudgetInternalOut(
        estimate=estimate,
        protectedTokens=protected_estimate.input_tokens,
        outputReserveTokens=reserve_tokens(estimate.context_window_tokens),
        fits=fits,
    )
