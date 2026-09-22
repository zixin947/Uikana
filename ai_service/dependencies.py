import os
from functools import lru_cache
from pathlib import Path

from context_compression.memory import ConversationMemoryStore
from context_compression.service import ContextCompressionEngine
from graphs.chat import ChatGraph
from llm.openai_compatible import OpenAICompatibleGateway
from mcp_runtime import McpHost
from rag_service import RagService
from runtime import AgentRuntime


@lru_cache
def get_gateway() -> OpenAICompatibleGateway:
    return OpenAICompatibleGateway()


@lru_cache
def get_context_compression_engine() -> ContextCompressionEngine:
    configured = os.environ.get("UIKANA_DATA_DIR")
    data_dir = (
        Path(configured)
        if configured
        else Path.home() / "Library" / "Application Support" / "Uikana"
    )
    return ContextCompressionEngine(
        ConversationMemoryStore(data_dir / "rag" / "v1"),
        gateway=get_gateway(),
    )


def get_chat_graph() -> ChatGraph:
    return ChatGraph(get_gateway())


@lru_cache
def get_agent_runtime() -> AgentRuntime:
    return AgentRuntime(get_gateway(), mcp_host=get_mcp_host())


@lru_cache
def get_mcp_host() -> McpHost:
    return McpHost()


@lru_cache
def get_rag_service() -> RagService:
    configured = os.environ.get("UIKANA_DATA_DIR")
    data_dir = (
        Path(configured)
        if configured
        else Path.home() / "Library" / "Application Support" / "Uikana"
    )
    return RagService(data_dir)
