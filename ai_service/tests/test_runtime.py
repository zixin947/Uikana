import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from langchain_core.messages import BaseMessage, SystemMessage, ToolMessage

import runtime as runtime_module
from commands import CommandManager, CommandUpdate
from llm.openai_compatible import (
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from runtime import AgentRuntime, RuntimeStateError
from schemas import ApprovalDecisionInternalIn, ChatStreamInternalIn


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
        return {"jobId": job_id, "status": "succeeded", "timedOut": False}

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
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway),
        approval_ttl_seconds=approval_ttl_seconds,
        tombstone_ttl_seconds=tombstone_ttl_seconds,
        command_manager=cast(CommandManager, commands),
    )
    return runtime, gateway, commands


async def collect_events(
    stream: AsyncIterator[tuple[str, dict[str, Any]]],
) -> list[tuple[str, dict[str, Any]]]:
    return [event async for event in stream]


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
        "tool_call_progress",
        "command_job_started",
        "command_job_output",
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
    assert all(len(tools) == 7 for tools in gateway.tools)
    assert {tool["function"]["name"] for tool in gateway.tools[0]} == {
        "read_file",
        "write_file",
        "edit_file",
        "bash",
        "bash_output",
        "wait",
        "kill_shell",
    }
    serialized = json.dumps(events, ensure_ascii=False)
    assert "secret-test-key" not in serialized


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
    assert done_events[-1]["result"]["content"] == "第二版"
    assert (workspace / "notes.txt").read_text(encoding="utf-8") == "第二版"
    assert all(len(tools) == 7 for tools in gateway.tools)
    assert events[-1] == ("done", {"status": "completed", "runId": "run-1"})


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

    paused_events = await collect_events(runtime.stream(agent_request()))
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
async def test_denied_and_expired_approvals_cannot_resume() -> None:
    denied_runtime, _, denied_commands = runtime_with([tool_round("rm denied.txt")])
    denied_events = await collect_events(denied_runtime.stream(agent_request()))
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

    with pytest.raises(RuntimeStateError) as denied:
        denied_runtime.validate_resume("run-1")
    assert denied_state == repeated_denied_state
    assert denied.value.code == "approval_denied"
    assert denied_runtime.health()["activeRunIds"] == []
    assert "run-1" not in denied_runtime._sessions
    denied_tombstone = denied_runtime._approval_tombstones["run-1"]
    assert set(denied_tombstone.__dict__) == {
        "approval_id",
        "status",
        "decision_scope",
        "expires_at",
    }
    assert "secret-test-key" not in repr(denied_tombstone)
    assert denied_commands.bash_calls == []

    expired_runtime, _, expired_commands = runtime_with(
        [tool_round("rm expired.txt")],
        approval_ttl_seconds=0,
    )
    expired_events = await collect_events(expired_runtime.stream(agent_request()))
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
async def test_expired_tombstones_are_cleaned_after_retention_window() -> None:
    runtime, _, _ = runtime_with(
        [tool_round("rm cleanup.txt")],
        approval_ttl_seconds=0,
        tombstone_ttl_seconds=0,
    )
    await collect_events(runtime.stream(agent_request()))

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
    events = await collect_events(runtime.stream(agent_request()))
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
async def test_approval_tombstones_have_a_hard_size_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_module, "MAX_APPROVAL_TOMBSTONES", 2)
    runtime, _, _ = runtime_with(
        [
            tool_round("rm one.txt"),
            tool_round("rm two.txt"),
            tool_round("rm three.txt"),
        ]
    )
    for index in range(3):
        run_id = f"run-{index}"
        events = await collect_events(runtime.stream(agent_request(runId=run_id)))
        approval_id = events[-2][1]["approvalId"]
        runtime.resolve_approval(
            run_id,
            approval_id,
            ApprovalDecisionInternalIn.model_validate(
                {"decision": "denied", "decisionScope": "once"}
            ),
        )

    assert list(runtime._approval_tombstones) == ["run-1", "run-2"]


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
