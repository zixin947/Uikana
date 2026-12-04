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
from context_compression.service import (
    ContextCompressionEngine,  # type: ignore[import-not-found]  # noqa: E402
)
from llm.openai_compatible import (  # type: ignore[import-not-found]  # noqa: E402
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from main import app  # type: ignore[import-not-found]  # noqa: E402
from runtime import AgentRuntime  # type: ignore[import-not-found]  # noqa: E402

dependencies = importlib.import_module("dependencies")
get_agent_runtime = dependencies.get_agent_runtime


class Gateway:
    calls = 0

    def __init__(self) -> None:
        self.barrier: asyncio.Event | None = None
        self.entered = asyncio.Event()
        self.child_waiting = False
        self.team_entered: set[str] = set()
        self.team_ready = asyncio.Event()
        self.team_leaf_entered = asyncio.Event()
        self.team_leaf_release = asyncio.Event()
        self.team_leaf_model_calls = 0

    async def team_turn(
        self, messages: list[Any], tool_names: set[str]
    ) -> AsyncIterator[Any]:
        humans = [str(m.content) for m in messages if m.type == "human"]
        task = humans[-1]
        tool_results = {
            m.name: json.loads(m.content) for m in messages if m.type == "tool"
        }
        delegates = {
            "验收三层隔离编辑": "团队第一层编辑",
            "团队第一层编辑": "团队第二层编辑",
            "团队第二层编辑": "团队最深层编辑",
            "运行 `echo team-control`": "团队控制中间层",
            "团队控制中间层": "团队控制叶子",
            "验收跨项目委派": "跨项目编辑子任务",
        }
        if task in delegates and "delegate_tasks" not in tool_results:
            assert "delegate_tasks" in tool_names
            child = {
                "task": delegates[task],
                "relativePaths": ["shared.txt"],
            }
            if "编辑" in child["task"]:
                child.update(profileId="implementer", writePaths=["shared.txt"])
            if task == "验收跨项目委派":
                child["projectId"] = "team-target"
            yield AgentModelChunk(
                "",
                (
                    ToolCallChunk(
                        0,
                        f"delegate-{task}",
                        "delegate_tasks",
                        json.dumps({"tasks": [child]}),
                    ),
                ),
            )
            return
        if task in {"验收三层隔离编辑", "验收跨项目委派"}:
            result = tool_results["delegate_tasks"]
            if not result.get("ok"):
                yield AgentModelChunk("委派范围未获准，项目文件未变更。", ())
            elif "write_file" not in tool_results:
                proposal = result["children"][0]["proposals"][0]
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "merge-team-output",
                            "write_file",
                            json.dumps({**proposal, "content": ""}),
                        ),
                    ),
                )
            else:
                yield AgentModelChunk("团队编辑已进入改动审核。", ())
            return
        if task in {"团队最深层编辑", "跨项目编辑子任务"}:
            if task == "团队最深层编辑":
                assert tool_names == {"read_file", "write_file"}
            assert {"bash", "edit_file"}.isdisjoint(tool_names)
            if "write_file" not in tool_results:
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "stage-team-output",
                            "write_file",
                            json.dumps(
                                {"path": "shared.txt", "content": "团队隔离产物"}
                            ),
                        ),
                    ),
                )
            else:
                assert tool_results["write_file"]["staged"] is True
                yield AgentModelChunk("隔离编辑已准备。", ())
            return
        if humans[0] == "团队控制叶子" and task != "继续团队控制叶子":
            self.team_leaf_model_calls += 1
            self.team_leaf_entered.set()
            if task == "团队控制叶子":
                await self.team_leaf_release.wait()
                yield AgentModelChunk("较早的候选答复。", ())
            else:
                yield AgentModelChunk("已收到补充：" + task, ())
            return
        if task == "继续团队控制叶子":
            if group := tool_results.get("delegate_tasks"):
                assert group["children"][0]["summary"] == "已读回上一轮子会话上下文。"
                yield AgentModelChunk("已续接原子会话。", ())
                return
            previous = "\n".join(
                str(m.content) for m in messages[:-1] if m.type != "system"
            )
            assert "团队控制叶子" in previous and "已收到补充" in previous
            assert not tool_results
            yield AgentModelChunk("已读回上一轮子会话上下文。", ())
            return
        report = tool_results.get("delegate_tasks", {})
        assert report.get("ok") is True
        if task == "运行 `echo team-control`" and "bash" not in tool_results:
            yield AgentModelChunk(
                "",
                (
                    ToolCallChunk(
                        0,
                        "team-verified",
                        "bash",
                        json.dumps({"command": "echo team-control"}),
                    ),
                ),
            )
            return
        yield AgentModelChunk("团队任务已返回。", ())

    async def stream_chat(self, **kwargs: Any) -> AsyncIterator[str]:
        source = json.loads(kwargs["messages"][-1].content)["messages"]
        yield json.dumps(
            {
                "userGoal": [
                    {
                        "text": "隔离验证",
                        "sourceMessageIds": [source[0]["id"]],
                        "confidence": "high",
                    }
                ],
                **{
                    field: []
                    for field in (
                        "executionProcess",
                        "majorOutputs",
                        "unresolvedIssues",
                        "userPreferences",
                        "keyDecisions",
                        "failureReasons",
                        "keyEntities",
                    )
                },
            }
        )

    async def stream_agent(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls += 1
        messages = kwargs["messages"]
        tool_names = {tool["function"]["name"] for tool in kwargs.get("tools", ())}
        humans = [
            str(message.content) for message in messages if message.type == "human"
        ]
        if humans and (
            humans[-1]
            in {
                "验收三层隔离编辑",
                "团队第一层编辑",
                "团队第二层编辑",
                "团队最深层编辑",
                "运行 `echo team-control`",
                "团队控制中间层",
                "验收跨项目委派",
                "跨项目编辑子任务",
                "继续团队控制叶子",
            }
            or humans[0] == "团队控制叶子"
        ):
            async for chunk in self.team_turn(messages, tool_names):
                yield chunk
            return
        task = next(
            (str(message.content) for message in messages if message.type == "human"),
            "",
        )
        if any(
            message.type == "human" and message.content == "什么是 RAG？"
            for message in messages
        ) and any("范围前原文" in str(message.content) for message in messages):
            wire = "\n".join(str(message.content) for message in messages)
            assert "范围前原文" in wire and "范围后原文" in wire
            assert "被摘要原文" not in wire
            yield AgentModelChunk("已带入区间摘要", ())
            return
        if task in {
            "为临时工作区生成验收计划",
            "为临时工作区规划产物",
            "最后一步交付产物",
        } and any(
            message.type == "system" and "逐项审核的执行计划" in message.content
            for message in messages
        ):
            assert {"bash", "write_file", "delegate_tasks"}.isdisjoint(tool_names)
            assert not any("旧会话内容" in str(message.content) for message in messages)
            lines = [f"运行 `echo stage-{index}`" for index in range(1, 6)]
            if task.endswith("规划产物"):
                lines[0] = "写入 `goal-result.txt` 保存验收结果"
            if task.startswith("最后一步"):
                lines[-1] = "写入 `goal-result.txt` 保存验收结果"
            yield AgentModelChunk("\n".join(lines), ())
            return
        if any(
            message.type == "system"
            and "只允许写入 goal-result.txt。" in message.content
            for message in messages
        ):
            if any(
                message.type == "tool" and message.name == "write_file"
                for message in messages
            ):
                yield AgentModelChunk("目标产物候选", ())
            else:
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "write-goal-artifact",
                            "write_file",
                            json.dumps(
                                {"path": "goal-result.txt", "content": "验收产物"}
                            ),
                        ),
                    ),
                )
            return
        if task in {"并行编辑夹具", "并行检查夹具"}:
            writing = task == "并行编辑夹具"
            assert tool_names - {"delegate_tasks"} == (
                {"read_file", "write_file"} if writing else {"read_file"}
            )
            if writing:
                assert kwargs["model"] == "fixture-writer"
            self.team_entered.add(task)
            if len(self.team_entered) == 2:
                self.team_ready.set()
            await self.team_ready.wait()
            if writing and not any(message.type == "tool" for message in messages):
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "stage-edit",
                            "write_file",
                            json.dumps(
                                {"path": "team-edit.txt", "content": "编辑后的副本"}
                            ),
                        ),
                    ),
                )
            else:
                yield AgentModelChunk("并行子任务报告", ())
            return
        if "delegate_tasks" in tool_names:
            grouped = next(
                (
                    json.loads(message.content)
                    for message in messages
                    if message.type == "tool" and message.name == "delegate_tasks"
                ),
                None,
            )
            if grouped is None:
                request = {
                    "tasks": [
                        {
                            "task": "并行编辑夹具",
                            "profileId": "local-writer",
                            "relativePaths": ["team-edit.txt"],
                            "writePaths": ["team-edit.txt"],
                        },
                        {"task": "并行检查夹具", "relativePaths": ["team-read.txt"]},
                    ]
                }
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0, "team-batch", "delegate_tasks", json.dumps(request)
                        ),
                    ),
                )
                return
            if not any(
                message.type == "tool" and message.name == "write_file"
                for message in messages
            ):
                proposal = grouped["children"][0]["proposals"][0]
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "merge-edit",
                            "write_file",
                            json.dumps({**proposal, "content": ""}),
                        ),
                    ),
                )
                return
        if any(
            message.type == "human" and "只读子任务夹具" in message.content
            for message in messages
        ):
            assert tool_names == {"read_file"}
            if any(
                message.type == "human" and "挂起" in message.content
                for message in messages
            ):
                self.child_waiting = True
                try:
                    await asyncio.Event().wait()
                finally:
                    self.child_waiting = False
            if not any(message.type == "tool" for message in messages):
                read = (
                    "outside.txt"
                    if any(
                        "拒绝" in message.content
                        for message in messages
                        if message.type == "human"
                    )
                    else "fixture.txt"
                )
                yield AgentModelChunk(
                    "",
                    (
                        ToolCallChunk(
                            0,
                            "child-read",
                            "read_file",
                            json.dumps({"path": read}),
                        ),
                    ),
                )
            else:
                assert any(
                    "临时文件内容" in message.content
                    for message in messages
                    if message.type == "tool"
                )
                yield AgentModelChunk("子任务保密结果", ())
            return
        if "readonly_subtask" in tool_names and not any(
            message.type == "tool" for message in messages
        ):
            child_task = (
                "只读子任务夹具拒绝"
                if any(
                    message.type == "system" and "拒绝夹具" in message.content
                    for message in messages
                )
                else "只读子任务夹具"
            )
            if any(
                message.type == "system" and "挂起夹具" in message.content
                for message in messages
            ):
                child_task = "只读子任务夹具挂起"
            yield AgentModelChunk(
                "",
                (
                    ToolCallChunk(
                        0,
                        "child-request",
                        "readonly_subtask",
                        json.dumps(
                            {"task": child_task, "relativePaths": ["fixture.txt"]}
                        ),
                    ),
                ),
            )
            return
        barrier = self.barrier
        if barrier is not None and not barrier.is_set():
            self.entered.set()
            yield AgentModelChunk("", (), "测试模型正在等待补充")
            await barrier.wait()
            yield AgentModelChunk("封口前的旧候选", ())
            return
        if any(
            message.type == "human" and "介绍一下你自己" in message.content
            for message in messages
        ):
            yield AgentModelChunk("收到补充后的答复", ())
            return
        command = next(
            (
                command
                for command in (
                    "echo second",
                    "echo fixture",
                    "false",
                    *(f"echo stage-{index}" for index in range(1, 6)),
                )
                if any(
                    message.type == "system"
                    and f"当前命令为 {command}。" in message.content
                    for message in messages
                )
            ),
            None,
        ) or next(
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
        if command and not any(
            message.type == "tool" and message.name == "bash" for message in messages
        ):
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
    app.dependency_overrides[dependencies.get_context_compression_engine] = lambda: (
        ContextCompressionEngine(gateway=cast(OpenAICompatibleGateway, gateway))
    )
    if len(sys.argv) > 3 and sys.argv[2] == "--http-fd":
        import socket

        import uvicorn

        gateway.barrier = asyncio.Event()

        @app.get("/fixture/control")
        async def control() -> dict[str, Any]:
            return {
                "entered": gateway.entered.is_set(),
                "calls": gateway.calls,
                "childWaiting": gateway.child_waiting,
                "teamParallel": gateway.team_ready.is_set(),
                "teamLeafEntered": gateway.team_leaf_entered.is_set(),
                "teamLeafModelCalls": gateway.team_leaf_model_calls,
            }

        @app.post("/fixture/release")
        async def release() -> dict[str, bool]:
            assert gateway.barrier is not None
            gateway.barrier.set()
            return {"ok": True}

        @app.post("/fixture/release-team-leaf")
        async def release_team_leaf() -> dict[str, bool]:
            gateway.team_leaf_release.set()
            return {"ok": True}

        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        try:
            await server.serve(sockets=[socket.socket(fileno=int(sys.argv[3]))])
        finally:
            await runtime.close()
        return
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
                    headers={
                        "content-type": "application/json",
                        **request.get("headers", {}),
                    },
                )
                print(
                    json.dumps(
                        {
                            "status": response.status_code,
                            "harness": response.headers.get("Uikana-Harness"),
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
