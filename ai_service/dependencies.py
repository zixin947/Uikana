from functools import lru_cache

from graphs.chat import ChatGraph
from llm.openai_compatible import OpenAICompatibleGateway


@lru_cache
def get_gateway() -> OpenAICompatibleGateway:
    return OpenAICompatibleGateway()


def get_chat_graph() -> ChatGraph:
    return ChatGraph(get_gateway())
