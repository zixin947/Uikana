from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.services.keychain import ApiKeyStore
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse
from tests.chat_budget_fake import BudgetPassingAiClient


class FakeKeychain(ApiKeyStore):
    async def get(self) -> str | None:
        return "saved-key"

    async def set(self, api_key: str) -> None:
        del api_key

    async def delete(self) -> None:
        return None


class PlanAwareAiClient(BudgetPassingAiClient):
    def __init__(self) -> None:
        self.chat_payloads: list[dict[str, object]] = []

    async def stream_chat(self, payload: dict[str, object]) -> AsyncIterator[bytes]:
        self.chat_payloads.append(payload)
        yield encode_sse("message", {"role": "assistant"})
        if payload.get("collaborationMode") == "plan":
            yield encode_sse("delta", {"delta": "计划：先检查，再实现，最后验证。"})
            yield encode_sse("done", {"status": "plan_ready"})
            return
        if payload.get("collaborationMode") == "goal":
            yield encode_sse(
                "message",
                {
                    "kind": "goal_state",
                    "summary": "正在推进目标闭环",
                    "todos": [
                        {
                            "id": "todo-1",
                            "text": "写入目标状态",
                            "status": "completed",
                        },
                        {
                            "id": "todo-2",
                            "text": "等待用户验收",
                            "status": "pending",
                        },
                    ],
                    "evidence": [
                        {
                            "kind": "verification",
                            "summary": "已生成持久化事件",
                            "command": "pytest tests/test_conversation_plans.py",
                        }
                    ],
                    "verificationStatus": "pending",
                    "updatedAt": 123,
                },
            )
            yield encode_sse("done", {"status": "goal_waiting_confirmation"})
            return
        yield encode_sse("delta", {"delta": "执行完成"})
        yield encode_sse("done", {"status": "completed"})


@pytest.fixture
def settings_service(tmp_path: Path) -> SettingsService:
    return SettingsService(
        tmp_path / "settings.json",
        FakeKeychain(),
        SettingsFile(
            baseUrl="https://models.test/v1",
            model="test-model",
            temperature=0,
        ),
        "saved-key",
    )


@pytest.fixture
def fake_ai_client() -> PlanAwareAiClient:
    return PlanAwareAiClient()


@pytest.mark.anyio
async def test_plan_stream_persists_active_plan_and_execute_injects_confirmed_plan(
    api_client: AsyncClient,
    settings_service: SettingsService,
    fake_ai_client: PlanAwareAiClient,
) -> None:
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_ai_service_client] = lambda: fake_ai_client

    async with api_client as client:
        conversation_response = await client.post(
            "/api/v1/conversations",
            json={"id": "conv-plan", "title": "计划测试"},
        )
        assert conversation_response.status_code == 200

        plan_response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-plan",
                "collaborationMode": "plan",
                "messages": [{"id": "msg-user", "role": "user", "content": "先给计划"}],
            },
        )

        assert plan_response.status_code == 200
        assert "plan_proposed" in plan_response.text
        active_response = await client.get(
            "/api/v1/conversations/conv-plan/plans/active"
        )
        active = active_response.json()["plan"]
        assert active["status"] == "pending"
        assert active["contentMarkdown"] == "计划：先检查，再实现，最后验证。"

        rejected_execute = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-plan",
                "planId": active["id"],
                "messages": [{"id": "msg-exec-1", "role": "user", "content": "执行"}],
            },
        )
        assert rejected_execute.status_code == 200
        assert "plan_not_confirmed" in rejected_execute.text

        decision_response = await client.post(
            f"/api/v1/conversations/conv-plan/plans/{active['id']}/decision",
            json={"decision": "start", "assistantMessageId": "msg-assistant-plan"},
        )
        assert decision_response.status_code == 200
        assert decision_response.json()["status"] == "confirmed"

        execute_response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-plan",
                "planId": active["id"],
                "messages": [{"id": "msg-exec-2", "role": "user", "content": "执行"}],
            },
        )
        assert execute_response.status_code == 200

    execute_payload = fake_ai_client.chat_payloads[-1]
    assert execute_payload["messages"][0]["role"] == "system"  # type: ignore[index]
    assert "用户已经确认以下计划" in execute_payload["messages"][0]["content"]  # type: ignore[index]


@pytest.mark.anyio
async def test_goal_stream_persists_runtime_state_and_restores_active_goal(
    api_client: AsyncClient,
    settings_service: SettingsService,
    fake_ai_client: PlanAwareAiClient,
) -> None:
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_ai_service_client] = lambda: fake_ai_client

    async with api_client as client:
        conversation_response = await client.post(
            "/api/v1/conversations",
            json={"id": "conv-goal", "title": "目标测试"},
        )
        assert conversation_response.status_code == 200

        goal_response = await client.patch(
            "/api/v1/conversations/conv-goal",
            json={
                "collaborationMode": "goal",
                "goalText": "把目标功能做完整",
                "goalStatus": "running",
            },
        )
        assert goal_response.status_code == 200
        assert goal_response.json()["goalStatus"] == "running"

        stream_response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-goal",
                "collaborationMode": "goal",
                "goalText": "把目标功能做完整",
                "messages": [
                    {
                        "id": "msg-goal-user",
                        "role": "user",
                        "content": "继续做完",
                    }
                ],
            },
        )
        assert stream_response.status_code == 200
        assert "goal_state" in stream_response.text
        assert "goal_waiting_confirmation" in stream_response.text

        active_goal_response = await client.get("/api/v1/conversations/conv-goal/goal")
        assert active_goal_response.status_code == 200
        active_goal = active_goal_response.json()["goal"]
        assert active_goal["status"] == "waiting_confirmation"
        assert active_goal["userPrompt"] == "把目标功能做完整"
        assert active_goal["summary"] == "正在推进目标闭环"
        assert active_goal["todos"][0]["status"] == "completed"
        assert active_goal["evidence"] == ["已生成持久化事件"]
        assert active_goal["evidenceDetails"][0]["kind"] == "verification"
        assert active_goal["evidenceDetails"][0]["command"] == (
            "pytest tests/test_conversation_plans.py"
        )
        assert active_goal["verificationStatus"] == "pending"

        conversations_response = await client.get("/api/v1/conversations")
        conversation = conversations_response.json()["conversations"][0]
        assert conversation["goalStatus"] == "waiting_confirmation"
        assert conversation["collaborationMode"] == "goal"

        completed_response = await client.patch(
            "/api/v1/conversations/conv-goal",
            json={"collaborationMode": "chat", "goalStatus": "completed"},
        )
        assert completed_response.status_code == 200
        assert completed_response.json()["goalStatus"] == "completed"

        restored_response = await client.get("/api/v1/conversations/conv-goal/goal")
        assert restored_response.status_code == 200
        assert restored_response.json()["goal"] is None

    goal_payload = fake_ai_client.chat_payloads[-1]
    assert goal_payload["goalState"]["userPrompt"] == "把目标功能做完整"  # type: ignore[index]
    assert goal_payload["goalState"]["todos"] == []  # type: ignore[index]
