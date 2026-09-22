import asyncio
import base64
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

from app.dependencies import get_ai_service_client, get_settings_service
from app.main import app
from app.schemas.context_compression import (
    ContextCompressionDraftSnapshotInternalOut,
    ContextCompressionInternalIn,
    ContextCompressionInternalOut,
    ContextCompressionSnapshotOut,
)
from app.services.ai_client import AiServiceClient
from app.store import LocalStore
from tests.test_context_compression import (
    CompressionAi,
    install_compression_dependencies,
    seed_messages,
)
from tests.test_skill_runtime_contract import REPOSITORY_ROOT, strict_ai_command

pytestmark = pytest.mark.anyio

CONSUMER = Path(__file__).with_name("strict_context_compression_consumer.py")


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
