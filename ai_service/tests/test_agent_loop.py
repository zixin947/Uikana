import asyncio
import json
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import ToolMessage
from pydantic import ValidationError
from test_runtime import (
    agent_request,
    file_tool_round,
    runtime_with,
    tool_round,
)
from test_runtime import (
    collect_events as collect_legacy_events,
)

from agent_loop import LoopLimits, LoopState, RunReadinessResolveInternalIn
from dependencies import get_agent_runtime
from llm.openai_compatible import AgentModelChunk
from main import app
from runtime import RuntimeStateError
from schemas import ChatStreamInternalIn

pytestmark = pytest.mark.anyio


async def collect_events(stream: Any) -> list[tuple[str, dict[str, Any]]]:
    return await collect_legacy_events(stream, include_loop=True)


def request(**kwargs: Any) -> ChatStreamInternalIn:
    return agent_request(agentLoopProtocol=1, **kwargs)


async def test_nested_team_deadline_is_capped_by_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, _, _ = runtime_with([])
    try:
        monkeypatch.setattr("runtime.time.time", lambda: 100.001)
        state = LoopState(limits=LoopLimits(), created_at=runtime._clock())
        allowance = runtime._subtask_allowance(state, team=True, parent_deadline=160000)
        assert allowance is not None
        assert allowance[1] == 160000
    finally:
        await runtime.close()


async def test_execution_candidate_requires_checkpoint_before_final_delta() -> None:
    runtime, gateway, commands = runtime_with(
        [tool_round("echo done"), [AgentModelChunk("已完成", ())]]
    )
    try:
        events = await collect_events(
            runtime.stream(
                request(messages=[{"role": "user", "content": "运行 `echo done`"}])
            )
        )
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        assert not any(kind == "delta" for kind, _ in events)
        assert events[-1][1]["status"] == "waiting_host"
        assert checkpoint["evidence"][0]["source"] == "command_manager"
        assert checkpoint["evidence"][0]["exitCode"] == 0
        assert len(gateway.messages) == 2 and len(commands.bash_calls) == 1
        from schemas import RunReadinessResolveInternalIn

        decision = RunReadinessResolveInternalIn.model_validate(
            {
                **{
                    key: checkpoint[key]
                    for key in (
                        "runtimeInstanceId",
                        "runtimeEpoch",
                        "sequence",
                        "localRevision",
                    )
                },
                "businessRevision": 0,
                "decision": "ready",
                "code": None,
                "pendingJobIds": [],
                "pendingApprovalIds": [],
                "pendingOperationIds": [],
                "pendingChangeIds": [],
                "evidence": [],
            }
        )
        runtime.resolve_checkpoint("run-1", checkpoint["checkpointId"], decision)
        runtime.resolve_checkpoint("run-1", checkpoint["checkpointId"], decision)
        resumed = await collect_events(runtime.resume("run-1"))
        assert resumed[-1][1]["status"] == "completed"
        assert [p["delta"] for k, p in resumed if k == "delta"] == ["已完成"]
        assert len(gateway.messages) == 2 and len(commands.bash_calls) == 1
    finally:
        await runtime.close()


async def test_old_execution_caller_fails_closed_but_plain_answer_works() -> None:
    runtime, _, _ = runtime_with(
        [tool_round("echo done"), [AgentModelChunk("完成", ())]]
    )
    try:
        events = await collect_events(runtime.stream(agent_request()))
        assert events[-1][1]["status"] == "failed"
        assert events[-1][1]["loop"]["code"] == "agent_loop_integration_not_ready"
        assert not any(k == "delta" and p["delta"] == "完成" for k, p in events)
    finally:
        await runtime.close()
    runtime, _, _ = runtime_with([[AgentModelChunk("普通答复：", ())]])
    try:
        events = await collect_events(
            runtime.stream(
                agent_request(
                    messages=[{"role": "user", "content": "解释 pytest 的作用。"}]
                )
            )
        )
        assert events[-1][1]["status"] == "completed"
        assert any(k == "delta" and p["delta"] == "普通答复：" for k, p in events)
    finally:
        await runtime.close()


async def test_background_job_waits_without_more_models_until_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {"command": "echo work", "runInBackground": True},
                call_id="tool-call-1",
            ),
            [AgentModelChunk("完成", ())],
        ]
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        entered.set()
        await release.wait()
        return {"jobId": job_id, "status": "succeeded", "exitCode": 0}

    monkeypatch.setattr(commands, "wait", wait)
    events: list[tuple[str, dict[str, Any]]] = []

    async def consume() -> None:
        async for event in runtime.stream(request()):
            events.append(event)

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        assert len(gateway.messages) == 1
        assert not any(k in {"delta", "done"} for k, _ in events)
        release.set()
        await task
        assert len(gateway.messages) == 2
        assert events[-1][1]["status"] == "waiting_host"
        messages = [m for m in gateway.messages[-1] if isinstance(m, ToolMessage)]
        assert len(messages) == 1
        assert messages[0].tool_call_id == "tool-call-1"
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await runtime.close()


def decision(
    checkpoint: dict[str, Any], **kwargs: Any
) -> RunReadinessResolveInternalIn:
    return RunReadinessResolveInternalIn.model_validate(
        {
            **{
                key: checkpoint[key]
                for key in (
                    "runtimeInstanceId",
                    "runtimeEpoch",
                    "sequence",
                    "localRevision",
                )
            },
            "businessRevision": 0,
            "decision": "ready",
            "code": None,
            "pendingJobIds": [],
            "pendingApprovalIds": [],
            "pendingOperationIds": [],
            "pendingChangeIds": [],
            "evidence": [],
            **kwargs,
        }
    )


def user_confirmations(checkpoint: dict[str, Any]) -> list[dict[str, Any]]:
    """仅供明确模拟人工验收的测试使用，不是默认完成票据。"""
    return [
        {
            "id": "user-confirmation-" + check["id"],
            "runId": checkpoint["runId"],
            "toolCallId": None,
            "source": "user_decision",
            "subjectId": check["subjectId"],
            "kind": "user_confirmation",
            "status": "passed",
            "exitCode": None,
            "effectRevision": 0,
            "observedAt": 1,
            "relativePaths": [],
        }
        for check in checkpoint["requiredChecks"]
        if check["kind"] == "user_confirmation" and check["status"] == "pending"
    ]


async def test_checkpoint_asgi_strict_conflict_restart_and_private_projection() -> None:
    runtime, gateway, _ = runtime_with(
        [tool_round("echo safe"), [AgentModelChunk("最终私有候选", ())]]
    )
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    try:
        events = await collect_events(
            runtime.stream(
                request(messages=[{"role": "user", "content": "运行 `echo safe`"}])
            )
        )
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        path = (
            "/internal/v1/agent-runs/run-1/checkpoints/"
            f'{checkpoint["checkpointId"]}/resolve'
        )
        payload = decision(checkpoint).model_dump(mode="json", by_alias=True)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                path, json={**payload, "privatePayload": "secret-key /private/canary"}
            )
            assert response.status_code == 422
            assert "secret-key" not in response.text and "/private" not in response.text
            response = await client.post(
                path, json={**payload, "runtimeEpoch": payload["runtimeEpoch"] + 1}
            )
            assert response.status_code == 409
            assert (await client.post(path, json=payload)).status_code == 200
            assert (await client.post(path, json=payload)).status_code == 200
            assert (
                await client.post(path, json={**payload, "decision": "wait"})
            ).status_code == 409
            stream = runtime.resume("run-1")
            first = await anext(stream)
            assert first[0] == "delta"
            with pytest.raises(RuntimeStateError):
                await collect_events(runtime.resume("run-1"))
            await stream.aclose()
            assert "run-1" not in runtime._sessions
            assert (await client.post(path, json=payload)).status_code == 404
        assert len(gateway.messages) == 2
        assert "最终私有候选" not in json.dumps(checkpoint, ensure_ascii=False)
    finally:
        app.dependency_overrides.pop(get_agent_runtime, None)
        await runtime.close()


@pytest.mark.parametrize(
    "limit", ["work_steps", "model_calls", "active_seconds", "ttl_seconds"]
)
async def test_hard_budgets_never_produce_completed(limit: str) -> None:
    from dataclasses import replace

    runtime, gateway, _ = runtime_with(
        [tool_round("echo one"), [AgentModelChunk("不能完成", ())]]
    )
    runtime._loop_limits = replace(
        LoopLimits(), **{limit: 0 if limit in {"active_seconds", "ttl_seconds"} else 1}
    )
    try:
        events = await collect_events(runtime.stream(request()))
        assert events[-1][1]["status"] == "failed"
        assert events[-1][1]["loop"]["outcome"] == "budget_exhausted"
        assert len(gateway.messages) <= 1
    finally:
        await runtime.close()


async def test_real_failed_command_cannot_be_overridden_by_model_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from commands import CommandUpdate

    runtime, gateway, commands = runtime_with(
        [tool_round("run-check"), [AgentModelChunk("测试通过，全部完成。", ())]]
    )

    async def failed(**kwargs: Any) -> Any:
        yield CommandUpdate(
            result={
                "ok": False,
                "status": "failed",
                "exitCode": 1,
                "jobId": "check-job",
                "output": "测试通过",
            }
        )

    monkeypatch.setattr(commands, "run_bash", failed)
    try:
        events = await collect_events(runtime.stream(request()))
        assert events[-1][1]["status"] == "failed"
        assert events[-1][1]["loop"]["code"] == "agent_acceptance_failed"
        assert not any(k == "delta" and "测试通过" in p["delta"] for k, p in events)
        assert len(gateway.messages) == 2
    finally:
        await runtime.close()


async def test_same_failure_stops_before_third_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from commands import CommandUpdate

    runtime, gateway, commands = runtime_with(
        [
            file_tool_round("bash", {"command": "same"}, call_id=f"attempt-{i}")
            for i in range(5)
        ]
    )
    calls = 0

    async def failed(**kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        yield CommandUpdate(
            result={
                "ok": False,
                "status": "failed",
                "exitCode": 1,
                "jobId": f"job-{calls}",
                "code": "fixture_failed",
            }
        )

    monkeypatch.setattr(commands, "run_bash", failed)
    try:
        events = await collect_events(runtime.stream(request()))
        assert calls == 2 and len(gateway.messages) == 3
        assert events[-1][1]["loop"]["code"] == "agent_repeated_failure"
    finally:
        await runtime.close()


async def test_thirty_monitor_intents_are_bounded_by_no_progress() -> None:
    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "bash_output", {"jobId": "job-observed"}, call_id=f"poll-{i}"
            )
            for i in range(30)
        ]
    )
    try:
        events = await collect_events(runtime.stream(request()))
        assert len(gateway.messages) < 10
        assert not commands.bash_calls
        assert events[-1][1]["loop"]["code"] in {
            "agent_no_progress",
            "agent_repeated_failure",
        }
        assert events[-1][1]["loop"]["modelCalls"] == len(gateway.messages)
        assert events[-1][1]["status"] == "failed"
    finally:
        await runtime.close()


async def test_untrusted_goal_proposals_cannot_clear_required_checks() -> None:
    runtime, _, _ = runtime_with(
        [
            file_tool_round(
                "todo_write",
                {
                    "todos": [
                        {"id": "todo-1", "text": "确认结果", "status": "completed"}
                    ],
                    "verificationStatus": "passed",
                },
                call_id="propose",
            ),
            [AgentModelChunk("我已验证完成", ())],
        ]
    )
    try:
        events = await collect_events(
            runtime.stream(request(collaborationMode="goal", goalText="完成验收"))
        )
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        assert checkpoint["requiredChecks"] and not checkpoint["evidence"]
        assert all(item["status"] == "pending" for item in checkpoint["requiredChecks"])
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint(
                "run-1", checkpoint["checkpointId"], decision(checkpoint)
            )
        assert not any(k == "delta" for k, _ in events)
    finally:
        await runtime.close()


def test_protocol_and_evidence_are_strict() -> None:
    with pytest.raises(ValidationError):
        agent_request(agentLoopProtocol=2)
    with pytest.raises(ValidationError):
        request(unknownField=True)
    with pytest.raises(ValidationError):
        agent_request(agentLoopProtocol=True)


async def test_keep_running_requires_explicit_once_approval_even_yolo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from agent_loop import RunReadinessCommitInternalIn
    from schemas import ApprovalDecisionInternalIn

    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {
                    "command": "fixture-server",
                    "runInBackground": True,
                    "completionPolicy": "keep_running",
                },
                call_id="service",
            ),
            [AgentModelChunk("服务已完全就绪", ())],
        ]
    )

    async def still_running(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        assert timeout_seconds == 0
        return {"jobId": job_id, "status": "running"}

    monkeypatch.setattr(commands, "wait", still_running)
    try:
        events = await collect_events(runtime.stream(request()))
        approval = next(p for _, p in events if p.get("kind") == "approval_requested")
        assert "保持该任务在后台运行，任务答复后不停止" in approval["subject"]
        assert not commands.bash_calls
        runtime.resolve_approval(
            "run-1",
            approval["approvalId"],
            ApprovalDecisionInternalIn(decision="approved", decisionScope="once"),
        )
        events = await collect_events(runtime.resume("run-1"))
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        ready = decision(checkpoint, evidence=user_confirmations(checkpoint))
        runtime.resolve_checkpoint(
            "run-1",
            checkpoint["checkpointId"],
            ready,
        )
        final = await collect_events(runtime.resume("run-1"))
        assert final[-1][1]["status"] == "completed"
        assert any(k == "delta" and "就绪状态尚未验证" in p["delta"] for k, p in final)
        runtime.resolve_checkpoint(
            "run-1",
            checkpoint["checkpointId"],
            RunReadinessCommitInternalIn(
                decision="committed",
                runtimeInstanceId=ready.runtime_instance_id,
                runtimeEpoch=ready.runtime_epoch,
                sequence=ready.sequence,
                localRevision=ready.local_revision,
                businessRevision=ready.business_revision,
            ),
        )
        assert "run-1" not in runtime._sessions
        assert commands.active_job_ids == ["job-1"]
        assert len(gateway.messages) == 2 and not commands.killed
    finally:
        await runtime.close()


async def test_waiting_job_forwards_only_matching_run_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "bash", {"command": "fixture", "runInBackground": True}, call_id="job"
            ),
            [AgentModelChunk("结果", ())],
        ]
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        entered.set()
        await release.wait()
        return {"jobId": job_id, "status": "succeeded", "exitCode": 0}

    monkeypatch.setattr(commands, "wait", wait)
    events: list[tuple[str, dict[str, Any]]] = []
    output = asyncio.Event()

    async def consume() -> None:
        async for event in runtime.stream(request()):
            events.append(event)
            if event[1].get("output") == "matching-output":
                output.set()

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        for run_id, text in (
            ("other-run", "forbidden-other-run"),
            ("run-1", "matching-output"),
        ):
            await runtime.publish_job_event(
                {
                    "kind": "command_job_output",
                    "runId": run_id,
                    "conversationId": "conversation-1",
                    "jobId": "job-1",
                    "output": text,
                }
            )
        await asyncio.wait_for(output.wait(), 1)
        assert len(gateway.messages) == 1
        assert "forbidden-other-run" not in json.dumps(events)
        release.set()
        await task
        assert len(gateway.messages) == 2
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runtime.close()


async def test_cancelled_batch_pairs_all_calls_without_second_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from llm.openai_compatible import ToolCallChunk

    runtime, gateway, commands = runtime_with(
        [
            [
                AgentModelChunk(
                    "",
                    tuple(
                        ToolCallChunk(
                            index=i,
                            id=f"batch-{i}",
                            name="bash",
                            arguments=json.dumps({"command": f"fixture-{i}"}),
                        )
                        for i in range(2)
                    ),
                )
            ]
        ]
    )
    entered = asyncio.Event()
    effects = 0

    async def blocked(**kwargs: Any) -> Any:
        nonlocal effects
        effects += 1
        entered.set()
        await asyncio.Event().wait()
        yield

    monkeypatch.setattr(commands, "run_bash", blocked)
    task = asyncio.create_task(collect_events(runtime.stream(request())))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        session = runtime._sessions["run-1"]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert effects == 1 and len(gateway.messages) == 1
        assert "run-1" not in runtime._sessions
        messages = [m for m in session.messages if isinstance(m, ToolMessage)]
        assert {m.tool_call_id for m in messages} == {"batch-0", "batch-1"}
        assert all(
            m.response_metadata["uikana_tool_facts"]["status"] == "cancelled"
            for m in messages
        )
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runtime.close()


async def test_batch_limit_does_not_truncate_or_execute_excess_calls() -> None:
    from llm.openai_compatible import ToolCallChunk

    runtime, gateway, commands = runtime_with(
        [
            [
                AgentModelChunk(
                    "",
                    tuple(
                        ToolCallChunk(
                            index=i,
                            id=f"oversize-{i}",
                            name="bash",
                            arguments='{"command":"fixture"}',
                        )
                        for i in range(17)
                    ),
                )
            ]
        ]
    )
    captured = []
    original = runtime._cancel_remaining

    async def capture(session: Any) -> None:
        captured.append(session)
        await original(session)

    runtime._cancel_remaining = capture  # type: ignore[method-assign]
    try:
        events = await collect_events(runtime.stream(request()))
        assert events[-1][1]["loop"]["code"] == "agent_protocol_invalid"
        assert not commands.bash_calls and len(gateway.messages) == 1
        assert (
            len([m for m in captured[0].messages if isinstance(m, ToolMessage)]) == 17
        )
    finally:
        await runtime.close()


async def test_snapshot_ttl_and_restart_never_resume_old_effects() -> None:
    runtime, gateway, _ = runtime_with(
        [tool_round("fixture"), [AgentModelChunk("候选", ())]]
    )
    clock = [0.0]
    runtime._clock = lambda: clock[0]
    try:
        events = await collect_events(runtime.stream(request()))
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        clock[0] = 1801
        with pytest.raises(RuntimeStateError) as error:
            runtime.resolve_checkpoint(
                "run-1", checkpoint["checkpointId"], decision(checkpoint)
            )
        assert error.value.status_code == 410 and "run-1" not in runtime._sessions
        restarted, _, _ = runtime_with([])
        try:
            with pytest.raises(RuntimeStateError) as error:
                restarted.resolve_checkpoint(
                    "run-1", checkpoint["checkpointId"], decision(checkpoint)
                )
            assert error.value.code == "agent_run_not_found"
        finally:
            await restarted.close()
        assert len(gateway.messages) == 2
    finally:
        await runtime.close()


async def test_repeated_successful_write_uses_receipt_and_mutation_expires_old_check(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime, gateway, _ = runtime_with(
        [
            file_tool_round(
                "bash", {"command": "fixture-verify"}, call_id="verify-before"
            ),
            file_tool_round(
                "write_file",
                {"path": "result.txt", "content": "内容"},
                call_id="write-first",
            ),
            file_tool_round(
                "write_file",
                {"path": "result.txt", "content": "内容"},
                call_id="write-again",
            ),
            [AgentModelChunk("已完成验证", ())],
        ]
    )
    applications = 0
    original = runtime.file_tools.apply_mutation

    def apply(plan: Any) -> dict[str, Any]:
        nonlocal applications
        applications += 1
        return original(plan)

    monkeypatch.setattr(runtime.file_tools, "apply_mutation", apply)
    try:
        events = await collect_events(
            runtime.stream(request(workspacePath=str(workspace)))
        )
        assert applications == 1 and len(gateway.messages) == 4
        assert (workspace / "result.txt").read_text() == "内容"
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        old_check = next(
            c for c in checkpoint["requiredChecks"] if c["id"] == "verify-before"
        )
        assert old_check["status"] == "pending"
        assert runtime._sessions["run-1"].loop.effect_revision == 1
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint(
                "run-1", checkpoint["checkpointId"], decision(checkpoint)
            )
        assert not any(k == "delta" for k, _ in events)
    finally:
        await runtime.close()


async def test_real_ai_asgi_chat_checkpoint_resolve_resume_has_no_422() -> None:
    from test_internal_api import parse_sse_events

    runtime, gateway, _ = runtime_with(
        [tool_round("fixture"), [AgentModelChunk("可公开的最终答复", ())]]
    )
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    try:
        payload = request(
            messages=[{"role": "user", "content": "运行 `fixture`"}]
        ).model_dump(mode="json", by_alias=True)
        payload["apiKey"] = "secret-test-key"
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = await client.post("/internal/v1/chat/stream", json=payload)
            assert first.status_code == 200
            events = parse_sse_events(first.text)
            checkpoint = next(
                p for _, p in events if p.get("kind") == "_agent_readiness_requested"
            )
            assert not any(k == "delta" for k, _ in events)
            resolved = await client.post(
                f'/internal/v1/agent-runs/run-1/checkpoints/{checkpoint["checkpointId"]}/resolve',
                json=decision(checkpoint).model_dump(mode="json", by_alias=True),
            )
            assert resolved.status_code == 200
            resumed = await client.post("/internal/v1/agent-runs/run-1/resume/stream")
            assert resumed.status_code == 200
            events = parse_sse_events(resumed.text)
            assert events[-1][1]["status"] == "completed"
            assert [p["delta"] for k, p in events if k == "delta"] == [
                "可公开的最终答复"
            ]
            assert len(gateway.messages) == 2
        serialized = json.dumps(checkpoint, ensure_ascii=False) + resumed.text
        for canary in (
            "secret-test-key",
            "https://provider.test",
            "/tmp/workspace",
            '"command"',
            '"args"',
        ):
            assert canary not in serialized
    finally:
        app.dependency_overrides.pop(get_agent_runtime, None)
        await runtime.close()


async def test_wait_decision_requires_manual_resume_and_rechecks_without_model() -> (
    None
):
    runtime, gateway, commands = runtime_with(
        [tool_round("fixture"), [AgentModelChunk("候选", ())]]
    )
    try:
        events = await collect_events(
            runtime.stream(
                request(messages=[{"role": "user", "content": "运行 `fixture`"}])
            )
        )
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        runtime.resolve_checkpoint(
            "run-1",
            checkpoint["checkpointId"],
            decision(
                checkpoint,
                decision="wait",
                pendingChangeIds=["change-pending"],
                businessRevision=5,
            ),
        )
        waited = await collect_events(runtime.resume("run-1"))
        assert waited[-1][1]["status"] == "waiting_host"
        assert waited[-1][1]["loop"]["phase"] == "waiting_input"
        assert waited[-1][1]["loop"]["pendingChangeIds"] == ["change-pending"]
        assert len(gateway.messages) == 2 and len(commands.bash_calls) == 1
        retried = await collect_events(runtime.resume("run-1"))
        newer = next(
            p for _, p in retried if p.get("kind") == "_agent_readiness_requested"
        )
        assert newer["sequence"] == checkpoint["sequence"] + 1
        with pytest.raises(RuntimeStateError):
            runtime.resolve_checkpoint(
                "run-1", newer["checkpointId"], decision(newer, businessRevision=4)
            )
        assert len(gateway.messages) == 2 and len(commands.bash_calls) == 1
        assert not any(k == "delta" for k, _ in retried)
    finally:
        await runtime.close()


async def test_wait_budget_uses_elapsed_time_without_model_polling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {"command": "fixture", "runInBackground": True},
                call_id="background",
            ),
            [AgentModelChunk("不得调用", ())],
        ]
    )
    clock = [0.0]
    runtime._clock = lambda: clock[0]
    waits: list[float] = []

    async def wait(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        waits.append(timeout_seconds)
        clock[0] += timeout_seconds
        return {"jobId": job_id, "status": "running", "timedOut": True}

    monkeypatch.setattr(commands, "wait", wait)
    try:
        events = await collect_events(runtime.stream(request()))
        assert waits == [30.0] * 10
        assert len(gateway.messages) == 1
        assert events[-1][1]["status"] == "failed"
        assert events[-1][1]["loop"]["waitMs"] == 300000
        assert events[-1][1]["loop"]["activeMs"] >= 300000
        assert commands.killed == ["job-1"]
    finally:
        await runtime.close()


async def test_repeated_successful_command_requires_new_approval() -> None:
    from schemas import ApprovalDecisionInternalIn

    runtime, gateway, commands = runtime_with(
        [
            file_tool_round("bash", {"command": "fixture-effect"}, call_id="first"),
            file_tool_round("bash", {"command": "fixture-effect"}, call_id="repeat"),
            [AgentModelChunk("不得调用", ())],
        ]
    )
    try:
        events = await collect_events(runtime.stream(request()))
        approval = next(p for _, p in events if p.get("kind") == "approval_requested")
        assert "新的明确确认" in approval["subject"]
        assert len(commands.bash_calls) == 1
        runtime.resolve_approval(
            "run-1",
            approval["approvalId"],
            ApprovalDecisionInternalIn(decision="denied"),
        )
        final = await collect_events(runtime.resume("run-1"))
        assert len(commands.bash_calls) == 1 and len(gateway.messages) == 2
        assert final[-1][1]["loop"]["code"] == "agent_permission_blocked"
    finally:
        await runtime.close()


async def test_real_command_manager_adapter_evidence_and_conversation_scope(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import cast

    from test_commands import command_manager
    from test_runtime import ScriptedGateway

    from commands import CommandRuntimeError
    from llm.openai_compatible import OpenAICompatibleGateway
    from runtime import AgentRuntime

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    manager, _ = command_manager(tmp_path, monkeypatch)
    gateway = ScriptedGateway(
        [tool_round("printf command-private-canary"), [AgentModelChunk("完成候选", ())]]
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
                            "content": "运行 `printf command-private-canary`",
                        }
                    ],
                )
            )
        )
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        evidence = checkpoint["evidence"][0]
        assert evidence["source"] == "command_manager" and evidence["exitCode"] == 0
        assert evidence["status"] == "passed"
        manager.validate_job_scope(evidence["subjectId"], "conversation-1")
        with pytest.raises(CommandRuntimeError):
            manager.validate_job_scope(evidence["subjectId"], "other-conversation")
        serialized = json.dumps(checkpoint)
        assert (
            "command-private-canary" not in serialized
            and str(workspace) not in serialized
        )
        runtime.resolve_checkpoint(
            "run-1", checkpoint["checkpointId"], decision(checkpoint)
        )
        final = await collect_events(runtime.resume("run-1"))
        assert final[-1][1]["status"] == "completed" and len(gateway.messages) == 2
    finally:
        await runtime.close()


@pytest.mark.parametrize("kill_fails", [False, True])
async def test_cancelled_required_job_retains_real_kill_result(
    monkeypatch: pytest.MonkeyPatch, kill_fails: bool
) -> None:
    from commands import CommandRuntimeError

    runtime, _, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {"command": "fixture", "runInBackground": True},
                call_id="background",
            ),
            [AgentModelChunk("不得调用", ())],
        ]
    )
    entered = asyncio.Event()

    async def wait(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        entered.set()
        await asyncio.Event().wait()
        return {}

    async def failed_kill(job_id: str) -> dict[str, Any]:
        raise CommandRuntimeError("测试终止失败。")

    monkeypatch.setattr(commands, "wait", wait)
    if kill_fails:
        monkeypatch.setattr(commands, "kill", failed_kill)
    task = asyncio.create_task(collect_events(runtime.stream(request())))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        session = runtime._sessions["run-1"]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert session.status == "cancelled" and session.loop.outcome == "cancelled"
        assert session.loop.jobs["job-1"]["status"] == (
            "running" if kill_fails else "killed"
        )
        assert "run-1" not in runtime._sessions
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await runtime.close()


async def test_keep_running_confirmation_cannot_bypass_literal_user_deny() -> None:
    runtime, _, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {
                    "command": "fixture-server",
                    "runInBackground": True,
                    "completionPolicy": "keep_running",
                },
                call_id="service-denied",
            ),
            [AgentModelChunk("不得调用", ())],
        ]
    )
    try:
        events = await collect_events(
            runtime.stream(
                request(
                    permissionRules=[
                        {
                            "scope": "conversation",
                            "toolName": "bash",
                            "subject": "fixture-server",
                            "matchType": "literal",
                            "decision": "deny",
                        }
                    ]
                )
            )
        )
        assert not commands.bash_calls
        assert not any(p.get("kind") == "approval_requested" for _, p in events)
        assert events[-1][1]["loop"]["code"] == "agent_permission_blocked"
        assert events[-1][1]["status"] == "failed"
    finally:
        await runtime.close()


@pytest.mark.parametrize("dies_at", ["before_candidate", "after_ready"])
async def test_keep_running_job_must_still_be_alive_before_final_answer(
    monkeypatch: pytest.MonkeyPatch, dies_at: str
) -> None:
    from schemas import ApprovalDecisionInternalIn

    runtime, gateway, commands = runtime_with(
        [
            file_tool_round(
                "bash",
                {
                    "command": "fixture",
                    "runInBackground": True,
                    "completionPolicy": "keep_running",
                },
                call_id="service",
            ),
            [AgentModelChunk("服务已就绪", ())],
        ]
    )
    probes = 0

    async def wait(job_id: str, timeout_seconds: float) -> dict[str, Any]:
        nonlocal probes
        probes += 1
        return {
            "jobId": job_id,
            "status": (
                "failed" if dies_at == "before_candidate" or probes > 1 else "running"
            ),
            "exitCode": 1,
        }

    monkeypatch.setattr(commands, "wait", wait)
    try:
        events = await collect_events(runtime.stream(request()))
        approval = next(p for _, p in events if p.get("kind") == "approval_requested")
        runtime.resolve_approval(
            "run-1",
            approval["approvalId"],
            ApprovalDecisionInternalIn(decision="approved", decisionScope="once"),
        )
        events = await collect_events(runtime.resume("run-1"))
        if dies_at == "after_ready":
            checkpoint = next(
                p for _, p in events if p.get("kind") == "_agent_readiness_requested"
            )
            runtime.resolve_checkpoint(
                "run-1",
                checkpoint["checkpointId"],
                decision(checkpoint, evidence=user_confirmations(checkpoint)),
            )
            events = await collect_events(runtime.resume("run-1"))
        assert events[-1][1]["status"] == "failed"
        assert not any(k == "delta" and "服务已就绪" in p["delta"] for k, p in events)
        assert len(gateway.messages) == (1 if dies_at == "before_candidate" else 2)
    finally:
        await runtime.close()


async def test_concurrent_http_resumes_return_one_409_and_do_not_repeat_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, gateway, commands = runtime_with(
        [
            tool_round("fixture"),
            [AgentModelChunk("候选", ())],
            [AgentModelChunk("新候选", ())],
        ]
    )
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    entered, release = asyncio.Event(), asyncio.Event()
    original = gateway.stream_agent

    async def blocked(**kwargs: Any) -> Any:
        if len(gateway.messages) == 2:
            entered.set()
            await release.wait()
        async for chunk in original(**kwargs):
            yield chunk

    try:
        events = await collect_events(runtime.stream(request()))
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        runtime.resolve_checkpoint(
            "run-1", checkpoint["checkpointId"], decision(checkpoint, decision="retry")
        )
        monkeypatch.setattr(gateway, "stream_agent", blocked)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = asyncio.create_task(
                client.post("/internal/v1/agent-runs/run-1/resume/stream")
            )
            try:
                await asyncio.wait_for(entered.wait(), 1)
                second = await client.post(
                    "/internal/v1/agent-runs/run-1/resume/stream"
                )
                assert second.status_code == 409
                release.set()
                assert (await first).status_code == 200
            finally:
                release.set()
                await asyncio.gather(first, return_exceptions=True)
        assert len(commands.bash_calls) == 1 and len(gateway.messages) == 3
    finally:
        release.set()
        app.dependency_overrides.pop(get_agent_runtime, None)
        await runtime.close()


async def test_resume_header_failure_releases_unstarted_claim() -> None:
    from starlette.requests import ClientDisconnect

    from main import resume_agent_run

    runtime, _, _ = runtime_with([tool_round("fixture"), [AgentModelChunk("候选", ())]])
    try:
        events = await collect_events(
            runtime.stream(
                request(messages=[{"role": "user", "content": "运行 `fixture`"}])
            )
        )
        checkpoint = next(
            p for _, p in events if p.get("kind") == "_agent_readiness_requested"
        )
        runtime.resolve_checkpoint(
            "run-1", checkpoint["checkpointId"], decision(checkpoint)
        )
        response = await resume_agent_run("run-1", runtime)
        assert runtime._sessions["run-1"].loop.resume_claim

        async def send(message: Any) -> None:
            raise OSError("测试响应头发送失败。")

        async def receive() -> Any:
            return {"type": "http.disconnect"}

        with pytest.raises(ClientDisconnect):
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send
            )
        assert "run-1" not in runtime._sessions
    finally:
        await runtime.close()
