"""015 Wave 3：使用当前 AI ASGI strict schema 验证跨域请求。"""

import asyncio
import base64
import importlib
import json
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from httpx import ASGITransport, AsyncClient

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "ai_service"))

from dependencies import get_chat_graph  # type: ignore[import-not-found]  # noqa: E402
from main import app  # type: ignore[import-not-found]  # noqa: E402

compression_service = importlib.import_module("context_compression.service")
ai_dependencies = importlib.import_module("dependencies")
compression_memory = importlib.import_module("context_compression.memory")
chat_graph = importlib.import_module("graphs.chat")
gateway_types = importlib.import_module("llm.openai_compatible")


class ContractSummaryGateway:
    def __init__(self, expected: dict[str, Any]) -> None:
        self.expected = expected
        self.calls = 0
        self.verified = False

    async def stream_chat(self, **kwargs: Any) -> AsyncIterator[str]:
        self.calls += 1
        self.verified = all(
            kwargs.get(name) == value for name, value in self.expected.items()
        )
        history = json.loads(kwargs["messages"][1].content)["messages"]
        yield json.dumps(
            {
                "userGoal": [
                    {
                        "text": "已完成严格摘要契约验证",
                        "sourceMessageIds": [history[0]["id"]],
                        "confidence": "high",
                    }
                ],
                "executionProcess": [],
                "majorOutputs": [],
                "unresolvedIssues": [],
                "userPreferences": [],
                "keyDecisions": [],
                "failureReasons": [],
                "keyEntities": [],
            }
        )


class ContractChatGateway:
    def __init__(self) -> None:
        self.calls = 0
        self.memory_retrieved = False
        self.memory_key_seen = False

    async def stream_chat_with_reasoning(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls += 1
        self.memory_retrieved = any(
            message.type == "system"
            and message.response_metadata.get("uikana_retrieval")
            and "语义记忆验证标记" in message.content
            for message in kwargs["messages"]
        )
        self.memory_key_seen = any(
            message.response_metadata.get("uikana_retrieval")
            and "test-secret" in message.content
            for message in kwargs["messages"]
        )
        yield gateway_types.ChatModelChunk(content="严格压缩消费者完成")


class ContractEmbedding:
    def __init__(self) -> None:
        self.calls = 0
        self.key_verified = False
        self.model_key_seen = False
        self.semantic_input_seen = False

    def provider(self, runtime: Any) -> "ContractEmbedding":
        self.key_verified = (
            runtime.api_key.get_secret_value() == "contract-embedding-key"
        )
        if not self.key_verified:
            raise AssertionError("测试 Embedding 密钥未从内部契约传入。")
        return self

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.model_key_seen |= any("test-secret" in text for text in texts)
        self.semantic_input_seen |= any("语义记忆验证标记" in text for text in texts)
        return [[1.0, 0.0] if "语义" in text else [0.0, 1.0] for text in texts]


async def main() -> None:
    requests = json.loads(sys.stdin.buffer.read())
    responses: list[dict[str, object]] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://strict-context.test",
        ) as client:
            for item in requests:
                gateway = ContractSummaryGateway(item.get("expectedRuntime", {}))
                chat_gateway = ContractChatGateway()
                app.dependency_overrides[get_chat_graph] = lambda: chat_graph.ChatGraph(
                    chat_gateway
                )
                embedding = ContractEmbedding()
                memory = (
                    compression_memory.ConversationMemoryStore(
                        Path(os.environ["UIKANA_DATA_DIR"])
                        / "test-conversation-memory",
                        provider_factory=embedding.provider,
                    )
                    if item.get("memory")
                    else None
                )
                engine = compression_service.ContextCompressionEngine(
                    gateway=gateway, memory_store=memory
                )
                app.dependency_overrides[
                    ai_dependencies.get_context_compression_engine
                ] = lambda: engine
                response = await client.request(
                    item.get("method", "POST"), item["path"], json=item["payload"]
                )
                chroma_key_seen = chroma_semantic_seen = False
                if (
                    memory is not None
                    and item["path"].endswith("/memory/rebuild")
                    and response.status_code == 200
                ):
                    generation = response.json()["memoryGenerationId"]
                    hits = memory._store.query(generation, [1.0, 0.0], 12)
                    chroma_key_seen = any(
                        "test-secret" in hit.chunk.text for hit in hits
                    )
                    chroma_semantic_seen = any(
                        "语义记忆验证标记" in hit.chunk.text for hit in hits
                    )
                responses.append(
                    {
                        "status": response.status_code,
                        "body": base64.b64encode(response.content).decode("ascii"),
                        "gatewayVerified": gateway.calls == 1 and gateway.verified,
                        "modelCalls": chat_gateway.calls + gateway.calls,
                        "embeddingCalls": embedding.calls,
                        "keyVerified": embedding.key_verified,
                        "memoryRetrieved": chat_gateway.memory_retrieved,
                        "memoryKeySeen": chat_gateway.memory_key_seen,
                        "embeddingModelKeySeen": embedding.model_key_seen,
                        "embeddingSemanticInputSeen": embedding.semantic_input_seen,
                        "chromaModelKeySeen": chroma_key_seen,
                        "chromaSemanticSeen": chroma_semantic_seen,
                    }
                )
        sys.stdout.write(json.dumps(responses, separators=(",", ":")))
    finally:
        app.dependency_overrides.pop(get_chat_graph, None)
        app.dependency_overrides.pop(
            ai_dependencies.get_context_compression_engine, None
        )


if __name__ == "__main__":
    asyncio.run(main())
