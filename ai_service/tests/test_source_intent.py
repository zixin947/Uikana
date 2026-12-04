import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from test_agent_acceptance import PLAN_PREFIX, checkpoint, command_round
from test_agent_loop import collect_events, decision, request
from test_runtime import agent_request, file_tool_round, runtime_with

from llm.openai_compatible import AgentModelChunk
from runtime import RuntimeStateError
from schemas import ApprovalDecisionInternalIn, HostOperationResolutionInternalIn

pytestmark = pytest.mark.anyio

UNVERIFIED_REQUESTS = [
    "请帮我跑一下 pytest -q，必须真实通过后再报告。",
    "请测试这个项目的 pytest 用例，必须真实通过后再报告。",
    "请把 pytest -q 跑一遍，只有测试通过后才完成。",
    "帮忙检验项目用例；实际跑过再汇报。",
    "能帮我测试一下吗？",
    "解释 pytest，然后运行测试。",
    "不要只解释，必须实际测试。",
    "Please exercise the project tests and report only after real success.",
    "Please run pytest -q; report only after it really passes.",
    "照之前说的处理好再告诉我。",
    "整理成最后能交付的样子，细节由你判断。",
    "pytest 的作用是什么？然后实际执行 pytest -q。",
    "解释 pytest，再替我完成验收。",
    "请处理当前请求",
    "继续",
    "解释这句未闭合的引用：“请运行 pytest。",
    "什么是 RAG？顺便把项目用例跑一遍。",
    "请介绍一下你自己，然后执行 pytest。",
    "What is a vector index and then run the tests?",
    "什么是RAG并把我的文档整理好？",
]


@pytest.mark.parametrize("user_text", UNVERIFIED_REQUESTS)
@pytest.mark.parametrize("candidate", ["测试已通过，任务完成。", "所有要求都已落实。"])
@pytest.mark.parametrize("action", ["none", "echo", "read"])
async def test_unknown_or_execution_never_gets_answer_exemption(
    tmp_path: Path, user_text: str, candidate: str, action: str
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "fixture.txt").write_text("只读资料")
    rounds = []
    if action == "echo":
        rounds.append(command_round("echo unrelated", "unrelated"))
    elif action == "read":
        rounds.append(
            file_tool_round("read_file", {"path": "fixture.txt"}, call_id="read")
        )
    rounds.append([AgentModelChunk(candidate, ())])
    runtime, gateway, _ = runtime_with(rounds)
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    workspacePath=str(workspace),
                    messages=[{"role": "user", "content": user_text}],
                )
            )
        )
        assert events[-1][1]["status"] == "waiting_host"
        assert runtime._sessions["run-1"].loop.source_intent in {"execution", "unknown"}
        loop = events[-1][1]["loop"]
        assert loop["phase"] == "waiting_input"
        assert loop["outcome"] is None and loop["code"] == "agent_evidence_missing"
        assert any(
            row.get("kind") == "agent_thinking"
            and row.get("content")
            == (
                "尚未确认本次请求的执行与验收要求，未判定完成。请说明仅需解释，"
                "还是需要实际执行；若已执行，请核对对应结果。"
            )
            for _, row in events
        )
        ready = checkpoint(events)
        assert any(
            row["origin"] == "user" and row["status"] == "pending"
            for row in ready["requiredChecks"]
        )
        assert not any(kind == "delta" for kind, _ in events)
        assert candidate not in json.dumps(events, ensure_ascii=False)
        calls = len(gateway.messages)
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
        with pytest.raises(RuntimeStateError):
            runtime.validate_resume_request("run-1")
        with pytest.raises(RuntimeStateError):
            await collect_events(runtime.resume("run-1"))
        assert len(gateway.messages) == calls and "run-1" in runtime._sessions
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    "user_text",
    [
        "你好",
        "谢谢",
        "解释 pytest 的作用。",
        "pytest 是什么？",
        "运行 pytest 的语法是什么？",
        "只给 pytest 命令，不要执行。",
        "How do I run pytest?",
        "Explain pytest; do not execute anything.",
        "你好，谢谢。",
        "请说明 pytest 的用法。",
        "什么是 RAG？",
        "请问什么是向量索引？",
        "请介绍一下你自己",
        "Who are you?",
        "What is a vector index?",
        "什么是 RAG？它有什么用？",
    ],
)
async def test_confirmed_answer_covers_complete_input(user_text: str) -> None:
    from agent_loop import classify_source_intent

    assert classify_source_intent(user_text, "user") == "confirmed_answer"
    runtime, _, commands = runtime_with([[AgentModelChunk("这是说明。", ())]])
    try:
        events = await collect_events(
            runtime.stream(request(messages=[{"role": "user", "content": user_text}]))
        )
        assert events[-1][1]["status"] == "completed"
        assert not commands.bash_calls
        assert [row["delta"] for kind, row in events if kind == "delta"] == [
            "这是说明。"
        ]
    finally:
        await runtime.close()


def test_definition_subject_cannot_absorb_an_extra_action() -> None:
    from agent_loop import classify_source_intent

    for text in (
        "什么是向量索引顺手清理系统？",
        "什么是向量索引也给我优化数据库？",
        "What is a cache remove a database?",
    ):
        assert classify_source_intent(text, "user") != "confirmed_answer"


@pytest.mark.parametrize(
    "user_text",
    [
        "翻译这句话：“请运行 pytest 并确认通过。”",
        'Translate this sentence: "Please run pytest and verify it passes."',
        "解释 `pytest -q && echo done` 的作用。",
    ],
)
async def test_quoted_instructions_are_not_execution_sources(user_text: str) -> None:
    from agent_loop import classify_source_intent

    assert classify_source_intent(user_text, "user") in {"confirmed_answer", "unknown"}
    runtime, _, commands = runtime_with([[AgentModelChunk("这是引用内容的说明。", ())]])
    try:
        events = await collect_events(
            runtime.stream(request(messages=[{"role": "user", "content": user_text}]))
        )
        assert not commands.bash_calls
        if events[-1][1]["status"] != "completed":
            assert events[-1][1]["loop"]["phase"] == "waiting_input"
            assert not any(kind == "delta" for kind, _ in events)
    finally:
        await runtime.close()


def test_source_aggregation_and_unregistered_default_are_conservative() -> None:
    from agent_loop import LoopState, classify_source_intent

    assert classify_source_intent("unregistered request zqxv", "user") == "unknown"
    assert classify_source_intent("", "user") == "unknown"
    state = LoopState()
    state.bind_sources([], "/tmp/workspace")
    assert state.source_intent == "unknown" and state.source_pending
    state = LoopState()
    state.bind_sources(
        [
            ("system", PLAN_PREFIX + "运行 `pytest -q`，只有真正通过才完成。"),
            ("assistant", "解释 pytest 的作用。"),
            ("user", "继续"),
        ],
        "/tmp/workspace",
    )
    assert len(state.source_requirements) == len(state.checks) == 2
    assert state.source_intent == "execution" and state.source_pending
    assert {source.intent for source in state.source_requirements} == {
        "execution",
        "unknown",
    }
    assert {row.origin for row in state.checks.values()} == {"user", "confirmed_plan"}


@pytest.mark.parametrize(
    "text", ["你好；unregistered zqxv", "解释 pytest 的作用，然后按需处理。"]
)
def test_partial_answer_cannot_confirm_whole_source(text: str) -> None:
    from agent_loop import LoopState, classify_source_intent

    assert classify_source_intent(text, "user") == "unknown"
    state = LoopState()
    state.bind_sources([("user", text)], "/tmp/workspace")
    assert state.source_pending and len(state.checks) == 1


def test_all_sources_must_confirm_answer_and_non_source_messages_are_ignored() -> None:
    from agent_loop import LoopState

    state = LoopState()
    state.bind_sources(
        [("system", "运行 pytest"), ("assistant", "执行命令"), ("user", "你好，谢谢")],
        "/tmp/workspace",
    )
    assert state.source_intent == "confirmed_answer" and not state.source_pending
    assert len(state.source_requirements) == len(state.checks) == 1
    state = LoopState()
    state.bind_sources(
        [
            ("system", PLAN_PREFIX + "运行 `pytest -q`"),
            ("user", "解释 pytest 的作用。"),
        ],
        "/tmp/workspace",
    )
    assert state.source_intent == "execution" and state.source_pending
    assert len(state.checks) == 2


async def test_unknown_without_protocol_fails_closed_without_candidate_leak() -> None:
    runtime, _, _ = runtime_with([[AgentModelChunk("所有要求都已落实。", ())]])
    try:
        events = await collect_events(
            runtime.stream(
                agent_request(
                    messages=[{"role": "user", "content": "unregistered request zqxv"}],
                )
            )
        )
        assert events[-1][1]["status"] == "failed"
        assert events[-1][1]["loop"]["code"] == "agent_loop_integration_not_ready"
        assert "所有要求都已落实。" not in json.dumps(events, ensure_ascii=False)
    finally:
        await runtime.close()


@pytest.mark.parametrize("resume_kind", ["approval", "host"])
async def test_unknown_source_survives_approval_and_host_resume(
    resume_kind: str,
) -> None:
    first = (
        command_round("echo unrelated", "echo")
        if resume_kind == "approval"
        else file_tool_round(
            "skill_install_local", {"path": "/tmp/fixture/SKILL.md"}, call_id="install"
        )
    )
    runtime, _, _ = runtime_with([first, [AgentModelChunk("所有要求都已落实。", ())]])
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    toolApprovalMode="ask" if resume_kind == "approval" else "yolo",
                    messages=[
                        {"role": "user", "content": "照之前说的处理好再告诉我。"}
                    ],
                )
            )
        )
        state = runtime._sessions["run-1"].loop
        source_ids = {source.id for source in state.source_requirements}
        assert source_ids and all(
            state.checks[key].status == "pending" for key in source_ids
        )
        if resume_kind == "approval":
            event = next(
                row for _, row in events if row.get("kind") == "approval_requested"
            )
            runtime.resolve_approval(
                "run-1",
                event["approvalId"],
                ApprovalDecisionInternalIn(decision="approved"),
            )
        else:
            event = next(
                row
                for _, row in events
                if row.get("kind") == "host_operation_requested"
            )
            result: dict[str, Any] = {"ok": True, "status": "succeeded"}
            canonical = json.dumps(
                {
                    "status": "succeeded",
                    "result": result,
                    "errorCode": None,
                    "extensions": None,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            runtime.resolve_host_operation(
                "run-1",
                event["operationId"],
                HostOperationResolutionInternalIn(
                    toolCallId="install",
                    status="succeeded",
                    result=result,
                    resultSha256=hashlib.sha256(canonical.encode()).hexdigest(),
                ),
            )
        events = await collect_events(runtime.resume("run-1"))
        assert events[-1][1]["loop"]["phase"] == "waiting_input"
        assert source_ids == {source.id for source in state.source_requirements}
        assert all(state.checks[key].status == "pending" for key in source_ids)
        assert not any(kind == "delta" for kind, _ in events)
    finally:
        await runtime.close()
