import asyncio
import json
import os
import socket
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.schemas.agent_runtime import RunInputIn, ToolSettingsIn, WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.agent_runtime import RUNS_INDEX, AgentRuntimeService
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.services.run_inputs import RunInputs, recover_inputs
from app.services.run_options import PLAN_CONFIRMATION
from app.services.settings import SettingsFile, SettingsService
from app.sse import parse_sse_event
from app.store import LocalStore
from tests.test_skill_runtime_contract import ContractKeychain

pytestmark = pytest.mark.anyio


@pytest.fixture
async def team_harness(
    local_store: LocalStore,
    tmp_path: Path,
) -> AsyncIterator[tuple[httpx.AsyncClient, Path, str]]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    conversation = "harness-parity"
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id=conversation, title="Harness 验收")
    )
    runtime = AgentRuntimeService(local_store)
    await runtime.save_workspace(
        conversation, WorkspaceIn(workspacePath=str(workspace))
    )
    await runtime.save_tool_settings(
        conversation, ToolSettingsIn(toolApprovalMode="yolo")
    )
    wrapper = tmp_path / "sandbox-fixture"
    wrapper.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    wrapper.chmod(0o700)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        process = await asyncio.create_subprocess_exec(
            str(Path(__file__).resolve().parents[2] / "ai_service/.venv/bin/python"),
            str(Path(__file__).with_name("agent_loop_ai_consumer.py")),
            str(wrapper),
            "--http-fd",
            str(listener.fileno()),
            pass_fds=(listener.fileno(),),
            env={**os.environ, "UIKANA_DATA_DIR": str(tmp_path / "ai")},
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
    settings = SettingsService(
        tmp_path / "settings.json",
        ContractKeychain(),
        SettingsFile(
            model="fixture", baseUrl=f"{url}/v1", availableModels=["fixture-planner"]
        ),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: AiServiceClient(url)
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with httpx.AsyncClient(
            base_url=url, timeout=2, trust_env=False
        ) as external:
            async with asyncio.timeout(20):
                while True:
                    try:
                        if (await external.post("/fixture/release")).is_success:
                            break
                    except httpx.TransportError:
                        if process.returncode is not None:
                            assert process.stderr is not None
                            pytest.fail((await process.stderr.read()).decode())
                        await asyncio.sleep(0.05)
            yield external, workspace, conversation
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.communicate(), 12)


def harness_events(response: httpx.Response, kind: str) -> list[dict]:
    return [
        frame[1]
        for line in response.text.strip().split("\n\n")
        if (frame := parse_sse_event(line)) and frame[1].get("kind") == kind
    ]


@pytest.mark.parametrize("changed", [False, True])
async def test_parallel_profiles_and_reviewed_overlay_over_http(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    team_harness: tuple[httpx.AsyncClient, Path, str],
    changed: bool,
) -> None:
    external, workspace, conversation = team_harness
    route = f"/api/v1/conversations/{conversation}"
    edited = workspace / "team-edit.txt"
    edited.write_text("原文件")
    (workspace / "team-read.txt").write_text("分析资料")
    (workspace / ".uikana").mkdir()
    (workspace / ".uikana/agents.json").write_text(
        json.dumps(
            {
                "local-writer": {
                    "instructions": "只编辑自己的文件。",
                    "writable": True,
                    "model": "fixture-writer",
                },
            },
            ensure_ascii=False,
        )
    )
    user = {"id": "team-user", "role": "user", "content": "运行 `echo fixture`"}
    assert (await api_client.post(route + "/messages", json=user)).is_success
    armed = await api_client.put(
        route + "/run-options",
        json={
            "triggerMessageId": user["id"],
            "teamMode": "write",
        },
    )
    assert armed.is_success, armed.text
    response = await api_client.post(
        "/api/v1/chat/stream",
        json={
            "conversationId": conversation,
            "messages": [user],
        },
    )
    assert (await external.get("/fixture/control")).json()[
        "teamParallel"
    ], response.text
    parent, writer, reviewer = local_store.read_items(RUNS_INDEX)
    assert writer["model"] == "fixture-writer"
    assert writer["status"] == reviewer["status"] == "completed", response.text
    assert parent["status"] == "waiting_approval", response.text
    assert edited.read_text() == "原文件"
    assert "并行子任务报告" not in response.text
    group = (await api_client.get(route + "/agent-operations")).json()["items"][0]
    assert group["childRunIds"] == [writer["id"], reviewer["id"]]
    assert group["status"] == "succeeded"
    approval = harness_events(response, "approval_requested")[0]
    assert approval["toolName"] == "write_file"
    if changed:
        edited.write_text("外部改动")
    run_url = f"/api/v1/agent-runs/{parent['id']}"
    resolved = await api_client.post(
        run_url + "/approvals/" + approval["approvalId"],
        json={"decision": "approved"},
    )
    assert resolved.is_success, resolved.text
    resumed = await api_client.post(run_url + "/resume/stream")
    assert resumed.is_success, resumed.text
    changes = (await api_client.get(run_url + "/file-changes")).json()["items"]
    if changed:
        assert edited.read_text() == "外部改动"
        assert not changes and "file_change_conflict" in resumed.text
    else:
        assert edited.read_text() == "编辑后的副本", resumed.text
        assert [change["relativePath"] for change in changes] == ["team-edit.txt"]
        assert changes[0]["status"] == "pending"


async def team_input(
    client: httpx.AsyncClient, conversation: str, text: str, **settings: object
) -> dict:
    path = f"/api/v1/conversations/{conversation}"
    user = {"id": "msg_" + uuid4().hex, "role": "user", "content": text}
    assert (await client.post(path + "/messages", json=user)).is_success
    response = await client.put(
        path + "/run-options", json={"triggerMessageId": user["id"], **settings}
    )
    assert response.is_success, response.text
    return {"conversationId": conversation, "messages": [user]}


@pytest.mark.parametrize("cross_project", [False, True])
async def test_team_edit_requires_review_in_bound_project(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    team_harness: tuple[httpx.AsyncClient, Path, str],
    cross_project: bool,
) -> None:
    _, workspace, conversation = team_harness
    source = workspace / "shared.txt"
    source.write_text("当前项目原文")
    target = workspace
    if cross_project:
        target = workspace.parent / "team-project"
        target.mkdir()
        await ChatHistoryService(local_store).create_conversation(
            ConversationCreateIn(id="team-target", title="目标项目验收")
        )
        await AgentRuntimeService(local_store).save_workspace(
            "team-target", WorkspaceIn(workspacePath=str(target))
        )
        (target / "shared.txt").write_text("目标项目原文")
    original = (target / "shared.txt").read_text()
    body = await team_input(
        api_client,
        conversation,
        "验收跨项目委派" if cross_project else "验收三层隔离编辑",
        teamMode="write",
        **({"teamProjectIds": ["team-target"]} if cross_project else {}),
    )
    response = await api_client.post("/api/v1/chat/stream", json=body)
    approval_events = harness_events(response, "approval_requested")
    assert len(approval_events) == 1, response.text
    approval = approval_events[0]
    assert approval["approvalScope"] == "once"
    assert (target / "shared.txt").read_text() == original
    if cross_project:
        assert approval["teamProjectId"] == "team-target"
        assert str(target) in approval["subject"]
    else:
        runs = local_store.read_items(RUNS_INDEX)
        assert [r.get("subtask_depth", 0) for r in runs] == [0, 1, 2, 3]
        for parent, child in zip(runs, runs[1:]):
            assert (
                child["parent_run_id"] == parent["id"]
                and child["status"] == "completed"
            )
            assert parent["loop"]["modelCalls"] >= child["loop"]["modelCalls"] + 1
    run_path = f"/api/v1/agent-runs/{approval['runId']}"
    decision = run_path + "/approvals/" + approval["approvalId"]
    assert (
        await api_client.post(
            decision, json={"decision": "approved", "decisionScope": "workspace"}
        )
    ).status_code == 409
    assert (
        await api_client.post(
            decision, json={"decision": "approved", "decisionScope": "once"}
        )
    ).is_success
    resumed = await api_client.post(run_path + "/resume/stream")
    assert (target / "shared.txt").read_text() == "团队隔离产物", resumed.text
    assert harness_events(resumed, "file_change_detected"), resumed.text
    if cross_project:
        assert source.read_text() == "当前项目原文"
    changes = (await api_client.get(run_path + "/file-changes")).json()["items"]
    assert len(changes) == 1 and changes[0]["relativePath"] == "shared.txt"
    if cross_project:
        assert changes[0]["projectTitle"] == "目标项目验收"
    restored = await api_client.patch(
        run_path + "/file-changes/" + changes[0]["id"],
        json={
            "decision": "rejected",
            "idempotencyKey": "team-undo",
            "expectedSha256": changes[0]["after"]["sha256"],
        },
    )
    assert restored.is_success, restored.text
    assert (target / "shared.txt").read_text() == original


@pytest.mark.parametrize("grant", [False, True])
async def test_cross_project_delegation_checks_registration_and_live_identity(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    team_harness: tuple[httpx.AsyncClient, Path, str],
    grant: bool,
) -> None:
    _, workspace, conversation = team_harness
    target = workspace.parent / "target"
    target.mkdir()
    file = target / "shared.txt"
    file.write_text("未授权项目原文")
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="team-target", title="其他项目")
    )
    runtime = AgentRuntimeService(local_store)
    await runtime.save_workspace("team-target", WorkspaceIn(workspacePath=str(target)))
    request = await team_input(
        api_client,
        conversation,
        "验收跨项目委派",
        teamMode="write",
        **({"teamProjectIds": ["team-target"]} if grant else {}),
    )
    response = await api_client.post("/api/v1/chat/stream", json=request)
    approvals = harness_events(response, "approval_requested")
    if not grant:
        assert not approvals and not harness_events(response, "agent_operation_status")
        assert "agent_team_unavailable" in response.text
    else:
        assert len(approvals) == 1, response.text
        approval = approvals[0]
        other = workspace.parent / "new-target"
        other.mkdir()
        (other / "shared.txt").write_text("新目录原文")
        await runtime.save_workspace(
            "team-target", WorkspaceIn(workspacePath=str(other))
        )
        rejected = await api_client.post(
            f"/api/v1/agent-runs/{approval['runId']}/approvals/{approval['approvalId']}",
            json={"decision": "approved", "decisionScope": "once"},
        )
        assert (
            rejected.status_code == 409
            and (other / "shared.txt").read_text() == "新目录原文"
        )
    assert file.read_text() == "未授权项目原文"


@pytest.mark.parametrize("cancel", [False, True])
async def test_nested_team_steering_continuation_and_cascade(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    team_harness: tuple[httpx.AsyncClient, Path, str],
    cancel: bool,
) -> None:
    external, workspace, conversation = team_harness
    (workspace / "shared.txt").write_text("甲")
    body = await team_input(
        api_client, conversation, "运行 `echo team-control`", teamMode="read"
    )
    running = asyncio.create_task(api_client.post("/api/v1/chat/stream", json=body))
    try:
        async with asyncio.timeout(8):
            while not (await external.get("/fixture/control")).json()[
                "teamLeafEntered"
            ]:
                if running.done():
                    pytest.fail(running.result().text)
                await asyncio.sleep(0.03)
        root, child, leaf = local_store.read_items(RUNS_INDEX)
        assert leaf["parent_run_id"] == child["id"]
        if cancel:
            response = await api_client.post(
                f"/api/v1/agent-runs/{root['id']}/cancel",
                json={"conversationId": conversation},
            )
            assert response.status_code in {200, 202}
            await asyncio.wait_for(asyncio.gather(running, return_exceptions=True), 8)
            async with asyncio.timeout(5):
                while (await external.get("/internal/v1/runtime/health")).json()[
                    "activeRunIds"
                ]:
                    await asyncio.sleep(0.03)
            assert {row["status"] for row in local_store.read_items(RUNS_INDEX)} == {
                "cancelled"
            }
            assert not local_store.agent_stream_owners
            ops = (
                await api_client.get(
                    f"/api/v1/conversations/{conversation}/agent-operations"
                )
            ).json()["items"]
            assert len(ops) == 2 and {op["status"] for op in ops} == {"cancelled"}
            return
        text = "检查乙标记并给出结论"
        payload = {
            "conversationId": conversation,
            "inputId": str(uuid4()),
            "text": text,
        }
        input_url = f"/api/v1/agent-runs/{leaf['id']}/inputs"
        received = await api_client.post(input_url, json=payload)
        assert (
            received.status_code == 201 and received.json()["state"] == "queued"
        ), received.text
        assert (await api_client.post(input_url, json=payload)).status_code == 200
        await external.post("/fixture/release-team-leaf")
        result = await asyncio.wait_for(running, 10)
        receipts = harness_events(result, "agent_input_status")
        assert any(
            r["state"] == "consumed" and r["runId"] == leaf["id"] for r in receipts
        ), result.text
        assert text not in result.text
        assert (await external.get("/fixture/control")).json()[
            "teamLeafModelCalls"
        ] == 2
        history = await api_client.get(f"/api/v1/conversations/{conversation}/messages")
        assert text not in history.text
        restored = await api_client.get(f"/api/v1/agent-runs/{leaf['id']}")
        session_id = restored.json()["teamSessionId"]
        assert session_id
        assert restored.json()["inputs"][0]["state"] == "consumed"
        body = await team_input(
            api_client,
            conversation,
            "继续团队控制叶子",
            teamMode="read",
            continueSubtaskId=session_id,
        )
        continuation = await api_client.post("/api/v1/chat/stream", json=body)
        assert "已续接原子会话" in continuation.text, continuation.text
        history = LocalStore(local_store.data_dir).read_json(
            f"agent/team-sessions/{session_id}.json"
        )
        assert history["messages"][-1]["content"] == "已读回上一轮子会话上下文。"
        assert history["last_run_id"] != leaf["id"]
    finally:
        if not running.done():
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)


@pytest.mark.parametrize("artifact_at", ["none", "first", "last"])
async def test_independent_planner_and_goal_budget_renewal_over_http(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    team_harness: tuple[httpx.AsyncClient, Path, str],
    artifact_at: str,
) -> None:
    _, workspace, conversation = team_harness
    route = f"/api/v1/conversations/{conversation}"
    old = {"id": "old-user", "role": "user", "content": "旧会话内容"}
    user = {
        "id": "planner-user",
        "role": "user",
        "content": {
            "none": "为临时工作区生成验收计划",
            "first": "为临时工作区规划产物",
            "last": "最后一步交付产物",
        }[artifact_at],
    }
    for msg in (old, user):
        assert (await api_client.post(route + "/messages", json=msg)).is_success
    proposal = await api_client.post(
        "/api/v1/chat/stream",
        json={
            "conversationId": conversation,
            "messages": [old, user],
            "collaborationMode": "plan",
            "goalPlanning": True,
            "goalPlannerModel": "fixture-planner",
        },
    )
    plans = harness_events(proposal, "plan_proposed")
    assert len(plans) == 1 and plans[0]["plan"]["managedGoal"], proposal.text
    assert local_store.read_items(RUNS_INDEX)[0]["model"] == "fixture-planner"
    assert local_store.read_items("agent/command-jobs/index.json") == []
    plan = plans[0]["plan"]
    from app.schemas.conversations import PlanDecisionIn

    await ChatHistoryService(local_store).decide_plan(
        conversation,
        plan["id"],
        PlanDecisionIn(decision="start"),
    )
    updated = await api_client.patch(
        route,
        json={
            "collaborationMode": "goal",
            "goalText": plan["contentMarkdown"],
        },
    )
    assert updated.is_success, updated.text
    goal = (await api_client.get(route + "/goal")).json()["goal"]
    consent = {"id": "plan-approved", "role": "user", "content": PLAN_CONFIRMATION}
    assert (await api_client.post(route + "/messages", json=consent)).is_success
    armed = await api_client.put(
        route + "/run-options",
        json={
            "triggerMessageId": consent["id"],
            "autoContinue": True,
            "goalId": goal["id"],
        },
    )
    assert armed.is_success, armed.text
    executed = await api_client.post(
        "/api/v1/chat/stream",
        json={
            "conversationId": conversation,
            "collaborationMode": "goal",
            "messages": [consent],
            "planId": plan["id"],
        },
    )

    async def accept_artifact(waiting: httpx.Response) -> httpx.Response:
        assert "目标产物候选" not in waiting.text, waiting.text
        pending = local_store.read_items(RUNS_INDEX)[-1]
        assert (
            pending["status"] == "waiting_host"
            and pending["goal_file_path"] == "goal-result.txt"
        )
        assert (workspace / "goal-result.txt").read_text() == "验收产物"
        path = f"/api/v1/agent-runs/{pending['id']}"
        diff = (await api_client.get(path + "/file-changes")).json()["items"][0]
        approved = await api_client.patch(
            path + "/file-changes/" + diff["id"],
            json={
                "decision": "accepted",
                "expectedSha256": diff["after"]["sha256"],
                "idempotencyKey": "accept-goal-artifact",
            },
        )
        assert approved.is_success, approved.text
        return await api_client.post(path + "/resume/stream")

    if artifact_at == "first":
        executed = await accept_artifact(executed)
    assert len(harness_events(executed, "goal_turn_committed")) == 4, executed.text
    options = (await api_client.get(route + "/run-options")).json()
    assert options["canRenew"] and options["totalSpent"]["turns"] == 4
    renewal = {
        "conversationId": conversation,
        "requestId": str(uuid4()),
        "expectedRevision": options["revision"],
    }
    resumed = await api_client.post("/api/v1/chat/goal/renew", json=renewal)
    assert resumed.is_success, resumed.text
    if artifact_at == "last":
        assert "ETag" not in (await api_client.get(route + "/run-options")).headers
        assert (
            await api_client.patch(route, json={"goalStatus": "completed"})
        ).status_code == 409
        resumed = await accept_artifact(resumed)
        assert "目标产物候选" not in resumed.text, resumed.text
    assert len(local_store.read_items("agent/command-jobs/index.json")) == (
        5 if artifact_at == "none" else 4
    ), resumed.text
    assert (
        await api_client.post("/api/v1/chat/goal/renew", json=renewal)
    ).status_code == 409
    last = local_store.read_items(RUNS_INDEX)[-1]
    tag = (await api_client.get(route + "/run-options")).headers["ETag"]
    accepted = await api_client.patch(
        route, json={"goalStatus": "completed"}, headers={"If-Match": tag}
    )
    assert accepted.is_success, accepted.text
    final = await api_client.post(f"/api/v1/agent-runs/{last['id']}/resume/stream")
    assert len(harness_events(final, "goal_turn_committed")) == 1, final.text
    options = (await api_client.get(route + "/run-options")).json()
    assert options["state"] == "closed" and options["totalSpent"]["turns"] == 5


async def test_manual_range_summary_preserves_transcript_over_http(
    api_client: httpx.AsyncClient,
    team_harness: tuple[httpx.AsyncClient, Path, str],
) -> None:
    _, _, conversation = team_harness
    route = f"/api/v1/conversations/{conversation}"
    transcript = [
        {"id": f"range-message-{i}", "role": role, "content": content}
        for i, (role, content) in enumerate(
            (
                ("user", "范围前原文"),
                ("assistant", "之前的答复"),
                ("user", "被摘要原文"),
                ("assistant", "被摘要原文的答复"),
                ("user", "范围后原文"),
                ("assistant", "之后的答复"),
                ("user", "什么是 RAG？"),
            )
        )
    ]
    for message in transcript:
        assert (await api_client.post(route + "/messages", json=message)).is_success
    request = {
        "fromMessageId": "range-message-2",
        "throughMessageId": "range-message-3",
        "expectedSettingsRevision": 1,
        "requestId": str(uuid4()),
    }
    compressed = await api_client.post(route + "/context-compressions", json=request)
    assert (
        compressed.is_success and compressed.json()["status"] == "succeeded"
    ), compressed.text
    snapshot = (
        await api_client.get(route + "/context-compressions/" + compressed.json()["id"])
    ).json()["snapshot"]
    assert snapshot["coverage"]["messageCount"] == 2
    assert snapshot["retention"]["recentRawMessageIds"] == []
    assert (
        await api_client.post(
            route + "/context-compressions",
            json=request | {"throughMessageId": "range-message-5"},
        )
    ).status_code == 409
    readback = (await api_client.get(route + "/messages")).json()
    assert [m["content"] for m in readback["messages"]] == [
        m["content"] for m in transcript
    ]
    streamed = await api_client.post(
        "/api/v1/chat/stream",
        json={"conversationId": conversation, "messages": transcript},
    )
    assert (
        "已带入区间摘要" in streamed.text and "fatal_error" not in streamed.text
    ), streamed.text
    edited = await api_client.patch(
        route + "/messages/range-message-2",
        json={"content": "修改后的原文"},
    )
    assert edited.is_success, edited.text
    settings = (await api_client.get(route + "/context-compression-settings")).json()
    assert settings["activeSnapshotId"] is None


async def test_input_receipts_survive_restart_without_replaying_uncertain_work(
    local_store: LocalStore, tmp_path: Path
) -> None:
    class LostReply(AiServiceClient):
        calls = 0

        async def register_run_input(self, run_id: str, payload: dict) -> dict:
            self.calls += 1
            raise AiServiceError("模拟确认丢失", status_code=503)

    client = LostReply("http://fixture.test")
    cid = "input-recovery"
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id=cid, title=cid)
    )
    runtime = AgentRuntimeService(local_store)
    run_id = await runtime.create_agent_run_record(
        cid, model="fixture", input_protocol=True
    )
    inputs = RunInputs(local_store, str(run_id))
    first = RunInputIn(conversationId=cid, inputId=uuid4(), text="第一条原文")
    second = RunInputIn(conversationId=cid, inputId=uuid4(), text="第二条原文")
    await inputs.accept(first)
    async with local_store.transaction():
        rows = local_store.read_items(RUNS_INDEX)
        rows[0].update(runtime_instance_id="test-runtime", runtime_epoch=1)
        local_store.write_items(RUNS_INDEX, rows)
    await inputs.deliver(client)
    assert client.calls == 3
    await inputs.accept(second)
    async with local_store.transaction():
        rows = local_store.read_items(RUNS_INDEX)
        rows[0].update(status="interrupted", finished_at=101)
        local_store.write_items(RUNS_INDEX, rows)
    reopened = LocalStore(local_store.data_dir)
    await recover_inputs(reopened, client)
    snap = await AgentRuntimeService(reopened).get_agent_run_snapshot(run_id)
    assert snap.inputs and [r.state for r in snap.inputs] == [
        "unconfirmed",
        "follow_up",
    ]
    assert [
        m.content
        for m in (await ChatHistoryService(reopened).list_messages(cid)).messages
    ] == [first.text, second.text]
    assert client.calls == 3


async def test_input_quota_idempotency_and_safe_validation(
    api_client: httpx.AsyncClient, local_store: LocalStore
) -> None:
    cid = "harness-limits"
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id=cid, title=cid)
    )
    run_id = await AgentRuntimeService(local_store).create_agent_run_record(
        cid, model="fixture", input_protocol=True
    )
    path = f"/api/v1/agent-runs/{run_id}/inputs"

    async def submit(text: str, **extra: object) -> httpx.Response:
        return await api_client.post(
            path,
            json={
                "conversationId": cid,
                "inputId": str(uuid4()),
                "text": text,
                **extra,
            },
        )

    for invalid in ("", "   ", "字" * 4097):
        assert (await submit(invalid)).status_code == 422
    assert (
        "private-fixture"
        not in (await submit("private-fixture", decision="approved")).text
    )
    payload = {"conversationId": cid, "inputId": str(uuid4()), "text": "字" * 4096}
    assert (await api_client.post(path, json=payload)).status_code == 201
    for i in range(31):
        assert (await submit(str(i))).status_code == 201
    assert (await submit("第33条")).status_code == 429
    assert (await api_client.post(path, json=payload)).status_code == 200
    history = await ChatHistoryService(local_store).list_messages(cid)
    assert len(history.messages) == 32


async def test_inline_attachment_preserves_bytes_and_cannot_read_a_path(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.attachments import ATTACHMENTS_INDEX, AttachmentsService

    def unexpected_read(*args: object) -> bytes:
        pytest.fail("文本附件不应访问源路径")

    monkeypatch.setattr(AttachmentsService, "_read_and_validate_file", unexpected_read)
    for text in ("两行资料\n第二行", "a" * 102400):
        created = await api_client.post(
            "/api/v1/attachments", json={"name": "memo.txt", "content": text}
        )
        assert created.status_code == 200
        data = created.json()
        assert data["size"] == len(text.encode())
        path = "/api/v1/attachments/" + data["id"]
        assert (await api_client.get(path)).json()["content"] == text
        assert (await api_client.delete(path)).status_code == 200
        assert (await api_client.get(path)).status_code == 404
    existing = local_store.read_items(ATTACHMENTS_INDEX)
    for value, status in (
        ({"content": ""}, 400),
        ({"content": "a" * 102401}, 400),
        ({"content": "a\0b"}, 400),
        ({"content": "private-fixture", "path": "/unused", "size": 1}, 422),
        ({"content": "private-fixture", "role": "system"}, 422),
        ({}, 422),
    ):
        rejected = await api_client.post(
            "/api/v1/attachments", json={"name": "memo.txt", **value}
        )
        assert rejected.status_code == status and "private-fixture" not in rejected.text
    assert local_store.read_items(ATTACHMENTS_INDEX) == existing


async def test_input_during_real_ai_http_stream_and_late_follow_up(
    api_client: httpx.AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    conversation = "input-over-http"
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id=conversation, title="输入并发验收")
    )
    await AgentRuntimeService(local_store).save_workspace(
        conversation, WorkspaceIn(workspacePath=str(workspace))
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    ai_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    interpreter = Path(__file__).resolve().parents[2] / "ai_service/.venv/bin/python"
    process = await asyncio.create_subprocess_exec(
        str(interpreter),
        str(Path(__file__).with_name("agent_loop_ai_consumer.py")),
        "/usr/bin/false",
        "--http-fd",
        str(listener.fileno()),
        pass_fds=(listener.fileno(),),
        env={**os.environ, "UIKANA_DATA_DIR": str(tmp_path / "ai")},
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    listener.close()
    settings = SettingsService(
        tmp_path / "settings.json", ContractKeychain(), SettingsFile(model="fixture")
    )
    ai = AiServiceClient(ai_url)
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        async with httpx.AsyncClient(
            base_url=ai_url, timeout=2, trust_env=False
        ) as external:
            async with asyncio.timeout(25):
                while True:
                    try:
                        if (await external.get("/fixture/control")).is_success:
                            break
                    except httpx.TransportError:
                        pass
                    if process.returncode is not None:
                        pytest.fail("AI 测试服务启动失败")
                    await asyncio.sleep(0.05)
            stream_task = asyncio.create_task(
                api_client.post(
                    "/api/v1/chat/stream",
                    json={
                        "conversationId": conversation,
                        "messages": [{"role": "user", "content": "什么是 RAG？"}],
                    },
                )
            )
            try:
                async with asyncio.timeout(10):
                    while not (await external.get("/fixture/control")).json()[
                        "entered"
                    ]:
                        if stream_task.done():
                            pytest.fail(stream_task.result().text)
                        await asyncio.sleep(0.02)
                async with local_store.transaction():
                    run = local_store.read_items(RUNS_INDEX)[0]
                path = f"/api/v1/agent-runs/{run['id']}/inputs"
                supplement = {
                    "conversationId": conversation,
                    "inputId": str(uuid4()),
                    "text": "请介绍一下你自己",
                }
                one, two = await asyncio.gather(
                    *(api_client.post(path, json=supplement) for _ in range(2))
                )
                assert sorted([one.status_code, two.status_code]) == [200, 201]
                assert one.json()["messageId"] == two.json()["messageId"]
            finally:
                await external.post("/fixture/release")
                response = await asyncio.wait_for(stream_task, 15)
            assert (
                response.text.count("收到补充后的答复") == 1
                and "封口前的旧候选" not in response.text
            )
            assert "_agent_input_status" not in response.text
            assert (await external.get("/fixture/control")).json()["calls"] == 2
            assert (await api_client.post(path, json=supplement)).json()[
                "state"
            ] == "consumed"
            late = await api_client.post(
                path,
                json={**supplement, "inputId": str(uuid4()), "text": "什么是 RAG？"},
            )
            assert late.json()["state"] == "follow_up"
            trigger = {
                "conversationId": conversation,
                "messages": [
                    {
                        "id": late.json()["messageId"],
                        "role": "user",
                        "content": "什么是 RAG？",
                    }
                ],
            }
            first, duplicate = await asyncio.gather(
                *(
                    api_client.post("/api/v1/chat/stream", json=trigger)
                    for _ in range(2)
                )
            )
            assert sum("event: done" in r.text for r in [first, duplicate]) == 1
            assert len(local_store.read_items(RUNS_INDEX)) == 2
    finally:
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.communicate(), 12)
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)


@pytest.mark.parametrize("cancel_parent", [False, True])
async def test_cancel_running_subtask_over_real_http(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    cancel_parent: bool,
) -> None:
    from app.schemas.agent_runtime import ToolSettingsIn

    workspace = tmp_path / "cancel-workspace"
    workspace.mkdir()
    (workspace / "fixture.txt").write_text("隔离只读资料", encoding="utf-8")
    wrapper = tmp_path / "cancel-sandbox"
    wrapper.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    wrapper.chmod(0o700)
    conversation = "subtask-cancel"
    path = f"/api/v1/conversations/{conversation}"
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id=conversation, title="独立子任务取消")
    )
    runtime = AgentRuntimeService(local_store)
    await runtime.save_workspace(
        conversation, WorkspaceIn(workspacePath=str(workspace))
    )
    await runtime.save_tool_settings(
        conversation, ToolSettingsIn(toolApprovalMode="yolo")
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    ai_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    interpreter = Path(__file__).resolve().parents[2] / "ai_service/.venv/bin/python"
    process = await asyncio.create_subprocess_exec(
        str(interpreter),
        str(Path(__file__).with_name("agent_loop_ai_consumer.py")),
        str(wrapper),
        "--http-fd",
        str(listener.fileno()),
        pass_fds=(listener.fileno(),),
        env={**os.environ, "UIKANA_DATA_DIR": str(tmp_path / "ai")},
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    listener.close()
    ai = AiServiceClient(ai_url)
    settings = SettingsService(
        tmp_path / "settings.json", ContractKeychain(), SettingsFile(model="fixture")
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings
    pending = None
    try:
        async with httpx.AsyncClient(
            base_url=ai_url, timeout=2, trust_env=False
        ) as external:
            async with asyncio.timeout(20):
                while True:
                    try:
                        if (await external.post("/fixture/release")).is_success:
                            break
                    except httpx.TransportError:
                        pass
                    if process.returncode is not None:
                        pytest.fail("AI 测试服务启动失败")
                    await asyncio.sleep(0.05)
            assert (
                await api_client.put(
                    path + "/run-options",
                    json={"triggerMessageId": "root-message", "readOnlySubtasks": True},
                )
            ).status_code == 200
            user = {
                "id": "root-message",
                "role": "user",
                "content": "运行 `echo fixture`",
            }
            assert (await api_client.post(path + "/messages", json=user)).is_success
            pending = asyncio.create_task(
                api_client.post(
                    "/api/v1/chat/stream",
                    json={
                        "conversationId": conversation,
                        "messages": [
                            {"role": "system", "content": "挂起夹具"},
                            user,
                        ],
                    },
                )
            )
            async with asyncio.timeout(10):
                while not (await external.get("/fixture/control")).json()[
                    "childWaiting"
                ]:
                    if pending.done():
                        pytest.fail(pending.result().text)
                    await asyncio.sleep(0.03)
            parent, child = local_store.read_items(RUNS_INDEX)
            run_id = parent["id"] if cancel_parent else child["id"]
            cancel_url = f"/api/v1/agent-runs/{run_id}/cancel"
            cancelled = await api_client.post(
                cancel_url, json={"conversationId": conversation}
            )
            assert cancelled.status_code in {200, 202}, cancelled.text
            (result,) = await asyncio.wait_for(
                asyncio.gather(pending, return_exceptions=True), 10
            )
            if not cancel_parent:
                assert (
                    isinstance(result, httpx.Response)
                    and "完成候选保密标记" in result.text
                )
            async with asyncio.timeout(5):
                while (await external.get("/fixture/control")).json()["childWaiting"]:
                    await asyncio.sleep(0.03)
            repeated = await api_client.post(
                cancel_url, json={"conversationId": conversation}
            )
            assert (
                repeated.status_code == 200 and repeated.json()["status"] == "cancelled"
            )
            current, stopped = local_store.read_items(RUNS_INDEX)
            assert current["status"] == ("cancelled" if cancel_parent else "completed")
            assert stopped["status"] == "cancelled"
            operations = await api_client.get(path + "/agent-operations")
            assert [item["status"] for item in operations.json()["items"]] == [
                "cancelled"
            ]
            assert not local_store.agent_stream_owners
            assert len(local_store.read_items("agent/command-jobs/index.json")) == (
                0 if cancel_parent else 1
            )
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.communicate(), 12)
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
