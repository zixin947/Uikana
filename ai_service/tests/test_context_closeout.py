from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError
from test_context_compression import SummaryGateway, compact_payload

from context_compression.models import ContextCompressionInternalIn
from context_compression.service import ContextCompressionEngine
from llm.openai_compatible import AgentModelChunk, OpenAICompatibleGateway
from main import app
from schemas import ChatStreamInternalIn

pytestmark = pytest.mark.anyio


def chat(**overrides: Any) -> ChatStreamInternalIn:
    return ChatStreamInternalIn.model_validate(
        {
            "apiKey": "private-key",
            "baseUrl": "https://provider.invalid",
            "model": "test-model",
            "temperature": 0,
            "conversationId": "conversation-a",
            "messages": [{"role": "user", "content": "当前完整输入"}],
            **overrides,
        }
    )


def test_protection_strict_indexes_and_no_twenty_limit() -> None:
    request = chat(
        messages=[{"role": "user", "content": str(i)} for i in range(30)],
        contextProtection={"protectedMessageIndexes": list(range(30)) + [1]},
    )
    assert request.context_protection is not None
    assert request.context_protection.protected_message_indexes == list(range(30))
    with pytest.raises(ValidationError):
        chat(contextProtection={"protectedMessageIndexes": [1]})
    with pytest.raises(ValidationError):
        chat(contextProtection={"protectedMessageIndexes": [], "unknown": True})


async def test_key_messages_source_validation_and_roundtrip() -> None:
    payload = compact_payload()
    payload["protectedContext"]["keyMessageIds"] = ["m-1", "m-3"]
    result = await ContextCompressionEngine(gateway=SummaryGateway()).compact(
        ContextCompressionInternalIn.model_validate(payload)
    )
    assert result.key_message_ids == ["m-1", "m-3"]
    assert result.snapshot.retention.key_message_ids == ["m-1", "m-3"]
    payload["protectedContext"]["keyMessageIds"] = ["another-conversation"]
    with pytest.raises(ValidationError):
        ContextCompressionInternalIn.model_validate(payload)


def test_final_budget_keeps_current_system_and_tool_pairs() -> None:
    from context_compression.budget import enforce_budget

    request = chat()
    messages = [
        SystemMessage(content="安全规则"),
        HumanMessage(content="旧问" * 30000),
        AIMessage(content="旧答"),
        HumanMessage(content="当前完整输入"),
        AIMessage(
            content="", tool_calls=[{"id": "call", "name": "read_file", "args": {}}]
        ),
        ToolMessage(content="资料" * 40000, tool_call_id="call", name="read_file"),
    ]
    prepared = enforce_budget(request, messages, ())
    assert any(m.content == "安全规则" for m in prepared)
    assert any(m.content == "当前完整输入" for m in prepared)
    assert any(isinstance(m, AIMessage) and m.tool_calls for m in prepared)
    assert any(
        isinstance(m, ToolMessage) and m.tool_call_id == "call" for m in prepared
    )
    assert messages[-1].content == "资料" * 40000


def test_unmatched_call_and_large_tool_schema_fail_closed() -> None:
    from context_compression.budget import ContextBudgetError, enforce_budget

    request = chat()
    with pytest.raises(ContextBudgetError):
        enforce_budget(
            request,
            [
                HumanMessage(content="完整请求"),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "pending",
                            "name": "tool",
                            "args": {"data": "x" * 150000},
                        }
                    ],
                ),
            ],
            (),
        )
    with pytest.raises(ContextBudgetError):
        enforce_budget(
            request,
            [HumanMessage(content="当前")],
            (
                {
                    "type": "function",
                    "function": {"name": "tool", "description": "x" * 150000},
                },
            ),
        )


async def test_budget_endpoint_uses_real_schema_without_gateway() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        payload = chat().model_dump(mode="json", by_alias=True)
        payload["apiKey"] = "private-key"
        response = await client.post(
            "/internal/v1/context-compression/budget", json={"chat": payload}
        )
        assert response.status_code == 200
        assert response.json()["fits"]
        payload["messages"][0]["content"] = "secret /private/location " * 15000
        response = await client.post(
            "/internal/v1/context-compression/budget", json={"chat": payload}
        )
        assert response.status_code == 200
        assert not response.json()["fits"]
        assert "secret" not in response.text
        assert "/private/" not in response.text


@pytest.mark.parametrize(("window", "length"), [(None, 200000), (128, 240)])
async def test_plain_chat_budget_blocks_before_gateway(
    window: int | None, length: int
) -> None:
    from graphs.chat import ChatGraph

    class NoGateway:
        calls = 0

        async def stream_chat_with_reasoning(self, **kwargs: Any) -> Any:
            self.calls += 1
            yield None

    from context_compression.budget import ContextBudgetError

    gateway = NoGateway()
    with pytest.raises(ContextBudgetError):
        async for _ in ChatGraph(cast(OpenAICompatibleGateway, gateway)).stream_events(
            chat(
                contextWindowTokens=window,
                messages=[{"role": "user", "content": "x" * length}],
            )
        ):
            pass
    assert gateway.calls == 0


def test_old_usage_cannot_hide_large_current_payload() -> None:
    from context_compression.models import ContextEstimateInternalIn
    from context_compression.service import TokenBudgetEstimator

    estimate = TokenBudgetEstimator().estimate(
        ContextEstimateInternalIn.model_validate(
            {
                "conversationId": "c",
                "model": "test-model",
                "segments": [{"kind": "message", "content": "x" * 200000}],
                "toolSchemaBytes": 0,
                "extensionSchemaBytes": 0,
                "lastProviderUsage": {
                    "inputTokens": 1,
                    "outputTokens": 1,
                    "totalTokens": 2,
                    "model": "test-model",
                    "providerReported": True,
                },
            }
        )
    )
    assert estimate.input_tokens > estimate.context_window_tokens
    assert estimate.count_method == "estimated"


def test_thirty_protected_turns_preserved_and_retrieval_removed_first() -> None:
    from context_compression.budget import enforce_budget
    from graphs.chat import to_langchain_messages

    messages = []
    for index in range(30):
        messages.extend(
            [
                {"role": "user", "content": f"关键{index}"},
                {"role": "assistant", "content": "答"},
            ]
        )
    request = chat(
        messages=messages,
        contextProtection={"protectedMessageIndexes": list(range(0, 60, 2))},
    )
    converted = to_langchain_messages(request)
    retrieval = SystemMessage(
        content="检索" * 30000, response_metadata={"uikana_retrieval": True}
    )
    result = enforce_budget(request, [retrieval, *converted], ())
    assert len([m for m in result if isinstance(m, HumanMessage)]) == 30
    assert retrieval not in result
    for index in range(30):
        assert any(m.content == f"关键{index}" for m in result)


async def test_agent_first_call_and_resume_guard_use_actual_messages() -> None:
    from test_runtime import agent_request, collect_events, runtime_with, tool_round

    from context_compression.budget import ContextBudgetError
    from schemas import ApprovalDecisionInternalIn

    runtime, gateway, _ = runtime_with([[AgentModelChunk("完成", ())]])
    with pytest.raises(ContextBudgetError):
        await collect_events(
            runtime.stream(
                agent_request(messages=[{"role": "user", "content": "x" * 200000}])
            )
        )
    assert not gateway.messages
    await runtime.close()

    runtime, gateway, _ = runtime_with(
        [tool_round("rm local.txt"), [AgentModelChunk("完成", ())]]
    )
    events = await collect_events(runtime.stream(agent_request(toolApprovalMode="ask")))
    approval = next(
        payload for _, payload in events if payload.get("kind") == "approval_requested"
    )
    runtime.resolve_approval(
        "run-1", approval["approvalId"], ApprovalDecisionInternalIn(decision="approved")
    )
    runtime._sessions["run-1"].messages.insert(
        0, SystemMessage(content="安全状态" * 50000)
    )
    calls = len(gateway.messages)
    with pytest.raises(ContextBudgetError):
        await collect_events(runtime.resume("run-1"))
    assert len(gateway.messages) == calls
    assert "run-1" not in runtime._sessions
    await runtime.close()


async def test_agent_loop_bounds_completed_tool_output_without_losing_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from test_runtime import agent_request, collect_events, runtime_with, tool_round

    from context_compression.budget import estimate_messages, reserve_tokens

    runtime, gateway, commands = runtime_with(
        [tool_round("pwd"), [AgentModelChunk("已完成结果", ())]]
    )
    # 复用已有纯内存 command fake，只扩大已完成结果。
    from commands import CommandUpdate

    async def large_result(**parameters: Any) -> AsyncIterator[CommandUpdate]:
        yield CommandUpdate(
            result={
                "status": "succeeded",
                "exitCode": 0,
                "jobId": "j",
                "output": "x" * 200000,
            }
        )

    monkeypatch.setattr(commands, "run_bash", large_result)
    await collect_events(runtime.stream(agent_request()))
    assert len(gateway.messages) == 2
    actual = gateway.messages[-1]
    estimate = estimate_messages(agent_request(), actual, gateway.tools[-1])
    assert (
        estimate.input_tokens + reserve_tokens(estimate.context_window_tokens)
        <= estimate.context_window_tokens
    )
    tool = next(message for message in actual if isinstance(message, ToolMessage))
    assert '"exitCode": 0' in tool.content
    assert '"jobId": "j"' in tool.content
    assert tool.tool_call_id == "tool-call-1"
    await runtime.close()


async def test_budget_preflight_does_not_open_mcp_or_execute_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from context_compression.budget import preflight_budget
    from mcp_runtime import McpHost

    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("预算预检不允许创建 MCP Host")

    monkeypatch.setattr(McpHost, "__init__", forbidden)
    result = preflight_budget(
        chat(toolApprovalMode="ask", workspacePath="/private/workspace")
    )
    assert result.estimate.input_tokens > 1000
    assert result.protected_tokens > 1000


def test_protected_result_protects_all_results_in_same_tool_call_message() -> None:
    from context_compression.budget import protected_indexes

    messages = [
        HumanMessage(content="当前输入"),
        AIMessage(
            content="",
            tool_calls=[
                {"id": "first", "name": "read_file", "args": {}},
                {"id": "second", "name": "bash", "args": {}},
            ],
        ),
        ToolMessage(content="完整结果", tool_call_id="first"),
        ToolMessage(
            content="未完成任务",
            tool_call_id="second",
            response_metadata={"uikana_protected": True},
        ),
    ]
    assert protected_indexes(messages) == {0, 1, 2, 3}


def test_goal_state_not_silently_truncated_before_budget() -> None:
    from graphs.chat import build_chat_messages

    request = chat(
        collaborationMode="goal",
        goalText="完成全部步骤",
        goalState={
            "todos": [{"text": f"任务{i}", "status": "pending"} for i in range(60)],
            "evidence": [f"证据{i}" for i in range(30)],
        },
    )
    system = "\n".join(
        str(message.content)
        for message in build_chat_messages(request)
        if isinstance(message, SystemMessage)
    )
    assert "任务59" in system
    assert "证据29" in system


async def test_budget_sse_failure_is_safe_and_has_no_success_done() -> None:
    from test_internal_api import parse_sse_events

    from dependencies import get_chat_graph
    from graphs.chat import ChatGraph

    class Gateway:
        calls = 0

        async def stream_chat_with_reasoning(self, **kwargs: Any) -> Any:
            self.calls += 1
            raise AssertionError("预算超限不能调用模型")
            yield

    gateway = Gateway()
    app.dependency_overrides[get_chat_graph] = lambda: ChatGraph(
        cast(OpenAICompatibleGateway, gateway)
    )
    try:
        request = chat(
            messages=[
                {
                    "role": "user",
                    "content": "secret-budget-canary /private/budget/path " * 10000,
                }
            ]
        )
        payload = request.model_dump(mode="json", by_alias=True)
        payload["apiKey"] = "private-key"
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/internal/v1/chat/stream", json=payload)
        events = parse_sse_events(response.text)
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "context_protected_budget_exceeded"
        assert not any(kind == "done" for kind, _ in events)
        assert gateway.calls == 0
        for value in ("secret-budget-canary", "/private/budget/path", "private-key"):
            assert value not in response.text
    finally:
        app.dependency_overrides.pop(get_chat_graph, None)


async def test_host_resume_final_guard_blocks_without_extra_gateway_call() -> None:
    import hashlib
    import json

    from test_runtime import (
        agent_request,
        collect_events,
        file_tool_round,
        runtime_with,
    )

    from context_compression.budget import ContextBudgetError
    from schemas import HostOperationResolutionInternalIn

    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "skill_install_local", {"path": "/tmp/demo/SKILL.md"}, call_id="install"
            ),
            [AgentModelChunk("完成", ())],
        ]
    )
    events = await collect_events(runtime.stream(agent_request()))
    operation = next(
        payload
        for _, payload in events
        if payload.get("kind") == "host_operation_requested"
    )
    result = {"ok": True, "status": "succeeded", "message": "已完成"}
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
    )
    runtime.resolve_host_operation(
        "run-1",
        operation["operationId"],
        HostOperationResolutionInternalIn(
            toolCallId="install",
            status="succeeded",
            result=result,
            resultSha256=hashlib.sha256(encoded.encode()).hexdigest(),
        ),
    )
    runtime._sessions["run-1"].messages.insert(
        0, SystemMessage(content="安全状态" * 50000)
    )
    with pytest.raises(ContextBudgetError):
        await collect_events(runtime.resume("run-1"))
    assert len(gateway.messages) == 1
    assert "run-1" not in runtime._sessions
    await runtime.close()
