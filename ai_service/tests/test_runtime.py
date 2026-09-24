import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from langchain_core.messages import BaseMessage, SystemMessage, ToolMessage

import runtime as runtime_module
from commands import CommandManager, CommandUpdate
from file_tools import WorkspaceFileError
from llm.openai_compatible import (
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from runtime import AgentRuntime, AgentSession, RuntimeStateError
from schemas import (
    ApprovalDecisionInternalIn,
    ChatStreamInternalIn,
    HostOperationResolutionInternalIn,
)
from snapshot_spool import SnapshotSpool, SnapshotSpoolError


class ScriptedGateway:
    def __init__(self, rounds: list[list[AgentModelChunk]]) -> None:
        self.rounds = rounds
        self.messages: list[list[BaseMessage]] = []
        self.tools: list[Sequence[dict[str, Any]]] = []

    async def stream_agent(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float,
        messages: Sequence[BaseMessage],
        tools: Sequence[dict[str, Any]],
    ) -> AsyncIterator[AgentModelChunk]:
        assert api_key == "secret-test-key"
        assert base_url == "https://provider.test/v1"
        assert model == "test-model"
        assert temperature == 0
        self.messages.append(list(messages))
        self.tools.append(tools)
        if not self.rounds:
            raise AssertionError("缺少模型脚本轮次")
        for chunk in self.rounds.pop(0):
            yield chunk


class FakeCommandManager:
    def __init__(self) -> None:
        self.active_job_ids: list[str] = []
        self.bash_calls: list[dict[str, Any]] = []
        self.wait_calls: list[tuple[str, float]] = []
        self.killed: list[str] = []

    async def run_bash(self, **parameters: Any) -> AsyncIterator[CommandUpdate]:
        self.bash_calls.append(parameters)
        yield CommandUpdate(
            event={
                "kind": "command_job_started",
                "runId": parameters["run_id"],
                "conversationId": parameters["conversation_id"],
                "jobId": "job-1",
                "command": parameters["command"],
                "cwd": parameters["workspace_path"],
                "pid": 123,
                "processGroupId": 123,
                "status": "running",
                "exitCode": None,
                "runInBackground": parameters["run_in_background"],
                "runtimeInstanceId": "runtime-test",
                "runtimeEpoch": 1,
                "eventCursor": 1,
            }
        )
        yield CommandUpdate(
            event={
                "kind": "command_job_output",
                "runId": parameters["run_id"],
                "conversationId": parameters["conversation_id"],
                "jobId": "job-1",
                "output": "ok\n",
                "outputStartOffset": 0,
                "outputEndOffset": 3,
                "cursor": 3,
                "outputCursor": 3,
                "eventCursor": 2,
            }
        )
        if parameters["run_in_background"]:
            self.active_job_ids = ["job-1"]
            yield CommandUpdate(
                result={
                    "jobId": "job-1",
                    "status": "running",
                    "background": True,
                }
            )
            return
        yield CommandUpdate(
            result={
                "ok": True,
                "jobId": "job-1",
                "status": "succeeded",
                "exitCode": 0,
                "output": "ok\n",
            }
        )

    def bash_output(self, job_id: str, cursor: int = 0) -> dict[str, Any]:
        return {"jobId": job_id, "cursor": cursor, "output": ""}

    async def wait(self, job_id: str, timeout_seconds: float) -> dict[str, Any]:
        self.wait_calls.append((job_id, timeout_seconds))
        self.active_job_ids = [item for item in self.active_job_ids if item != job_id]
        return {
            "jobId": job_id,
            "status": "succeeded",
            "exitCode": 0,
            "timedOut": False,
        }

    async def kill(self, job_id: str) -> dict[str, Any]:
        self.killed.append(job_id)
        return {"jobId": job_id, "status": "killed"}

    async def close(self) -> None:
        return None


class BlockingCommandManager(FakeCommandManager):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def run_bash(self, **parameters: Any) -> AsyncIterator[CommandUpdate]:
        self.bash_calls.append(parameters)
        yield CommandUpdate(
            event={
                "kind": "command_job_started",
                "runId": parameters["run_id"],
                "conversationId": parameters["conversation_id"],
                "jobId": "job-blocking",
                "eventCursor": 1,
            }
        )
        self.started.set()
        await self.release.wait()
        yield CommandUpdate(
            result={"ok": True, "jobId": "job-blocking", "status": "succeeded"}
        )


def agent_request(**overrides: Any) -> ChatStreamInternalIn:
    payload: dict[str, Any] = {
        "apiKey": "secret-test-key",
        "baseUrl": "https://provider.test/v1",
        "model": "test-model",
        "temperature": 0,
        "messages": [{"role": "user", "content": "执行命令"}],
        "conversationId": "conversation-1",
        "runId": "run-1",
        "workspacePath": "/tmp/workspace",
        "workspacePlatform": "macos",
        "toolApprovalMode": "yolo",
        "permissionRules": [],
    }
    payload.update(overrides)
    return ChatStreamInternalIn.model_validate(payload)


def tool_round(command: str) -> list[AgentModelChunk]:
    arguments = json.dumps({"command": command})
    argument_split = max(1, len(arguments) // 2)
    return [
        AgentModelChunk(
            "",
            (
                ToolCallChunk(
                    index=0,
                    id="tool-call-1",
                    name="bash",
                    arguments=arguments[:argument_split],
                ),
            ),
        ),
        AgentModelChunk(
            "",
            (
                ToolCallChunk(
                    index=0,
                    id=None,
                    name=None,
                    arguments=arguments[argument_split:],
                ),
            ),
        ),
    ]


def file_tool_round(
    name: str,
    arguments: dict[str, Any],
    *,
    call_id: str,
) -> list[AgentModelChunk]:
    return [
        AgentModelChunk(
            "",
            (
                ToolCallChunk(
                    index=0,
                    id=call_id,
                    name=name,
                    arguments=json.dumps(arguments, ensure_ascii=False),
                ),
            ),
        )
    ]


def runtime_with(
    rounds: list[list[AgentModelChunk]],
    *,
    approval_ttl_seconds: float = 1800,
    tombstone_ttl_seconds: float = 300,
) -> tuple[AgentRuntime, ScriptedGateway, FakeCommandManager]:
    gateway = ScriptedGateway(rounds)
    commands = FakeCommandManager()
    spool = SnapshotSpool()

    async def acknowledge_private_event(event: dict[str, Any]) -> None:
        snapshot = event.get("before") or event.get("after")
        if not isinstance(snapshot, dict):
            return
        handle = snapshot["snapshotHandle"]
        await spool.get(handle)
        await spool.acknowledge(
            handle,
            run_id=event["runId"],
            change_id=event["changeId"],
            phase="before" if event["kind"] == "_file_change_prepare" else "after",
            persisted_sha256=snapshot["sha256"],
        )

    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        approval_ttl_seconds=approval_ttl_seconds,
        tombstone_ttl_seconds=tombstone_ttl_seconds,
        command_manager=cast(CommandManager, commands),
        snapshot_spool=spool,
        private_event_hook=acknowledge_private_event,
        snapshot_ack_timeout_seconds=1,
    )
    return runtime, gateway, commands


async def collect_events(
    stream: AsyncIterator[tuple[str, dict[str, Any]]],
) -> list[tuple[str, dict[str, Any]]]:
    return [event async for event in stream]


def test_failed_foreground_command_is_a_failed_tool_step() -> None:
    part = AgentRuntime._command_update_part(
        CommandUpdate(
            result={
                "jobId": "job-failed",
                "status": "failed",
                "exitCode": 1,
                "output": "502 Bad Gateway",
            }
        )
    )

    assert part.result == {
        "jobId": "job-failed",
        "status": "failed",
        "exitCode": 1,
        "output": "502 Bad Gateway",
        "ok": False,
        "code": "tool_execution_failed",
        "message": "命令执行失败。",
    }


def test_command_artifact_outside_workspace_is_not_accepted(tmp_path: Path) -> None:
    workspace = tmp_path / "当前工作区"
    workspace.mkdir()
    outside = tmp_path / "临时产物.pptx"

    part = AgentRuntime._command_update_part(
        CommandUpdate(
            result={
                "jobId": "job-outside-artifact",
                "status": "succeeded",
                "exitCode": 0,
                "output": f"OK {outside}",
            }
        ),
        workspace_path=str(workspace),
    )

    assert part.result is not None
    assert part.result["ok"] is False
    assert part.result["code"] == "artifact_outside_workspace"
    assert "当前工作区" in part.result["message"]


def test_command_artifact_inside_workspace_is_accepted(tmp_path: Path) -> None:
    workspace = tmp_path / "当前工作区"
    workspace.mkdir()
    artifact = workspace / "聊天 Agent 架构设计.pptx"
    artifact.write_bytes(b"pptx-placeholder")

    part = AgentRuntime._command_update_part(
        CommandUpdate(
            result={
                "jobId": "job-inside-artifact",
                "status": "succeeded",
                "exitCode": 0,
                "output": f"OK {artifact}",
            }
        ),
        workspace_path=str(workspace),
    )

    assert part.result is not None
    assert part.result.get("ok", True) is True
    assert "code" not in part.result
    assert part.result["taskComplete"] is True
    assert part.result["artifactRelativePaths"] == ["聊天 Agent 架构设计.pptx"]


def test_fallback_prefers_verified_artifact_over_later_check_step() -> None:
    session = AgentSession(
        request=agent_request(),
        messages=[
            ToolMessage(
                content=json.dumps(
                    {
                        "ok": True,
                        "status": "succeeded",
                        "taskComplete": True,
                        "artifactRelativePaths": ["聊天 Agent 架构设计.pptx"],
                    },
                    ensure_ascii=False,
                ),
                tool_call_id="generate-ppt",
            ),
            ToolMessage(
                content=json.dumps(
                    {"ok": True, "status": "succeeded", "output": "幻灯片数量: 1"},
                    ensure_ascii=False,
                ),
                tool_call_id="verify-ppt",
            ),
        ],
    )

    text = AgentRuntime._fallback_completion_text(session)

    assert "任务已完成" in text
    assert "文件：`聊天 Agent 架构设计.pptx`" in text
    assert "未完成：无" in text
    assert "工具状态" not in text
    assert "退出码" not in text


@pytest.mark.anyio
async def test_plan_mode_exposes_only_read_only_tools() -> None:
    runtime, gateway, _ = runtime_with([[AgentModelChunk("计划如下", ())]])

    events = await collect_events(
        runtime.stream(agent_request(collaborationMode="plan"))
    )

    assert events[-1] == ("done", {"status": "plan_ready", "runId": "run-1"})
    exposed = {
        tool["function"]["name"]
        for tool in gateway.tools[0]
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict)
    }
    assert "read_file" in exposed
    assert "skill_install_local" not in exposed
    assert "skill_install_url" not in exposed
    assert "mcp_register" not in exposed
    assert "write_file" not in exposed
    assert "edit_file" not in exposed
    assert "bash" not in exposed


@pytest.mark.anyio
async def test_plan_mode_blocks_fabricated_write_tool_call(tmp_path: Path) -> None:
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "write_file",
                {"path": "blocked.txt", "content": "nope"},
                call_id="write-call",
            ),
            [AgentModelChunk("计划已更新", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(
                collaborationMode="plan",
                workspacePath=str(tmp_path),
            )
        )
    )

    assert not (tmp_path / "blocked.txt").exists()
    blocked = [
        payload
        for event, payload in events
        if event == "message"
        and payload.get("kind") == "tool_call_done"
        and payload.get("toolName") == "write_file"
    ]
    assert blocked
    assert blocked[0]["result"]["code"] == "plan_mode_side_effect_blocked"


@pytest.mark.anyio
async def test_goal_mode_intercepts_completion_without_evidence() -> None:
    runtime, _, _ = runtime_with([[AgentModelChunk("目标已完成。", ())]])

    events = await collect_events(
        runtime.stream(
            agent_request(
                collaborationMode="goal",
                goalText="实现一个功能并验证。",
                goalStatus="running",
            )
        )
    )

    assert events[-1] == (
        "done",
        {"status": "goal_waiting_confirmation", "runId": "run-1"},
    )
    assert any(
        payload.get("status") == "waiting_confirmation"
        for event, payload in events
        if event == "message" and payload.get("kind") == "run_status"
    )


@pytest.mark.anyio
async def test_goal_mode_todo_write_emits_goal_state_and_gates_completion() -> None:
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "todo_write",
                {
                    "summary": "正在推进目标",
                    "todos": [
                        {"id": "a", "text": "实现功能", "status": "completed"},
                        {"id": "b", "text": "补验证", "status": "pending"},
                    ],
                    "evidence": ["已完成实现"],
                    "verificationStatus": "pending",
                },
                call_id="todo-call",
            ),
            [AgentModelChunk("目标已完成。", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(
                collaborationMode="goal",
                goalText="实现并验证。",
                goalStatus="running",
            )
        )
    )

    exposed = {
        tool["function"]["name"]
        for tool in gateway.tools[0]
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict)
    }
    assert "todo_write" in exposed
    assert "complete_step" in exposed
    goal_state = next(
        payload
        for event, payload in events
        if event == "message" and payload.get("kind") == "goal_state"
    )
    assert goal_state["summary"] == "正在推进目标"
    assert goal_state["todos"][1]["status"] == "pending"
    assert events[-1] == (
        "done",
        {"status": "goal_waiting_confirmation", "runId": "run-1"},
    )


@pytest.mark.anyio
async def test_goal_mode_complete_step_requires_evidence_and_advances_todos() -> None:
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "todo_write",
                {
                    "summary": "目标已拆解",
                    "todos": [
                        {"id": "a", "text": "实现功能", "status": "in_progress"},
                        {"id": "b", "text": "补验证", "status": "pending"},
                    ],
                    "verificationStatus": "pending",
                },
                call_id="todo-call",
            ),
            file_tool_round(
                "complete_step",
                {
                    "step": "实现功能",
                    "result": "功能代码已经写入",
                    "evidence": [
                        {
                            "kind": "files",
                            "summary": "修改了实现文件",
                            "paths": ["src/feature.ts"],
                        }
                    ],
                },
                call_id="complete-call",
            ),
            [AgentModelChunk("继续验证。", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(
                collaborationMode="goal",
                goalText="实现并验证。",
                goalStatus="running",
            )
        )
    )

    goal_states = [
        payload
        for event, payload in events
        if event == "message" and payload.get("kind") == "goal_state"
    ]
    final_goal_state = goal_states[-1]
    assert final_goal_state["todos"][0]["status"] == "completed"
    assert final_goal_state["todos"][1]["status"] == "in_progress"
    assert final_goal_state["evidenceDetails"][0]["kind"] == "files"
    assert final_goal_state["evidenceDetails"][0]["paths"] == ["src/feature.ts"]


async def acknowledge_private_snapshot(
    spool: SnapshotSpool,
    event: dict[str, Any],
) -> None:
    snapshot = event.get("before") or event.get("after")
    if not isinstance(snapshot, dict):
        return
    handle = snapshot["snapshotHandle"]
    fetched = await spool.get(handle)
    assert fetched["content"] is None or isinstance(fetched["content"], str)
    await spool.acknowledge(
        handle,
        run_id=event["runId"],
        change_id=event["changeId"],
        phase="before" if event["kind"] == "_file_change_prepare" else "after",
        persisted_sha256=snapshot["sha256"],
    )


@pytest.mark.anyio
async def test_agent_loop_aggregates_tool_calls_and_continues_model() -> None:
    runtime, gateway, commands = runtime_with(
        [tool_round("echo ok"), [AgentModelChunk("完成", ())]]
    )

    events = await collect_events(runtime.stream(agent_request()))

    assert isinstance(gateway.messages[0][0], SystemMessage)
    assert "必须使用工具完成" in str(gateway.messages[0][0].content)

    kinds = [payload.get("kind") for _, payload in events]
    assert kinds == [
        "assistant_start",
        "run_status",
        "tool_call_started",
        "tool_step_started",
        "command_job_started",
        "command_job_output",
        "tool_step_succeeded",
        "tool_call_done",
        None,
        "run_status",
        None,
    ]
    assert events[-2][1]["status"] == "completed"
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})
    assert commands.bash_calls[0]["command"] == "echo ok"
    assert len(gateway.messages) == 2
    assert any(isinstance(message, ToolMessage) for message in gateway.messages[1])
    assert all(len(tools) == 10 for tools in gateway.tools)
    assert {tool["function"]["name"] for tool in gateway.tools[0]} == {
        "read_file",
        "write_file",
        "edit_file",
        "bash",
        "bash_output",
        "wait",
        "kill_shell",
        "skill_install_local",
        "skill_install_url",
        "mcp_register",
    }


@pytest.mark.anyio
async def test_agent_loop_emits_thinking_delta_without_adding_it_to_model_content() -> (
    None
):
    runtime, gateway, _ = runtime_with(
        [[AgentModelChunk("完成", (), "正在检查工具结果。")]]
    )

    events = await collect_events(runtime.stream(agent_request()))

    thinking = [
        payload
        for event, payload in events
        if event == "message" and payload.get("kind") == "thinking_delta"
    ]
    assert thinking == [
        {
            "kind": "thinking_delta",
            "delta": "正在检查工具结果。",
            "runId": "run-1",
        }
    ]
    assert all(
        "正在检查工具结果" not in str(message.content)
        for messages in gateway.messages
        for message in messages
    )


@pytest.mark.anyio
async def test_agent_loop_does_not_treat_one_successful_tool_as_task_completion() -> (
    None
):
    runtime, _, _ = runtime_with(
        [
            tool_round("echo ok"),
            [AgentModelChunk("", ())],
            [AgentModelChunk("", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    deltas = [payload["delta"] for event, payload in events if event == "delta"]
    final_text = "".join(deltas)
    assert "任务尚未完成" in final_text
    assert "已完成：" in final_text
    assert "未完成：" in final_text
    assert "工具状态" not in final_text
    assert "退出码" not in final_text
    assert "最近工具输出" not in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_empty_terminal_completion_gets_a_dedicated_finalization_round() -> None:
    runtime, gateway, _ = runtime_with(
        [
            tool_round("printf 'OK artifact.pptx'"),
            [AgentModelChunk("", ())],
            [AgentModelChunk("PPT 已生成并验证：artifact.pptx。", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    assert any(
        isinstance(message, SystemMessage)
        and "没有返回任何最终内容" in str(message.content)
        for message in gateway.messages[-1]
    )
    final_text = "".join(
        payload["delta"] for event, payload in events if event == "delta"
    )
    assert "PPT 已生成并验证：artifact.pptx" in final_text
    assert "本轮未形成可确认的最终结果" not in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_agent_loop_automatically_waits_for_running_background_job() -> None:
    runtime, _, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {
                    "command": "node generate_contextweave.cjs",
                    "runInBackground": True,
                },
                call_id="background-diagram",
            ),
            [AgentModelChunk("", ())],
            [AgentModelChunk("聊天 Agent 架构图已生成并完成产物验证。", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    assert commands.wait_calls == [("job-1", 30.0)]
    final_text = "".join(
        payload["delta"] for event, payload in events if event == "delta"
    )
    assert "聊天 Agent 架构图已生成并完成产物验证" in final_text
    assert "本轮未形成可确认的最终结果" not in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_running_job_monitoring_does_not_trigger_forced_summary() -> None:
    rounds = [
        tool_round(f"echo prepare-{index}")
        for index in range(runtime_module.MAX_AGENT_ITERATIONS - 2)
    ]
    rounds.extend(
        [
            file_tool_round(
                "bash",
                {
                    "command": "node generate_contextweave.cjs",
                    "runInBackground": True,
                },
                call_id="background-at-limit",
            ),
            file_tool_round(
                "wait",
                {"jobId": "job-1", "timeoutSeconds": 30},
                call_id="wait-at-limit",
            ),
            [AgentModelChunk("架构图任务已完成并确认最终文件。", ())],
        ]
    )
    runtime, gateway, commands = runtime_with(rounds)

    events = await collect_events(runtime.stream(agent_request()))

    assert commands.wait_calls == [("job-1", 30.0)]
    assert gateway.tools[7]
    assert gateway.tools[-1] == ()
    final_text = "".join(
        payload["delta"] for event, payload in events if event == "delta"
    )
    assert "架构图任务已完成并确认最终文件" in final_text
    assert "本轮未形成可确认的最终结果" not in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_skill_workflow_can_exceed_legacy_eight_round_limit() -> None:
    rounds = [tool_round(f"echo build-step-{index}") for index in range(10)]
    rounds.append([AgentModelChunk("PPT 已生成并完成最终文件验证。", ())])
    runtime, gateway, commands = runtime_with(rounds)

    events = await collect_events(runtime.stream(agent_request()))

    assert len(commands.bash_calls) == 10
    assert gateway.tools[8]
    assert gateway.tools[9]
    final_text = "".join(
        payload["delta"] for event, payload in events if event == "delta"
    )
    assert "PPT 已生成并完成最终文件验证" in final_text
    assert "本轮未形成可确认的最终结果" not in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_agent_loop_passes_controlled_bash_timeout() -> None:
    runtime, _, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {"command": "python3 -m venv venv", "timeoutSeconds": 120},
                call_id="bash-timeout-1",
            ),
            [AgentModelChunk("虚拟环境已创建。", ())],
        ]
    )

    await collect_events(runtime.stream(agent_request()))

    assert commands.bash_calls[0]["timeout_seconds"] == 120.0


@pytest.mark.anyio
async def test_agent_loop_continues_after_incomplete_transition_sentences() -> None:
    runtime, gateway, commands = runtime_with(
        [
            tool_round("python -m pip install plotly pandas"),
            [AgentModelChunk("依赖安装成功。现在测试脚本：", ())],
            tool_round("python test_skill.py"),
            [
                AgentModelChunk(
                    "脚本运行成功！现在用真实测试数据生成图表，证明 Skill 可用：",
                    (),
                )
            ],
            tool_round("python generate_chart.py"),
            [AgentModelChunk("图表生成成功，已完成真实数据验证。", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    assert [call["command"] for call in commands.bash_calls] == [
        "python -m pip install plotly pandas",
        "python test_skill.py",
        "python generate_chart.py",
    ]
    assert len(gateway.messages) == 6
    assert (
        sum(
            isinstance(message, SystemMessage)
            and "上一条回复以未完成的过渡语结束" in str(message.content)
            for messages in gateway.messages
            for message in messages
        )
        >= 2
    )
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_agent_loop_closes_incomplete_response_after_retry_limit() -> None:
    runtime, _, _ = runtime_with(
        [
            tool_round("echo dependency-ready"),
            [AgentModelChunk("依赖安装成功。现在测试脚本：", ())],
            [AgentModelChunk("继续测试：", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    final_text = "".join(
        payload["delta"] for event, payload in events if event == "delta"
    )
    assert "本轮未能完成刚才承诺的后续操作" in final_text
    assert "尚未确认" in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


def test_agent_loop_fallback_explains_failed_tool_and_next_step() -> None:
    session = AgentSession(
        request=agent_request(),
        messages=[
            ToolMessage(
                content=json.dumps(
                    {
                        "ok": False,
                        "code": "command_failed",
                        "message": "pip 安装被系统限制。",
                        "status": "failed",
                        "exitCode": 1,
                        "output": "externally-managed-environment\n",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id="bash-1",
            )
        ],
    )

    text = AgentRuntime._fallback_completion_text(session)

    assert "任务尚未完成" in text
    assert "已完成：" in text
    assert "未完成：" in text
    assert "pip 安装被系统限制" in text
    assert "externally-managed-environment" not in text
    assert "工具状态" not in text
    assert "退出码" not in text
    assert "下一步" in text


def test_agent_loop_does_not_treat_downloaded_html_as_skill_install_success() -> None:
    session = AgentSession(
        request=agent_request(
            messages=[
                {
                    "role": "user",
                    "content": (
                        "请根据 https://skillhub.cn/install/skillhub.md，"
                        "安装 tax-policy-knowledge Skill。"
                    ),
                }
            ]
        ),
        messages=[
            ToolMessage(
                content=json.dumps(
                    {
                        "ok": True,
                        "status": "succeeded",
                        "exitCode": 0,
                        "output": "<!DOCTYPE html><html><title>SkillHub</title></html>",
                    },
                    ensure_ascii=False,
                ),
                tool_call_id="download-doc",
            )
        ],
    )

    text = AgentRuntime._fallback_completion_text(session)

    assert "Skill 尚未安装" in text
    assert "HTML 网页" in text
    assert "安装成功" not in text


@pytest.mark.anyio
async def test_skill_install_local_emits_host_registration_request() -> None:
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "skill_install_local",
                {"path": "/Users/alice/Skills/demo/SKILL.md", "enabled": True},
                call_id="install-skill-1",
            ),
            [AgentModelChunk("已提交", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    tool_names = {tool["function"]["name"] for tool in gateway.tools[0]}
    assert {"skill_install_local", "skill_install_url", "mcp_register"} <= tool_names
    request_event = next(
        payload
        for _, payload in events
        if payload.get("kind") == "host_operation_requested"
    )
    assert request_event["operationType"] == "skill_install_local"
    assert request_event["payload"]["path"] == "/Users/alice/Skills/demo/SKILL.md"
    assert events[-1] == (
        "done",
        {"status": "waiting_host", "runId": "run-1"},
    )
    assert not any(payload.get("kind") == "tool_call_done" for _, payload in events)


@pytest.mark.anyio
async def test_skill_install_url_emits_host_registration_request_without_raw_url() -> (
    None
):
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "skill_install_url",
                {
                    "url": "https://example.test/private/SKILL.md?token=raw-secret",
                    "enabled": True,
                },
                call_id="install-url-1",
            ),
            [AgentModelChunk("已提交", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    request_event = next(
        payload
        for _, payload in events
        if payload.get("kind") == "host_operation_requested"
    )
    assert request_event["operationType"] == "skill_install_url"
    assert (
        request_event["payload"]["url"]
        == "https://example.test/private/SKILL.md?token=raw-secret"
    )
    public_frames = [
        payload
        for _, payload in events
        if payload.get("kind") in {"tool_call_started", "tool_call_done"}
    ]
    encoded = json.dumps(public_frames, ensure_ascii=False)
    assert "example.test" in encoded
    assert "raw-secret" not in encoded
    assert "/private/SKILL.md" not in encoded


@pytest.mark.anyio
async def test_mcp_register_emits_disabled_host_registration_request() -> None:
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "mcp_register",
                {
                    "name": "Local Tools",
                    "slug": "local-tools",
                    "transport": "stdio",
                    "stdio": {
                        "command": "/Users/alice/private/bin/mcp-server",
                        "args": ["--safe"],
                        "env": {"PUBLIC_MODE": "safe"},
                        "secretEnvNames": ["ACCESS_TOKEN"],
                        "networkAccess": False,
                    },
                },
                call_id="register-mcp-1",
            ),
            [AgentModelChunk("已提交", ())],
        ]
    )

    events = await collect_events(runtime.stream(agent_request()))

    request_event = next(
        payload
        for _, payload in events
        if payload.get("kind") == "host_operation_requested"
    )
    assert request_event["operationType"] == "mcp_register"
    assert request_event["payload"]["stdio"]["secretEnvNames"] == ["ACCESS_TOKEN"]
    public_frames = [
        payload
        for _, payload in events
        if payload.get("kind") in {"tool_call_started", "tool_call_done"}
    ]
    public_encoded = json.dumps(public_frames, ensure_ascii=False)
    assert "/Users/alice" not in public_encoded
    assert "private/bin" not in public_encoded
    assert "ACCESS_TOKEN" not in public_encoded
    assert "PUBLIC_MODE" not in public_encoded
    serialized = json.dumps(events, ensure_ascii=False)
    assert "secret-test-key" not in serialized


@pytest.mark.anyio
async def test_host_operation_resolution_resumes_same_run() -> None:
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "skill_install_local",
                {"path": "/tmp/demo/SKILL.md", "enabled": True},
                call_id="install-skill-1",
            ),
            [AgentModelChunk("Skill 已安装并完成后续任务。", ())],
        ]
    )

    initial = await collect_events(runtime.stream(agent_request()))
    request_event = next(
        payload
        for _, payload in initial
        if payload.get("kind") == "host_operation_requested"
    )
    result = {
        "ok": True,
        "status": "succeeded",
        "message": "Skill 已安装到全局扩展库。",
    }
    encoded = json.dumps(
        {
            "status": "succeeded",
            "result": result,
            "errorCode": None,
            "extensions": None,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    runtime.resolve_host_operation(
        "run-1",
        request_event["operationId"],
        HostOperationResolutionInternalIn(
            toolCallId="install-skill-1",
            status="succeeded",
            result=result,
            resultSha256=hashlib.sha256(encoded).hexdigest(),
        ),
    )

    resumed = await collect_events(runtime.resume("run-1"))

    final_text = "".join(
        payload["delta"] for event, payload in resumed if event == "delta"
    )
    assert final_text == "Skill 已安装并完成后续任务。"
    assert resumed[-1] == ("done", {"status": "completed", "runId": "run-1"})
    tool_result = next(
        message
        for messages in gateway.messages
        for message in messages
        if isinstance(message, ToolMessage)
    )
    assert json.loads(str(tool_result.content))["status"] == "succeeded"


@pytest.mark.anyio
async def test_host_operation_refreshes_catalog_after_tool_message() -> None:
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "skill_install_local",
                {"path": "/tmp/demo/SKILL.md", "enabled": True},
                call_id="install-skill-order",
            ),
            [AgentModelChunk("安装失败，Skill YAML 字段无效。", ())],
        ]
    )

    initial = await collect_events(runtime.stream(agent_request()))
    request_event = next(
        payload
        for _, payload in initial
        if payload.get("kind") == "host_operation_requested"
    )
    extensions = {
        "schemaVersion": 2,
        "registryRevision": 2,
        "snapshotSha256": "b" * 64,
        "skills": [
            {
                "id": "skill-existing",
                "revision": 1,
                "name": "existing-skill",
                "description": "已有 Skill",
                "version": None,
                "contentSha256": "c" * 64,
                "basePath": "/tmp/uikana/extensions/skills/skill-existing",
                "instructions": "保持安全。",
                "allowedTools": [],
                "resources": [],
                "explicitlySelected": False,
            }
        ],
        "mcpServers": [],
        "degradedReasons": [],
    }
    result = {
        "ok": False,
        "status": "failed",
        "message": "Skill YAML 字段无效。",
        "code": "skill_invalid",
        "retryable": False,
    }
    encoded = json.dumps(
        {
            "status": "failed",
            "result": result,
            "errorCode": "skill_invalid",
            "extensions": extensions,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    runtime.resolve_host_operation(
        "run-1",
        request_event["operationId"],
        HostOperationResolutionInternalIn(
            toolCallId="install-skill-order",
            status="failed",
            result=result,
            errorCode="skill_invalid",
            resultSha256=hashlib.sha256(encoded).hexdigest(),
            extensions=extensions,
        ),
    )

    resumed = await collect_events(runtime.resume("run-1"))

    assert resumed[-1] == ("done", {"status": "completed", "runId": "run-1"})
    resumed_messages = gateway.messages[1]
    tool_index = next(
        index
        for index, message in enumerate(resumed_messages)
        if isinstance(message, ToolMessage)
        and message.tool_call_id == "install-skill-order"
    )
    catalog_index = next(
        index
        for index, message in enumerate(resumed_messages)
        if isinstance(message, SystemMessage)
        and "当前 run 可发现的 Skill 安全目录" in str(message.content)
    )
    assert tool_index < catalog_index
    assert gateway.tools[1] == ()


@pytest.mark.anyio
async def test_non_retryable_host_failure_forces_truthful_completion() -> None:
    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "skill_install_local",
                {"path": "/tmp/invalid/SKILL.md", "enabled": True},
                call_id="install-invalid",
            ),
            file_tool_round(
                "bash",
                {"command": "cat /tmp/invalid/SKILL.md"},
                call_id="should-not-run",
            ),
            [AgentModelChunk("Skill 安装失败：Skill YAML 字段无效。", ())],
        ]
    )

    initial = await collect_events(runtime.stream(agent_request()))
    request_event = next(
        payload
        for _, payload in initial
        if payload.get("kind") == "host_operation_requested"
    )
    result = {
        "ok": False,
        "status": "failed",
        "message": "Skill YAML 字段无效。",
        "code": "skill_invalid",
        "retryable": False,
    }
    encoded = json.dumps(
        {
            "status": "failed",
            "result": result,
            "errorCode": "skill_invalid",
            "extensions": None,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    runtime.resolve_host_operation(
        "run-1",
        request_event["operationId"],
        HostOperationResolutionInternalIn(
            toolCallId="install-invalid",
            status="failed",
            result=result,
            errorCode="skill_invalid",
            resultSha256=hashlib.sha256(encoded).hexdigest(),
        ),
    )

    resumed = await collect_events(runtime.resume("run-1"))

    assert commands.bash_calls == []
    assert gateway.tools[1] == ()
    final_text = "".join(
        payload["delta"] for event, payload in resumed if event == "delta"
    )
    assert "Skill YAML 字段无效" in final_text
    assert resumed[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_host_operation_resolution_rejects_caller_supplied_partial_hash() -> None:
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "skill_install_local",
                {"path": "/tmp/demo/SKILL.md", "enabled": True},
                call_id="install-hash",
            )
        ]
    )
    initial = await collect_events(runtime.stream(agent_request()))
    request_event = next(
        payload
        for _, payload in initial
        if payload.get("kind") == "host_operation_requested"
    )
    result = {"ok": True, "status": "succeeded"}
    partial_hash = hashlib.sha256(
        json.dumps(
            result,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    with pytest.raises(RuntimeStateError) as captured:
        runtime.resolve_host_operation(
            "run-1",
            request_event["operationId"],
            HostOperationResolutionInternalIn(
                toolCallId="install-hash",
                status="succeeded",
                result=result,
                resultSha256=partial_hash,
            ),
        )

    assert captured.value.code == "host_operation_resolution_invalid"


@pytest.mark.anyio
async def test_agent_loop_forces_summary_before_iteration_limit() -> None:
    rounds = [
        file_tool_round(
            "bash",
            {"command": f"echo {index}"},
            call_id=f"tool-call-{index}",
        )
        for index in range(runtime_module.MAX_AGENT_ITERATIONS - 1)
    ]
    rounds.append([AgentModelChunk("我已经停止继续调用工具，并总结当前进展。", ())])
    runtime, gateway, commands = runtime_with(rounds)

    events = await collect_events(runtime.stream(agent_request()))

    assert events[-2][1]["status"] == "completed"
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})
    assert len(commands.bash_calls) == runtime_module.MAX_AGENT_ITERATIONS - 1
    assert gateway.tools[-1] == ()
    assert any(
        isinstance(message, SystemMessage)
        and "接近本轮 Agent 的工具调用上限" in str(message.content)
        for message in gateway.messages[-1]
    )


@pytest.mark.anyio
async def test_agent_loop_ignores_tool_call_during_forced_summary() -> None:
    rounds = [
        file_tool_round(
            "bash",
            {"command": f"echo {index}"},
            call_id=f"tool-call-{index}",
        )
        for index in range(runtime_module.MAX_AGENT_ITERATIONS)
    ]
    rounds.append([AgentModelChunk("已停止继续调用工具，并基于现有结果完整收尾。", ())])
    runtime, gateway, commands = runtime_with(rounds)

    events = await collect_events(runtime.stream(agent_request()))

    assert len(commands.bash_calls) == runtime_module.MAX_AGENT_ITERATIONS - 1
    assert gateway.tools[-1] == ()
    final_text = "".join(
        payload["delta"] for event, payload in events if event == "delta"
    )
    assert "已停止继续调用工具，并基于现有结果完整收尾" in final_text
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_agent_loop_executes_file_tools_and_keeps_sse_shape(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "write_file",
                {"path": "notes.txt", "content": "第一版"},
                call_id="write-1",
            ),
            file_tool_round(
                "edit_file",
                {"path": "notes.txt", "oldText": "第一版", "newText": "第二版"},
                call_id="edit-1",
            ),
            file_tool_round(
                "read_file",
                {"path": "notes.txt"},
                call_id="read-1",
            ),
            [AgentModelChunk("完成", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(
                workspacePath=str(workspace),
                toolApprovalMode="yolo",
            )
        )
    )

    done_events = [
        payload
        for event, payload in events
        if event == "message" and payload.get("kind") == "tool_call_done"
    ]
    assert [payload["toolName"] for payload in done_events] == [
        "write_file",
        "edit_file",
        "read_file",
    ]
    assert all(payload["result"]["ok"] is True for payload in done_events)
    assert all(
        set(payload["result"]) <= {"ok", "code", "size", "sha256", "replacements"}
        for payload in done_events
    )
    assert "content" not in done_events[-1]["result"]
    assert all("content" not in payload["args"] for payload in done_events)
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "第二版"
    prepare_events = [
        payload
        for _, payload in events
        if payload.get("kind") == "_file_change_prepare"
    ]
    assert [payload["sequence"] for payload in prepare_events] == [1, 2]
    assert all("content" not in json.dumps(payload) for payload in prepare_events)
    assert all(len(tools) == 10 for tools in gateway.tools)
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_file_change_prepare_and_commit_ack_gate_exact_sequence(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-gate"
    workspace.mkdir()
    gateway = ScriptedGateway(
        [
            file_tool_round(
                "write_file",
                {"path": "created.txt", "content": "两阶段正文"},
                call_id="write-gate",
            ),
            [AgentModelChunk("完成", ())],
        ]
    )
    spool = SnapshotSpool(root=tmp_path / "spool-gate")
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, FakeCommandManager()),
        snapshot_spool=spool,
        snapshot_ack_timeout_seconds=1,
    )
    stream = runtime.stream(
        agent_request(
            workspacePath=str(workspace),
            toolApprovalMode="yolo",
        )
    )

    first = [await anext(stream) for _ in range(5)]
    prepare = first[-1][1]

    assert [payload.get("kind") for _, payload in first] == [
        "assistant_start",
        "run_status",
        "tool_call_started",
        "tool_step_started",
        "_file_change_prepare",
    ]
    assert not (workspace / "created.txt").exists()
    assert prepare["before"]["exists"] is False
    assert prepare["before"]["sha256"] is None
    assert (
        prepare["plannedAfterSha256"]
        == hashlib.sha256("两阶段正文".encode()).hexdigest()
    )
    assert len(prepare["before"]["snapshotHandle"]) >= 43

    await acknowledge_private_snapshot(spool, prepare)
    commit_event, commit = await anext(stream)
    assert commit_event == "message"
    assert commit["kind"] == "_file_change_commit"
    assert (workspace / "created.txt").read_text(encoding="utf-8") == "两阶段正文"
    assert commit["changeId"] == prepare["changeId"]
    assert commit["sequence"] == prepare["sequence"] == 1
    assert commit["after"]["sha256"] == prepare["plannedAfterSha256"]
    assert commit["after"]["size"] == prepare["plannedAfterSize"]

    await acknowledge_private_snapshot(spool, commit)
    step_succeeded = await anext(stream)
    tool_done = await anext(stream)
    assert step_succeeded[1]["kind"] == "tool_step_succeeded"
    assert tool_done[1]["kind"] == "tool_call_done"
    assert "content" not in json.dumps(tool_done[1], ensure_ascii=False)
    remaining = [event async for event in stream]
    assert remaining[-1] == ("done", {"status": "completed", "runId": "run-1"})
    await runtime.close()


@pytest.mark.anyio
async def test_edit_file_change_hashes_before_planned_and_after_snapshots(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-edit-snapshots"
    workspace.mkdir()
    target = workspace / "notes.txt"
    before_content = "旧值"
    after_content = "新值"
    target.write_text(before_content, encoding="utf-8")
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "edit_file",
                {
                    "path": "notes.txt",
                    "oldText": before_content,
                    "newText": after_content,
                },
                call_id="edit-snapshots",
            ),
            [AgentModelChunk("完成", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        )
    )
    prepare = next(
        payload
        for _, payload in events
        if payload.get("kind") == "_file_change_prepare"
    )
    commit = next(
        payload for _, payload in events if payload.get("kind") == "_file_change_commit"
    )
    before_bytes = before_content.encode("utf-8")
    after_bytes = after_content.encode("utf-8")

    assert prepare["before"]["exists"] is True
    assert prepare["before"]["sha256"] == hashlib.sha256(before_bytes).hexdigest()
    assert prepare["before"]["size"] == len(before_bytes)
    assert prepare["plannedAfterSha256"] == hashlib.sha256(after_bytes).hexdigest()
    assert prepare["plannedAfterSize"] == len(after_bytes)
    assert commit["after"]["sha256"] == prepare["plannedAfterSha256"]
    assert commit["after"]["size"] == prepare["plannedAfterSize"]
    assert commit["changeId"] == prepare["changeId"]
    assert commit["sequence"] == prepare["sequence"] == 1
    assert target.read_text(encoding="utf-8") == after_content
    await runtime.close()


@pytest.mark.anyio
async def test_prepare_ack_timeout_never_writes_file(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace-timeout"
    workspace.mkdir()
    gateway = ScriptedGateway(
        [
            file_tool_round(
                "write_file",
                {"path": "blocked.txt", "content": "不得写入"},
                call_id="write-timeout",
            )
        ]
    )
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, FakeCommandManager()),
        snapshot_spool=SnapshotSpool(root=tmp_path / "spool-timeout"),
        snapshot_ack_timeout_seconds=0.001,
    )
    events: list[tuple[str, dict[str, Any]]] = []

    with pytest.raises(SnapshotSpoolError) as error:
        async for event in runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        ):
            events.append(event)

    assert error.value.code == "snapshot_ack_timeout"
    assert not (workspace / "blocked.txt").exists()
    kinds = [payload.get("kind") for _, payload in events]
    assert kinds == [
        "assistant_start",
        "run_status",
        "tool_call_started",
        "tool_step_started",
        "_file_change_prepare",
        "_file_change_abort",
        "tool_step_failed",
        "tool_call_done",
    ]
    assert not any(
        payload.get("kind") == "_file_change_commit" for _, payload in events
    )
    abort = next(
        payload for _, payload in events if payload.get("kind") == "_file_change_abort"
    )
    assert abort["errorCode"] == "snapshot_ack_timeout"
    assert "snapshotHandle" not in abort
    public = [
        payload
        for _, payload in events
        if not str(payload.get("kind", "")).startswith("_")
    ]
    serialized = json.dumps(public, ensure_ascii=False)
    assert "snapshotHandle" not in serialized
    assert "不得写入" not in serialized
    assert str(workspace.resolve()) not in serialized
    assert runtime.health()["activeRunIds"] == []
    await runtime.close()


@pytest.mark.anyio
@pytest.mark.parametrize("abort_fails", [False, True])
async def test_prepare_ack_response_loss_emits_best_effort_abort_and_tool_done(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    abort_fails: bool,
) -> None:
    workspace = tmp_path / "workspace-response-loss"
    workspace.mkdir()
    spool = SnapshotSpool(root=tmp_path / "spool-response-loss")
    monkeypatch.setattr(spool, "_new_handle", lambda: "r" * 43)
    persisted_prepare: list[dict[str, Any]] = []
    abort_events: list[dict[str, Any]] = []

    async def persist_then_lose_response(event: dict[str, Any]) -> None:
        if event["kind"] == "_file_change_prepare":
            persisted_prepare.append(dict(event))
            await acknowledge_private_snapshot(spool, event)
            raise SnapshotSpoolError(
                "snapshot_ack_failed",
                "模拟 ACK 响应丢失。",
                502,
            )
        if event["kind"] == "_file_change_abort":
            abort_events.append(dict(event))
            if abort_fails:
                raise RuntimeError("模拟 abort 持久化失败")

    gateway = ScriptedGateway(
        [
            file_tool_round(
                "write_file",
                {"path": "lost.txt", "content": "响应丢失正文"},
                call_id="write-response-loss",
            )
        ]
    )
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, FakeCommandManager()),
        snapshot_spool=spool,
        private_event_hook=persist_then_lose_response,
        snapshot_ack_timeout_seconds=1,
    )
    events: list[tuple[str, dict[str, Any]]] = []

    with pytest.raises(SnapshotSpoolError) as error:
        async for event in runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        ):
            events.append(event)

    assert error.value.code == "snapshot_ack_failed"
    assert len(persisted_prepare) == 1
    assert len(abort_events) == 1
    assert not (workspace / "lost.txt").exists()
    kinds = [payload.get("kind") for _, payload in events]
    assert kinds[-4:] == [
        "_file_change_prepare",
        "_file_change_abort",
        "tool_step_failed",
        "tool_call_done",
    ]
    abort = abort_events[0]
    assert abort["errorCode"] == "snapshot_ack_failed"
    assert "snapshotHandle" not in abort
    assert "content" not in abort
    assert str(workspace.resolve()) not in json.dumps(abort, ensure_ascii=False)
    public = [
        payload
        for _, payload in events
        if not str(payload.get("kind", "")).startswith("_")
    ]
    serialized = json.dumps(public, ensure_ascii=False)
    assert "snapshotHandle" not in serialized
    assert "响应丢失正文" not in serialized
    assert str(workspace.resolve()) not in serialized
    await runtime.close()


@pytest.mark.anyio
async def test_commit_ack_timeout_writes_but_never_reports_success(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-commit-timeout"
    workspace.mkdir()
    spool = SnapshotSpool(root=tmp_path / "spool-commit-timeout")

    async def acknowledge_prepare_only(event: dict[str, Any]) -> None:
        if event["kind"] == "_file_change_prepare":
            await acknowledge_private_snapshot(spool, event)

    gateway = ScriptedGateway(
        [
            file_tool_round(
                "write_file",
                {"path": "recovery.txt", "content": "等待恢复"},
                call_id="write-commit-timeout",
            )
        ]
    )
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, FakeCommandManager()),
        snapshot_spool=spool,
        private_event_hook=acknowledge_prepare_only,
        snapshot_ack_timeout_seconds=0.001,
    )
    events: list[tuple[str, dict[str, Any]]] = []

    with pytest.raises(SnapshotSpoolError) as error:
        async for event in runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        ):
            events.append(event)

    assert error.value.code == "snapshot_ack_timeout"
    assert (workspace / "recovery.txt").read_text(encoding="utf-8") == "等待恢复"
    kinds = [payload.get("kind") for _, payload in events]
    assert "_file_change_commit" in kinds
    assert "_file_change_abort" not in kinds
    assert "tool_step_succeeded" not in kinds
    assert kinds[-2:] == ["tool_step_failed", "tool_call_done"]
    await runtime.close()


@pytest.mark.anyio
async def test_write_conflict_emits_abort_then_public_failure_without_leaks(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-conflict"
    workspace.mkdir()
    target = workspace / "conflict.txt"
    target.write_text("before", encoding="utf-8")
    spool = SnapshotSpool(root=tmp_path / "spool-conflict")

    async def acknowledge_then_modify(event: dict[str, Any]) -> None:
        await acknowledge_private_snapshot(spool, event)
        if event["kind"] == "_file_change_prepare":
            target.write_text("external", encoding="utf-8")

    gateway = ScriptedGateway(
        [
            file_tool_round(
                "write_file",
                {"path": "conflict.txt", "content": "agent"},
                call_id="write-conflict",
            ),
            [AgentModelChunk("已停止", ())],
        ]
    )
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, FakeCommandManager()),
        snapshot_spool=spool,
        private_event_hook=acknowledge_then_modify,
        snapshot_ack_timeout_seconds=1,
    )

    events = await collect_events(
        runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        )
    )
    kinds = [payload.get("kind") for _, payload in events]

    assert "_file_change_abort" in kinds
    assert "_file_change_commit" not in kinds
    assert kinds.index("_file_change_abort") < kinds.index("tool_step_failed")
    assert kinds.index("tool_step_failed") < kinds.index("tool_call_done")
    assert target.read_text(encoding="utf-8") == "external"
    public_events = [
        payload
        for _, payload in events
        if not str(payload.get("kind", "")).startswith("_")
    ]
    serialized = json.dumps(public_events, ensure_ascii=False)
    assert "snapshotHandle" not in serialized
    assert str(workspace.resolve()) not in serialized
    assert "agent" not in serialized
    await runtime.close()


@pytest.mark.anyio
async def test_same_tool_call_retry_reuses_single_change_identity(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-retry"
    workspace.mkdir()
    repeated_round = file_tool_round(
        "write_file",
        {"path": "same.txt", "content": "same"},
        call_id="same-tool-call",
    )
    runtime, _, _ = runtime_with(
        [repeated_round, repeated_round, [AgentModelChunk("完成", ())]]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        )
    )
    prepares = [
        payload
        for _, payload in events
        if payload.get("kind") == "_file_change_prepare"
    ]
    commits = [
        payload for _, payload in events if payload.get("kind") == "_file_change_commit"
    ]

    assert len(prepares) == len(commits) == 1
    assert prepares[0]["changeId"] == commits[0]["changeId"]
    assert prepares[0]["sequence"] == 1
    assert (workspace / "same.txt").read_text(encoding="utf-8") == "same"
    await runtime.close()


@pytest.mark.anyio
async def test_read_file_has_no_change_event_or_public_content(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace-read"
    workspace.mkdir()
    (workspace / "read.txt").write_text("只给模型的正文", encoding="utf-8")
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round("read_file", {"path": "read.txt"}, call_id="read-only"),
            [AgentModelChunk("完成", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        )
    )
    serialized = json.dumps(events, ensure_ascii=False)

    assert "_file_change_" not in serialized
    assert "只给模型的正文" not in serialized
    assert any(
        "只给模型的正文" in str(message.content)
        for message in gateway.messages[1]
        if isinstance(message, ToolMessage)
    )
    await runtime.close()


@pytest.mark.anyio
async def test_oversized_write_fails_before_private_event(tmp_path: Path) -> None:
    from context_compression.budget import ContextBudgetError

    workspace = tmp_path / "workspace-oversized"
    workspace.mkdir()
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "write_file",
                {"path": "large.txt", "content": "x" * (1024 * 1024 + 1)},
                call_id="write-large",
            ),
            [AgentModelChunk("未写入", ())],
        ]
    )

    events = []
    with pytest.raises(ContextBudgetError):
        async for event in runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        ):
            events.append(event)
    serialized = json.dumps(events, ensure_ascii=False)
    done = next(
        payload for _, payload in events if payload.get("kind") == "tool_call_done"
    )

    assert done["result"]["code"] == "file_too_large"
    assert "_file_change_" not in serialized
    assert not (workspace / "large.txt").exists()
    assert len(gateway.messages) == 1
    assert "run-1" not in runtime._sessions
    await runtime.close()


@pytest.mark.anyio
async def test_tcc_tool_error_does_not_expose_workspace_or_runtime_detail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "Documents"
    workspace.mkdir()
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "write_file",
                {"path": "blocked.txt", "content": "blocked"},
                call_id="write-tcc",
            ),
            [AgentModelChunk("未写入", ())],
        ]
    )

    def deny_prepare(*_: Any, **__: Any) -> None:
        raise WorkspaceFileError(
            "workspace_tcc_permission_denied",
            "macOS 拒绝了工作区文件访问。",
            detail={
                "workspacePath": str(workspace.resolve()),
                "runtimeOwner": "python-secret-owner",
                "recoveryHint": "private hint",
            },
        )

    monkeypatch.setattr(runtime.file_tools, "prepare_write", deny_prepare)
    events = await collect_events(
        runtime.stream(
            agent_request(workspacePath=str(workspace), toolApprovalMode="yolo")
        )
    )
    serialized = json.dumps(events, ensure_ascii=False)

    assert "workspacePath" not in serialized
    assert str(workspace.resolve()) not in serialized
    assert "python-secret-owner" not in serialized
    assert "private hint" not in serialized
    assert "snapshotHandle" not in serialized
    await runtime.close()


@pytest.mark.anyio
async def test_file_tool_path_escape_returns_structured_result(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "read_file",
                {"path": "../secret.txt"},
                call_id="read-escape",
            ),
            [AgentModelChunk("已拒绝", ())],
        ]
    )

    events = await collect_events(
        runtime.stream(agent_request(workspacePath=str(workspace)))
    )
    completed = next(
        payload
        for event, payload in events
        if event == "message" and payload.get("kind") == "tool_call_done"
    )

    assert completed["toolName"] == "read_file"
    assert completed["result"]["code"] == "path_escape_denied"
    assert "secret-test-key" not in json.dumps(events, ensure_ascii=False)


@pytest.mark.anyio
async def test_foreground_command_events_reach_chat_stream_before_completion() -> None:
    gateway = ScriptedGateway(
        [tool_round("echo streaming"), [AgentModelChunk("完成", ())]]
    )
    commands = BlockingCommandManager()
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        command_manager=cast(CommandManager, commands),
    )
    observed: list[tuple[str, dict[str, Any]]] = []

    async def consume() -> None:
        async for event in runtime.stream(agent_request()):
            observed.append(event)

    task = asyncio.create_task(consume())
    await asyncio.wait_for(commands.started.wait(), timeout=1)

    assert not task.done()
    assert any(payload.get("kind") == "command_job_started" for _, payload in observed)
    commands.release.set()
    await asyncio.wait_for(task, timeout=1)
    assert observed[-1][0] == "done"


@pytest.mark.anyio
async def test_builtin_ask_pauses_then_approved_resume_continues() -> None:
    runtime, _, commands = runtime_with(
        [tool_round("rm local.txt"), [AgentModelChunk("已处理", ())]]
    )

    paused_events = await collect_events(
        runtime.stream(agent_request(toolApprovalMode="ask"))
    )
    approval = next(
        payload
        for event, payload in paused_events
        if event == "message" and payload.get("kind") == "approval_requested"
    )

    assert paused_events[-1] == (
        "done",
        {"status": "waiting_approval", "runId": "run-1"},
    )
    assert approval["toolName"] == "bash"
    assert approval["subject"] == "rm local.txt"
    assert runtime.health()["activeRunIds"] == ["run-1"]

    resolved = runtime.resolve_approval(
        "run-1",
        approval["approvalId"],
        ApprovalDecisionInternalIn.model_validate(
            {
                "decision": "approved",
                "decisionScope": "conversation",
                "reason": "允许本次执行",
            }
        ),
    )
    resumed_events = await collect_events(runtime.resume("run-1"))

    assert resolved["status"] == "approved"
    resolved_event = next(
        payload
        for event, payload in resumed_events
        if event == "message" and payload.get("kind") == "approval_resolved"
    )
    assert resolved_event["approvalId"] == approval["approvalId"]
    assert resolved_event["decisionScope"] == "conversation"
    assert commands.bash_calls[0]["command"] == "rm local.txt"
    assert resumed_events[-1][0] == "done"
    assert runtime.health()["activeRunIds"] == []


@pytest.mark.anyio
async def test_denied_approval_resumes_with_real_denial_result_and_expired_cannot() -> (
    None
):
    denied_runtime, _, denied_commands = runtime_with(
        [
            tool_round("rm denied.txt"),
            [AgentModelChunk("用户已拒绝删除操作，本轮未修改文件。", ())],
        ]
    )
    denied_events = await collect_events(
        denied_runtime.stream(agent_request(toolApprovalMode="ask"))
    )
    denied_id = denied_events[-2][1]["approvalId"]
    denied_state = denied_runtime.resolve_approval(
        "run-1",
        denied_id,
        ApprovalDecisionInternalIn.model_validate(
            {"decision": "denied", "decisionScope": "once"}
        ),
    )
    repeated_denied_state = denied_runtime.resolve_approval(
        "run-1",
        denied_id,
        ApprovalDecisionInternalIn.model_validate(
            {"decision": "denied", "decisionScope": "once"}
        ),
    )

    resumed = await collect_events(denied_runtime.resume("run-1"))
    assert denied_state == repeated_denied_state
    assert denied_runtime.health()["activeRunIds"] == []
    assert "run-1" not in denied_runtime._sessions
    assert denied_commands.bash_calls == []
    denied_result = next(
        payload["result"]
        for event, payload in resumed
        if event == "message" and payload.get("kind") == "tool_call_done"
    )
    assert denied_result["code"] == "approval_denied"
    assert resumed[-1] == ("done", {"status": "completed", "runId": "run-1"})

    expired_runtime, _, expired_commands = runtime_with(
        [tool_round("rm expired.txt")],
        approval_ttl_seconds=0,
    )
    expired_events = await collect_events(
        expired_runtime.stream(agent_request(toolApprovalMode="ask"))
    )
    expired_id = expired_events[-2][1]["approvalId"]
    assert expired_runtime.health()["activeRunIds"] == []
    assert "run-1" not in expired_runtime._sessions
    expired_tombstone = expired_runtime._approval_tombstones["run-1"]
    assert "secret-test-key" not in repr(expired_tombstone)
    with pytest.raises(RuntimeStateError) as expired:
        expired_runtime.resolve_approval(
            "run-1",
            expired_id,
            ApprovalDecisionInternalIn(decision="approved"),
        )
    assert expired.value.code == "approval_expired"
    assert expired.value.status_code == 410
    with pytest.raises(RuntimeStateError) as expired_resume:
        expired_runtime.validate_resume("run-1")
    assert expired_resume.value.code == "approval_expired"
    assert expired_resume.value.status_code == 410
    assert expired_commands.bash_calls == []


@pytest.mark.anyio
async def test_denied_first_of_multiple_tool_calls_pairs_every_tool_message() -> None:
    runtime, gateway, commands = runtime_with(
        [
            [
                AgentModelChunk(
                    "准备执行两个命令。",
                    (
                        ToolCallChunk(
                            index=0,
                            id="denied-first",
                            name="bash",
                            arguments=json.dumps({"command": "echo first"}),
                        ),
                        ToolCallChunk(
                            index=1,
                            id="cancelled-second",
                            name="bash",
                            arguments=json.dumps({"command": "echo second"}),
                        ),
                    ),
                )
            ],
            [AgentModelChunk("用户拒绝执行，因此两个命令均未运行。", ())],
        ]
    )

    initial = await collect_events(
        runtime.stream(agent_request(toolApprovalMode="ask"))
    )
    approval_id = next(
        payload["approvalId"]
        for event, payload in initial
        if event == "message" and payload.get("kind") == "approval_requested"
    )
    runtime.resolve_approval(
        "run-1",
        approval_id,
        ApprovalDecisionInternalIn(decision="denied"),
    )

    resumed = await collect_events(runtime.resume("run-1"))

    assert commands.bash_calls == []
    results = [
        payload["result"]
        for event, payload in resumed
        if event == "message" and payload.get("kind") == "tool_call_done"
    ]
    assert [result["code"] for result in results] == [
        "approval_denied",
        "approval_cancelled",
    ]
    paired_ids = {
        message.tool_call_id
        for message in gateway.messages[-1]
        if isinstance(message, ToolMessage)
    }
    assert {"denied-first", "cancelled-second"} <= paired_ids
    assert resumed[-1] == ("done", {"status": "completed", "runId": "run-1"})


@pytest.mark.anyio
async def test_expired_tombstones_are_cleaned_after_retention_window() -> None:
    runtime, _, _ = runtime_with(
        [tool_round("rm cleanup.txt")],
        approval_ttl_seconds=0,
        tombstone_ttl_seconds=0,
    )
    await collect_events(runtime.stream(agent_request(toolApprovalMode="ask")))

    runtime.health()
    assert "run-1" in runtime._approval_tombstones
    runtime.health()
    assert runtime._approval_tombstones == {}


@pytest.mark.anyio
async def test_approved_but_not_resumed_session_expires_and_releases_secret() -> None:
    runtime, _, commands = runtime_with(
        [tool_round("rm approved-expiry.txt")],
        approval_ttl_seconds=0.01,
    )
    events = await collect_events(runtime.stream(agent_request(toolApprovalMode="ask")))
    approval_id = events[-2][1]["approvalId"]
    runtime.resolve_approval(
        "run-1",
        approval_id,
        ApprovalDecisionInternalIn.model_validate(
            {"decision": "approved", "decisionScope": "once"}
        ),
    )

    await asyncio.sleep(0.02)
    assert runtime.health()["activeRunIds"] == []
    assert "run-1" not in runtime._sessions
    tombstone = runtime._approval_tombstones["run-1"]
    assert tombstone.status == "expired"
    assert "secret-test-key" not in repr(tombstone)
    with pytest.raises(RuntimeStateError) as captured:
        runtime.validate_resume("run-1")
    assert captured.value.code == "approval_expired"
    assert captured.value.status_code == 410
    assert commands.bash_calls == []


@pytest.mark.anyio
async def test_runtime_health_and_job_event_replay_use_distinct_cursors() -> None:
    runtime, _, commands = runtime_with([])
    commands.active_job_ids = ["job-active"]
    first = await runtime.publish_job_event(
        {"kind": "command_job_output", "jobId": "job-1", "output": "a"}
    )
    second = await runtime.publish_job_event(
        {
            "kind": "command_job_output",
            "jobId": "job-1",
            "output": "b",
            "outputCursor": 2,
        }
    )

    replay = runtime.stream_job_events(first["eventCursor"])
    replayed = await anext(replay)
    await replay.aclose()
    health = runtime.health()

    assert replayed == second
    assert replayed["eventCursor"] == first["eventCursor"] + 1
    assert replayed["outputCursor"] == 2
    assert health["runtimeInstanceId"]
    assert isinstance(health["runtimeEpoch"], int)
    assert health["activeJobIds"] == ["job-active"]


@pytest.mark.anyio
async def test_job_event_stream_waits_for_and_delivers_next_event() -> None:
    runtime, _, _ = runtime_with([])
    stream = runtime.stream_job_events(0)
    waiting = asyncio.create_task(anext(stream))
    await asyncio.sleep(0)

    published = await runtime.publish_job_event(
        {"kind": "command_job_status", "jobId": "job-next", "status": "succeeded"}
    )

    assert await asyncio.wait_for(waiting, timeout=1) == published
    await stream.aclose()
