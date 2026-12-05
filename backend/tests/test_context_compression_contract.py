import asyncio
import base64
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr

from app.dependencies import (
    get_ai_service_client,
    get_rag_service,
    get_settings_service,
)
from app.main import app
from app.schemas.context_compression import (
    ContextCompressionActiveIn,
    ContextCompressionCreateIn,
    ContextCompressionDraftSnapshotInternalOut,
    ContextCompressionInternalIn,
    ContextCompressionInternalOut,
    ContextCompressionSnapshotOut,
    ContextMemoryRebuildInternalIn,
    ContextMemoryRebuildInternalOut,
)
from app.schemas.conversations import MessageUpdateIn
from app.services.ai_client import AiServiceClient
from app.services.chat_history import ChatHistoryService
from app.services.context_compression import (
    COMPRESSIONS_EVENTS,
    COMPRESSIONS_INDEX,
    ContextCompressionRecoveryWorker,
    ContextCompressionService,
    _safe_memory_history_content,
)
from app.services.rag import RagService
from app.store import LocalStore
from tests.test_context_compression import (
    CompressionAi,
    install_compression_dependencies,
    seed_messages,
)
from tests.test_rag_control_plane import FakeKeychain, settings_request
from tests.test_skill_runtime_contract import REPOSITORY_ROOT, strict_ai_command

pytestmark = pytest.mark.anyio

CONSUMER = Path(__file__).with_name("strict_context_compression_consumer.py")


async def test_public_chat_budget_rejects_oversized_input_before_run(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_messages(local_store)
    rows = local_store.read_items("conversations/index.json")
    rows[0]["workspace_path"] = str(tmp_path)
    local_store.write_items("conversations/index.json", rows)
    from app.api import chat as chat_api

    async def attachment(*args: object) -> str:
        return "ATTACHMENT_BUDGET_MARKER " + "附件内容" * 100_000

    monkeypatch.setattr(chat_api, "build_attachment_context", attachment)
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/internal/v1/runtime/health":
            return httpx.Response(
                200,
                headers={"Uikana-Harness": "source-v1"},
                json={
                    "runtimeInstanceId": "budget-fixture",
                    "runtimeEpoch": 1,
                },
            )
        assert request.url.path.endswith("/budget")
        payload = json.loads(request.content)
        assert (
            "ATTACHMENT_BUDGET_MARKER"
            not in payload["chat"]["sourceInput"]["user"]["text"]
        )
        assert "runId" not in payload["chat"]
        assert payload["chat"]["workspacePath"] == str(tmp_path)
        assert payload["chat"]["agentLoopProtocol"] == 1
        assert "permissionRules" in payload["chat"]
        assert (
            sum(
                message["content"].count("ATTACHMENT_BUDGET_MARKER")
                for message in payload["chat"]["messages"]
            )
            == 1
        )
        responses = await strict_context_requests(
            [{"path": request.url.path, "payload": payload}], tmp_path
        )
        assert responses[0]["status"] == 200
        assert responses[0]["modelCalls"] == 0
        return httpx.Response(
            responses[0]["status"], content=base64.b64decode(responses[0]["body"])
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    install_compression_dependencies(local_store, CompressionAi())
    app.dependency_overrides[get_ai_service_client] = lambda: AiServiceClient(
        "http://strict-consumer.test"
    )
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/chat/stream",
                json={
                    "conversationId": "conv",
                    "messages": [{"role": "user", "content": "继续"}],
                    "attachmentIds": [str(uuid4())],
                },
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert calls == [
        "/internal/v1/runtime/health",
        "/internal/v1/context-compression/budget",
    ]
    assert "context_protected_budget_exceeded" in response.text
    assert "ATTACHMENT_BUDGET_MARKER" not in response.text
    assert "event: done" not in response.text
    assert local_store.read_items("agent/runs/index.json") == []


async def test_public_chat_recovers_memory_through_strict_ai_after_restart(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_messages(local_store)
    escaped_key = r"\u0074est-secret"
    escaped_record = '{"label":"语义记忆验证标记","note":"' + escaped_key + '"}'
    escaped_key_field = r"\u0074est-\u0073ecret"
    inner = '{"' + escaped_key_field + '":"嵌套语义保留","note":"' + escaped_key + '"}'
    nested_record = json.dumps({"details": [json.dumps(inner, ensure_ascii=False)]})
    await ChatHistoryService(local_store).update_message(
        "conv",
        "msg-1",
        MessageUpdateIn(
            content="语义记忆验证标记\n"
            "Authorization: Bearer raw-private-token\n"
            "cwd /private/workspace/absolute-path\n"
            "<think>raw-thinking</think>\n"
            "--- BEGIN LOCAL FILE: a ---\nattachment-private-body\n"
            "--- END LOCAL FILE: a ---\n"
            "curl raw-command-operand\n"
            f"行内记录 {escaped_record}\n"
            f"嵌套记录 {nested_record}",
        ),
    )
    forbidden = (
        "raw-private-token",
        "/private/workspace/absolute-path",
        "raw-thinking",
        "attachment-private-body",
        "raw-command-operand",
        "contract-embedding-key",
        "test-secret",
    )
    history = local_store.path("conversations/conv/messages.jsonl")
    if not history.is_file():
        history = local_store.path(
            f"conversations/{local_store.opaque_component('conv')}/messages.jsonl"
        )
    history_before = history.read_bytes()
    install_compression_dependencies(local_store, CompressionAi())
    settings = app.dependency_overrides[get_settings_service]()
    ai = AiServiceClient("http://strict-consumer.test")
    wire: list[tuple[str, dict[str, Any]]] = []
    projection_key_seen: list[bool] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content) if request.content else {}
        path = request.url.path
        if path.endswith("/memory/rebuild"):
            projected = json.dumps(payload["messages"], ensure_ascii=False)
            assert "语义记忆验证标记" in projected
            assert all(value not in projected for value in forbidden)
            assert payload["embedding"]["apiKey"] == "contract-embedding-key"
            projection_key_seen.append(
                escaped_key in projected or escaped_key_field in projected
            )
            assert "嵌套语义保留" in projected
            assert set(payload) == {
                "requestId",
                "conversationId",
                "snapshotId",
                "sourceSha256",
                "messages",
                "embedding",
            }
        results = await strict_context_requests(
            [
                {
                    "path": path,
                    "method": request.method,
                    "payload": payload,
                    "memory": True,
                }
            ],
            tmp_path,
        )
        result = results[0]
        wire.append((path, result))
        assert result["status"] == 200
        return httpx.Response(
            result["status"], content=base64.b64decode(result["body"])
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    keychain = FakeKeychain()
    rag = RagService(local_store, ai, keychain)
    app.dependency_overrides[get_rag_service] = lambda: rag
    chat = {
        "conversationId": "conv",
        "messages": [{"role": "user", "content": "语义查询"}],
    }
    try:
        async with api_client as client:
            created = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={"requestId": str(uuid4()), "expectedSettingsRevision": 1},
            )
            assert created.json()["status"] == "succeeded"
            snapshot_id = created.json()["id"]
            snapshot_path = local_store.path(
                f"context-compression/snapshots/{snapshot_id}.json"
            )
            snapshot_before = snapshot_path.read_bytes()
            app.dependency_overrides[get_ai_service_client] = lambda: ai

            # 无配置时重复通知只产生一个任务，不接触 Embedding。
            for _ in range(2):
                degraded = await client.post("/api/v1/chat/stream", json=chat)
                assert "context_memory_status" in degraded.text
                assert "event: done" in degraded.text
                assert "_context_memory_degraded" not in degraded.text
                assert "memoryGenerationId" not in degraded.text
                assert all(value not in degraded.text for value in forbidden)
            assert all(result["embeddingCalls"] == 0 for _, result in wire)
            assert (
                sum(
                    row["kind"] == "memory_rebuild_pending"
                    for row in local_store.read_jsonl(COMPRESSIONS_EVENTS)
                )
                == 1
            )
            records = local_store.read_items(COMPRESSIONS_INDEX)
            records[0]["memory_rebuild"]["next_attempt_at"] = 0
            local_store.write_items(COMPRESSIONS_INDEX, records)
            await ContextCompressionRecoveryWorker(
                ContextCompressionService(local_store, ai, settings, rag)
            ).run_once()
            records = local_store.read_items(COMPRESSIONS_INDEX)
            assert records[0]["memory_rebuild"]["attempt_count"] == 0
            assert not any(path.endswith("/memory/rebuild") for path, _ in wire)
            await rag.update_settings(
                settings_request("contract-embedding-key").model_copy(
                    update={"embedding_dimensions": 2}
                )
            )

            # 模拟目录已丢失的旧 generation，继续摘要且不调用 Embedding。
            records[0][
                "memory_generation_id"
            ] = f"conv_{hashlib.sha256(b'conv').hexdigest()[:32]}_{'0' * 24}"
            local_store.write_items(COMPRESSIONS_INDEX, records)
            missing = await client.post("/api/v1/chat/stream", json=chat)
            assert "context_memory_status" in missing.text
            assert "event: done" in missing.text
            assert wire[-1][1]["embeddingCalls"] == 0

            # Business 和 AI 都重新初始化，密钥仍从 Keychain 取回。
            reopened = LocalStore(local_store.data_dir)
            await reopened.initialize()
            records = reopened.read_items(COMPRESSIONS_INDEX)
            records[0]["memory_rebuild"]["next_attempt_at"] = 0
            request_id = records[0]["memory_rebuild"]["request_id"]
            reopened.write_items(COMPRESSIONS_INDEX, records)
            rag = RagService(reopened, ai, keychain)
            recovery = ContextCompressionService(reopened, ai, settings, rag)
            await recovery.initialize()
            await ContextCompressionRecoveryWorker(recovery).run_once()
            record = reopened.read_items(COMPRESSIONS_INDEX)[0]
            assert record["memory_status"] == "ready"
            assert record["memory_rebuild"]["request_id"] == request_id
            assert record["memory_rebuild"]["attempt_count"] == 1

            ready = await client.post("/api/v1/chat/stream", json=chat)
            assert (
                "event: done" in ready.text
                and "context_memory_status" not in ready.text
            )
            assert wire[-1][0] == "/internal/v1/chat/stream"
            assert wire[-1][1]["memoryRetrieved"] is True
            assert wire[-1][1]["keyVerified"] is True
            assert wire[-1][1]["embeddingCalls"] == 1
            assert wire[-1][1]["memoryKeySeen"] is False
            assert all(value not in ready.text for value in forbidden)
            assert history.read_bytes() == history_before
            assert snapshot_path.read_bytes() == snapshot_before
    finally:
        for dependency in (
            get_ai_service_client,
            get_settings_service,
            get_rag_service,
        ):
            app.dependency_overrides.pop(dependency, None)
    assert sum(path.endswith("/memory/rebuild") for path, _ in wire) == 1
    rebuild_result = next(
        result for path, result in wire if path.endswith("/memory/rebuild")
    )
    assert (
        projection_key_seen,
        rebuild_result["embeddingModelKeySeen"],
        rebuild_result["embeddingSemanticInputSeen"],
        rebuild_result["chromaModelKeySeen"],
        rebuild_result["chromaSemanticSeen"],
    ) == ([False], False, True, False, True)
    assert all(value not in caplog.text for value in forbidden)
    assert (
        b"contract-embedding-key"
        not in local_store.path(COMPRESSIONS_INDEX).read_bytes()
    )


@pytest.mark.parametrize(
    "content",
    [
        r'{"note":"\u0074est-secret',
        "[" * 40 + r'"\u0074est-secret"' + "]" * 40,
        "记录 " + "[] " * 129 + r'{"note":"\u0074est-secret"}',
        "[" + "0," * 4096 + r'"\u0074est-secret"]',
        r'{"note":"\ud800\u0074est-secret"}',
    ],
    ids=["incomplete", "deep", "fragments", "nodes", "invalid-unicode"],
)
def test_memory_projection_fails_closed_at_decode_boundaries(content: str) -> None:
    assert _safe_memory_history_content(content, ("test-secret",)) == "[私有内容已隐藏]"


@pytest.mark.parametrize(
    "invalidated_by", ["history-edit", "active-pointer", "shutdown"]
)
async def test_memory_rebuild_late_result_cannot_publish(
    local_store: LocalStore,
    invalidated_by: str,
) -> None:
    await seed_messages(local_store)
    entered, release = asyncio.Event(), asyncio.Event()

    class LateMemoryAi(CompressionAi):
        async def get_runtime_health(self) -> dict[str, Any]:
            return {"ok": True}

        async def rebuild_context_memory(
            self, request: ContextMemoryRebuildInternalIn
        ) -> ContextMemoryRebuildInternalOut:
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()
            return ContextMemoryRebuildInternalOut(
                requestId=request.request_id,
                conversationId=request.conversation_id,
                snapshotId=request.snapshot_id,
                sourceSha256=request.source_sha256,
                memoryGenerationId="late-generation",
            )

    ai = LateMemoryAi()
    install_compression_dependencies(local_store, ai)
    settings = app.dependency_overrides.pop(get_settings_service)()
    app.dependency_overrides.pop(get_ai_service_client)
    rag = RagService(local_store, ai, FakeKeychain())
    service = ContextCompressionService(local_store, ai, settings, rag)
    item = await service.create_manual(
        "conv",
        ContextCompressionCreateIn(requestId=uuid4(), expectedSettingsRevision=1),
    )
    await rag.update_settings(settings_request())
    signal = {
        "conversationId": "conv",
        "snapshotId": item.id,
        "memoryGenerationId": None,
        "code": "context_memory_degraded",
    }
    assert (
        await service.consume_memory_degraded("different-conversation", signal) is None
    )
    assert await service.consume_memory_degraded("conv", signal) is not None
    records = local_store.read_items(COMPRESSIONS_INDEX)
    records[0]["memory_rebuild"]["next_attempt_at"] = 0
    local_store.write_items(COMPRESSIONS_INDEX, records)
    snapshot = local_store.path(f"context-compression/snapshots/{item.id}.json")
    immutable = snapshot.read_bytes()
    worker = ContextCompressionRecoveryWorker(service, shutdown_timeout=0)
    worker.start()
    runner = worker._task
    assert runner is not None
    stop = invalidated_by == "shutdown"
    try:
        await asyncio.wait_for(entered.wait(), timeout=3)
        if stop:
            await worker.stop()
        elif invalidated_by == "history-edit":
            await ChatHistoryService(local_store).update_message(
                "conv", "msg-1", MessageUpdateIn(content="覆盖范围已变更")
            )
        else:
            await asyncio.wait_for(
                service.set_active(
                    "conv",
                    ContextCompressionActiveIn(snapshotId=None, expectedRevision=2),
                ),
                timeout=1,
            )
    finally:
        release.set()
    if not stop:
        async with asyncio.timeout(3):
            while (
                local_store.read_items(COMPRESSIONS_INDEX)[0]["memory_rebuild"][
                    "status"
                ]
                == "running"
            ):
                await asyncio.sleep(0)
        await worker.stop()
    await asyncio.gather(runner, return_exceptions=True)
    record = local_store.read_items(COMPRESSIONS_INDEX)[0]
    assert record["memory_generation_id"] is None
    assert record["memory_rebuild"]["status"] == ("pending" if stop else "failed")
    assert snapshot.read_bytes() == immutable


async def strict_context_requests(
    requests: list[dict[str, Any]], tmp_path: Path
) -> list[dict[str, Any]]:
    uv_executable = shutil.which("uv")
    assert uv_executable is not None
    environment = dict(os.environ)
    environment["UIKANA_DATA_DIR"] = str(tmp_path / "ai-data")
    environment.setdefault("UV_CACHE_DIR", "/tmp/uikana-uv-cache")
    process = await asyncio.create_subprocess_exec(
        *strict_ai_command(
            uv_executable,
            repository_root=REPOSITORY_ROOT,
            consumer=CONSUMER,
        ),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
    )
    stdout, _stderr = await process.communicate(
        json.dumps(requests, separators=(",", ":")).encode()
    )
    assert process.returncode == 0, "严格消费者执行失败。"
    responses: list[dict[str, Any]] = json.loads(stdout)
    return responses


async def test_saved_context_window_controls_strict_chat_budget(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checked_windows: list[int] = []
    chat_calls: list[int] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        (result,) = await strict_context_requests(
            [{"path": path, "payload": json.loads(request.content)}], tmp_path
        )
        assert result["status"] == 200
        body = base64.b64decode(result["body"])
        if path.endswith("/budget"):
            checked_windows.append(json.loads(body)["estimate"]["contextWindowTokens"])
            assert result["modelCalls"] == 0
        else:
            assert path.endswith("/chat/stream")
            chat_calls.append(result["modelCalls"])
        return httpx.Response(200, content=body)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    install_compression_dependencies(local_store, CompressionAi())
    app.dependency_overrides[get_ai_service_client] = lambda: AiServiceClient(
        "http://strict-consumer.test"
    )
    chat = {"messages": [{"role": "user", "content": "请解释这个概念。" * 300}]}
    async with api_client as client:
        settings = await client.put(
            "/api/v1/settings",
            json={"modelContextWindows": {"test-model": 512}},
        )
        assert settings.json()["modelContextWindows"] == {"test-model": 512}
        rejected = await client.post("/api/v1/chat/stream", json=chat)
        assert "context_protected_budget_exceeded" in rejected.text
        assert "event: done" not in rejected.text
        assert not chat_calls

        settings = await client.put(
            "/api/v1/settings", json={"modelContextWindows": {"test-model": None}}
        )
        assert "modelContextWindows" not in settings.json()
        allowed = await client.post("/api/v1/chat/stream", json=chat)
        assert "event: done" in allowed.text
        assert "event: error" not in allowed.text

    assert checked_windows == [512, 32768]
    assert chat_calls == [1]


def summary_payload() -> dict[str, list[dict[str, object]]]:
    return {
        "userGoal": [],
        "executionProcess": [],
        "majorOutputs": [],
        "unresolvedIssues": [],
        "userPreferences": [],
        "keyDecisions": [],
        "failureReasons": [],
        "keyEntities": [],
    }


def runtime_snapshot() -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "strategyVersion": "uikana-context-compression-v1",
        "promptVersion": "uikana-context-summary-v1",
        "compressionId": "ctxc-contract",
        "conversationId": "contract-conversation",
        "parentSnapshotId": None,
        "compressedAt": 1,
        "model": "contract-model",
        "summarizerModel": "contract-model",
        "coverage": {
            "dividerMessageId": None,
            "fromMessageId": "message-1",
            "throughMessageId": "message-1",
            "messageCount": 1,
            "sourceSha256": "a" * 64,
        },
        "tokens": {
            "contextWindow": 32768,
            "before": 100,
            "after": 50,
            "compressionRatio": 0.5,
            "countMethod": "estimated",
            "counterVersion": "uikana-conservative-v1",
        },
        "summary": summary_payload(),
        "references": {
            "planIds": [],
            "goalIds": [],
            "todoIds": [],
            "operationIds": [],
            "fileChangeIds": [],
            "citationIds": [],
        },
        "retention": {
            "recentRawMessageIds": ["message-1"],
            "keyMessageIds": [],
            "protectedContextSha256": "b" * 64,
        },
        "integrity": {
            "summarySha256": "c" * 64,
            "canonicalizationVersion": "uikana-context-canonical-v1",
        },
    }


def chat_payload(*, context: dict[str, Any] | None | object = ...) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "apiKey": "contract-secret",
        "baseUrl": "https://provider.invalid/v1",
        "model": "contract-model",
        "temperature": 0,
        "messages": [{"role": "user", "content": "继续"}],
    }
    if context is not ...:
        payload["conversationId"] = "contract-conversation"
        if context is not None:
            payload["contextCompression"] = context
    return payload


async def test_current_ai_strict_context_contract_has_no_422(tmp_path: Path) -> None:
    estimate = {
        "conversationId": "contract-conversation",
        "model": "contract-model",
        "segments": [{"kind": "message", "content": "继续"}],
        "toolSchemaBytes": 0,
        "extensionSchemaBytes": 0,
        "lastProviderUsage": None,
    }
    compact: dict[str, Any] = {
        "requestId": "contract-request",
        "conversationId": "contract-conversation",
        "strategy": "hybrid",
        "strength": "standard",
        "trigger": "manual",
        "sourceMessages": [
            {
                "id": "message-1",
                "role": "user",
                "content": "继续",
                "createdAt": 1,
            }
        ],
        "protectedContext": {
            "planIds": [],
            "goalIds": [],
            "operationIds": [],
            "approvalIds": [],
        },
        "previousSnapshot": None,
        "summarizer": {
            "baseUrl": "https://provider.invalid/v1",
            "model": "contract-model",
            "apiKey": "contract-secret",
        },
        "embedding": None,
        "tokenBudget": {
            "model": "contract-model",
            "contextWindowTokens": 32768,
            "inputTokens": 100,
            "usageRatio": 0.01,
            "countMethod": "estimated",
            "counterVersion": "uikana-conservative-v1",
        },
    }
    context = {
        "snapshotId": "ctxc-contract",
        "snapshot": runtime_snapshot(),
        "memoryGenerationId": None,
        "memoryTopK": 12,
        "memoryMaxContextChars": 8000,
    }
    requests = [
        {"path": "/internal/v1/context-compression/estimate", "payload": estimate},
        {"path": "/internal/v1/context-compression/compact", "payload": compact},
        {"path": "/internal/v1/chat/stream", "payload": chat_payload()},
        {"path": "/internal/v1/chat/stream", "payload": chat_payload(context=None)},
        {"path": "/internal/v1/chat/stream", "payload": chat_payload(context=context)},
    ]
    responses = await strict_context_requests(requests, tmp_path)
    assert [item["status"] for item in responses] == [200, 200, 200, 200, 200]
    assert all(item["status"] != 422 for item in responses)
    chat_bodies = [base64.b64decode(item["body"]) for item in responses[2:]]
    assert all(
        b"event: done" in body and b"event: error" not in body for body in chat_bodies
    )


async def test_business_wire_key_reaches_strict_ai_gateway_without_public_leak(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_messages(local_store)
    verified: list[bool] = []
    wire_requests: list[dict[str, Any]] = []

    class WireAi(CompressionAi):
        async def compact_context(
            self, payload: dict[str, Any]
        ) -> ContextCompressionInternalOut:
            assert isinstance(payload["summarizer"]["apiKey"], SecretStr)
            assert "test-secret" not in repr(payload)
            request_model = ContextCompressionInternalIn.model_validate(payload)
            assert (
                request_model.model_dump(mode="json", by_alias=True)["summarizer"][
                    "apiKey"
                ]
                == "**********"
            )
            return await AiServiceClient("http://strict-consumer.test").compact_context(
                payload
            )

    async def handler(request: httpx.Request) -> httpx.Response:
        wire_payload = json.loads(request.content)
        wire_requests.append(wire_payload)
        responses = await strict_context_requests(
            [
                {
                    "path": request.url.path,
                    "payload": wire_payload,
                    "expectedRuntime": {
                        "api_key": "test-secret",
                        "base_url": "https://model.invalid/v1",
                        "model": "test-model",
                    },
                }
            ],
            tmp_path,
        )
        assert len(responses) == 1
        verified.append(responses[0]["gatewayVerified"])
        return httpx.Response(
            responses[0]["status"],
            content=base64.b64decode(responses[0]["body"]),
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    install_compression_dependencies(local_store, WireAi())
    try:
        async with api_client as client:
            response = await client.post(
                "/api/v1/conversations/conv/context-compressions",
                json={"requestId": str(uuid4()), "expectedSettingsRevision": 1},
            )
            detail = await client.get(
                "/api/v1/conversations/conv/context-compressions/"
                + response.json()["id"]
            )
    finally:
        app.dependency_overrides.pop(get_ai_service_client, None)
        app.dependency_overrides.pop(get_settings_service, None)
    assert verified == [True]
    assert response.status_code == 202
    assert response.json()["status"] == "succeeded"
    snapshot = detail.json()["snapshot"]
    full = ContextCompressionSnapshotOut.model_validate(snapshot)
    assert full.compression_id == response.json()["id"]
    assert full.conversation_id == "conv"
    assert full.coverage.through_message_id == "msg-4"
    assert full.tokens.before == 12000
    assert (
        local_store.read_json(
            f"context-compression/snapshots/{full.compression_id}.json"
        )
        == snapshot
    )
    runtime = {
        "snapshotId": full.compression_id,
        "snapshot": snapshot,
        "memoryGenerationId": None,
        "memoryTopK": 12,
        "memoryMaxContextChars": 8000,
    }
    chat = chat_payload(context=runtime)
    chat["conversationId"] = "conv"
    roundtrip = await strict_context_requests(
        [
            {
                "path": "/internal/v1/context-compression/compact",
                "payload": {**wire_requests[0], "previousSnapshot": snapshot},
            },
            {"path": "/internal/v1/chat/stream", "payload": chat},
        ],
        tmp_path,
    )
    assert [item["status"] for item in roundtrip] == [200, 200]
    assert b"event: done" in base64.b64decode(roundtrip[1]["body"])
    assert "test-secret" not in response.text
    assert "test-secret" not in caplog.text
    for path in local_store.root.rglob("*"):
        if path.is_file():
            assert b"test-secret" not in path.read_bytes()


def draft_snapshot() -> dict[str, Any]:
    return {
        key: value
        for key, value in runtime_snapshot().items()
        if key not in {"compressionId", "conversationId", "coverage", "tokens"}
    }


def test_business_compact_response_accepts_only_draft_snapshot() -> None:
    payload = {
        "snapshot": draft_snapshot(),
        "recentRawMessageIds": ["message-1"],
        "keyMessageIds": [],
        "memoryGenerationId": None,
        "memoryStatus": "unavailable",
        "tokensAfter": 50,
        "countMethod": "estimated",
        "counterVersion": "uikana-conservative-v1",
        "warnings": [],
    }
    parsed = ContextCompressionInternalOut.model_validate(payload)
    assert parsed.snapshot.model == "contract-model"
    with pytest.raises(ValueError):
        ContextCompressionInternalOut.model_validate(
            {**payload, "snapshot": runtime_snapshot()}
        )
    with pytest.raises(ValueError):
        ContextCompressionSnapshotOut.model_validate(draft_snapshot())


@pytest.mark.parametrize(
    "field", ["compressionId", "conversationId", "coverage", "tokens", "unknown"]
)
def test_draft_rejects_business_and_unknown_fields(field: str) -> None:
    with pytest.raises(ValueError):
        ContextCompressionDraftSnapshotInternalOut.model_validate(
            {**draft_snapshot(), field: "forbidden"}
        )


def test_draft_required_fields_and_size_limit_remain_strict() -> None:
    missing = draft_snapshot()
    missing.pop("summarizerModel")
    with pytest.raises(ValueError):
        ContextCompressionDraftSnapshotInternalOut.model_validate(missing)
    oversized = draft_snapshot()
    oversized["promptVersion"] = "x" * (256 * 1024)
    with pytest.raises(ValueError):
        ContextCompressionDraftSnapshotInternalOut.model_validate(oversized)
