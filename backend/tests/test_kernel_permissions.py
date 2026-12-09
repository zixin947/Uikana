import json
import tomllib
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.errors import ApiError
from app.schemas.agent_runtime import AgentRunOut, QuestionAnswerIn
from app.services.kernel_acp import AcpError
from app.services.kernel_questions import check_answers, parse_question
from app.services.kernel_runtime import (
    KernelRuntime,
    KernelTurn,
    _can_grant_for_session,
    _config_text,
    get_kernel_runtime,
)
from app.services.settings import SettingsFile
from app.services.workspace_settings import (
    CONVERSATIONS_INDEX,
    WorkspaceSettingsService,
)
from app.store import LocalStore, now_ms


@pytest.mark.anyio
async def test_session_modes_read_old_values_without_migrating(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    first = (
        (await api_client.post("/api/v1/conversations", json={"title": "旧会话"}))
        .raise_for_status()
        .json()["id"]
    )
    second = (
        (await api_client.post("/api/v1/conversations", json={"title": "新会话"}))
        .raise_for_status()
        .json()["id"]
    )
    first_route = f"/api/v1/conversations/{first}/tool-settings"
    second_route = f"/api/v1/conversations/{second}/tool-settings"
    async with local_store.transaction():
        conversations = local_store.read_items(CONVERSATIONS_INDEX)
        next(item for item in conversations if item["id"] == first).update(
            tool_approval_mode="ask"
        )
        local_store.write_items(CONVERSATIONS_INDEX, conversations)

    assert (await api_client.get(first_route)).json()["toolApprovalMode"] == "auto"
    assert (
        next(
            item
            for item in local_store.read_items(CONVERSATIONS_INDEX)
            if item["id"] == first
        )["tool_approval_mode"]
        == "ask"
    )
    assert (
        await api_client.put(first_route, json={"toolApprovalMode": "plan"})
    ).raise_for_status().json()["toolApprovalMode"] == "plan"
    reopened = WorkspaceSettingsService(LocalStore(local_store.data_dir))
    assert (await reopened.get_tool_settings(first)).tool_approval_mode == "plan"
    assert (await api_client.get(second_route)).json()["toolApprovalMode"] == "auto"
    for old_value in ("ask", "auto", "yolo"):
        assert (
            await api_client.put(first_route, json={"toolApprovalMode": old_value})
        ).raise_for_status().json()["toolApprovalMode"] == "auto"


@pytest.mark.anyio
async def test_failed_native_switch_does_not_save_the_new_mode(
    api_client: AsyncClient, local_store: LocalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation = (
        (await api_client.post("/api/v1/conversations", json={"title": "运行中会话"}))
        .raise_for_status()
        .json()["id"]
    )
    runtime = get_kernel_runtime(local_store)
    timestamp = now_ms()
    turn = KernelTurn(
        AgentRunOut(
            id=uuid4(),
            conversationId=conversation,
            triggerMessageId=None,
            status="running",
            workspacePath="",
            workspacePlatform="macos",
            toolApprovalMode="auto",
            model="test",
            failureReason=None,
            interruptedReason=None,
            createdAt=timestamp,
            updatedAt=timestamp,
            startedAt=timestamp,
            finishedAt=None,
        ),
        mode_ready=True,
    )
    runtime.active[turn.run.id] = turn

    async def reject_mode(active: KernelTurn, mode: str) -> None:
        assert active is turn and mode == "plan"
        raise AcpError("RPC refused")

    monkeypatch.setattr(runtime, "_set_native_mode", reject_mode)
    route = f"/api/v1/conversations/{conversation}/tool-settings"
    response = await api_client.put(route, json={"toolApprovalMode": "plan"})
    assert response.status_code == 409
    assert (await api_client.get(route)).json()["toolApprovalMode"] == "auto"
    assert turn.collaboration_mode == "chat"
    assert not turn.cancelled.is_set()


def test_session_grants_respect_protected_decisions_and_powershell() -> None:
    assert _can_grant_for_session("write_file", {})
    assert not _can_grant_for_session("exit_plan_mode", {})
    assert not _can_grant_for_session("write_file", {"fresh": True})
    assert not _can_grant_for_session("PowerShell", {})
    assert not _can_grant_for_session("bash", {})
    assert not _can_grant_for_session(
        "bash", {"commandSchemaVersion": 1, "argv": ["env", "PowerShell.exe"]}
    )
    assert _can_grant_for_session(
        "bash", {"commandSchemaVersion": 1, "argv": ["printf", "hello"]}
    )


@pytest.mark.parametrize("bound_workspace", [True, False])
def test_native_ask_tool_disabled(tmp_path: Path, bound_workspace: bool) -> None:
    text = _config_text(
        SettingsFile(),
        "http://127.0.0.1:8000",
        tmp_path,
        tmp_path / "skills",
        [],
        [],
        bound_workspace=bound_workspace,
        vision=False,
    )
    config = tomllib.loads(text)
    assert config["agent"] == {"max_subagent_depth": 2, "max_subagent_concurrency": 4}
    tools = config["tools"]
    assert tools["disabled"] == ["ask"]
    assert "ask" not in tools["enabled"]


def test_native_ask_tool_only_for_attended_turns(tmp_path: Path) -> None:
    text = _config_text(
        SettingsFile(),
        "http://127.0.0.1:8000",
        tmp_path,
        tmp_path / "skills",
        [],
        [],
        bound_workspace=False,
        vision=False,
        ask_user=True,
    )
    tools = tomllib.loads(text)["tools"]
    assert tools["disabled"] == []
    assert "ask" in tools["enabled"]


def test_question_answers_follow_the_card() -> None:
    item = parse_question(
        uuid4(),
        "conv_1",
        {
            "questions": [
                {
                    "id": "q1",
                    "question": "数据库？",
                    "options": [{"label": "SQLite"}, {"label": "Postgres"}],
                },
                {
                    "id": "q2",
                    "question": "平台？",
                    "multiSelect": True,
                    "options": [{"label": "macOS"}, {"label": "Linux"}],
                },
            ]
        },
    )
    assert item is not None
    answers = check_answers(
        item,
        [
            QuestionAnswerIn(questionId="q1", other="  JSON 文件  "),
            QuestionAnswerIn(questionId="q2", selected=["macOS"], other="Windows"),
        ],
    )
    assert [(a.question_id, a.selected, a.other) for a in answers] == [
        ("q1", [], "JSON 文件"),
        ("q2", ["macOS"], "Windows"),
    ]
    assert check_answers(item, [QuestionAnswerIn(questionId="q1")]) == []
    for bad in (
        [QuestionAnswerIn(questionId="q1", selected=["SQLite", "Postgres"])],
        [QuestionAnswerIn(questionId="q1", selected=["SQLite"], other="都行")],
        [QuestionAnswerIn(questionId="q1", selected=["MySQL"])],
        [QuestionAnswerIn(questionId="q3", selected=["SQLite"])],
        [QuestionAnswerIn(questionId="q2", selected=["macOS", "macOS"])],
        [
            QuestionAnswerIn(questionId="q1", selected=["SQLite"]),
            QuestionAnswerIn(questionId="q1", selected=["Postgres"]),
        ],
    ):
        with pytest.raises(ApiError):
            check_answers(item, bad)
    for broken in (
        {},
        {"questions": [{"id": "q1", "options": []}]},
        {"questions": [{"id": "q1", "options": [{"label": "A"}, {"label": "A"}]}]},
    ):
        assert parse_question(uuid4(), "conv_1", broken) is None


def test_tool_steps_record_position_timing_and_output(tmp_path: Path) -> None:
    timestamp = now_ms()
    turn = KernelTurn(
        AgentRunOut(
            id=uuid4(),
            conversationId="conv_steps",
            triggerMessageId=None,
            status="running",
            workspacePath=str(tmp_path),
            workspacePlatform="macos",
            toolApprovalMode="auto",
            model="test",
            failureReason=None,
            interruptedReason=None,
            createdAt=timestamp,
            updatedAt=timestamp,
            startedAt=timestamp,
            finishedAt=None,
        )
    )

    def send(update: dict) -> dict:
        event = KernelRuntime.update(turn, tmp_path, update, "sk-secret")
        assert event is not None
        return json.loads(event.decode().split("data: ", 1)[1])

    send(
        {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": "先看看😀"},
        }
    )
    send(
        {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": "好"},
        }
    )
    started = send(
        {
            "sessionUpdate": "tool_call",
            "toolCallId": "t1",
            "name": "bash",
            "rawInput": {"command": "ls"},
        }
    )
    # 偏移按 UTF-16 计数，emoji 占两个单位。
    assert started["thinkingOffset"] == 5 and started["contentOffset"] == 1
    assert started["startedAt"] >= timestamp
    done = send(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t1",
            "status": "completed",
            "content": [
                {
                    "type": "content",
                    "content": {
                        "type": "text",
                        "text": "a.md\nkey=sk-secret\n" + "x" * 5000,
                    },
                }
            ],
        }
    )
    assert done["result"] == {"ok": True}
    assert done["finishedAt"] >= started["startedAt"]
    assert done["output"].startswith("a.md\nkey=[redacted]\n")
    assert done["output"].endswith("（输出过长，已截断）")
    step = turn.run.steps[0]
    assert step["status"] == "completed" and step["thinkingOffset"] == 5
    assert step["output"] == done["output"]
