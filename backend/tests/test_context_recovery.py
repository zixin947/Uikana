import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from app.schemas.agent_operations import AgentOperationPrivateIn
from app.schemas.context_compression import ContextCompressionCreateIn
from app.schemas.conversations import ConversationUpdateIn, PlanDecisionIn
from app.services.agent_operations import AgentOperationService
from app.services.ai_client import AiServiceError
from app.services.chat_history import ChatHistoryService
from app.services.context_compression import (
    ContextCompressionRecoveryWorker,
    ContextCompressionService,
    record_context_stage_change,
)
from app.services.settings import SettingsFile, SettingsService
from app.store import LocalStore, StoreTransactionCommitError, now_ms
from tests.test_context_compression import (
    CompressionAi,
    MemoryApiKeyStore,
    seed_messages,
)

pytestmark = pytest.mark.anyio


def service(store: LocalStore, ai: CompressionAi) -> ContextCompressionService:
    return ContextCompressionService(
        store,
        ai,
        SettingsService(
            store.data_dir / "settings.json",
            MemoryApiKeyStore(),
            SettingsFile(baseUrl="https://model.invalid/v1", model="test-model"),
        ),
    )


def conversation(store: LocalStore) -> dict[str, Any]:
    return store.read_items("conversations/index.json")[0]


async def claim(svc: ContextCompressionService) -> dict[str, Any]:
    return await svc._claim_manual(
        "conv",
        ContextCompressionCreateIn(requestId=uuid4(), expectedSettingsRevision=1),
    )


async def test_real_plan_confirmation_100_repeats_one_stage(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    history = ChatHistoryService(local_store)
    plan = await history.create_plan(
        "conv", content_markdown="确认后执行", source_message_id=None
    )
    for _ in range(100):
        await history.decide_plan("conv", plan.id, PlanDecisionIn(decision="start"))
    assert conversation(local_store)["context_stage_sequence"] == 1
    assert conversation(local_store)["pending_compression_reason"] == "plan_execution"
    events = local_store.read_jsonl("context-compression/events.jsonl")
    assert len([e for e in events if e["kind"] == "stage_pending"]) == 1


async def test_goal_and_todo_state_changes_not_repeated_state(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    history = ChatHistoryService(local_store)
    await history.update_conversation(
        "conv", ConversationUpdateIn(goalText="完成任务", goalStatus="running")
    )
    await history.persist_goal_state(
        "conv", {"todos": [{"id": "todo-1", "text": "验证", "status": "pending"}]}
    )
    before = conversation(local_store).get("context_stage_sequence", 0)
    for _ in range(100):
        await history.persist_goal_state(
            "conv",
            {"todos": [{"id": "todo-1", "text": "验证", "status": "completed"}]},
        )
    assert conversation(local_store)["context_stage_sequence"] == before + 1
    for _ in range(100):
        await history.set_goal_status("conv", "completed")
    assert conversation(local_store)["context_stage_sequence"] == before + 2


async def test_operation_busy_and_long_terminal_stage(local_store: LocalStore) -> None:
    await seed_messages(local_store)
    operations = AgentOperationService(local_store)
    operation = await operations.request(
        AgentOperationPrivateIn(
            operationId=uuid4(),
            idempotencyKey="long-operation",
            runId=uuid4(),
            conversationId="conv",
            operationType="mcp_register",
            toolCallId="call",
            payload={},
        )
    )
    assert ContextCompressionService(local_store)._busy("conv")
    async with local_store.transaction():
        records = local_store.read_items("agent/operations/index.json")
        records[0]["createdAt"] = now_ms() - 31_000
        local_store.write_items("agent/operations/index.json", records)
    for _ in range(100):
        await operations.transition(operation.id, "succeeded")
    assert conversation(local_store)["context_stage_sequence"] == 1
    assert not ContextCompressionService(local_store)._busy("conv")


async def test_stage_arriving_during_compact_is_not_consumed(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    history = ChatHistoryService(local_store)
    plan = await history.create_plan(
        "conv", content_markdown="开始", source_message_id=None
    )
    await history.decide_plan("conv", plan.id, PlanDecisionIn(decision="start"))
    entered, release = asyncio.Event(), asyncio.Event()

    class BarrierAi(CompressionAi):
        async def compact_context(self, payload: dict[str, Any]) -> Any:
            entered.set()
            await release.wait()
            return await super().compact_context(payload)

    svc = service(local_store, BarrierAi())
    task = asyncio.create_task(
        svc.create_manual(
            "conv",
            ContextCompressionCreateIn(requestId=uuid4(), expectedSettingsRevision=1),
        )
    )
    await entered.wait()
    await history.decide_plan("conv", plan.id, PlanDecisionIn(decision="revise"))
    await history.decide_plan("conv", plan.id, PlanDecisionIn(decision="start"))
    release.set()
    assert (await task).status == "succeeded"
    current = conversation(local_store)
    assert current["context_stage_sequence"] == 2
    assert current["context_stage_consumed_sequence"] == 1
    assert current["pending_compression_reason"] == "plan_execution"


async def test_claim_rechecks_busy_before_running(local_store: LocalStore) -> None:
    await seed_messages(local_store)
    svc = service(local_store, CompressionAi())
    record = await claim(svc)
    async with local_store.transaction():
        local_store.write_items(
            "agent/runs/index.json",
            [{"id": "run", "conversation_id": "conv", "status": "waiting_host"}],
        )
    running = await svc._begin_running("conv", record["id"])
    assert running["status"] == "queued"
    assert running.get("attempt_count", 0) == 0


async def test_recovery_worker_preserves_identity_and_publishes_once(
    local_store: LocalStore,
) -> None:
    from app.services.context_compression import ContextCompressionRecoveryWorker

    await seed_messages(local_store)

    class HealthyAi(CompressionAi):
        async def get_runtime_health(self) -> dict[str, Any]:
            return {"activeRunIds": []}

    ai = HealthyAi()
    svc = service(local_store, ai)
    original = await claim(svc)
    await svc.initialize()
    async with local_store.transaction():
        records = local_store.read_items("context-compression/index.json")
        records[0]["next_attempt_at"] = 0
        local_store.write_items("context-compression/index.json", records)
    worker = ContextCompressionRecoveryWorker(svc)
    await worker.run_once()
    await worker.run_once()
    current = local_store.read_items("context-compression/index.json")[0]
    assert current["id"] == original["id"]
    assert current["request_id"] == original["request_id"]
    assert current["source_sha256"] == original["source_sha256"]
    assert current["status"] == "succeeded"
    assert len(await svc.context_events("conv")) == 1
    assert len(ai.compact_calls) == 1


class HealthyAi(CompressionAi):
    async def get_runtime_health(self) -> dict[str, Any]:
        return {"activeRunIds": []}


async def make_due(store: LocalStore) -> None:
    async with store.transaction():
        records = store.read_items("context-compression/index.json")
        for record in records:
            record["next_attempt_at"] = 0
        store.write_items("context-compression/index.json", records)


async def test_recovery_three_attempts_durable_backoff_and_no_hot_retry(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = HealthyAi(fail_compact_after=0)
    svc = service(local_store, ai)
    original = await claim(svc)
    worker = ContextCompressionRecoveryWorker(svc)
    for attempt, delay in [(1, 30_000), (2, 120_000), (3, 120_000)]:
        before = now_ms()
        await worker.run_once()
        row = local_store.read_items("context-compression/index.json")[0]
        assert row["attempt_count"] == attempt
        assert row["next_attempt_at"] >= before + delay
        assert row["request_id"] == original["request_id"]
        assert row["status"] == ("failed" if attempt == 3 else "queued")
        await svc.initialize()
        await worker.run_once()
        assert len(ai.compact_calls) == attempt
        await make_due(local_store)
    await worker.run_once()
    assert len(ai.compact_calls) == 3
    assert await svc.context_events("conv") == []
    assert conversation(local_store).get("active_context_snapshot_id") is None


async def test_unhealthy_and_busy_do_not_consume_attempts(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)

    class UnhealthyAi(HealthyAi):
        health_calls = 0

        async def get_runtime_health(self) -> dict[str, Any]:
            self.health_calls += 1
            return {}

    ai = UnhealthyAi()
    svc = service(local_store, ai)
    await claim(svc)
    worker = ContextCompressionRecoveryWorker(svc)
    for _ in range(100):
        await worker.run_once()
    assert ai.health_calls == 1
    assert (
        local_store.read_items("context-compression/index.json")[0]["attempt_count"]
        == 0
    )
    async with local_store.transaction():
        local_store.write_items(
            "agent/operations/index.json",
            [{"id": "op", "conversationId": "conv", "status": "running"}],
        )
    healthy = HealthyAi()
    await ContextCompressionRecoveryWorker(service(local_store, healthy)).run_once()
    assert not healthy.compact_calls
    assert (
        local_store.read_items("context-compression/index.json")[0]["attempt_count"]
        == 0
    )


async def test_hundred_queued_tasks_have_twenty_candidates_one_executor(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    entered, release = asyncio.Event(), asyncio.Event()

    class BlockingAi(HealthyAi):
        active = 0
        maximum = 0

        async def compact_context(self, payload: dict[str, Any]) -> Any:
            self.active += 1
            self.maximum = max(self.maximum, self.active)
            entered.set()
            await release.wait()
            result = await super().compact_context(payload)
            self.active -= 1
            return result

    ai = BlockingAi()
    svc = service(local_store, ai)
    template = await claim(svc)
    original_conversation = conversation(local_store)
    original_messages = local_store.read_jsonl(
        f"conversations/{local_store.opaque_component('conv')}/messages.jsonl"
    )
    async with local_store.transaction():
        conversations = []
        records = []
        for index in range(100):
            cid = f"conv-{index:03}"
            conversations.append({**original_conversation, "id": cid})
            records.append(
                {
                    **template,
                    "id": f"ctxc_{index:03}",
                    "conversation_id": cid,
                    "request_id": str(uuid4()),
                }
            )
            local_store._rewrite_jsonl(
                f"conversations/{local_store.opaque_component(cid)}/messages.jsonl",
                original_messages,
            )
        local_store.write_items("conversations/index.json", conversations)
        local_store.write_items("context-compression/index.json", records)
    worker = ContextCompressionRecoveryWorker(svc)
    assert len(await worker.candidates()) == 20
    execution = asyncio.create_task(worker.run_once())
    await entered.wait()
    await ContextCompressionRecoveryWorker(service(local_store, ai)).run_once()
    assert ai.maximum == 1
    release.set()
    await execution
    rows = local_store.read_items("context-compression/index.json")
    assert sum(row["status"] == "succeeded" for row in rows) == 20
    assert len(ai.compact_calls) == 20
    assert len(await worker.candidates()) == 20


async def test_shutdown_cancels_http_and_fences_late_success(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    class LateAi(HealthyAi):
        async def compact_context(self, payload: dict[str, Any]) -> Any:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
            return await super().compact_context(payload)

    ai = LateAi()
    svc = service(local_store, ai)
    original = await claim(svc)
    worker = ContextCompressionRecoveryWorker(svc, shutdown_timeout=0.01)
    worker.start()
    await entered.wait()
    await asyncio.wait_for(worker.stop(), timeout=1)
    assert cancelled.is_set()
    assert not local_store.context_execution_tasks
    row = local_store.read_items("context-compression/index.json")[0]
    assert row["id"] == original["id"]
    assert row["status"] == "queued"
    assert conversation(local_store).get("active_context_snapshot_id") is None
    assert await svc.context_events("conv") == []


async def test_stage_baseline_bounded_and_eviction_cannot_retrigger_terminal(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    async with local_store.transaction():
        for index in range(1050):
            record_context_stage_change(
                local_store,
                "conv",
                source=f"operation:{index}",
                previous="running",
                current="succeeded",
                reason="long_task_finished",
                qualifies=True,
                terminal=True,
            )
    current = conversation(local_store)
    assert len(current["context_stage_sources"]) == 1024
    assert current["context_stage_sequence"] == 1050
    async with local_store.transaction():
        for _ in range(100):
            record_context_stage_change(
                local_store,
                "conv",
                source="operation:0",
                previous="succeeded",
                current="succeeded",
                reason="long_task_finished",
                qualifies=True,
                terminal=True,
            )
        record_context_stage_change(
            local_store,
            "conv",
            source="legacy:object",
            previous=None,
            current="completed",
            reason="goal_changed",
            qualifies=True,
            terminal=True,
        )
    assert conversation(local_store)["context_stage_sequence"] == 1050


@pytest.mark.parametrize("mutation", ["settings", "parent", "deleted"])
async def test_publish_rechecks_frozen_conversation_state(
    local_store: LocalStore,
    mutation: str,
) -> None:
    await seed_messages(local_store)

    class MutatingAi(HealthyAi):
        async def compact_context(self, payload: dict[str, Any]) -> Any:
            async with local_store.transaction():
                rows = local_store.read_items("conversations/index.json")
                if mutation == "settings":
                    rows[0]["context_compression_revision"] = 2
                elif mutation == "parent":
                    rows[0]["active_context_snapshot_id"] = "other"
                else:
                    rows[0]["deleted_at"] = now_ms()
                local_store.write_items("conversations/index.json", rows)
            return await super().compact_context(payload)

    svc = service(local_store, MutatingAi())
    result = await svc.create_manual(
        "conv",
        ContextCompressionCreateIn(requestId=uuid4(), expectedSettingsRevision=1),
    )
    assert result.status in {"stale", "failed"}
    assert await svc.context_events("conv") == []


@pytest.mark.parametrize(
    "point", ["snapshot", "index", "active", "timeline", "committed"]
)
async def test_publication_fault_and_restart_never_duplicate_timeline(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
) -> None:
    await seed_messages(local_store)
    ai = HealthyAi()
    svc = service(local_store, ai)
    original = await claim(svc)
    armed = False
    injected = False
    write_json = local_store.write_json
    append_jsonl = local_store.append_jsonl
    apply_commit = local_store._apply_committed_transaction

    def fail_once() -> None:
        nonlocal injected
        if not injected:
            injected = True
            raise OSError("模拟发布断电")

    def write(relative: str, value: Any) -> None:
        nonlocal armed
        if relative.startswith("context-compression/snapshots/"):
            armed = True
            if point == "snapshot":
                fail_once()
        if armed and (
            (point == "index" and relative == "context-compression/index.json")
            or (point == "active" and relative == "conversations/index.json")
        ):
            fail_once()
        write_json(relative, value)

    def append(relative: str, value: Any) -> None:
        if point == "timeline" and relative.endswith("/context-events.jsonl"):
            fail_once()
        append_jsonl(relative, value)

    def apply(directory: Path, manifest: Any) -> None:
        if point == "committed" and armed:
            fail_once()
        apply_commit(directory, manifest)

    with monkeypatch.context() as patch:
        patch.setattr(local_store, "write_json", write)
        patch.setattr(local_store, "append_jsonl", append)
        patch.setattr(local_store, "_apply_committed_transaction", apply)
        with pytest.raises((OSError, StoreTransactionCommitError)):
            await svc._execute_claimed(
                "conv", original, request_id=original["request_id"], recovery=True
            )
    assert injected
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    recovered = service(restarted, ai)
    await recovered.initialize()
    await make_due(restarted)
    worker = ContextCompressionRecoveryWorker(recovered)
    await worker.run_once()
    await worker.run_once()
    assert len(await recovered.context_events("conv")) == 1
    assert (
        restarted.read_items("context-compression/index.json")[0]["id"]
        == original["id"]
    )
    assert not list(restarted.path("context-compression/journal").glob("*.json"))


async def test_real_command_terminal_hook_and_duplicate_cursor(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    from app.schemas.agent_runtime import WorkspaceIn
    from app.services.agent_runtime import AgentRuntimeService

    await seed_messages(local_store)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime = AgentRuntimeService(local_store)
    await runtime.save_workspace("conv", WorkspaceIn(workspacePath=str(workspace)))
    run_id = await runtime.create_agent_run_record("conv", model="test")
    await runtime.apply_ai_sse_event(
        "message",
        {
            "kind": "command_job_started",
            "runId": str(run_id),
            "conversationId": "conv",
            "jobId": "long-job",
            "command": "printf test",
            "cwd": str(workspace),
            "eventCursor": 1,
        },
    )
    async with local_store.transaction():
        jobs = local_store.read_items("agent/command-jobs/index.json")
        jobs[0]["created_at"] = now_ms() - 31_000
        jobs[0]["started_at"] = now_ms() - 31_000
        local_store.write_items("agent/command-jobs/index.json", jobs)
    for cursor in range(2, 102):
        await runtime.apply_ai_sse_event(
            "message",
            {
                "kind": "command_job_status",
                "runId": str(run_id),
                "conversationId": "conv",
                "jobId": "long-job",
                "status": "succeeded",
                "exitCode": 0,
                "eventCursor": cursor,
            },
        )
    assert conversation(local_store)["context_stage_sequence"] == 1
    assert (
        conversation(local_store)["pending_compression_reason"] == "long_task_finished"
    )


async def test_accepted_file_is_idle_only_after_durable_decision(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    from app.services.file_changes import FileChangeService
    from tests.test_file_changes_4b_decisions import (
        CONVERSATION_ID,
        decision,
        digest,
        seed_complete_change,
        seed_run,
    )

    workspace = tmp_path / "files"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("after")
    run_id = await seed_run(local_store, workspace)
    change_id = uuid4()
    await seed_complete_change(
        local_store,
        run_id=run_id,
        change_id=change_id,
        relative_path="notes.txt",
        sequence=1,
        before="before",
        after="after",
    )
    async with local_store.transaction():
        runs = local_store.read_items("agent/runs/index.json")
        runs[0]["status"] = "completed"
        local_store.write_items("agent/runs/index.json", runs)
    svc = ContextCompressionService(local_store)
    assert svc._busy(CONVERSATION_ID)
    await FileChangeService(local_store).decide(
        run_id,
        change_id,
        decision("accepted", digest("after"), "accept"),
    )
    assert not svc._busy(CONVERSATION_ID)
    # 真实 accepted 决策不等于结构化验证，不能制造 file_batch_verified。
    assert not any(
        event.get("reason") == "file_batch_verified"
        for event in local_store.read_jsonl("context-compression/events.jsonl")
    )
    async with local_store.transaction():
        local_store.write_json(
            "agent/file-changes/decisions/pending.json", {"run_id": str(run_id)}
        )
    assert svc._busy(CONVERSATION_ID)


async def test_stage_and_host_commit_are_atomic_on_power_loss(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_messages(local_store)
    history = ChatHistoryService(local_store)
    plan = await history.create_plan(
        "conv", content_markdown="开始", source_message_id=None
    )
    original = local_store._apply_committed_transaction

    def broken(directory: Path, manifest: Any) -> None:
        raise OSError("模拟断电")

    monkeypatch.setattr(local_store, "_apply_committed_transaction", broken)
    with pytest.raises(StoreTransactionCommitError):
        await history.decide_plan("conv", plan.id, PlanDecisionIn(decision="start"))
    monkeypatch.setattr(local_store, "_apply_committed_transaction", original)
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    for _ in range(100):
        await ChatHistoryService(restarted).decide_plan(
            "conv", plan.id, PlanDecisionIn(decision="start")
        )
    assert conversation(restarted)["context_stage_sequence"] == 1
    assert restarted.read_items("agent/plans/index.json")[0]["status"] == "confirmed"


async def test_recovery_occupancy_does_not_block_new_chat(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    entered, release = asyncio.Event(), asyncio.Event()

    class BlockingAi(HealthyAi):
        async def compact_context(self, payload: dict[str, Any]) -> Any:
            entered.set()
            await release.wait()
            return await super().compact_context(payload)

    ai = BlockingAi(usage_ratio=0.95)
    svc = service(local_store, ai)
    record = await claim(svc)
    worker = ContextCompressionRecoveryWorker(svc)
    task = asyncio.create_task(worker.run_once())
    await entered.wait()
    events, runtime = await asyncio.wait_for(
        svc.prepare_chat(
            "conv",
            model="test",
            base_url="https://model.invalid",
            api_key="test",
            messages=[{"role": "user", "content": "继续"}],
        ),
        timeout=1,
    )
    assert events == []
    assert runtime is None
    release.set()
    await task
    assert (
        local_store.read_items("context-compression/index.json")[0]["id"]
        == record["id"]
    )


async def test_running_restart_keeps_attempt_and_source_without_duplicate_event(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = HealthyAi()
    svc = service(local_store, ai)
    record = await claim(svc)
    await svc._begin_running("conv", record["id"])
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    recovered = service(restarted, ai)
    await recovered.initialize()
    events = restarted.read_jsonl("context-compression/events.jsonl")
    await recovered.initialize()
    assert restarted.read_jsonl("context-compression/events.jsonl") == events
    row = restarted.read_items("context-compression/index.json")[0]
    assert row["status"] == "queued"
    assert row["attempt_count"] == 1
    assert row["source_sha256"] == record["source_sha256"]
    assert row["request_id"] == record["request_id"]
    assert row["next_attempt_at"] > now_ms()
    await make_due(restarted)
    await ContextCompressionRecoveryWorker(recovered).run_once()
    assert len(await recovered.context_events("conv")) == 1
    assert (
        restarted.read_items("context-compression/index.json")[0]["attempt_count"] == 2
    )


@pytest.mark.parametrize("committed", [False, True])
async def test_claim_fault_recovery_has_one_logical_task(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
    committed: bool,
) -> None:
    await seed_messages(local_store)
    request = ContextCompressionCreateIn(requestId=uuid4(), expectedSettingsRevision=1)
    svc = service(local_store, HealthyAi())

    def fail(*args: Any) -> None:
        raise OSError("模拟事务断电")

    with monkeypatch.context() as patch:
        patch.setattr(
            local_store,
            (
                "_apply_committed_transaction"
                if committed
                else "_mark_transaction_committed"
            ),
            fail,
        )
        with pytest.raises(StoreTransactionCommitError):
            await svc._claim_manual("conv", request)
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    recovered = service(restarted, HealthyAi())
    await recovered.initialize()
    record = await recovered._claim_manual("conv", request)
    assert record["request_id"] == str(request.request_id)
    assert len(restarted.read_items("context-compression/index.json")) == 1
    await make_due(restarted)
    await ContextCompressionRecoveryWorker(recovered).run_once()
    assert len(await recovered.context_events("conv")) == 1


async def test_automatic_failed_source_not_recreated_without_manual_request(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = HealthyAi(fail_compact_after=0, usage_ratio=0.95)
    svc = service(local_store, ai)
    for _ in range(3):
        await svc.prepare_chat(
            "conv",
            model="test",
            base_url="https://model.invalid",
            api_key="test",
            messages=[{"role": "user", "content": "继续"}],
        )
    assert len(ai.compact_calls) == 1
    assert len(local_store.read_items("context-compression/index.json")) == 1
    await svc.create_manual(
        "conv",
        ContextCompressionCreateIn(requestId=uuid4(), expectedSettingsRevision=1),
    )
    assert len(ai.compact_calls) == 2


async def test_shutdown_returns_before_cancellation_resistant_late_http(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    entered, release, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class LateAi(HealthyAi):
        async def compact_context(self, payload: dict[str, Any]) -> Any:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
            return await super().compact_context(payload)

    svc = service(local_store, LateAi())
    await claim(svc)
    worker = ContextCompressionRecoveryWorker(svc, shutdown_timeout=0.01)
    worker.start()
    execution = worker._task
    assert execution is not None
    await entered.wait()
    await asyncio.wait_for(worker.stop(), timeout=1)
    assert cancelled.is_set()
    assert not execution.done()
    assert (
        local_store.read_items("context-compression/index.json")[0]["status"]
        == "queued"
    )
    release.set()
    await execution
    assert await svc.context_events("conv") == []
    assert conversation(local_store).get("active_context_snapshot_id") is None
    assert not local_store.context_execution_tasks


async def test_automatic_claim_rechecks_disabled_setting(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    async with local_store.transaction():
        records = local_store.read_items("conversations/index.json")
        records[0]["context_compression_auto_enabled"] = False
        local_store.write_items("conversations/index.json", records)
    record = await service(local_store, HealthyAi())._claim_automatic(
        "conv",
        request_id=str(uuid4()),
        strategy="hybrid",
        trigger="stage_change",
        strength="standard",
        summarizer_model=None,
    )
    assert record is None
    assert local_store.read_items("context-compression/index.json") == []


@pytest.mark.parametrize("duration,expected", [(29_999, 0), (30_000, 1)])
async def test_operation_duration_boundary(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
    duration: int,
    expected: int,
) -> None:
    await seed_messages(local_store)
    import app.services.agent_operations as module

    monkeypatch.setattr(module, "now_ms", lambda: 100_000)
    operations = AgentOperationService(local_store)
    operation = await operations.request(
        AgentOperationPrivateIn(
            operationId=uuid4(),
            runId=uuid4(),
            conversationId="conv",
            operationType="mcp_register",
            idempotencyKey="duration",
            toolCallId="call",
            payload={},
        )
    )
    monkeypatch.setattr(module, "now_ms", lambda: 100_000 + duration)
    await operations.transition(operation.id, "succeeded")
    assert conversation(local_store).get("context_stage_sequence", 0) == expected


@pytest.mark.parametrize("blocked_by", ["busy", "conversation_lock"])
async def test_twenty_blocked_tasks_do_not_starve_twenty_first(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
    blocked_by: str,
) -> None:
    import app.services.context_compression as module

    await seed_messages(local_store)
    ai = HealthyAi()
    svc = service(local_store, ai)
    template = await claim(svc)
    original_conversation = conversation(local_store)
    original_messages = local_store.read_jsonl(
        f"conversations/{local_store.opaque_component('conv')}/messages.jsonl"
    )
    clock = now_ms()
    monkeypatch.setattr(module, "now_ms", lambda: clock)
    async with local_store.transaction():
        conversations, records, runs = [], [], []
        for index in range(21):
            cid = f"conv-{index:03}"
            conversations.append({**original_conversation, "id": cid})
            records.append(
                {
                    **template,
                    "id": f"ctxc_{index:03}",
                    "conversation_id": cid,
                    "request_id": str(uuid4()),
                    "created_at": clock + index,
                }
            )
            if index < 20 and blocked_by == "busy":
                runs.append(
                    {
                        "id": f"run-{index}",
                        "conversation_id": cid,
                        "status": "waiting_approval",
                    }
                )
            local_store._rewrite_jsonl(
                f"conversations/{local_store.opaque_component(cid)}/messages.jsonl",
                original_messages,
            )
        local_store.write_items("conversations/index.json", conversations)
        local_store.write_items("context-compression/index.json", records)
        local_store.write_items("agent/runs/index.json", runs)
    locks = []
    if blocked_by == "conversation_lock":
        for index in range(20):
            lock = local_store.context_compression_lock(f"conv-{index:03}")
            await lock.acquire()
            locks.append(lock)
    try:
        worker = ContextCompressionRecoveryWorker(svc)
        await worker.run_once()
        rows = local_store.read_items("context-compression/index.json")
        assert all(row["next_attempt_at"] > clock for row in rows[:20])
        assert all(row["attempt_count"] == 0 for row in rows[:20])
        # 即使旧项重新到期，未获执行机会的后项也不能再次被挤出批次。
        clock += 6_000
        assert (await worker.candidates())[0]["id"] == "ctxc_020"
        await worker.run_once()
        rows = local_store.read_items("context-compression/index.json")
        assert rows[20]["status"] == "succeeded"
        assert len(ai.compact_calls) == 1
        assert len(await svc.context_events("conv-020")) == 1
        assert all(row["attempt_count"] == 0 for row in rows[:20])
    finally:
        for lock in locks:
            lock.release()


@pytest.mark.parametrize(
    "outcomes,expected_status,expected_attempts",
    [
        (["busy"] * 4 + ["success"], "succeeded", [0, 0, 0, 0, 1]),
        (["failure"] + ["busy"] * 4 + ["success"], "succeeded", [1, 1, 1, 1, 1, 2]),
        (
            ["failure", "failure"] + ["busy"] * 4 + ["success"],
            "succeeded",
            [1, 2, 2, 2, 2, 2, 3],
        ),
        (["failure", "busy", "failure", "busy", "failure"], "failed", [1, 1, 2, 2, 3]),
    ],
)
async def test_publish_busy_refunds_only_current_successful_attempt(
    local_store: LocalStore,
    outcomes: list[str],
    expected_status: str,
    expected_attempts: list[int],
) -> None:
    await seed_messages(local_store)

    class PublishBusyAi(HealthyAi):
        async def compact_context(self, payload: dict[str, Any]) -> Any:
            result = await super().compact_context(payload)
            outcome = outcomes[len(self.compact_calls) - 1]
            if outcome == "failure":
                raise AiServiceError(
                    "摘要服务暂不可用。",
                    code="context_compaction_service_unavailable",
                    status_code=503,
                )
            if outcome == "busy":
                async with local_store.transaction():
                    local_store.write_items(
                        "agent/runs/index.json",
                        [
                            {
                                "id": "run",
                                "conversation_id": "conv",
                                "status": "running",
                            }
                        ],
                    )
            return result

    ai = PublishBusyAi()
    svc = service(local_store, ai)
    original = await claim(svc)
    worker = ContextCompressionRecoveryWorker(svc)
    for index, expected in enumerate(expected_attempts):
        await worker.run_once()
        row = local_store.read_items("context-compression/index.json")[0]
        assert row["attempt_count"] == expected
        assert row["id"] == original["id"]
        assert row["status"] == (
            expected_status if index == len(outcomes) - 1 else "queued"
        )
        if outcomes[index] == "busy":
            assert row["next_attempt_at"] > now_ms()
            assert await svc.context_events("conv") == []
            assert conversation(local_store).get("active_context_snapshot_id") is None
            journal = local_store.read_json(svc._journal_relative(row["id"]))
            assert journal["phase"] == "claimed"
            await svc.initialize()
            persisted = local_store.read_items("context-compression/index.json")[0]
            assert persisted["attempt_count"] == expected
            assert persisted["status"] == "queued"
        async with local_store.transaction():
            local_store.write_items("agent/runs/index.json", [])
        await make_due(local_store)
    await worker.run_once()
    assert len(ai.compact_calls) == len(outcomes)
    assert len(await svc.context_events("conv")) == int(expected_status == "succeeded")


async def test_lock_deferral_does_not_modify_already_claimed_task(
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    svc = service(local_store, HealthyAi())
    task = await claim(svc)
    running = await svc._begin_running("conv", task["id"])
    await svc.defer_locked_task(task["id"])
    assert local_store.read_items("context-compression/index.json")[0] == running


async def test_publish_busy_refund_survives_committed_apply_failure(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_messages(local_store)
    ai = HealthyAi(fail_compact_after=0)
    svc = service(local_store, ai)
    task = await claim(svc)
    await ContextCompressionRecoveryWorker(svc).run_once()
    assert (
        local_store.read_items("context-compression/index.json")[0]["attempt_count"]
        == 1
    )
    await make_due(local_store)
    await svc._begin_running("conv", task["id"])
    async with local_store.transaction():
        local_store.write_items(
            "agent/runs/index.json",
            [
                {
                    "id": "run",
                    "conversation_id": "conv",
                    "status": "running",
                }
            ],
        )
    successful_ai = HealthyAi()
    result = await successful_ai.compact_context(ai.compact_calls[0])
    estimate = await successful_ai.estimate_context_compression({})

    def interrupted_apply(directory: Path, manifest: Any) -> None:
        raise OSError("模拟延期提交断电")

    with monkeypatch.context() as patch:
        patch.setattr(local_store, "_apply_committed_transaction", interrupted_apply)
        with pytest.raises(StoreTransactionCommitError) as error:
            await svc._publish(
                "conv",
                task["id"],
                estimate.model_dump(mode="python"),
                result.model_dump(mode="python", by_alias=True),
                "test",
                recovery=True,
            )
        assert error.value.committed
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    recovered = service(restarted, successful_ai)
    await recovered.initialize()
    row = restarted.read_items("context-compression/index.json")[0]
    assert row["status"] == "queued"
    assert row["attempt_count"] == 1
    assert row["next_attempt_at"] > now_ms()
    assert (
        restarted.read_json(recovered._journal_relative(row["id"]))["phase"]
        == "claimed"
    )
    assert await recovered.context_events("conv") == []
    assert conversation(restarted).get("active_context_snapshot_id") is None
