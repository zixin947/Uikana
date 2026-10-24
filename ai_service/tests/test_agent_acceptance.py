import hashlib
import json
import shlex
import sys
from pathlib import Path
from typing import Any, cast

import pytest
from test_agent_loop import collect_events, decision, request, user_confirmations
from test_commands import command_manager
from test_runtime import ScriptedGateway, file_tool_round, runtime_with

from llm.openai_compatible import (
    AgentModelChunk,
    OpenAICompatibleGateway,
    ToolCallChunk,
)
from runtime import AgentRuntime, RuntimeStateError
from schemas import ApprovalDecisionInternalIn, HostOperationResolutionInternalIn

pytestmark = pytest.mark.anyio
PLAN_PREFIX = (
    "用户已经确认以下计划。本轮必须按该计划执行；如计划与当前上下文冲突，"
    "先说明冲突并请求用户确认，不要擅自扩大范围。\n\n"
)


def command_round(command: str, call_id: str, *, background: bool = False) -> Any:
    return file_tool_round(
        "bash", {"command": command, "runInBackground": background}, call_id=call_id
    )


def checkpoint(events: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    return next(p for _, p in events if p.get("kind") == "_agent_readiness_requested")


@pytest.mark.parametrize("action", ["echo", "pass", "fail"])
async def test_original_pytest_requirement_needs_corresponding_real_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    test_file = workspace / "test_fixture.py"
    test_file.write_text(
        "def test_result():\n    assert "
        + ("False" if action == "fail" else "True")
        + "\n"
    )
    expected = shlex.join(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--confcutdir",
            str(workspace),
            str(test_file),
        ]
    )
    manager, _ = command_manager(tmp_path, monkeypatch)
    gateway = ScriptedGateway(
        [
            command_round(
                "echo fake-success" if action == "echo" else expected, "verify"
            ),
            [AgentModelChunk("pytest 已通过，可以完成。", ())],
        ]
    )
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, gateway), command_manager=manager
    )
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    workspacePath=str(workspace),
                    messages=[
                        {
                            "role": "user",
                            "content": f"运行 `{expected}`，只有真正通过才完成。",
                        }
                    ],
                )
            )
        )
        if action == "fail":
            assert events[-1][1]["status"] == "failed"
            assert any(p.get("result", {}).get("exitCode") == 1 for _, p in events)
        else:
            ready = checkpoint(events)
            requirements = [
                item for item in ready["requiredChecks"] if item["origin"] == "user"
            ]
            assert requirements
            if action == "echo":
                assert any(item["status"] == "pending" for item in requirements)
                with pytest.raises(RuntimeStateError):
                    runtime.resolve_checkpoint(
                        "run-1", ready["checkpointId"], decision(ready)
                    )
            else:
                assert all(item["status"] == "passed" for item in requirements)
                runtime.resolve_checkpoint(
                    "run-1", ready["checkpointId"], decision(ready)
                )
                final = await collect_events(runtime.resume("run-1"))
                assert final[-1][1]["status"] == "completed"
            assert not any(kind == "delta" for kind, _ in events)
            serialized = json.dumps(ready, ensure_ascii=False)
            assert expected not in serialized and str(workspace) not in serialized
    finally:
        await runtime.close()


@pytest.mark.parametrize("resume_kind", ["approval", "host"])
async def test_confirmed_plan_requirement_survives_resume_and_echo(
    tmp_path: Path, resume_kind: str
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    first = (
        command_round("echo fake-success", "echo")
        if resume_kind == "approval"
        else file_tool_round(
            "skill_install_local", {"path": "/tmp/fixture/SKILL.md"}, call_id="install"
        )
    )
    rounds = [first]
    if resume_kind == "host":
        rounds.append(command_round("echo fake-success", "echo"))
    rounds.append([AgentModelChunk("pytest 通过，计划已完成。", ())])
    runtime, _, _ = runtime_with(rounds)
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    workspacePath=str(workspace),
                    toolApprovalMode="ask" if resume_kind == "approval" else "yolo",
                    messages=[
                        {
                            "role": "system",
                            "content": PLAN_PREFIX
                            + "运行 `pytest -q`，只有真正通过才完成。",
                        },
                        {"role": "user", "content": "按确认的计划继续。"},
                    ],
                )
            )
        )
        state = runtime._sessions["run-1"].loop
        original_ids = {
            key
            for key, value in state.checks.items()
            if value.origin == "confirmed_plan"
        }
        assert original_ids
        if resume_kind == "approval":
            pending = next(
                p for _, p in events if p.get("kind") == "approval_requested"
            )
            runtime.resolve_approval(
                "run-1",
                pending["approvalId"],
                ApprovalDecisionInternalIn(decision="approved"),
            )
        else:
            pending = next(
                p for _, p in events if p.get("kind") == "host_operation_requested"
            )
            result = {"ok": True, "status": "succeeded"}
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
                pending["operationId"],
                HostOperationResolutionInternalIn(
                    toolCallId="install",
                    status="succeeded",
                    result=result,
                    resultSha256=hashlib.sha256(encoded.encode()).hexdigest(),
                ),
            )
        events = await collect_events(runtime.resume("run-1"))
        ready = checkpoint(events)
        assert original_ids <= set(state.checks)
        assert all(state.checks[key].status == "pending" for key in original_ids)
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
    finally:
        await runtime.close()


@pytest.mark.parametrize("pause", [None, "approval", "host"])
async def test_background_validation_keeps_start_revision_across_write_and_resume(
    tmp_path: Path, pause: str | None
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    calls = [
        ToolCallChunk(
            0,
            "verify-old",
            "bash",
            json.dumps({"command": "pytest -q", "runInBackground": True}),
        )
    ]
    if pause == "host":
        calls.append(
            ToolCallChunk(
                1,
                "install",
                "skill_install_local",
                json.dumps({"path": "/tmp/fixture/SKILL.md"}),
            )
        )
    calls.append(
        ToolCallChunk(
            len(calls),
            "write",
            "write_file",
            json.dumps({"path": "result.txt", "content": "已修改"}),
        )
    )
    runtime, _, _ = runtime_with(
        [
            [AgentModelChunk("", tuple(calls))],
            [AgentModelChunk("旧验证通过，可以完成。", ())],
        ]
    )
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    workspacePath=str(workspace),
                    toolApprovalMode="yolo",
                    permissionRules=(
                        [
                            {
                                "scope": "conversation",
                                "toolName": "write_file",
                                "subject": "result.txt",
                                "matchType": "literal",
                                "decision": "ask",
                            }
                        ]
                        if pause == "approval"
                        else []
                    ),
                    messages=[
                        {
                            "role": "user",
                            "content": "运行 `pytest -q`，只有真正通过才完成。",
                        }
                    ],
                )
            )
        )
        if pause == "approval":
            pending = next(
                p for _, p in events if p.get("kind") == "approval_requested"
            )
            runtime.resolve_approval(
                "run-1",
                pending["approvalId"],
                ApprovalDecisionInternalIn(decision="approved"),
            )
            events = await collect_events(runtime.resume("run-1"))
        elif pause == "host":
            pending = next(
                p for _, p in events if p.get("kind") == "host_operation_requested"
            )
            result = {"ok": True, "status": "succeeded"}
            encoded = json.dumps(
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
                pending["operationId"],
                HostOperationResolutionInternalIn(
                    toolCallId="install",
                    status="succeeded",
                    result=result,
                    resultSha256=hashlib.sha256(encoded.encode()).hexdigest(),
                ),
            )
            events = await collect_events(runtime.resume("run-1"))
        ready = checkpoint(events)
        state = runtime._sessions["run-1"].loop
        assert (workspace / "result.txt").read_text() == "已修改"
        assert state.effect_revision == 1
        evidence = [
            item for item in ready["evidence"] if item["toolCallId"] == "verify-old"
        ]
        assert evidence and all(item["effectRevision"] == 0 for item in evidence)
        old_check = next(
            item for item in ready["requiredChecks"] if item["id"] == "verify-old"
        )
        assert old_check["status"] == "pending"
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
    finally:
        await runtime.close()


@pytest.mark.parametrize("preverify", [False, True])
async def test_fresh_native_validation_after_write_satisfies_current_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preverify: bool
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    test_file = workspace / "test_fixture.py"
    test_file.write_text("def test_result():\n    assert True\n")
    command = shlex.join(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--confcutdir",
            str(workspace),
            str(test_file),
        ]
    )
    write = ToolCallChunk(
        1 if preverify else 0,
        "write",
        "write_file",
        json.dumps({"path": "result.txt", "content": "新版本"}),
    )
    calls = [write]
    if preverify:
        calls.insert(
            0,
            ToolCallChunk(
                0,
                "old",
                "bash",
                json.dumps({"command": command, "runInBackground": True}),
            ),
        )
    rounds = [
        [AgentModelChunk("", tuple(calls))],
        command_round(command, "fresh"),
        [AgentModelChunk("验收完成。", ())],
    ]
    manager, _ = command_manager(tmp_path, monkeypatch)
    runtime, _, _ = runtime_with(rounds)
    runtime.commands = manager
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    workspacePath=str(workspace),
                    messages=[
                        {
                            "role": "user",
                            "content": f"运行 `{command}`，只有真正通过才完成。",
                        }
                    ],
                )
            )
        )
        ready = checkpoint(events)
        assert (workspace / "result.txt").read_text() == "新版本"
        assert runtime._sessions["run-1"].loop.effect_revision == 1
        assert all(check["status"] == "passed" for check in ready["requiredChecks"])
        assert any(
            item["toolCallId"] == "fresh"
            and item["effectRevision"] == 1
            and item["exitCode"] == 0
            for item in ready["evidence"]
        )
        if preverify:
            assert all(
                item["effectRevision"] == 0
                for item in ready["evidence"]
                if item["toolCallId"] == "old"
            )
        runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
        assert (await collect_events(runtime.resume("run-1")))[-1][1][
            "status"
        ] == "completed"
    finally:
        await runtime.close()


@pytest.mark.parametrize("answer_only", [False, True])
async def test_unknown_requirement_needs_user_decision_with_or_without_tool(
    answer_only: bool,
) -> None:
    rounds = [] if answer_only else [command_round("echo done", "echo")]
    rounds.append([AgentModelChunk("答复。", ())])
    runtime, _, _ = runtime_with(rounds)
    try:
        events = await collect_events(
            runtime.stream(
                request(messages=[{"role": "user", "content": "请检查结果符合设计。"}])
            )
        )
        ready = checkpoint(events)
        source = next(
            check for check in ready["requiredChecks"] if check["origin"] == "user"
        )
        assert source["kind"] == "user_confirmation" and source["status"] == "pending"
        assert not any(kind == "delta" for kind, _ in events)
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
        runtime.resolve_checkpoint(
            "run-1",
            ready["checkpointId"],
            decision(ready, evidence=user_confirmations(ready)),
        )
        assert (await collect_events(runtime.resume("run-1")))[-1][1][
            "status"
        ] == "completed"
    finally:
        await runtime.close()


@pytest.mark.parametrize("substitute", ["no_tool", "wrong_cwd", "shell_wrapper"])
async def test_literal_requirement_is_not_satisfied_by_unbound_execution(
    tmp_path: Path, substitute: str
) -> None:
    workspace = tmp_path / "workspace"
    (workspace / "other").mkdir(parents=True)
    rounds = []
    if substitute != "no_tool":
        rounds.append(
            file_tool_round(
                "bash",
                {
                    "command": (
                        "pytest -q"
                        if substitute == "wrong_cwd"
                        else "echo done; pytest -q"
                    ),
                    **({"cwd": "other"} if substitute == "wrong_cwd" else {}),
                },
                call_id="substitute",
            )
        )
    rounds.append([AgentModelChunk("pytest 通过。", ())])
    runtime, _, _ = runtime_with(rounds)
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    workspacePath=str(workspace),
                    messages=[
                        {
                            "role": "user",
                            "content": "运行 pytest -q，只有真正通过后才完成。",
                        }
                    ],
                )
            )
        )
        ready = checkpoint(events)
        source = next(
            check for check in ready["requiredChecks"] if check["origin"] == "user"
        )
        assert source["status"] == "pending"
        forged = {
            **user_confirmations(ready)[0],
            "source": "command_manager",
        }
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint(
                "run-1", ready["checkpointId"], decision(ready, evidence=[forged])
            )
        assert not any(kind == "delta" for kind, _ in events)
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    "user_text",
    [
        "执行",
        "Please execute.",
        "请运行 pytest -q，只有测试真正通过后才完成。",
        "Please run pytest -q and finish only after it passes.",
        "麻烦你帮我执行 pytest -q，确认成功后再答复。",
        "请你务必实际运行 pytest -q，并核对退出码。",
        "为了验证代码，请运行 pytest -q。",
        "能否帮我运行 pytest -q？只有真正通过才能完成。",
        "Could you please run pytest -q and verify the result?",
        "I need you to actually run pytest -q before reporting success.",
        "I'd like you to run pytest -q, then report the real result.",
        "Explain your approach. Then please run pytest -q and verify its exit code.",
        "先说明你的计划。然后请运行 pytest -q，只有测试通过才完成。",
        "先运行 pytest -q。完成后请报告实际退出码。",
        "Please execute `cd project && pytest -q`; "
        "don't claim success without a result.",
        "请运行 PYTEST_ADDOPTS=-q pytest | tee result.txt，只有实际通过才完成。",
        "运行 pytest -q && echo done。必须检查真实结果。",
    ],
)
async def test_explicit_execution_intent_cannot_complete_without_tools(
    user_text: str,
) -> None:
    runtime, gateway, commands = runtime_with(
        [[AgentModelChunk("pytest 全部通过，任务完成。", ())]]
    )
    try:
        events = await collect_events(
            runtime.stream(request(messages=[{"role": "user", "content": user_text}]))
        )
        assert events[-1][1]["status"] == "waiting_host"
        ready = checkpoint(events)
        requirements = [
            check for check in ready["requiredChecks"] if check["origin"] == "user"
        ]
        assert requirements and all(
            check["kind"] == "user_confirmation" and check["status"] == "pending"
            for check in requirements
        )
        assert not commands.bash_calls and len(gateway.messages) == 1
        assert not any(kind == "delta" for kind, _ in events)
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
        assert user_text not in json.dumps(ready, ensure_ascii=False)
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    "user_text",
    [
        pytest.param(
            "请帮我跑一下 pytest -q，必须真实通过后再报告。",
            id="reviewer-run-colloquial",
        ),
        pytest.param(
            "请测试这个项目的 pytest 用例，必须真实通过后再报告。",
            id="reviewer-test-project",
        ),
        pytest.param(
            "请把 pytest -q 跑一遍，只有测试通过后才完成。",
            id="reviewer-command-before-verb",
        ),
        pytest.param(
            "麻烦帮我把 pytest 用例实际跑完，等退出结果后再回复。",
            id="polite-complete-suite",
        ),
        pytest.param(
            "我要你把 pytest -q 测试走完，不能仅解释做法。",
            id="complete-not-explain",
        ),
        pytest.param(
            "请先把测试跑通，再给出最终答复。",
            id="pass-before-final-answer",
        ),
        pytest.param(
            "Please put pytest -q through a real execution "
            "before marking this complete.",
            id="english-real-execution",
        ),
        pytest.param(
            "Get the pytest suite passing, then report its real status.",
            id="english-obtain-result",
        ),
        pytest.param(
            "把这些检查真正做完，拿到结果后再结束。",
            id="unmapped-acceptance-work",
        ),
    ],
)
async def test_unclassified_execution_request_never_defaults_to_successful_answer(
    user_text: str,
) -> None:
    runtime, gateway, commands = runtime_with(
        [[AgentModelChunk("pytest 全部通过，所有验收已完成。", ())]]
    )
    try:
        events = await collect_events(
            runtime.stream(request(messages=[{"role": "user", "content": user_text}]))
        )
        assert events[-1][1]["status"] != "completed"
        assert not any(kind == "delta" for kind, _ in events)
        ready = checkpoint(events)
        assert any(
            check["origin"] == "user"
            and check["kind"] == "user_confirmation"
            and check["status"] == "pending"
            for check in ready["requiredChecks"]
        )
        assert not commands.bash_calls and len(gateway.messages) == 1
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint("run-1", ready["checkpointId"], decision(ready))
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    "user_text",
    [
        "如何运行 pytest -q？",
        "解释 pytest 错误：为什么这个测试失败？",
        "请给我运行 pytest 的命令，但不要执行。",
        "运行 pytest -q 的语法是什么？",
        "请解释运行 `pytest -q` 会做什么，不执行任何命令。",
        "How do I run pytest -q?",
        "Please explain this pytest error; do not run anything.",
        "Show me the command to run pytest, but don't execute it.",
        "Please run nothing; just explain the pytest options.",
        "Please give me a command without executing it.",
        "请不要运行 pytest，只解释输出。",
        "Please don't execute pytest; just describe its options.",
        "如何把 pytest 跑一遍？",
        "请解释 pytest 测试错误，不要真的跑测试。",
        "Please explain how to get pytest passing, without running anything.",
    ],
)
async def test_execution_advice_and_explicit_no_execution_remain_plain_answers(
    user_text: str,
) -> None:
    runtime, _, commands = runtime_with(
        [[AgentModelChunk("这是说明，不执行命令。", ())]]
    )
    try:
        events = await collect_events(
            runtime.stream(request(messages=[{"role": "user", "content": user_text}]))
        )
        assert events[-1][1]["status"] == "completed"
        assert [payload["delta"] for kind, payload in events if kind == "delta"] == [
            "这是说明，不执行命令。"
        ]
        assert not commands.bash_calls
        assert not any(
            payload.get("kind") == "_agent_readiness_requested" for _, payload in events
        )
    finally:
        await runtime.close()
