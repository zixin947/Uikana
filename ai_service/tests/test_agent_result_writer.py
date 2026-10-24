import hashlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from test_runtime import (
    agent_request,
    collect_events,
    file_tool_round,
    runtime_with,
    tool_round,
)

from commands import CommandUpdate
from context_compression.budget import ContextBudgetError, enforce_budget
from llm.openai_compatible import AgentModelChunk, ToolCallChunk
from runtime import AgentSession, ToolCall
from schemas import ApprovalDecisionInternalIn, HostOperationResolutionInternalIn

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("entry", ["normal", "approval", "host"])
@pytest.mark.parametrize("status", ["succeeded", "failed"])
async def test_real_gateway_receives_same_bounded_tool_facts(
    monkeypatch: pytest.MonkeyPatch, entry: str, status: str
) -> None:
    call_id = "install" if entry == "host" else "tool-call-1"
    name = "skill_install_local" if entry == "host" else "bash"
    first_round = (
        file_tool_round(name, {"path": "/tmp/demo/SKILL.md"}, call_id=call_id)
        if entry == "host"
        else tool_round("echo done")
    )
    runtime, gateway, commands = runtime_with(
        [first_round, [AgentModelChunk("已处理。", ())]]
    )
    result = {
        "ok": status == "succeeded",
        "status": status,
        "exitCode": 0 if status == "succeeded" else 1,
        "jobId": "job-fact",
        "operationId": "operation-fact",
        "changeId": "change-fact",
        "toolCallId": call_id,
        "errorCode": "fixture_failed" if status == "failed" else None,
        "output": "x" * 200000,
    }
    executions = 0

    async def run_bash(**kwargs: Any) -> AsyncIterator[CommandUpdate]:
        nonlocal executions
        executions += 1
        yield CommandUpdate(result=result)

    monkeypatch.setattr(commands, "run_bash", run_bash)
    try:
        initial = await collect_events(
            runtime.stream(
                agent_request(toolApprovalMode="ask" if entry == "approval" else "yolo")
            )
        )
        if entry == "approval":
            approval = next(
                p for _, p in initial if p.get("kind") == "approval_requested"
            )
            runtime.resolve_approval(
                "run-1",
                approval["approvalId"],
                ApprovalDecisionInternalIn(decision="approved"),
            )
            await collect_events(runtime.resume("run-1"))
        elif entry == "host":
            operation = next(
                p for _, p in initial if p.get("kind") == "host_operation_requested"
            )
            result["operationId"] = operation["operationId"]
            encoded = json.dumps(
                {
                    "status": status,
                    "result": result,
                    "errorCode": None,
                    "extensions": None,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            resolution = HostOperationResolutionInternalIn.model_validate(
                {
                    "toolCallId": call_id,
                    "status": status,
                    "result": result,
                    "resultSha256": hashlib.sha256(encoded.encode()).hexdigest(),
                }
            )
            runtime.resolve_host_operation(
                "run-1", operation["operationId"], resolution
            )
            runtime.resolve_host_operation(
                "run-1", operation["operationId"], resolution
            )
            await collect_events(runtime.resume("run-1"))
        assert len(gateway.messages) == 2
        actual = gateway.messages[-1]
        tools = [m for m in actual if isinstance(m, ToolMessage)]
        assert len(tools) == 1
        message = tools[0]
        assert message.name == name and message.tool_call_id == call_id
        expected = {
            key: result[key]
            for key in (
                "status",
                "exitCode",
                "jobId",
                "operationId",
                "changeId",
                "toolCallId",
                "errorCode",
            )
        }
        assert message.response_metadata == {
            "uikana_protected": False,
            "uikana_tool_facts": expected,
        }
        assert json.loads(str(message.content)) == {
            "summary": "已完成工具输出已按预算缩减。",
            **expected,
        }
        assert any(
            isinstance(m, AIMessage) and m.tool_calls[0]["id"] == call_id
            for m in actual
        )
        assert executions == (0 if entry == "host" else 1)
    finally:
        await runtime.close()


async def test_denied_batch_results_have_names_terminal_facts_and_no_execution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, gateway, commands = runtime_with(
        [
            [
                AgentModelChunk(
                    "",
                    tuple(
                        ToolCallChunk(
                            index=i,
                            id=f"call-{i}",
                            name="bash",
                            arguments=json.dumps({"command": f"echo {i}"}),
                        )
                        for i in range(2)
                    ),
                )
            ],
            [AgentModelChunk("未执行。", ())],
        ]
    )
    captured: list[AgentSession] = []
    original = runtime._append_tool_result

    def capture(
        session: AgentSession, call: ToolCall, result: dict[str, Any], **kwargs: Any
    ) -> None:
        original(session, call, result, **kwargs)
        captured.append(session)

    monkeypatch.setattr(runtime, "_append_tool_result", capture)
    try:
        events = await collect_events(
            runtime.stream(agent_request(toolApprovalMode="ask"))
        )
        approval = next(p for _, p in events if p.get("kind") == "approval_requested")
        runtime.resolve_approval(
            "run-1",
            approval["approvalId"],
            ApprovalDecisionInternalIn(decision="denied"),
        )
        await collect_events(runtime.resume("run-1"))
        messages = [m for m in captured[-1].messages if isinstance(m, ToolMessage)]
        assert len(gateway.messages) == 1
        assert len(messages) == 2 and not commands.bash_calls
        for index, (message, status, code) in enumerate(
            zip(
                messages,
                ("denied", "cancelled"),
                ("approval_denied", "approval_cancelled"),
                strict=True,
            )
        ):
            assert message.name == "bash" and message.tool_call_id == f"call-{index}"
            assert message.response_metadata == {
                "uikana_protected": False,
                "uikana_tool_facts": {
                    "status": status,
                    "toolCallId": f"call-{index}",
                    "errorCode": code,
                },
            }
    finally:
        await runtime.close()


@pytest.mark.parametrize("entry", ["normal", "approval"])
async def test_unfinished_result_keeps_full_body_and_blocks_next_gateway(
    monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    import asyncio

    runtime, gateway, commands = runtime_with(
        [tool_round("echo pending"), [AgentModelChunk("不会调用", ())]]
    )
    captured: list[AgentSession] = []
    entered = asyncio.Event()
    original = runtime._append_tool_result

    def capture(
        session: AgentSession, call: ToolCall, result: dict[str, Any], **kwargs: Any
    ) -> None:
        original(session, call, result, **kwargs)
        captured.append(session)

    async def run_bash(**kwargs: Any) -> AsyncIterator[CommandUpdate]:
        yield CommandUpdate(
            result={"status": "running", "jobId": "job-pending", "output": "x" * 200000}
        )

    async def wait(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        entered.set()
        await asyncio.Event().wait()
        return {}

    monkeypatch.setattr(runtime, "_append_tool_result", capture)
    monkeypatch.setattr(commands, "run_bash", run_bash)
    monkeypatch.setattr(commands, "wait", wait)
    if entry == "normal":
        stream = runtime.stream(agent_request())
    else:
        events = await collect_events(
            runtime.stream(agent_request(toolApprovalMode="ask"))
        )
        approval = next(p for _, p in events if p.get("kind") == "approval_requested")
        runtime.resolve_approval(
            "run-1",
            approval["approvalId"],
            ApprovalDecisionInternalIn(decision="approved"),
        )
        stream = runtime.resume("run-1")
    task = asyncio.create_task(collect_events(stream))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        assert len(gateway.messages) == 1
        message = next(m for m in captured[0].messages if isinstance(m, ToolMessage))
        assert message.name == "bash" and message.tool_call_id == "tool-call-1"
        assert message.response_metadata == {
            "uikana_protected": True,
            "uikana_tool_facts": {
                "status": "running",
                "jobId": "job-pending",
                "toolCallId": "tool-call-1",
            },
        }
        assert json.loads(str(message.content))["output"] == "x" * 200000
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert "run-1" not in runtime._sessions
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runtime.close()


def test_shared_writer_preserves_unmatched_result_and_authoritative_host_identity() -> (
    None
):
    from runtime import AgentRuntime

    session = AgentSession(request=agent_request(), messages=[])
    call = ToolCall(id="orphan", name="skill_install_local", args={})
    AgentRuntime._append_tool_result(
        session,
        call,
        {"ok": False, "code": "host_failed", "output": "x" * 200000},
        status="failed",
        operation_id="operation-host",
    )
    message = session.messages[0]
    assert message.response_metadata["uikana_tool_facts"] == {
        "status": "failed",
        "operationId": "operation-host",
        "toolCallId": "orphan",
        "errorCode": "host_failed",
    }
    with pytest.raises(ContextBudgetError):
        enforce_budget(session.request, session.messages, ())
    assert json.loads(str(message.content))["output"] == "x" * 200000
