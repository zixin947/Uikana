"""015 Wave 3：使用当前 AI ASGI strict schema 验证跨域请求。"""

import asyncio
import base64
import importlib
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from httpx import ASGITransport, AsyncClient

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "ai_service"))

from dependencies import get_chat_graph  # type: ignore[import-not-found]  # noqa: E402
from main import app  # type: ignore[import-not-found]  # noqa: E402
from schemas import ChatStreamInternalIn  # type: ignore[import-not-found]  # noqa: E402

compression_service = importlib.import_module("context_compression.service")
ai_dependencies = importlib.import_module("dependencies")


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


class ContractGraph:
    async def stream(self, request: ChatStreamInternalIn) -> AsyncIterator[str]:
        _ = request
        yield "严格压缩消费者完成"


async def main() -> None:
    requests = json.loads(sys.stdin.buffer.read())
    app.dependency_overrides[get_chat_graph] = ContractGraph
    responses: list[dict[str, object]] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://strict-context.test",
        ) as client:
            for item in requests:
                gateway = ContractSummaryGateway(item.get("expectedRuntime", {}))
                engine = compression_service.ContextCompressionEngine(gateway=gateway)
                app.dependency_overrides[
                    ai_dependencies.get_context_compression_engine
                ] = lambda: engine
                response = await client.post(item["path"], json=item["payload"])
                responses.append(
                    {
                        "status": response.status_code,
                        "body": base64.b64encode(response.content).decode("ascii"),
                        "gatewayVerified": gateway.calls == 1 and gateway.verified,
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
