"""013-4B 测试进程：使用真实 AI ASGI schema/runtime 消费 Business payload。"""

import asyncio
import base64
import json
import sys
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, cast

from httpx import ASGITransport, AsyncClient

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "ai_service"))

from dependencies import get_agent_runtime, get_chat_graph  # noqa: E402
from graphs.chat import ChatGraph  # noqa: E402
from llm.openai_compatible import (  # noqa: E402
    AgentModelChunk,
    OpenAICompatibleGateway,
)
from main import app  # noqa: E402
from runtime import AgentRuntime  # noqa: E402
from schemas import ChatStreamInternalIn  # noqa: E402


class ContractGateway:
    async def stream_agent(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[Any],
        tools: Sequence[dict[str, Any]],
    ) -> AsyncIterator[AgentModelChunk]:
        _ = api_key, base_url, model, temperature, messages, tools
        yield AgentModelChunk("严格消费者完成", ())


class ContractGraph:
    async def stream(self, request: ChatStreamInternalIn) -> AsyncIterator[str]:
        _ = request
        yield "普通聊天完成"


async def main() -> None:
    payload = json.loads(sys.stdin.buffer.read())
    runtime = AgentRuntime(cast(OpenAICompatibleGateway, ContractGateway()))
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    app.dependency_overrides[get_chat_graph] = lambda: cast(
        ChatGraph,
        ContractGraph(),
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://strict-ai.test",
        ) as client:
            response = await client.post("/internal/v1/chat/stream", json=payload)
        envelope = {
            "status": response.status_code,
            "body": base64.b64encode(response.content).decode("ascii"),
        }
        sys.stdout.write(json.dumps(envelope, separators=(",", ":")))
    finally:
        app.dependency_overrides.pop(get_agent_runtime, None)
        app.dependency_overrides.pop(get_chat_graph, None)
        await runtime.close()


if __name__ == "__main__":
    asyncio.run(main())
