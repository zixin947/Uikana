import asyncio
import base64
import json
import os
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.api.chat import recover_goal_rounds
from app.dependencies import get_ai_service_client, get_settings_service
from app.errors import ApiError
from app.main import app
from app.schemas.agent_runtime import ToolSettingsIn, WorkspaceIn
from app.schemas.conversations import ConversationCreateIn, PlanDecisionIn
from app.services.agent_runtime import RUNS_INDEX, AgentRuntimeService
from app.services.ai_client import AiServiceClient
from app.services.chat_history import ChatHistoryService
from app.services.mcp import McpService
from app.services.rag import RagService
from app.services.run_options import OPTIONS, PLAN_CONFIRMATION, RunOptions
from app.services.settings import SettingsFile, SettingsService
from app.sse import parse_sse_event
from app.store import LocalStore
from tests.test_skill_runtime_contract import (
    ContractKeychain,
    ContractMcpSecrets,
    strict_ai_command,
)

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "mode",
    [
        "ready",
        "question",
        "clarify",
        "wait",
        "durable_wait",
        "race",
        "race_aba",
        "resolve_timeout",
        "duplicate_resume",
        "restart",
        "failed_job",
        "commit_failure",
        "confirm_request_lost",
        "confirm_response_lost",
        "managed_goal",
        "managed_goal_restart",
        "managed_goal_project_removed",
        "managed_goal_confirmed_plan",
        "project_pass",
        "project_nonzero",
        "project_sync_race",
        "subtask",
        "subtask_denied",
    ],
)
async def test_real_ai_business_checkpoints(
    api_client: httpx.AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    wrapper = tmp_path / "sandbox-fixture"
    wrapper.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    wrapper.chmod(0o700)
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="loop-contract", title="检查点")
    )
    service = AgentRuntimeService(local_store)
    await service.save_workspace(
        "loop-contract", WorkspaceIn(workspacePath=str(workspace))
    )
    await service.save_tool_settings(
        "loop-contract", ToolSettingsIn(toolApprovalMode="yolo")
    )
    uv = shutil.which("uv")
    assert uv is not None
    process = await asyncio.create_subprocess_exec(
        *strict_ai_command(
            uv, consumer=Path(__file__).with_name("agent_loop_ai_consumer.py")
        ),
        str(wrapper),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "UIKANA_DATA_DIR": str(tmp_path / "ai-data")},
    )
    assert process.stdin is not None and process.stdout is not None
    writer, reader = process.stdin, process.stdout
    calls: list[tuple[str, int]] = []
    duplicate_status: list[int] = []
    confirmations: list[str] = []
    ready_requests: dict[str, dict[str, object]] = {}
    drained: set[str] = set()
    counts: list[tuple[int, int]] = []
    race_injected = False
    managed = mode.startswith("managed_goal")
    settle = RunOptions.settle

    async def stop_before_dispatch(self: RunOptions, run_id: str, **kwargs: str):
        following, message_id = await settle(self, run_id, **kwargs)
        return None, message_id

    if mode == "managed_goal_restart":
        monkeypatch.setattr(RunOptions, "settle", stop_before_dispatch)

    class CandidateStream(httpx.AsyncByteStream):
        def __init__(self, content: bytes, checkpoint_id: str) -> None:
            self.content = content
            self.checkpoint_id = checkpoint_id

        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield self.content
            drained.add(self.checkpoint_id)

    original_commit = local_store._commit_batch

    def fail_terminal_commit(writes: dict[str, bytes | None]) -> None:
        if any(
            path.endswith("/evidence.jsonl")
            and value
            and b'"event":"terminal"' in value
            for path, value in writes.items()
        ):
            raise OSError("测试：终态事务未提交。")
        original_commit(writes)

    if mode == "commit_failure":
        monkeypatch.setattr(local_store, "_commit_batch", fail_terminal_commit)

    async def transport(request: httpx.Request) -> httpx.Response:
        nonlocal race_injected
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        confirmation = body.get("decision") == "committed"
        if path.endswith("/resolve") and body.get("decision") == "ready":
            ready_requests[path] = body
        if confirmation:
            run_id, checkpoint_id = path.split("/")[-4:-1:2]
            assert checkpoint_id in drained
            assert local_store._pending_writes is None
            durable = LocalStore(local_store.data_dir)
            record = next(
                row for row in durable.read_items(RUNS_INDEX) if row["id"] == run_id
            )
            assert record["status"] == "completed" and record["finished_at"] is not None
            assert record["readiness"]["committed"] is True
            assert record["readiness"]["checkpoint_id"] == checkpoint_id
            ready = ready_requests[path]
            assert body == {
                "decision": "committed",
                **{
                    key: ready[key]
                    for key in (
                        "runtimeInstanceId",
                        "runtimeEpoch",
                        "sequence",
                        "localRevision",
                        "businessRevision",
                    )
                },
            }
            assert any(
                row["event"] == "terminal" and row["subject_id"] == checkpoint_id
                for row in durable.read_jsonl(f"agent/runs/{run_id}/evidence.jsonl")
            )
            confirmations.append(checkpoint_id)
            if mode == "managed_goal_project_removed" and len(confirmations) == 1:
                (workspace / ".uikana/checks.json").unlink()
            if mode == "confirm_request_lost":
                raise httpx.ConnectError("测试：未送达确认。")
        lose_ack = (
            mode == "resolve_timeout"
            and path.endswith("/resolve")
            and not any(item.endswith("/resolve") for item, _ in calls)
        )
        wire = (
            json.dumps(
                {
                    "method": request.method,
                    "path": path,
                    "body": base64.b64encode(request.content).decode(),
                    "headers": (
                        {"Uikana-Harness": request.headers["Uikana-Harness"]}
                        if "Uikana-Harness" in request.headers
                        else {}
                    ),
                }
            ).encode()
            + b"\n"
        )
        writer.write(wire)
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 20)
        assert line, "真实 AI ASGI 进程未返回响应。"
        envelope = json.loads(line)
        if "model_calls" in envelope:
            counts.append((envelope["model_calls"], envelope["jobs"]))
        if confirmation:
            assert envelope["status"] == 200
            if mode == "confirm_response_lost":
                raise httpx.ReadTimeout("测试：丢失确认回执。")
        if lose_ack:
            assert envelope["status"] == 200
            calls.append((path, 504))
            raise httpx.ReadTimeout("内部地址不得外发")
        calls.append((path, envelope["status"]))
        if mode == "duplicate_resume" and path.endswith("/resume/stream"):
            run_id = path.split("/")[-3]
            duplicate = await api_client.post(
                f"/api/v1/agent-runs/{run_id}/resume/stream"
            )
            duplicate_status.append(duplicate.status_code)
        content = base64.b64decode(envelope["body"])
        if (
            mode == "project_sync_race"
            and path.endswith("/chat/stream")
            and "runId" in body
        ):
            started = next(
                frame[1]
                for raw in content.decode().split("\n\n")
                if (frame := parse_sse_event(raw))
                and frame[1].get("kind") == "command_job_started"
            )
            # 命令同步流可先于聊天流领取启动事件，不能依赖当时的 current tool。
            await service.apply_ai_sse_event("message", started)
        if envelope["status"] == 200 and (
            mode in {"race", "race_aba"}
            and path.endswith("/resume/stream")
            and not race_injected
            and b"event: delta" in content
            or mode == "durable_wait"
            and path.endswith("/chat/stream")
        ):
            race_injected = True
            run_id = (
                json.loads(request.content)["runId"]
                if mode == "durable_wait"
                else path.split("/")[-3]
            )
            async with local_store.transaction():
                local_store.write_items(
                    "agent/approvals/index.json",
                    [
                        {
                            "id": str(uuid4()),
                            "run_id": run_id,
                            "conversation_id": "loop-contract",
                            "status": "pending",
                        }
                    ],
                )
            if mode == "race_aba":
                async with local_store.transaction():
                    local_store.write_items("agent/approvals/index.json", [])
        if mode == "ready" and path.endswith("/resume/stream"):
            content += content.rstrip().split(b"\n\n")[-1] + b"\n\n"
        if path.endswith("/resume/stream"):
            for raw in content.decode().split("\n\n"):
                frame = parse_sse_event(raw)
                if frame and frame[0] == "delta" and frame[1].get("checkpointId"):
                    return httpx.Response(
                        envelope["status"],
                        stream=CandidateStream(content, frame[1]["checkpointId"]),
                    )
        negotiated = (
            envelope.get("harness")
            if managed
            or mode
            in {
                "clarify",
                "question",
                "managed_goal",
                "project_pass",
                "project_nonzero",
                "project_sync_race",
                "subtask",
                "subtask_denied",
            }
            else None
        )
        return httpx.Response(
            envelope["status"],
            content=content,
            headers={"Uikana-Harness": negotiated} if negotiated else {},
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(
            transport=httpx.MockTransport(transport), **kwargs
        ),
    )
    settings = SettingsService(
        tmp_path / "settings.json",
        ContractKeychain(),
        SettingsFile(model="strict-model", temperature=0),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: AiServiceClient(
        "http://ai.test"
    )
    app.dependency_overrides[get_settings_service] = lambda: settings
    try:
        prompts = {
            "question": "什么是 RAG？",
            "clarify": "照之前说的处理好再告诉我。",
            "wait": "照之前说的处理好再告诉我。",
            "restart": "照之前说的处理好再告诉我。",
            "failed_job": "运行 `false`",
            "project_nonzero": "运行 `false`",
            "managed_goal": "运行 `echo fixture`\n运行 `echo second`",
        }
        prompt = (
            prompts["managed_goal"]
            if managed
            else prompts.get(mode, "运行 `echo fixture`")
        )
        opts: dict[str, object] = {"triggerMessageId": "harness-trigger"}
        route = "/api/v1/conversations/loop-contract"
        plan_id = None
        if mode == "managed_goal_confirmed_plan":
            history = ChatHistoryService(local_store)
            plan = await history.create_plan(
                "loop-contract",
                source_message_id=None,
                content_markdown=prompt,
            )
            await history.decide_plan(
                "loop-contract", plan.id, PlanDecisionIn(decision="start")
            )
            plan_id = plan.id
            prompt = PLAN_CONFIRMATION
        if managed:
            changed = await api_client.patch(
                route, json={"goalText": prompt, "goalStatus": "running"}
            )
            assert changed.status_code == 200, changed.text
            goal = await api_client.get(route + "/goal")
            opts.update(autoContinue=True, goalId=goal.json()["goal"]["id"])
        if mode.startswith("project_") or mode == "managed_goal_project_removed":
            (workspace / ".uikana").mkdir()
            command = ["false"] if mode == "project_nonzero" else ["echo", "fixture"]
            (workspace / ".uikana/checks.json").write_text(
                json.dumps(
                    {
                        "checks": [
                            {
                                "id": "unit.test",
                                "argv": command,
                                "cwd": ".",
                                "expectedExitCode": (
                                    1 if mode == "project_nonzero" else 0
                                ),
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            opts["projectChecks"] = True
        if mode.startswith("subtask"):
            (workspace / "fixture.txt").write_text("临时文件内容", encoding="utf-8")
            (workspace / "outside.txt").write_text("其他文件", encoding="utf-8")
            opts["readOnlySubtasks"] = True
        if len(opts) > 1:
            armed = await api_client.put(route + "/run-options", json=opts)
            assert armed.status_code == 200, armed.text
            assert not counts or counts[-1] == (0, 0)
            saved = await api_client.post(
                route + "/messages",
                json={"id": "harness-trigger", "role": "user", "content": prompt},
            )
            assert saved.status_code in {200, 201}, saved.text
        response = await api_client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "loop-contract",
                "messages": [
                    *(
                        [{"role": "system", "content": "拒绝夹具"}]
                        if mode == "subtask_denied"
                        else []
                    ),
                    {
                        "role": "user",
                        "content": prompt,
                        **({"id": "harness-trigger"} if len(opts) > 1 else {}),
                    },
                ],
                **({"collaborationMode": "goal"} if managed else {}),
                **({"planId": plan_id} if plan_id else {}),
            },
        )
        assert response.status_code == 200
        frames = [
            parse_sse_event(frame) for frame in response.text.strip().split("\n\n")
        ]
        assert all(frame is not None for frame in frames)
        assert "_agent_readiness_requested" not in response.text
        assert "contract-api-key" not in response.text
        runs = local_store.read_items(RUNS_INDEX)
        if mode.startswith("subtask"):
            assert len(runs) == 2, response.text
            parent, child = runs
            assert parent["status"] == "completed", response.text
            assert child["parent_run_id"] == parent["id"]
            status = "failed" if mode == "subtask_denied" else "completed"
            assert child["status"] == status, response.text
            assert response.text.count("完成候选保密标记") == 1
            assert "子任务保密结果" not in response.text
            assert (
                "临时文件内容" not in response.text
                and "outside.txt" not in response.text
            )
            assert len(local_store.read_items("agent/command-jobs/index.json")) == 1
            child_out = await api_client.get(f"/api/v1/agent-runs/{child['id']}")
            assert child_out.json()["parentRunId"] == parent["id"]
            operations = await api_client.get(route + "/agent-operations")
            assert [
                (item["subjectType"], item["subjectId"])
                for item in operations.json()["items"]
            ] == [("agent_run", child["id"])]
            assert len(confirmations) == 1
            assert parent["loop"]["modelCalls"] == counts[-1][0]
            wrong = await api_client.post(
                f"/api/v1/agent-runs/{child['id']}/cancel",
                json={"conversationId": "other"},
            )
            assert wrong.status_code == 404
            repeated = await api_client.post(
                f"/api/v1/agent-runs/{child['id']}/cancel",
                json={"conversationId": "loop-contract"},
            )
            assert repeated.status_code == 200 and repeated.json()["status"] == status
            return
        if mode == "managed_goal_restart":
            assert len(runs) == 1 and runs[0]["status"] == "completed", response.text
            option = local_store.read_items(OPTIONS)[0]
            assert (
                option["state"] == "armed"
                and option["previous_run_id"] == runs[0]["id"]
            )
            recovered_store = LocalStore(local_store.data_dir)
            client = AiServiceClient("http://ai.test")
            rag = RagService(recovered_store, client, ContractKeychain(), "")
            mcp = McpService(recovered_store, client, ContractMcpSecrets())
            monkeypatch.setattr(RunOptions, "settle", settle)
            await recover_goal_rounds(recovered_store, client, settings, rag, mcp)
            await recover_goal_rounds(recovered_store, client, settings, rag, mcp)
            runs = local_store.read_items(RUNS_INDEX)
            assert runs[-1]["id"] == option["reserved_run_id"]
        if mode == "managed_goal_project_removed":
            assert len(runs) == 2 and runs[0]["status"] == "completed", response.text
            assert runs[1]["status"] != "completed"
            assert runs[1]["project_check_keys"] == runs[0]["project_check_keys"]
            assert (
                len(confirmations) == 1 and response.text.count("完成候选保密标记") == 1
            )
            return
        if managed:
            assert len(runs) == 2, response.text
            assert [row["status"] for row in runs] == ["completed", "waiting_host"]
            assert len(confirmations) == 1
            assert response.text.count("完成候选保密标记") == 1
            assert response.text.count("goal_turn_committed") == 1
            option = await api_client.get(route + "/run-options")
            assert option.json()["state"] == "waiting"
            assert (
                await api_client.patch(route, json={"goalStatus": "completed"})
            ).status_code == 409
            accepted = await api_client.patch(
                route,
                json={"goalStatus": "completed"},
                headers={"If-Match": option.headers["ETag"]},
            )
            assert accepted.status_code == 200, accepted.text
            resumed = await api_client.post(
                f"/api/v1/agent-runs/{runs[-1]['id']}/resume/stream"
            )
            assert resumed.text.count("完成候选保密标记") == 1, resumed.text
            assert len(confirmations) == 2 and counts[-1] == (4, 2)
            messages = await api_client.get(route + "/messages")
            assert (
                sum(m["role"] == "assistant" for m in messages.json()["messages"]) == 2
            )
            return
        assert len(runs) == 1
        run = runs[0]
        if mode.startswith("project_"):
            assert run.get("project_checks") == ["passed"], response.text
            assert (
                "projectOrigin" not in response.text
                and "projectEffectRevision" not in response.text
            )
            if mode == "project_nonzero":
                assert run["status"] != "completed"
                assert "完成候选保密标记" not in response.text
                assert (
                    local_store.read_items("agent/command-jobs/index.json")[0][
                        "exit_code"
                    ]
                    == 1
                )
            else:
                assert run["status"] == "completed", response.text
            return
        if mode == "clarify":
            path = f"/api/v1/agent-runs/{run['id']}"
            assert run["loop"]["code"] == "agent_clarification_required"
            assert "完成候选保密标记" not in response.text
            item = {
                "conversationId": "loop-contract",
                "inputId": str(uuid4()),
                "text": "只需解释 RAG",
                "replyToCheckpointId": run["loop"]["checkpointId"],
            }
            for status in (201, 200):
                posted = await api_client.post(path + "/inputs", json=item)
                assert posted.status_code == status, posted.text
                assert posted.json()["state"] == "queued"
            wrong = await api_client.post(
                path + "/inputs", json={**item, "conversationId": "other"}
            )
            assert wrong.status_code == 404
            conflict = await api_client.post(
                path + "/inputs", json={**item, "text": "其他内容"}
            )
            assert conflict.status_code == 409
            resumed = await api_client.post(path + "/resume/stream")
            assert resumed.text.count("完成候选保密标记") == 1, resumed.text
            assert (
                "_agent_input_status" not in resumed.text
                and "只需解释 RAG" not in resumed.text
            )
            assert local_store.read_items(RUNS_INDEX)[0]["status"] == "completed"
            assert (await api_client.post(path + "/inputs", json=item)).json()[
                "state"
            ] == "consumed"
            late = await api_client.post(
                path + "/inputs",
                json={**item, "inputId": str(uuid4()), "text": "下一轮补充"},
            )
            assert late.status_code == 201 and late.json()["state"] == "follow_up"
            history = await ChatHistoryService(local_store).list_messages(
                "loop-contract"
            )
            assert [m.content for m in history.messages].count("只需解释 RAG") == 1
            records = local_store.read_jsonl(f"agent/runs/{run['id']}/inputs.jsonl")
            assert "只需解释 RAG" not in json.dumps(records, ensure_ascii=False)
            assert counts[-1] == (2, 0) and len(confirmations) == 1
            return
        if mode == "question":
            assert run["status"] == "completed"
            assert run["finished_at"] is not None
            assert [
                frame[1]["delta"] for frame in frames if frame and frame[0] == "delta"
            ] == ["完成候选保密标记"]
            assert not local_store.read_items("agent/command-jobs/index.json")
            assert not any(path.endswith("/resolve") for path, _ in calls)
            return
        if mode == "failed_job":
            assert run["status"] == "failed"
            assert (
                local_store.read_items("agent/command-jobs/index.json")[0]["exit_code"]
                == 1
            )
            assert "完成候选保密标记" not in response.text
            assert not any(path.endswith("/resolve") for path, _ in calls)
            return
        ledger = local_store.read_jsonl(f"agent/runs/{run['id']}/evidence.jsonl")
        assert any(item["event"] == "readiness" for item in ledger)
        assert [item["sequence"] for item in ledger] == list(range(1, len(ledger) + 1))
        serialized = json.dumps(ledger, ensure_ascii=False)
        assert not any(
            secret in serialized
            for secret in (
                str(workspace),
                "echo fixture",
                "完成候选保密标记",
                "contract-api-key",
            )
        )
        if mode == "commit_failure":
            assert run["status"] != "completed"
            assert "完成候选保密标记" not in response.text
            assert not confirmations and not any(
                item["event"] == "terminal" for item in ledger
            )
            return
        if mode in {
            "ready",
            "duplicate_resume",
            "confirm_request_lost",
            "confirm_response_lost",
        }:
            assert run["status"] == "completed"
            assert run["finished_at"] is not None
            assert response.text.count("完成候选保密标记") == 1
            assert sum(item["event"] == "terminal" for item in ledger) == 1
            assert len(confirmations) == 1
            duplicate = await api_client.post(
                f"/api/v1/agent-runs/{run['id']}/resume/stream"
            )
            assert duplicate.status_code == 409
            if mode == "duplicate_resume":
                assert duplicate_status == [409]
        else:
            assert "完成候选保密标记" not in response.text
            assert run["status"] == "waiting_host" and run["finished_at"] is None
            assert run["loop"]["phase"] == "waiting_input"
            assert not any(item["event"] == "terminal" for item in ledger)
            assert any(path.endswith("/resolve") for path, _ in calls)
            if mode == "resolve_timeout":
                resumed = await api_client.post(
                    f"/api/v1/agent-runs/{run['id']}/resume/stream"
                )
                assert resumed.text.count("完成候选保密标记") == 1
                assert local_store.read_items(RUNS_INDEX)[0]["status"] == "completed"
            if mode in {"wait", "durable_wait"}:
                assert not any(path.endswith("/resume/stream") for path, _ in calls)
            if mode == "durable_wait":
                async with local_store.transaction():
                    approvals = local_store.read_items("agent/approvals/index.json")
                    approvals[0]["status"] = "approved"
                    local_store.write_items("agent/approvals/index.json", approvals)
                resumed = await api_client.post(
                    f"/api/v1/agent-runs/{run['id']}/resume/stream"
                )
                assert resumed.text.count("完成候选保密标记") == 1
                assert local_store.read_items(RUNS_INDEX)[0]["status"] == "completed"
            if mode in {"race", "race_aba"}:
                assert run["loop"]["code"] == "agent_completion_conflict"
                assert not confirmations
                previous = run["readiness"]["checkpoint_id"]
                resume_path = f"/api/v1/agent-runs/{run['id']}/resume/stream"
                if mode == "race":
                    waiting = await api_client.post(resume_path)
                    assert "完成候选保密标记" not in waiting.text
                    current = local_store.read_items(RUNS_INDEX)[0]
                    assert (
                        current["status"] == "waiting_host"
                        and current["finished_at"] is None
                    )
                    assert current["readiness"]["checkpoint_id"] != previous
                    assert not confirmations
                    async with local_store.transaction():
                        approvals = local_store.read_items("agent/approvals/index.json")
                        approvals[0]["status"] = "approved"
                        local_store.write_items("agent/approvals/index.json", approvals)
                resumed = await api_client.post(resume_path)
                assert resumed.text.count("完成候选保密标记") == 1
                assert resumed.text.count("event: done") == 1
                current = local_store.read_items(RUNS_INDEX)[0]
                assert current["status"] == "completed"
                assert confirmations == [current["readiness"]["checkpoint_id"]]
                assert confirmations[0] != previous
                assert counts[-1] == (2, 1)
                assert (
                    sum(
                        item["event"] == "terminal"
                        for item in local_store.read_jsonl(
                            f"agent/runs/{run['id']}/evidence.jsonl"
                        )
                    )
                    == 1
                )
            if mode == "restart":
                await transport(httpx.Request("POST", "http://ai.test/fixture/restart"))
                resumed = await api_client.post(
                    f"/api/v1/agent-runs/{run['id']}/resume/stream"
                )
                assert "完成候选保密标记" not in resumed.text
                assert local_store.read_items(RUNS_INDEX)[0]["status"] == "interrupted"
    finally:
        writer.close()
        await writer.wait_closed()
        await asyncio.wait_for(process.communicate(), 20)
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)


async def test_evidence_tail_recovery_interrupts_unsettled_run(
    local_store: LocalStore,
) -> None:
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="loop-repair", title="恢复")
    )
    service = AgentRuntimeService(local_store)
    run_id = await service.create_agent_run_record("loop-repair", model="fixture")
    await service.apply_ai_sse_event(
        "done", {"status": "waiting_host"}, default_run_id=run_id
    )
    assert (await service.get_agent_run_snapshot(run_id)).finished_at is None
    with pytest.raises(ApiError, match="运行终态无效"):
        await service.apply_ai_sse_event(
            "done", {"status": "future_status"}, default_run_id=run_id
        )
    path = f"agent/runs/{run_id}/evidence.jsonl"
    local_store.write_text(path, '{"event_id":"safe","sequence":1}\n{')
    recovered = LocalStore(local_store.data_dir)
    await recovered.initialize()
    run = await AgentRuntimeService(recovered).get_agent_run(run_id)
    assert run.status == "interrupted" and run.finished_at is not None
    assert recovered.read_jsonl(path) == [{"event_id": "safe", "sequence": 1}]
