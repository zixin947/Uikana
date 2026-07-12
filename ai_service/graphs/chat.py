from collections.abc import AsyncIterator

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from llm.openai_compatible import OpenAICompatibleGateway
from schemas import ChatStreamInternalIn


def to_langchain_messages(request: ChatStreamInternalIn) -> list[BaseMessage]:
    message_types = {
        "system": SystemMessage,
        "user": HumanMessage,
        "assistant": AIMessage,
    }
    return [
        message_types[message.role](content=message.content)
        for message in request.messages
    ]


class ChatGraph:
    def __init__(self, gateway: OpenAICompatibleGateway) -> None:
        self._gateway = gateway

    async def stream(self, request: ChatStreamInternalIn) -> AsyncIterator[str]:
        async for delta in self._gateway.stream_chat(
            api_key=request.api_key.get_secret_value(),
            base_url=request.base_url,
            model=request.model,
            temperature=request.temperature,
            messages=to_langchain_messages(request),
        ):
            yield delta
