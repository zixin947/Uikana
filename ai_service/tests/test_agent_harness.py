import json
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from test_agent_loop import collect_events, request
from test_runtime import file_tool_round, runtime_with

from harness.intent import CONFIRMED_PLAN_PREFIX
from harness.protocol import RunInputInternalIn
from llm.openai_compatible import AgentModelChunk
from main import app
from runtime import AgentRuntime, RuntimeStateError


def offer(
    runtime: AgentRuntime, text: str, sequence: int = 1, reply: str | None = None
) -> RunInputInternalIn:
    return RunInputInternalIn.model_validate(
        {
            "conversationId": request().conversation_id,
            "inputId": str(uuid4()),
            "runtimeEpoch": runtime.runtime_epoch,
            "runtimeInstanceId": runtime.runtime_instance_id,
            "text": text,
            "sequence": sequence,
            "replyToCheckpointId": reply,
        }
    )


def conversation(text: str) -> Any:
    return request(
        sourceInput=source(text), messages=[{"role": "user", "content": text}]
    )


async def test_steer_during_sampling_discards_only_undispatched_proposal() -> None:
    first = [
        AgentModelChunk("", (), "处理中"),
        *file_tool_round("bash", {"command": "echo stale"}, call_id="stale"),
    ]
    runtime, gateway, commands = runtime_with(
        [first, [AgentModelChunk("新的答复", ())]]
    )
    stream = runtime.stream(conversation("什么是 RAG？"), accept_inputs=True)
    events = []
    try:
        async for event in stream:
            events.append(event)
            kind = event[1].get("kind")
            if kind == "thinking_delta":
                item = offer(runtime, "请介绍一下你自己")
                assert runtime.offer_input("run-1", item).state == "buffered"
                assert runtime.offer_input("run-1", item).state == "buffered"
            if kind == "_agent_input_status" and event[1]["state"] == "sealed":
                assert runtime.offer_input("run-1", item).state == "consumed"
                assert (
                    runtime.offer_input("run-1", offer(runtime, "迟到的补充", 2)).state
                    == "late"
                )
        assert not commands.bash_calls and len(gateway.messages) == 2
        assert sum(m.content == "请介绍一下你自己" for m in gateway.messages[-1]) == 1
        assert [p["delta"] for k, p in events if k == "delta"] == ["新的答复"]
    finally:
        await stream.aclose()
        await runtime.close()


async def test_clarification_resumes_original_run_without_publishing_stale_text() -> (
    None
):
    from test_agent_loop import decision

    runtime, gateway, commands = runtime_with(
        [[AgentModelChunk("旧候选", ())], [AgentModelChunk("澄清后的答复", ())]]
    )
    try:
        events = await collect_events(
            runtime.stream(conversation("照之前说的处理一下"), accept_inputs=True)
        )
        loop = events[-1][1]["loop"]
        assert loop["code"] == "agent_clarification_required"
        reply = offer(runtime, "只需解释 RAG", reply=loop["checkpointId"])
        assert runtime.offer_input("run-1", reply).state == "buffered"
        with pytest.raises(RuntimeStateError):
            runtime.offer_input("run-1", reply.model_copy(update={"text": "内容已改"}))
        assert (
            runtime.offer_input(
                "run-1", offer(runtime, "第二条答复", 2, loop["checkpointId"])
            ).state
            == "buffered"
        )
        events += await collect_events(runtime.resume("run-1"))
        assert any(p.get("state") == "follow_up" for _, p in events)
        checks = [p for _, p in events if p.get("kind") == "_agent_readiness_requested"]
        assert len(checks) == 2 and checks[1]["sequence"] == 2
        assert all(check["status"] == "passed" for check in checks[1]["requiredChecks"])
        assert not any(k == "delta" for k, _ in events)
        runtime.resolve_checkpoint(
            "run-1", checks[1]["checkpointId"], decision(checks[1])
        )
        final = await collect_events(runtime.resume("run-1"))
        assert [p["delta"] for k, p in final if k == "delta"] == ["澄清后的答复"]
        assert len(gateway.messages) == 2 and not commands.bash_calls
        assert all("旧候选" not in str(m.content) for m in gateway.messages[1])
    finally:
        await runtime.close()


pytestmark = pytest.mark.anyio


def source(text: str) -> dict[str, Any]:
    return {"user": {"messageId": "m1", "text": text}, "confirmedPlan": None}


@pytest.mark.parametrize("question", ["什么是 RAG？", "能介绍一下你自己吗？"])
async def test_original_question_uses_full_context_without_tools(question: str) -> None:
    runtime, gateway, commands = runtime_with([[AgentModelChunk("正文", ())]])
    wire = [
        {"role": "system", "content": CONFIRMED_PLAN_PREFIX + "运行脚本"},
        {"role": "user", "content": question + "\n\n资料：实际运行测试。"},
    ]
    try:
        events = await collect_events(
            runtime.stream(request(sourceInput=source(question), messages=wire))
        )
        assert [p["delta"] for kind, p in events if kind == "delta"] == ["正文"]
        assert events[-1][1]["status"] == "completed"
        assert len(gateway.messages) == 1 and gateway.tools == [()]
        assert "资料：实际运行测试" in str(gateway.messages[0][-1].content)
        assert not commands.bash_calls
        assert not any(p.get("kind") == "_agent_readiness_requested" for _, p in events)
    finally:
        await runtime.close()


@pytest.mark.parametrize("case", ["user", "plan", "unknown"])
async def test_enrichment_cannot_erase_original_obligations(case: str) -> None:
    runtime, _, _ = runtime_with([[AgentModelChunk("验收通过标记", ())]])
    original = source("实际运行 pytest" if case == "user" else "你好")
    if case == "plan":
        original["confirmedPlan"] = {"planId": "p1", "text": "运行 pytest"}
    if case == "unknown":
        original["user"] = None
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    sourceInput=original,
                    messages=[{"role": "user", "content": "请介绍一下你自己"}],
                )
            )
        )
        assert events[-1][1]["status"] == "waiting_host"
        assert not any(kind == "delta" for kind, _ in events)
        assert "验收通过标记" not in json.dumps(events, ensure_ascii=False)
    finally:
        await runtime.close()


async def test_unsolicited_tool_call_on_a_text_only_turn_has_no_effect() -> None:
    runtime, _, commands = runtime_with(
        [file_tool_round("bash", {"command": "echo test"}, call_id="unexpected")]
    )
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    sourceInput=source("什么是 RAG？"),
                    messages=[{"role": "user", "content": "什么是 RAG？"}],
                )
            )
        )
        assert not commands.bash_calls
        assert events[-1][1]["status"] == "failed"
        assert events[-1][1]["loop"]["code"] == "agent_protocol_invalid"
        assert all(
            "本轮未完成" in row["delta"] for kind, row in events if kind == "delta"
        )
    finally:
        await runtime.close()


async def test_source_capability_and_invalid_source_redaction() -> None:
    marker = "private-fixture-content"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        health = await client.get("/internal/v1/runtime/health")
        assert "source-v1" in health.headers["Uikana-Harness"]
        bad = source(marker)
        bad["user"]["principal"] = marker
        payload = request().model_dump(mode="json", by_alias=True)
        payload["sourceInput"] = bad
        response = await client.post("/internal/v1/chat/stream", json=payload)
        assert response.status_code == 422 and marker not in response.text
