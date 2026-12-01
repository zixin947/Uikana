import hashlib
import json
from collections.abc import AsyncIterator
from typing import Any, Literal, cast
from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.schemas.chat import ChatStreamIn
from app.schemas.context_compression import (
    ContextBudgetInternalOut,
    ContextCompactionCompletedEventOut,
    ContextCompactionDegradedEventOut,
    ContextCompactionStartedEventOut,
    ContextCompressionInternalOut,
    ContextEstimateInternalOut,
    ContextTimelineEventOut,
)
from app.schemas.conversations import ConversationCreateIn, MessageCreateIn
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.services.context_compression import ContextCompressionService
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse
from app.store import LocalStore

pytestmark = pytest.mark.anyio


class CompressionAi(AiServiceClient):
    def __init__(
        self,
        *,
        usage_ratio: float = 0.3662,
        fail_compact_after: int | None = None,
    ) -> None:
        self.estimate_calls: list[dict[str, Any]] = []
        self.budget_calls: list[dict[str, Any]] = []
        self.compact_calls: list[dict[str, Any]] = []
        self.stream_payloads: list[dict[str, Any]] = []
        self.usage_ratio = usage_ratio
        self.fail_compact_after = fail_compact_after
        self.warning: str | None = None

    async def check_context_budget(
        self, chat: dict[str, Any]
    ) -> ContextBudgetInternalOut:
        self.budget_calls.append({**chat})
        return ContextBudgetInternalOut(
            estimate=self._estimate(),
            protectedTokens=10,
            outputReserveTokens=3276,
            fits=True,
        )

    async def estimate_context_compression(
        self, payload: dict[str, Any]
    ) -> ContextEstimateInternalOut:
        self.estimate_calls.append(payload)
        return self._estimate()

    def _estimate(self) -> ContextEstimateInternalOut:
        return ContextEstimateInternalOut(
            model="test-model",
            contextWindowTokens=32768,
            inputTokens=12000,
            usageRatio=self.usage_ratio,
            countMethod="estimated",
            counterVersion="uikana-conservative-v1",
        )

    async def compact_context(
        self, payload: dict[str, Any]
    ) -> ContextCompressionInternalOut:
        self.compact_calls.append(payload)
        if (
            self.fail_compact_after is not None
            and len(self.compact_calls) > self.fail_compact_after
        ):
            raise AiServiceError(
                "private compact failure https://internal.invalid/secret",
                code="context_compaction_service_unavailable",
                status_code=503,
            )
        source_ids = [item["id"] for item in payload["sourceMessages"]]
        protected_ids = payload["protectedContext"].get("keyMessageIds", [])
        summary = {
            "userGoal": [
                {
                    "text": "完成当前会话任务",
                    "sourceMessageIds": source_ids[:1],
                    "confidence": "high",
                }
            ],
            "executionProcess": [],
            "majorOutputs": [],
            "unresolvedIssues": [],
            "userPreferences": [],
            "keyDecisions": [],
            "failureReasons": [],
            "keyEntities": [],
        }
        summary_sha = hashlib.sha256(
            json.dumps(summary, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        result = ContextCompressionInternalOut.model_validate(
            {
                "snapshot": {
                    "schemaVersion": 1,
                    "strategyVersion": "uikana-context-compression-v1",
                    "promptVersion": "uikana-context-summary-v1",
                    "parentSnapshotId": None,
                    "compressedAt": 1,
                    "model": "test-model",
                    "summarizerModel": "test-model",
                    "summary": summary,
                    "references": {
                        "planIds": [],
                        "goalIds": [],
                        "todoIds": [],
                        "operationIds": [],
                        "fileChangeIds": [],
                        "citationIds": [],
                    },
                    "retention": {
                        "recentRawMessageIds": source_ids[-2:],
                        "keyMessageIds": protected_ids,
                        "protectedContextSha256": "0" * 64,
                    },
                    "integrity": {
                        "summarySha256": summary_sha,
                        "canonicalizationVersion": "uikana-context-canonical-v1",
                    },
                },
                "recentRawMessageIds": source_ids[-2:],
                "keyMessageIds": protected_ids,
                "memoryGenerationId": None,
                "memoryStatus": "unavailable",
                "tokensAfter": 5000,
                "countMethod": "estimated",
                "counterVersion": "uikana-conservative-v1",
                "warnings": [],
            }
        )
        if self.warning is not None:
            result.warnings = [self.warning]
            result.memory_status = "degraded"
            if self.warning == "summary_degraded_sliding_window":
                result.snapshot.summary = result.snapshot.summary.model_validate(
                    {
                        key: []
                        for key in result.snapshot.summary.model_dump(by_alias=True)
                    }
                )
        return result

    async def stream_chat(
        self,
        payload: dict[str, Any],
    ) -> AsyncIterator[bytes]:
        self.stream_payloads.append(payload)
        yield encode_sse("message", {"role": "assistant"})
        yield encode_sse("delta", {"delta": "继续完成"})
        yield encode_sse("done", {})


class MemoryApiKeyStore:
    async def get(self) -> str | None:
        return "test-secret"

    async def set(self, value: str) -> None:
        _ = value

    async def delete(self) -> None:
        return None


async def test_budget_retains_over_twenty_key_turns_before_trimming(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    await seed_messages(local_store)
    history = ChatHistoryService(local_store)
    key_ids = [f"key-{index}" for index in range(24)]
    for key_id in key_ids:
        await history.create_message(
            "conv", MessageCreateIn(id=key_id, role="user", content=key_id)
        )
    conversations = local_store.read_items("conversations/index.json")
    conversations[0]["context_length"] = "0"
    local_store.write_items("conversations/index.json", conversations)
    local_store.write_items(
        "agent/plans/index.json",
        [
            {
                "id": f"plan-{key_id}",
                "conversation_id": "conv",
                "status": "confirmed",
                "source_message_id": key_id,
            }
            for key_id in key_ids
        ],
    )
    ai = CompressionAi()
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            compact = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={"requestId": str(uuid4()), "expectedSettingsRevision": 1},
            )
            assert compact.json()["status"] == "succeeded"
            assert ai.compact_calls[0]["protectedContext"]["keyMessageIds"] == key_ids
            local_store.write_items("agent/plans/index.json", [])
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [
                        {"id": key_ids[-1], "role": "user", "content": "本轮完整输入"}
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert "event: done" in response.text
    checked = ai.budget_calls[-1]
    assert checked == ai.stream_payloads[-1]
    protected = checked["contextProtection"]["protectedMessageIndexes"]
    assert [checked["messages"][index]["content"] for index in protected] == [
        *key_ids,
        "本轮完整输入",
    ]


def install_compression_dependencies(
    store: LocalStore,
    ai: CompressionAi,
) -> None:
    settings = SettingsService(
        store.data_dir / "settings.json",
        MemoryApiKeyStore(),
        SettingsFile(baseUrl="https://model.invalid/v1", model="test-model"),
    )
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings


async def seed_messages(store: LocalStore, conversation_id: str = "conv") -> None:
    history = ChatHistoryService(store)
    await history.create_conversation(
        ConversationCreateIn(id=conversation_id, title="压缩测试")
    )
    for index, (role, content) in enumerate(
        [
            ("user", "第一问"),
            ("assistant", "第一答"),
            ("user", "第二问"),
            ("assistant", "第二答"),
        ],
        start=1,
    ):
        await history.create_message(
            conversation_id,
            MessageCreateIn(
                id=f"msg-{index}",
                role=cast(Literal["user", "assistant"], role),
                content=content,
            ),
        )


async def test_settings_defaults_update_revision_and_openapi(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    async with api_client as client:
        initial = await client.get(
            "/api/v1/conversations/conv/context-compression-settings"
        )
        updated = await client.put(
            "/api/v1/conversations/conv/context-compression-settings",
            json={
                "strategy": "hierarchical",
                "autoEnabled": False,
                "summarizerModel": "summary-model",
                "expectedRevision": 1,
            },
        )
        conflict = await client.put(
            "/api/v1/conversations/conv/context-compression-settings",
            json={
                "strategy": "hybrid",
                "autoEnabled": True,
                "summarizerModel": None,
                "expectedRevision": 1,
            },
        )
        openapi = await client.get("/openapi.json")

    assert initial.json() == {
        "conversationId": "conv",
        "strategy": "hybrid",
        "autoEnabled": True,
        "summarizerModel": None,
        "revision": 1,
        "activeSnapshotId": None,
        "lastCompactedAt": None,
        "pendingReason": None,
        "updatedAt": initial.json()["updatedAt"],
    }
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "context_compaction_revision_conflict"
    assert conflict.json()["detail"] == {"currentRevision": 2}
    document = openapi.json()
    assert (
        "/api/v1/conversations/{conversationId}/context-compressions"
        in document["paths"]
    )
    assert (
        "contextCompression"
        not in document["components"]["schemas"]["ChatStreamIn"]["properties"]
    )


async def test_manual_compaction_is_request_idempotent_and_publishes_atomically(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi()
    install_compression_dependencies(local_store, ai)
    request_id = str(uuid4())
    try:
        async with api_client as client:
            first = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={"requestId": request_id, "expectedSettingsRevision": 1},
            )
            repeated = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={"requestId": request_id, "expectedSettingsRevision": 1},
            )
            listed = await client.get("/api/v1/conversations/conv/context-compressions")
            detail = await client.get(
                f"/api/v1/conversations/conv/context-compressions/{first.json()['id']}"
            )
            settings = await client.get(
                "/api/v1/conversations/conv/context-compression-settings"
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert first.status_code == repeated.status_code == 202
    assert first.json()["id"] == repeated.json()["id"]
    assert first.json()["status"] == "succeeded"
    assert len(ai.estimate_calls) == len(ai.compact_calls) == 1
    assert listed.json()["items"][0]["id"] == first.json()["id"]
    assert "snapshot" not in listed.json()["items"][0]
    assert detail.json()["snapshot"]["compressionId"] == first.json()["id"]
    assert settings.json()["activeSnapshotId"] == first.json()["id"]
    assert settings.json()["revision"] == 2
    assert local_store.read_jsonl(
        f"conversations/{local_store.opaque_component('conv')}/messages.jsonl"
    )
    private_dump = json.dumps(
        local_store.read_json("context-compression/index.json"), ensure_ascii=False
    )
    assert "第一问" not in private_dump
    assert "apiKey" not in private_dump


async def test_active_pointer_rejects_stale_snapshot_and_keeps_old_pointer(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi()
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            created = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 1,
                },
            )
            snapshot_id = created.json()["id"]
            await client.patch(
                "/api/v1/conversations/conv/messages/msg-1",
                json={"content": "已编辑"},
            )
            stale = await client.put(
                "/api/v1/conversations/conv/context-compressions/active",
                json={"snapshotId": snapshot_id, "expectedRevision": 3},
            )
            settings = await client.get(
                "/api/v1/conversations/conv/context-compression-settings"
            )
            detail = await client.get(
                f"/api/v1/conversations/conv/context-compressions/{snapshot_id}"
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert stale.status_code == 409
    assert stale.json()["code"] == "context_compaction_stale"
    assert settings.json()["activeSnapshotId"] is None
    assert detail.json()["status"] == "stale"


async def test_messages_include_context_events_and_branch_does_not_inherit_snapshot(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi()
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            created = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 1,
                },
            )
            messages = await client.get("/api/v1/conversations/conv/messages")
            branch = await client.post(
                "/api/v1/conversations/conv/branches",
                json={"messageId": "msg-4"},
            )
            branch_id = branch.json()["conversation"]["id"]
            branch_settings = await client.get(
                f"/api/v1/conversations/{branch_id}/context-compression-settings"
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    event = messages.json()["contextEvents"][0]
    assert event["type"] == "context_compacted"
    assert event["compressionId"] == created.json()["id"]
    assert event["afterMessageId"] == "msg-4"
    assert branch_settings.json()["activeSnapshotId"] is None
    assert branch_settings.json()["revision"] == 1


async def test_ai_client_context_contract_is_strict_and_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/estimate"):
            return httpx.Response(
                200,
                json={
                    "model": "m",
                    "contextWindowTokens": 32768,
                    "inputTokens": 10,
                    "usageRatio": 0.1,
                    "countMethod": "estimated",
                    "counterVersion": "v1",
                },
            )
        return httpx.Response(503, json={"detail": "private-body"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=transport, **kwargs),
    )
    client = AiServiceClient("http://ai.internal:8001")
    estimate = await client.estimate_context_compression(
        {
            "conversationId": "conv",
            "model": "m",
            "segments": [{"kind": "message", "content": "private"}],
            "toolSchemaBytes": 0,
            "extensionSchemaBytes": 0,
            "lastProviderUsage": None,
        }
    )
    with pytest.raises(Exception) as captured:
        await client.compact_context({"requestId": "r"})

    assert estimate.input_tokens == 10
    assert [request.url.path for request in requests] == [
        "/internal/v1/context-compression/estimate",
        "/internal/v1/context-compression/compact",
    ]
    assert requests[0].extensions["timeout"]["read"] == 15
    assert requests[1].extensions["timeout"]["read"] == 110
    assert "private-body" not in str(captured.value)
    ChatStreamIn.model_validate(
        {"conversationId": "conv", "messages": [{"role": "user", "content": "x"}]}
    )
    with pytest.raises(Exception):
        ChatStreamIn.model_validate(
            {
                "conversationId": "conv",
                "messages": [{"role": "user", "content": "x"}],
                "contextCompression": {},
            }
        )


async def test_recovery_requeues_running_and_clears_broken_active_snapshot(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi()
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            created = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 1,
                },
            )
        compression_id = created.json()["id"]
        local_store.delete(f"context-compression/snapshots/{compression_id}.json")
        records = local_store.read_items("context-compression/index.json")
        record = next(item for item in records if item["id"] == compression_id)
        record["status"] = "running"
        local_store.write_items("context-compression/index.json", records)
        conversations = local_store.read_items("conversations/index.json")
        conversation = next(item for item in conversations if item["id"] == "conv")
        conversation["active_context_snapshot_id"] = compression_id
        local_store.write_items("conversations/index.json", conversations)
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    await ContextCompressionService(local_store).initialize()
    records = local_store.read_items("context-compression/index.json")
    record = next(item for item in records if item["id"] == compression_id)
    conversation = next(
        item
        for item in local_store.read_items("conversations/index.json")
        if item["id"] == "conv"
    )
    assert record["status"] == "stale"
    assert conversation["active_context_snapshot_id"] is None
    assert conversation["pending_compression_reason"] == (
        "context_compaction_recovery_required"
    )
    assert local_store.path("context-compression/journal").is_dir()


async def test_active_snapshot_allows_new_messages_but_edit_invalidates_prefix(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi()
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            created = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 1,
                },
            )
            await client.post(
                "/api/v1/conversations/conv/messages",
                json={"id": "msg-5", "role": "user", "content": "追加问题"},
            )
            settings = await client.get(
                "/api/v1/conversations/conv/context-compression-settings"
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert settings.json()["activeSnapshotId"] == created.json()["id"]


async def test_context_compaction_public_event_schemas_are_safe() -> None:
    timeline = {
        "id": "ctxe_1",
        "type": "context_compacted",
        "compressionId": "ctxc_1",
        "trigger": "manual",
        "strategy": "hybrid",
        "strength": "standard",
        "tokensBefore": 10,
        "tokensAfter": 5,
        "compressionRatio": 0.5,
        "afterMessageId": "msg-4",
        "createdAt": 1,
    }
    started = ContextCompactionStartedEventOut(
        kind="context_compaction_started",
        compressionId="ctxc_1",
        trigger="manual",
        strategy="hybrid",
        strength="standard",
    )
    completed = ContextCompactionCompletedEventOut(
        kind="context_compaction_completed",
        compressionId="ctxc_1",
        strategy="hybrid",
        strength="standard",
        tokensBefore=10,
        tokensAfter=5,
        compressionRatio=0.5,
        timelineEvent=ContextTimelineEventOut.model_validate(timeline),
    )
    degraded = ContextCompactionDegradedEventOut(
        kind="context_compaction_degraded",
        compressionId="ctxc_1",
        code="context_compaction_service_unavailable",
        message="上下文压缩暂不可用，本轮已使用安全滑动窗口继续。",
        fallback="sliding_window",
    )
    public = json.dumps(
        [
            started.model_dump(mode="json", by_alias=True),
            completed.model_dump(mode="json", by_alias=True),
            degraded.model_dump(mode="json", by_alias=True),
        ],
        ensure_ascii=False,
    )
    assert "instructions" not in public
    assert "apiKey" not in public
    assert "/private/" not in public


async def test_chat_preflight_compacts_before_delta_and_injects_snapshot(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi(usage_ratio=0.8)
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [
                        {"id": "msg-1", "role": "user", "content": "第一问"},
                        {
                            "id": "msg-2",
                            "role": "assistant",
                            "content": "第一答",
                        },
                        {"id": "msg-3", "role": "user", "content": "第二问"},
                        {
                            "id": "msg-4",
                            "role": "assistant",
                            "content": "第二答",
                        },
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert len(ai.budget_calls) == 2
    assert ai.estimate_calls == []
    assert len(ai.compact_calls) == len(ai.stream_payloads) == 1
    runtime = ai.stream_payloads[0]["contextCompression"]
    assert runtime["snapshot"]["conversationId"] == "conv"
    assert runtime["snapshotId"] == runtime["snapshot"]["compressionId"]
    injected_messages = ai.stream_payloads[0]["messages"]
    assert [item["content"] for item in injected_messages] == [
        "第二问",
        "第二答",
    ]
    started = response.text.index('"kind":"context_compaction_started"')
    completed = response.text.index('"kind":"context_compaction_completed"')
    delta = response.text.index('"delta":"继续完成"')
    assert started < completed < delta
    assert "第一问" not in response.text
    assert "apiKey" not in response.text


async def test_chat_preflight_respects_busy_boundary_and_keeps_chat_available(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    local_store.write_items(
        "agent/runs/index.json",
        [
            {
                "id": "run-busy",
                "conversation_id": "conv",
                "status": "waiting_approval",
            }
        ],
    )
    ai = CompressionAi(usage_ratio=0.95)
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [{"id": "msg-1", "role": "user", "content": "继续"}],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert ai.compact_calls == []
    assert len(ai.stream_payloads) == 1
    assert "contextCompression" not in ai.stream_payloads[0]
    assert '"delta":"继续完成"' in response.text


async def test_chat_preflight_stage_change_uses_pending_reason_with_new_turns(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    conversations = local_store.read_items("conversations/index.json")
    conversation = next(item for item in conversations if item["id"] == "conv")
    conversation["pending_compression_reason"] = "plan_stage_changed"
    local_store.write_items("conversations/index.json", conversations)
    ai = CompressionAi(usage_ratio=0.2)
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [
                        {"id": "msg-3", "role": "user", "content": "第二问"},
                        {
                            "id": "msg-4",
                            "role": "assistant",
                            "content": "第二答",
                        },
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert len(ai.compact_calls) == 1
    assert ai.compact_calls[0]["trigger"] == "stage_change"
    assert '"trigger":"stage_change"' in response.text


async def test_chat_preflight_time_trigger_uses_only_messages_after_active_snapshot(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi(usage_ratio=0.2)
    install_compression_dependencies(local_store, ai)
    history = ChatHistoryService(local_store)
    try:
        async with api_client as client:
            manual = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 1,
                },
            )
            assert manual.status_code == 202
            for index in range(4):
                await history.create_message(
                    "conv",
                    MessageCreateIn(
                        id=f"time-user-{index}",
                        role="user",
                        content=f"十分钟后的问题 {index}",
                    ),
                )
                await history.create_message(
                    "conv",
                    MessageCreateIn(
                        id=f"time-assistant-{index}",
                        role="assistant",
                        content=f"十分钟后的回答 {index}",
                    ),
                )
            conversations = local_store.read_items("conversations/index.json")
            conversation = next(item for item in conversations if item["id"] == "conv")
            conversation["last_context_compressed_at"] = 1
            local_store.write_items("conversations/index.json", conversations)
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [
                        {
                            "id": "time-user-3",
                            "role": "user",
                            "content": "十分钟后的问题 3",
                        }
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert len(ai.compact_calls) == 2
    assert ai.compact_calls[-1]["trigger"] == "auto_time"
    assert '"trigger":"auto_time"' in response.text


async def test_chat_preflight_failure_preserves_old_snapshot_and_degrades_safely(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi(usage_ratio=0.2, fail_compact_after=1)
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            manual = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 1,
                },
            )
            old_snapshot_id = manual.json()["id"]
            ai.usage_ratio = 0.95
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [
                        {"id": "msg-3", "role": "user", "content": "继续任务"}
                    ],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)

    assert response.status_code == 200
    assert len(ai.compact_calls) == 2
    runtime = ai.stream_payloads[-1]["contextCompression"]
    assert runtime["snapshotId"] == old_snapshot_id
    degraded = response.text.index('"kind":"context_compaction_degraded"')
    delta = response.text.index('"delta":"继续完成"')
    assert degraded < delta
    assert "private compact failure" not in response.text
    assert "https://internal.invalid" not in response.text
    assert "test-secret" not in response.text
    assert "第一问" not in response.text


@pytest.mark.parametrize("has_prior", [False, True])
@pytest.mark.parametrize("automatic", [False, True])
async def test_summary_degraded_never_publishes_and_keeps_history_and_active(
    api_client: AsyncClient,
    local_store: LocalStore,
    has_prior: bool,
    automatic: bool,
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi(usage_ratio=0.95)
    install_compression_dependencies(local_store, ai)
    history = ChatHistoryService(local_store)
    prior_id = None
    try:
        async with api_client as client:
            if has_prior:
                prior = await client.post(
                    "/api/v1/conversations/conv/context-compressions",
                    json={"requestId": str(uuid4()), "expectedSettingsRevision": 1},
                )
                prior_id = prior.json()["id"]
            for index in range(5, 25):
                await history.create_message(
                    "conv",
                    MessageCreateIn(
                        id=f"msg-{index}",
                        role="user" if index % 2 else "assistant",
                        content=f"保留原始任务历史 {index}",
                    ),
                )
            records = local_store.read_items("conversations/index.json")
            records[0]["context_length"] = "infinite"
            local_store.write_items("conversations/index.json", records)
            messages_path = local_store.path(
                f"conversations/{local_store.opaque_component('conv')}/messages.jsonl"
            )
            history_before = messages_path.read_bytes()
            snapshots_before = {
                path.name: path.read_bytes()
                for path in local_store.path("context-compression/snapshots").glob(
                    "*.json"
                )
            }
            ai.warning = "summary_degraded_sliding_window"
            call_count = len(ai.compact_calls)
            if automatic:
                response = await client.post(
                    "/api/v1/chat/stream",
                    json={
                        "conversationId": "conv",
                        "messages": [
                            {
                                "id": f"msg-{index}",
                                "role": "user" if index % 2 else "assistant",
                                "content": f"本轮任务 {index}",
                            }
                            for index in range(1, 25)
                        ],
                    },
                )
                assert response.status_code == 200
                assert "context_compaction_degraded" in response.text
                assert "context_compaction_completed" not in response.text
                assert "event: done" in response.text
                assert len(ai.stream_payloads[-1]["messages"]) == 20
                if prior_id is None:
                    assert "contextCompression" not in ai.stream_payloads[-1]
                else:
                    assert (
                        ai.stream_payloads[-1]["contextCompression"]["snapshotId"]
                        == prior_id
                    )
            else:
                body = {
                    "requestId": str(uuid4()),
                    "expectedSettingsRevision": 2 if has_prior else 1,
                }
                response = await client.post(
                    "/api/v1/conversations/conv/context-compressions", json=body
                )
                assert response.status_code == 202
                assert response.json()["status"] == "failed"
                await ContextCompressionService(local_store).initialize()
                repeated = await client.post(
                    "/api/v1/conversations/conv/context-compressions", json=body
                )
                assert repeated.json()["id"] == response.json()["id"]
                assert repeated.json()["status"] == "failed"
            assert len(ai.compact_calls) == call_count + 1
            assert messages_path.read_bytes() == history_before
            assert snapshots_before == {
                path.name: path.read_bytes()
                for path in local_store.path("context-compression/snapshots").glob(
                    "*.json"
                )
            }
            conversation = local_store.read_items("conversations/index.json")[0]
            assert conversation["active_context_snapshot_id"] == prior_id
            tasks = local_store.read_items("context-compression/index.json")
            assert sum(task["status"] == "failed" for task in tasks) == 1
            assert sum(task["status"] == "succeeded" for task in tasks) == int(
                has_prior
            )
            assert "test-secret" not in response.text
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)


async def test_memory_only_degraded_still_publishes_valid_summary(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    await seed_messages(local_store)
    ai = CompressionAi()
    ai.warning = "context_memory_degraded"
    install_compression_dependencies(local_store, ai)
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={"requestId": str(uuid4()), "expectedSettingsRevision": 1},
            )
        assert response.json()["status"] == "succeeded"
        assert response.json()["memoryStatus"] == "degraded"
        assert (
            local_store.read_items("conversations/index.json")[0][
                "active_context_snapshot_id"
            ]
            == response.json()["id"]
        )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
