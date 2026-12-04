from collections.abc import AsyncIterator
from math import ceil
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from context_compression.prompt import context_compression_system_context
from llm.openai_compatible import OpenAICompatibleGateway
from schemas import ChatStreamInternalIn

PLAN_SYSTEM_CONTEXT = (
    "当前开启 Uikana 计划模式。你只能做只读分析并输出可确认的计划，不能声称已经修改、"
    "创建、删除文件，不能声称已经执行命令、提交、发布或完成有副作用操作。请用中文输出："
    "目标理解、风险点、执行步骤、验收方式。最后提醒用户确认后再开始执行。"
)


def collaboration_system_context(request: ChatStreamInternalIn) -> str:
    lines: list[str] = []
    if request.collaboration_mode == "plan":
        lines.append(PLAN_SYSTEM_CONTEXT)
    if request.collaboration_mode == "goal" and request.goal_text:
        lines.append(
            "当前开启 Uikana 目标模式。会话目标如下：\n"
            f"{request.goal_text}\n\n"
            "你必须持续围绕该目标推进，明确当前状态、已完成事项、剩余事项和验证证据。"
            "复杂目标必须先调用 todo_write 建立完整 Todo；"
            "每完成一个步骤必须调用 complete_step 并提供 evidence。"
            "除非所有 Todo 已完成且已经给出可检查的验收证据或必要验证结果，"
            "否则不要宣布目标已经完成。"
        )
        if isinstance(request.goal_state, dict):
            lines.append(_goal_state_context(request.goal_state))
    return "\n\n".join(lines)


def _goal_state_context(goal_state: dict[str, object]) -> str:
    lines = ["当前目标的宿主持久化进度如下，请基于它继续，不要从头重置："]
    summary = goal_state.get("summary")
    if isinstance(summary, str) and summary.strip():
        lines.append(f"- 摘要：{summary.strip()}")
    todos = goal_state.get("todos")
    if isinstance(todos, list) and todos:
        lines.append("- Todo：")
        for index, item in enumerate(todos, start=1):
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            status = item.get("status")
            if isinstance(text, str) and text.strip():
                lines.append(f"  {index}. [{status or 'pending'}] {text.strip()}")
    evidence = goal_state.get("evidenceDetails")
    if not isinstance(evidence, list):
        evidence = goal_state.get("evidence")
    if isinstance(evidence, list) and evidence:
        lines.append("- 已记录证据：")
        for index, item in enumerate(evidence, start=1):
            if isinstance(item, str) and item.strip():
                lines.append(f"  {index}. [manual] {item.strip()}")
            elif isinstance(item, dict):
                kind = item.get("kind") or "manual"
                summary = item.get("summary")
                if isinstance(summary, str) and summary.strip():
                    lines.append(f"  {index}. [{kind}] {summary.strip()}")
    verification_status = goal_state.get("verificationStatus")
    if isinstance(verification_status, str):
        lines.append(f"- 验证状态：{verification_status}")
    return "\n".join(lines)


def to_langchain_messages(request: ChatStreamInternalIn) -> list[BaseMessage]:
    message_types = {
        "system": SystemMessage,
        "user": HumanMessage,
        "assistant": AIMessage,
    }
    output: list[BaseMessage] = []
    protected = (
        set(request.context_protection.protected_message_indexes)
        if request.context_protection
        else set()
    )
    original_index = 0
    for message in request.messages:
        content: str | list[str | dict[str, Any]] = message.content
        image_tokens = 0
        if message.images:
            content = [{"type": "text", "text": message.content}]
            for image in message.images:
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{image.media_type};base64,{image.data}"
                        },
                    }
                )
                image_tokens += 85 + 170 * ceil(image.width / 512) * ceil(
                    image.height / 512
                )
        output.append(
            message_types[message.role](
                content=content,
                response_metadata={
                    "uikana_retrieval": message._retrieval,
                    "uikana_protected": not message._retrieval
                    and original_index in protected,
                    **({"uikana_image_tokens": image_tokens} if image_tokens else {}),
                },
            )
        )
        if not message._retrieval:
            original_index += 1
    return output


def build_chat_messages(request: ChatStreamInternalIn) -> list[BaseMessage]:
    messages = to_langchain_messages(request)
    for context in (
        collaboration_system_context(request),
        context_compression_system_context(request.context_compression),
    ):
        if context:
            messages.insert(0, SystemMessage(content=context))
    return messages


class ChatGraph:
    def __init__(self, gateway: OpenAICompatibleGateway) -> None:
        self._gateway = gateway

    async def stream(self, request: ChatStreamInternalIn) -> AsyncIterator[str]:
        async for event, payload in self.stream_events(request):
            if event == "delta":
                yield str(payload.get("delta", ""))

    async def stream_events(
        self,
        request: ChatStreamInternalIn,
    ) -> AsyncIterator[tuple[str, dict[str, str]]]:
        from context_compression.budget import enforce_budget

        messages = enforce_budget(request, build_chat_messages(request), ())
        async for chunk in self._gateway.stream_chat_with_reasoning(
            api_key=request.api_key.get_secret_value(),
            base_url=request.base_url,
            model=request.model,
            temperature=request.temperature,
            messages=messages,
        ):
            if chunk.thinking:
                yield "message", {
                    "kind": "thinking_delta",
                    "delta": chunk.thinking,
                }
            if chunk.content:
                yield "delta", {"delta": chunk.content}
