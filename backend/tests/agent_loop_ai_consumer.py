"""隔离进程中的真实 AI ASGI；只替换模型和操作系统沙箱夹具。"""

import asyncio
import base64
import importlib
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ai_service"))

import commands  # type: ignore[import-not-found]  # noqa: E402
from llm.openai_compatible import (  # type: ignore[import-not-found]  # noqa: E402
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from main import app  # type: ignore[import-not-found]  # noqa: E402
from runtime import AgentRuntime  # type: ignore[import-not-found]  # noqa: E402

get_agent_runtime = importlib.import_module("dependencies").get_agent_runtime


class Gateway:
    calls = 0

    async def stream_agent(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls += 1
        messages = kwargs["messages"]
        command = next(
            (
                command
                for command in ("echo fixture", "false")
                if any(
                    message.type == "human" and f"`{command}`" in message.content
                    for message in messages
                )
            ),
            None,
        )
        if command and not any(message.type == "tool" for message in messages):
            yield AgentModelChunk(
                "",
                (
                    ToolCallChunk(
                        0,
                        "verify-1",
                        "bash",
                        json.dumps({"command": command}),
                    ),
                ),
            )
        else:
            yield AgentModelChunk("完成候选保密标记", ())


async def main() -> None:
    commands.SANDBOX_EXEC = sys.argv[1]

    async def available() -> bool:
        return True

    gateway = Gateway()

    def create_runtime() -> Any:
        instance = AgentRuntime(cast(OpenAICompatibleGateway, gateway))
        instance.commands._probe = available
        return instance

    runtime = create_runtime()
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://ai.test"
        ) as client:
            while line := await asyncio.to_thread(sys.stdin.buffer.readline):
                request = json.loads(line)
                if request["path"] == "/fixture/restart":
                    await runtime.close()
                    runtime = create_runtime()
                    print(json.dumps({"status": 200, "body": ""}), flush=True)
                    continue
                response = await client.request(
                    request["method"],
                    request["path"],
                    content=base64.b64decode(request["body"]),
                    headers={"content-type": "application/json"},
                )
                print(
                    json.dumps(
                        {
                            "status": response.status_code,
                            "body": base64.b64encode(response.content).decode(),
                            "model_calls": gateway.calls,
                            "jobs": len(runtime.commands._jobs),
                        }
                    ),
                    flush=True,
                )
    finally:
        await runtime.close()


if __name__ == "__main__":
    asyncio.run(main())
