from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies import (
    get_ai_service_client,
    get_rag_service,
    get_settings_service,
    get_store,
)
from app.errors import ApiError
from app.main import app
from app.schemas.conversations import ConversationCreateIn, MessageCreateIn
from app.schemas.rag import (
    RagCapabilitiesInternalOut,
    RagIndexTaskInternalOut,
    RagReindexIn,
    RagSettingsIn,
    RagSourceContentInternalOut,
    RagSourceCreateIn,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.services.keychain import ApiKeyStore, KeychainError
from app.services.rag import (
    RAG_GENERATIONS_EVENTS,
    RAG_GENERATIONS_INDEX,
    RAG_JOURNAL_PENDING,
    RAG_SETTINGS,
    RAG_SOURCES_EVENTS,
    RAG_SOURCES_INDEX,
    RAG_TASKS_EVENTS,
    RAG_TASKS_INDEX,
    RagService,
    pending_citations_relative,
    utc_now,
)
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse
from app.store import JsonObject, LocalStore
from tests.chat_budget_fake import BudgetPassingAiClient


class FakeKeychain(ApiKeyStore):
    def __init__(self, value: str | None = None) -> None:
        self.value = value
        self.get_calls = 0
        self.fail_get = False
        self.fail_set = False
        self.fail_delete = False

    async def get(self) -> str | None:
        self.get_calls += 1
        if self.fail_get:
            raise KeychainError("读取失败")
        return self.value

    async def set(self, api_key: str) -> None:
        if self.fail_set:
            raise KeychainError("写入失败")
        self.value = api_key

    async def delete(self) -> None:
        if self.fail_delete:
            raise KeychainError("删除失败")
        self.value = None


class FakeRagAiClient(BudgetPassingAiClient):
    def __init__(self) -> None:
        self.created_payloads: list[dict[str, Any]] = []
        self.staged_sources: list[dict[str, Any]] = []
        self.outputs: dict[str, RagIndexTaskInternalOut] = {}
        self.create_error: AiServiceError | None = None
        self.get_error: AiServiceError | None = None
        self.cancelled_task_ids: list[str] = []
        self.chat_payloads: list[dict[str, Any]] = []
        self.chat_events: list[bytes] = []

    async def stage_rag_source(
        self,
        *,
        source_id: str,
        content: bytes,
        content_sha256: str,
        media_type: str,
        display_name_b64: str,
    ) -> RagSourceContentInternalOut:
        self.staged_sources.append(
            {
                "sourceId": source_id,
                "content": content,
                "contentSha256": content_sha256,
                "mediaType": media_type,
                "displayNameB64": display_name_b64,
            }
        )
        return RagSourceContentInternalOut.model_validate(
            {
                "sourceHandle": f"handle_{source_id}",
                "contentSha256": content_sha256,
                "size": len(content),
                "expiresAt": datetime.now(UTC),
            }
        )

    async def create_rag_index_task(
        self,
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        self.created_payloads.append(payload)
        if self.create_error is not None:
            raise self.create_error
        task_id = str(payload["taskId"])
        output = self.outputs.get(task_id)
        if output is None:
            output = task_output(
                task_id,
                str(payload["generationId"]),
                str(payload["scope"]),
                "running",
            )
            self.outputs[task_id] = output
        return output

    async def get_rag_index_task(self, task_id: str) -> RagIndexTaskInternalOut:
        if self.get_error is not None:
            raise self.get_error
        return self.outputs[task_id]

    async def cancel_rag_index_task(self, task_id: str) -> RagIndexTaskInternalOut:
        self.cancelled_task_ids.append(task_id)
        current = self.outputs[task_id]
        output = task_output(
            task_id,
            current.generation_id,
            current.scope,
            "cancelled",
        )
        self.outputs[task_id] = output
        return output

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        self.chat_payloads.append(payload)
        request_id = (
            str(payload["rag"]["requestId"])
            if isinstance(payload.get("rag"), dict)
            else ""
        )
        for event in self.chat_events:
            yield event.replace(b"__RAG_REQUEST_ID__", request_id.encode("utf-8"))


class SimulatedProcessExit(BaseException):
    pass


@pytest.mark.anyio
async def test_rag_client_malformed_success_response_is_result_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = AiServiceClient("http://127.0.0.1:8001")

    async def malformed_response(
        _method: str,
        _path: str,
        **_kwargs: Any,
    ) -> Any:
        return {"taskId": "task-without-required-fields"}

    monkeypatch.setattr(client, "_rag_json_request", malformed_response)
    with pytest.raises(AiServiceError) as captured:
        await client.create_rag_index_task({"taskId": "task-1"})
    assert captured.value.request_not_sent is False
    assert captured.value.structured_response is False
    assert captured.value.status_code == 503


def task_output(
    task_id: str,
    generation_id: str,
    scope: str,
    status: str,
    *,
    ready: bool = False,
    resumable: bool = False,
    checkpoint: dict[str, Any] | None = None,
    indexed_files: int = 2,
    chunks: int = 3,
    error_code: str | None = None,
    error_message: str | None = None,
) -> RagIndexTaskInternalOut:
    now = datetime.now(UTC)
    return RagIndexTaskInternalOut.model_validate(
        {
            "taskId": task_id,
            "generationId": generation_id,
            "scope": scope,
            "status": status,
            "progress": {
                "phase": status,
                "scannedFiles": indexed_files,
                "indexedFiles": indexed_files,
                "skippedFiles": 0,
                "chunks": chunks,
                "bytes": 128,
                "totalEstimate": indexed_files,
            },
            "checkpoint": checkpoint,
            "errorCode": error_code,
            "errorMessage": error_message,
            "resumable": resumable,
            "ready": ready,
            "createdAt": now,
            "startedAt": now,
            "finishedAt": (
                now if status in {"succeeded", "failed", "cancelled"} else None
            ),
            "updatedAt": now,
        }
    )


def settings_request(secret: str | None = "embedding-secret") -> RagSettingsIn:
    return RagSettingsIn.model_validate(
        {
            "enabled": True,
            "embeddingProvider": "online",
            "onlineBaseUrl": "https://embedding.test/v1",
            "onlineModel": "embed-v1",
            "embeddingDimensions": 768,
            "onlineApiKey": secret,
            "clearOnlineApiKey": False,
            "localModelId": None,
            "defaultConversationEnabled": True,
            "topK": 12,
            "scoreThreshold": 0.4,
            "maxContextChars": 12000,
        }
    )


def store_bytes(store: LocalStore) -> bytes:
    return b"\n".join(
        path.read_bytes()
        for path in store.root.rglob("*")
        if path.is_file() and path.name != "store.lock"
    )


async def seed_unknown_global_child(
    store: LocalStore,
    tmp_path: Path,
) -> tuple[RagService, FakeRagAiClient, str, str]:
    workspace = tmp_path / "workspace-fix4"
    workspace.mkdir()
    store.write_items(
        "workspaces/index.json",
        [{"id": "ws-fix4", "path": str(workspace), "missing": False}],
    )
    ai = FakeRagAiClient()
    service = RagService(store, ai, FakeKeychain())
    await service.initialize()
    await service.update_settings(settings_request())
    coordinator = await service.reindex(RagReindexIn(scope="all"))
    tasks = store.read_json(RAG_TASKS_INDEX)["items"]
    child_id = next(
        task_id
        for task_id in tasks[coordinator.id]["childTaskIds"]
        if tasks[task_id]["scope"] == "global"
    )
    await service._mark_delivery_recoverable(child_id, "unknown")
    return service, ai, child_id, tasks[child_id]["generationId"]


@pytest.fixture(autouse=True)
def clear_overrides() -> Iterator[None]:
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_rag_settings_secret_stays_in_keychain_and_failure_is_atomic(
    local_store: LocalStore,
) -> None:
    keychain = FakeKeychain()
    service = RagService(local_store, FakeRagAiClient(), keychain)
    await service.initialize()

    before = local_store.path(RAG_SETTINGS).read_bytes()
    keychain.fail_set = True
    with pytest.raises(ApiError) as captured:
        await service.update_settings(settings_request("never-persist-this"))
    assert captured.value.code == "rag_service_unavailable"
    assert local_store.path(RAG_SETTINGS).read_bytes() == before
    assert b"never-persist-this" not in store_bytes(local_store)

    keychain.fail_set = False
    result = await service.update_settings(settings_request())
    assert result.has_online_api_key is True
    assert keychain.value == "embedding-secret"
    assert b"embedding-secret" not in store_bytes(local_store)
    assert "onlineApiKey" not in result.model_dump(by_alias=True, mode="json")


@pytest.mark.anyio
async def test_rag_openapi_is_minimal_and_local_model_is_frozen_409(
    local_store: LocalStore,
) -> None:
    service = RagService(local_store, FakeRagAiClient(), FakeKeychain())
    await service.initialize()
    app.dependency_overrides[get_rag_service] = lambda: service
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        schema = (await client.get("/openapi.json")).json()
        response = await client.post(
            "/api/v1/rag/embedding/local-model/download",
            json={"modelId": "anything", "revision": "main"},
        )

    paths = schema["paths"]
    assert {
        "/api/v1/rag/settings",
        "/api/v1/rag/status",
        "/api/v1/rag/sources",
        "/api/v1/rag/sources/{sourceId}",
        "/api/v1/rag/reindex",
        "/api/v1/rag/tasks",
        "/api/v1/rag/tasks/{taskId}",
        "/api/v1/rag/tasks/{taskId}/cancel",
        "/api/v1/rag/embedding/local-model/download",
        "/api/v1/conversations/{conversationId}/rag-settings",
    } <= set(paths)
    request_schema = schema["components"]["schemas"]["RagSettingsIn"]
    assert request_schema["properties"]["onlineApiKey"]["writeOnly"] is True
    response_schema = schema["components"]["schemas"]["RagSettingsOut"]
    assert "onlineApiKey" not in response_schema["properties"]
    assert (
        "ragCitations"
        not in schema["components"]["schemas"]["MessageCreateIn"]["properties"]
    )
    assert (
        "ragCitations"
        not in schema["components"]["schemas"]["MessageUpdateIn"]["properties"]
    )
    assert "ragCitations" in schema["components"]["schemas"]["MessageOut"]["properties"]
    assert (
        "embedding" not in schema["components"]["schemas"]["ChatStreamIn"]["properties"]
    )
    assert response.status_code == 409
    assert response.json()["code"] == "rag_local_model_unavailable"


@pytest.mark.anyio
async def test_source_pending_journal_recovers_without_persisting_local_path(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, FakeKeychain())
    await service.initialize()
    source_path = tmp_path / "private-origin.md"
    content = "只复制内容，不保存原路径。".encode()
    source_path.write_bytes(content)
    request = RagSourceCreateIn(
        localPath=str(source_path),
        displayName=source_path.name,
        expectedSize=len(content),
        expectedSha256=hashlib.sha256(content).hexdigest(),
    )

    def crash_before_finalize(_journal: JsonObject, _pending: str) -> None:
        raise RuntimeError("模拟提交前崩溃")

    monkeypatch.setattr(service, "_finalize_source_journal", crash_before_finalize)
    with pytest.raises(RuntimeError, match="模拟提交前崩溃"):
        await service.create_source(request)
    assert list(local_store.path(RAG_JOURNAL_PENDING).glob("*.json"))
    assert str(source_path).encode() not in store_bytes(local_store)

    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    restarted = RagService(reopened_store, ai, FakeKeychain())
    await restarted.initialize()
    page = await restarted.list_sources(cursor=None, limit=50, status=None)
    assert len(page.items) == 1
    assert page.items[0].display_name == source_path.name
    assert str(source_path).encode() not in store_bytes(local_store)
    assert not list(reopened_store.path(RAG_JOURNAL_PENDING).glob("*.json"))
    stored = reopened_store.read_json(RAG_SOURCES_INDEX)["items"][page.items[0].id]
    assert set(stored) >= {"storedRelativePath", "contentSha256"}
    assert "localPath" not in stored
    assert reopened_store.read_bytes(stored["storedRelativePath"]) == content


@pytest.mark.anyio
async def test_source_jsonl_bad_tail_rebuilds_index_and_delete_is_idempotent(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    service = RagService(local_store, FakeRagAiClient(), FakeKeychain())
    await service.initialize()
    path = tmp_path / "manual.txt"
    path.write_text("知识", encoding="utf-8")
    created = await service.create_source(
        RagSourceCreateIn(
            localPath=str(path),
            displayName=path.name,
            expectedSize=len(path.read_bytes()),
            expectedSha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
    )
    with local_store.path(RAG_SOURCES_EVENTS).open("ab") as handle:
        handle.write(b'{"broken":')
    local_store.path(RAG_SOURCES_INDEX).write_text("{}", encoding="utf-8")

    await RagService(local_store, FakeRagAiClient(), FakeKeychain()).initialize()
    rebuilt = local_store.read_json(RAG_SOURCES_INDEX)
    assert created.id in rebuilt["items"]
    assert list(local_store.path("repair").glob("*_rag_sources_events.jsonl.bad.jsonl"))

    await service.delete_source(created.id)
    await service.delete_source(created.id)
    deleted = local_store.read_json(RAG_SOURCES_INDEX)["items"][created.id]
    assert deleted["status"] == "deleted"
    queued = local_store.read_json(RAG_TASKS_INDEX)["items"]
    assert any(item["status"] == "queued" for item in queued.values())


@pytest.mark.anyio
async def test_source_rejects_binary_content_disguised_as_text(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    service = RagService(local_store, FakeRagAiClient(), FakeKeychain())
    await service.initialize()
    source = tmp_path / "binary.txt"
    source.write_bytes(b"\x00\xff\xfeprivate")
    with pytest.raises(ApiError) as captured:
        await service.create_source(
            RagSourceCreateIn(
                localPath=str(source),
                displayName=source.name,
                expectedSize=len(source.read_bytes()),
                expectedSha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            )
        )
    assert captured.value.status_code == 400
    assert captured.value.code == "rag_unsupported_source"
    assert not local_store.read_json(RAG_SOURCES_INDEX)["items"]


@pytest.mark.anyio
async def test_task_generation_replay_activation_and_cas_conflict(
    local_store: LocalStore,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())

    first = await service.reindex(RagReindexIn(scope="global", reason="manual"))
    duplicate = await service.reindex(RagReindexIn(scope="global", reason="manual"))
    assert duplicate.id == first.id
    assert len(ai.created_payloads) == 1
    internal = ai.created_payloads[0]
    assert set(internal) == {
        "taskId",
        "generationId",
        "scope",
        "workspace",
        "sources",
        "embedding",
        "chunker",
        "limits",
        "resumeCheckpoint",
    }
    assert set(internal["embedding"]) == {
        "provider",
        "baseUrl",
        "model",
        "dimensions",
        "apiKey",
        "batchSize",
        "timeoutSeconds",
    }
    assert internal["embedding"]["apiKey"] == "embedding-secret"
    assert b"embedding-secret" not in store_bytes(local_store)

    ai.outputs[first.id] = task_output(
        first.id,
        first.generation_id or "",
        "global",
        "succeeded",
        ready=True,
    )
    completed = await service.get_task(first.id)
    assert completed.status == "succeeded"
    generations = local_store.read_json(RAG_GENERATIONS_INDEX)
    assert generations["active"]["global"] == first.generation_id
    assert generations["items"][first.generation_id]["status"] == "active"

    second = await service.reindex(RagReindexIn(scope="global", reason="repair"))
    generations = local_store.read_json(RAG_GENERATIONS_INDEX)
    generations["active"]["global"] = "raggen_external"
    generations["items"]["raggen_external"] = {
        **generations["items"][first.generation_id],
        "id": "raggen_external",
        "status": "active",
    }
    local_store.write_json(RAG_GENERATIONS_INDEX, generations)
    local_store.append_jsonl(
        RAG_GENERATIONS_EVENTS,
        {
            "eventId": "evt_external_activation",
            "kind": "active",
            "record": generations["items"]["raggen_external"],
            "active": generations["active"],
            "at": utc_now(),
        },
    )
    ai.outputs[second.id] = task_output(
        second.id,
        second.generation_id or "",
        "global",
        "succeeded",
        ready=True,
    )
    with pytest.raises(ApiError) as captured:
        await service.get_task(second.id)
    assert captured.value.code == "rag_generation_conflict"
    persisted = local_store.read_json(RAG_TASKS_INDEX)["items"][second.id]
    assert persisted["status"] == "failed"
    assert local_store.read_json(RAG_GENERATIONS_INDEX)["active"]["global"] == (
        "raggen_external"
    )

    local_store.path(RAG_TASKS_INDEX).write_text("{}", encoding="utf-8")
    local_store.path(RAG_GENERATIONS_INDEX).write_text("{}", encoding="utf-8")
    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    await RagService(reopened_store, ai, keychain).initialize()
    assert second.id in reopened_store.read_json(RAG_TASKS_INDEX)["items"]
    assert reopened_store.read_json(RAG_GENERATIONS_INDEX)["active"]["global"] == (
        "raggen_external"
    )


@pytest.mark.anyio
async def test_generation_activation_retires_but_keeps_previous_generation(
    local_store: LocalStore,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())

    first = await service.reindex(RagReindexIn(scope="global"))
    ai.outputs[first.id] = task_output(
        first.id,
        first.generation_id or "",
        "global",
        "succeeded",
        ready=True,
    )
    await service.get_task(first.id)
    second = await service.reindex(RagReindexIn(scope="global", reason="repair"))
    ai.outputs[second.id] = task_output(
        second.id,
        second.generation_id or "",
        "global",
        "succeeded",
        ready=True,
        indexed_files=4,
        chunks=8,
    )
    await service.get_task(second.id)

    generations = local_store.read_json(RAG_GENERATIONS_INDEX)
    assert generations["active"]["global"] == second.generation_id
    assert generations["items"][first.generation_id]["status"] == "retired"
    assert generations["items"][second.generation_id]["status"] == "active"
    assert (
        sum(item["status"] == "active" for item in generations["items"].values()) == 1
    )


@pytest.mark.anyio
async def test_all_reindex_coordinates_independent_global_and_workspace_generations(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-current", "path": str(workspace), "missing": False}],
    )
    local_store.write_json(
        "desktop-state.json",
        {"activeConversationId": None, "recentWorkspaceId": "ws-current"},
    )
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())

    coordinator = await service.reindex(RagReindexIn(scope="all"))
    duplicate = await service.reindex(RagReindexIn(scope="all"))
    assert duplicate.id == coordinator.id
    assert coordinator.scope == "all"
    assert coordinator.workspace_id == "ws-current"
    assert coordinator.generation_id is None
    assert [payload["scope"] for payload in ai.created_payloads] == [
        "global",
        "workspace",
    ]
    assert ai.created_payloads[0]["workspace"] is None
    assert ai.created_payloads[1]["workspace"]["workspaceId"] == "ws-current"
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    child_ids = tasks[coordinator.id]["childTaskIds"]
    global_task = tasks[child_ids[0]]
    workspace_task = tasks[child_ids[1]]
    generations = local_store.read_json(RAG_GENERATIONS_INDEX)["items"]
    assert generations[global_task["generationId"]]["scope"] == "global"
    assert generations[workspace_task["generationId"]]["scope"] == "workspace"

    ai.outputs[global_task["id"]] = task_output(
        global_task["id"],
        global_task["generationId"],
        "global",
        "succeeded",
        ready=True,
    )
    ai.outputs[workspace_task["id"]] = task_output(
        workspace_task["id"],
        workspace_task["generationId"],
        "workspace",
        "failed",
        error_code="rag_index_unavailable",
        error_message="private workspace failure",
    )
    failed = await service.get_task(coordinator.id)
    assert failed.status == "failed"
    generation_index = local_store.read_json(RAG_GENERATIONS_INDEX)
    assert generation_index["active"]["global"] == global_task["generationId"]
    assert generation_index["active"]["workspaces"].get("ws-current") is None
    assert generation_index["items"][workspace_task["generationId"]]["status"] == (
        "failed"
    )

    second = await service.reindex(RagReindexIn(scope="all"))
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    second_children = [tasks[item] for item in tasks[second.id]["childTaskIds"]]
    for child in second_children:
        ai.outputs[child["id"]] = task_output(
            child["id"],
            child["generationId"],
            child["scope"],
            "succeeded",
            ready=True,
        )
    completed = await service.get_task(second.id)
    assert completed.status == "succeeded"
    generation_index = local_store.read_json(RAG_GENERATIONS_INDEX)
    second_global = next(item for item in second_children if item["scope"] == "global")
    second_workspace = next(
        item for item in second_children if item["scope"] == "workspace"
    )
    assert generation_index["active"]["global"] == second_global["generationId"]
    assert generation_index["active"]["workspaces"]["ws-current"] == (
        second_workspace["generationId"]
    )
    assert generation_index["items"][global_task["generationId"]]["status"] == (
        "retired"
    )


@pytest.mark.anyio
async def test_all_reindex_uses_registered_workspaces_and_aggregates_cancel(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    with pytest.raises(ApiError) as captured:
        await service.reindex(RagReindexIn(scope="all"))
    assert captured.value.status_code == 400
    assert captured.value.code == "rag_invalid_settings"

    workspaces = []
    for workspace_id in ("ws-a", "ws-b"):
        path = tmp_path / workspace_id
        path.mkdir()
        workspaces.append({"id": workspace_id, "path": str(path), "missing": False})
    local_store.write_items("workspaces/index.json", workspaces)
    coordinator = await service.reindex(RagReindexIn(scope="all"))
    assert coordinator.workspace_id is None
    assert [payload["scope"] for payload in ai.created_payloads] == [
        "global",
        "workspace",
        "workspace",
    ]
    assert {
        payload["workspace"]["workspaceId"]
        for payload in ai.created_payloads
        if payload["scope"] == "workspace"
    } == {"ws-a", "ws-b"}
    cancelled = await service.cancel_task(coordinator.id)
    assert cancelled.status == "cancelled"
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    assert {
        tasks[child_id]["status"] for child_id in tasks[coordinator.id]["childTaskIds"]
    } == {"cancelled"}


@pytest.mark.anyio
async def test_all_reindex_redelivers_after_crash_and_list_converges(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-delivery"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-delivery", "path": str(workspace), "missing": False}],
    )
    keychain = FakeKeychain()
    crashed_ai = FakeRagAiClient()
    service = RagService(local_store, crashed_ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())

    async def crash_before_first_create(
        _payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        raise SimulatedProcessExit

    monkeypatch.setattr(
        crashed_ai,
        "create_rag_index_task",
        crash_before_first_create,
    )
    with pytest.raises(SimulatedProcessExit):
        await service.reindex(RagReindexIn(scope="all"))

    persisted = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in persisted.values() if item["scope"] == "all")
    children = [persisted[task_id] for task_id in coordinator["childTaskIds"]]
    assert coordinator["status"] == "queued"
    assert {child["deliveryStatus"] for child in children} == {"undelivered"}

    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    ai = FakeRagAiClient()
    restarted = RagService(reopened_store, ai, keychain)
    await restarted.initialize()
    restarted_tasks = reopened_store.read_json(RAG_TASKS_INDEX)["items"]
    restarted_children = [
        restarted_tasks[task_id] for task_id in coordinator["childTaskIds"]
    ]
    assert {child["deliveryStatus"] for child in restarted_children} == {"delivered"}
    assert len(ai.created_payloads) == 2

    for child in restarted_children:
        ai.outputs[child["id"]] = task_output(
            child["id"],
            child["generationId"],
            child["scope"],
            "succeeded",
            ready=True,
        )
    page = await restarted.list_tasks(cursor=None, limit=50, status=None, kind=None)
    listed_coordinator = next(
        item for item in page.items if item.id == coordinator["id"]
    )
    assert listed_coordinator.status == "succeeded"
    assert "deliveryStatus" not in listed_coordinator.model_dump(
        by_alias=True, mode="json"
    )


@pytest.mark.anyio
async def test_all_reindex_replays_partial_delivery_from_jsonl_without_duplicate(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-partial"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-partial", "path": str(workspace), "missing": False}],
    )
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    original_create = ai.create_rag_index_task
    attempts = 0

    async def crash_before_second_create(
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise SimulatedProcessExit
        return await original_create(payload)

    monkeypatch.setattr(ai, "create_rag_index_task", crash_before_second_create)
    with pytest.raises(SimulatedProcessExit):
        await service.reindex(RagReindexIn(scope="all"))

    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in tasks.values() if item["scope"] == "all")
    child_ids = coordinator["childTaskIds"]
    assert [tasks[task_id]["deliveryStatus"] for task_id in child_ids] == [
        "delivered",
        "undelivered",
    ]
    local_store.path(RAG_TASKS_INDEX).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(ai, "create_rag_index_task", original_create)

    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    await RagService(reopened_store, ai, keychain).initialize()
    rebuilt = reopened_store.read_json(RAG_TASKS_INDEX)["items"]
    assert [rebuilt[task_id]["deliveryStatus"] for task_id in child_ids] == [
        "delivered",
        "delivered",
    ]
    payload_task_ids = [payload["taskId"] for payload in ai.created_payloads]
    assert payload_task_ids.count(child_ids[0]) == 1
    assert payload_task_ids.count(child_ids[1]) == 1


@pytest.mark.anyio
async def test_cancelled_undelivered_children_are_not_replayed_after_restart(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-cancel"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-cancel", "path": str(workspace), "missing": False}],
    )
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())

    async def crash_before_first_create(
        _payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        raise SimulatedProcessExit

    monkeypatch.setattr(ai, "create_rag_index_task", crash_before_first_create)
    with pytest.raises(SimulatedProcessExit):
        await service.reindex(RagReindexIn(scope="all"))
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in tasks.values() if item["scope"] == "all")
    cancelled = await service.cancel_task(coordinator["id"])
    assert cancelled.status == "cancelled"

    restarted_ai = FakeRagAiClient()
    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    await RagService(reopened_store, restarted_ai, keychain).initialize()
    assert restarted_ai.created_payloads == []
    rebuilt = reopened_store.read_json(RAG_TASKS_INDEX)["items"]
    assert {rebuilt[task_id]["status"] for task_id in coordinator["childTaskIds"]} == {
        "cancelled"
    }


@pytest.mark.anyio
async def test_unknown_create_result_reconciles_same_task_after_restart(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-unknown"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-unknown", "path": str(workspace), "missing": False}],
    )
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    original_create = ai.create_rag_index_task

    async def accept_then_timeout(
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        await original_create(payload)
        raise AiServiceError(
            "响应丢失",
            code="rag_service_unavailable",
            status_code=503,
        )

    monkeypatch.setattr(ai, "create_rag_index_task", accept_then_timeout)
    with pytest.raises(ApiError) as captured:
        await service.reindex(RagReindexIn(scope="all"))
    assert captured.value.status_code == 503
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in tasks.values() if item["scope"] == "all")
    child_ids = coordinator["childTaskIds"]
    assert {tasks[task_id]["status"] for task_id in child_ids} == {"queued"}
    assert {tasks[task_id]["deliveryStatus"] for task_id in child_ids} == {"unknown"}

    monkeypatch.setattr(ai, "create_rag_index_task", original_create)
    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    restarted = RagService(reopened_store, ai, keychain)
    await restarted.initialize()
    assert [payload["taskId"] for payload in ai.created_payloads] == child_ids
    restarted_tasks = reopened_store.read_json(RAG_TASKS_INDEX)["items"]
    for task_id in child_ids:
        task = restarted_tasks[task_id]
        ai.outputs[task_id] = task_output(
            task_id,
            task["generationId"],
            task["scope"],
            "succeeded",
            ready=True,
        )
    page = await restarted.list_tasks(cursor=None, limit=50, status=None, kind=None)
    completed = next(item for item in page.items if item.id == coordinator["id"])
    assert completed.status == "succeeded"
    generations = reopened_store.read_json(RAG_GENERATIONS_INDEX)
    global_child = next(
        restarted_tasks[task_id]
        for task_id in child_ids
        if restarted_tasks[task_id]["scope"] == "global"
    )
    assert generations["active"]["global"] == global_child["generationId"]


@pytest.mark.anyio
async def test_request_not_sent_child_is_retried_with_persisted_identity(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace-not-sent"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-not-sent", "path": str(workspace), "missing": False}],
    )
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    original_create = ai.create_rag_index_task
    attempts = 0

    async def fail_first_before_send(
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise AiServiceError(
                "连接拒绝",
                code="rag_service_unavailable",
                status_code=503,
                request_not_sent=True,
            )
        return await original_create(payload)

    monkeypatch.setattr(ai, "create_rag_index_task", fail_first_before_send)
    with pytest.raises(ApiError):
        await service.reindex(RagReindexIn(scope="all"))
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in tasks.values() if item["scope"] == "all")
    first_child_id = coordinator["childTaskIds"][0]
    assert tasks[first_child_id]["deliveryStatus"] == "undelivered"

    await service.list_tasks(cursor=None, limit=50, status=None, kind=None)
    persisted = local_store.read_json(RAG_TASKS_INDEX)["items"][first_child_id]
    assert persisted["deliveryStatus"] == "delivered"
    payload = next(
        item for item in ai.created_payloads if item["taskId"] == first_child_id
    )
    assert payload["generationId"] == persisted["generationId"]


@pytest.mark.anyio
async def test_structured_create_rejection_is_terminal_failed(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace-rejected"
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-rejected", "path": str(workspace), "missing": False}],
    )
    ai = FakeRagAiClient()
    ai.create_error = AiServiceError(
        "明确拒绝",
        code="rag_scale_limit_exceeded",
        status_code=413,
        structured_response=True,
    )
    service = RagService(local_store, ai, FakeKeychain())
    await service.initialize()
    await service.update_settings(settings_request())

    with pytest.raises(ApiError) as captured:
        await service.reindex(RagReindexIn(scope="all"))
    assert captured.value.status_code == 413
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in tasks.values() if item["scope"] == "all")
    assert coordinator["status"] == "failed"
    assert {tasks[task_id]["status"] for task_id in coordinator["childTaskIds"]} == {
        "failed"
    }


@pytest.mark.anyio
@pytest.mark.parametrize("failure_kind", ["malformed", "connection_drop"])
async def test_unknown_missing_ai_task_is_recreated_with_same_identity(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_kind: str,
) -> None:
    workspace = tmp_path / failure_kind
    workspace.mkdir()
    local_store.write_items(
        "workspaces/index.json",
        [{"id": "ws-recreate", "path": str(workspace), "missing": False}],
    )
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, FakeKeychain())
    await service.initialize()
    await service.update_settings(settings_request())
    original_create = ai.create_rag_index_task
    failed_task_id: str | None = None

    async def fail_first_after_possible_send(
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        nonlocal failed_task_id
        if failed_task_id is None:
            failed_task_id = str(payload["taskId"])
            raise AiServiceError(
                failure_kind,
                code="rag_service_unavailable",
                status_code=503,
            )
        return await original_create(payload)

    monkeypatch.setattr(ai, "create_rag_index_task", fail_first_after_possible_send)
    with pytest.raises(ApiError):
        await service.reindex(RagReindexIn(scope="all"))
    assert failed_task_id is not None

    original_get = ai.get_rag_index_task

    async def get_or_not_found(task_id: str) -> RagIndexTaskInternalOut:
        if task_id == failed_task_id:
            raise AiServiceError(
                "不存在",
                code="rag_task_not_found",
                status_code=404,
                structured_response=True,
            )
        return await original_get(task_id)

    monkeypatch.setattr(ai, "get_rag_index_task", get_or_not_found)
    monkeypatch.setattr(ai, "create_rag_index_task", original_create)
    await service.list_tasks(cursor=None, limit=50, status=None, kind=None)
    task = local_store.read_json(RAG_TASKS_INDEX)["items"][failed_task_id]
    payload = next(
        item for item in ai.created_payloads if item["taskId"] == failed_task_id
    )
    assert task["deliveryStatus"] == "delivered"
    assert payload["generationId"] == task["generationId"]


@pytest.mark.anyio
async def test_cancel_unknown_children_reconciles_all_three_outcomes(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspaces = []
    for workspace_id in ("ws-cancel-a", "ws-cancel-b"):
        path = tmp_path / workspace_id
        path.mkdir()
        workspaces.append({"id": workspace_id, "path": str(path), "missing": False})
    local_store.write_items("workspaces/index.json", workspaces)
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, FakeKeychain())
    await service.initialize()
    await service.update_settings(settings_request())
    original_create = ai.create_rag_index_task

    async def accept_then_drop(
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        await original_create(payload)
        raise AiServiceError(
            "结果未知",
            code="rag_service_unavailable",
            status_code=503,
        )

    monkeypatch.setattr(ai, "create_rag_index_task", accept_then_drop)
    with pytest.raises(ApiError):
        await service.reindex(RagReindexIn(scope="all"))
    tasks = local_store.read_json(RAG_TASKS_INDEX)["items"]
    coordinator = next(item for item in tasks.values() if item["scope"] == "all")
    exists_id, missing_id, unavailable_id = coordinator["childTaskIds"]
    original_get = ai.get_rag_index_task

    async def selective_get(task_id: str) -> RagIndexTaskInternalOut:
        if task_id == missing_id:
            raise AiServiceError(
                "不存在",
                code="rag_task_not_found",
                status_code=404,
                structured_response=True,
            )
        if task_id == unavailable_id:
            raise AiServiceError(
                "网络未知",
                code="rag_service_unavailable",
                status_code=503,
            )
        return await original_get(task_id)

    monkeypatch.setattr(ai, "get_rag_index_task", selective_get)
    assert (await service.cancel_task(exists_id)).status == "cancelled"
    assert (await service.cancel_task(missing_id)).status == "cancelled"
    with pytest.raises(ApiError) as captured:
        await service.cancel_task(unavailable_id)
    assert captured.value.status_code == 503
    persisted = local_store.read_json(RAG_TASKS_INDEX)["items"]
    assert persisted[unavailable_id]["status"] == "queued"
    assert persisted[unavailable_id]["deliveryStatus"] == "unknown"
    assert isinstance(persisted[unavailable_id]["cancelRequestedAt"], str)

    create_count = len(ai.created_payloads)
    monkeypatch.setattr(ai, "get_rag_index_task", original_get)
    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    await RagService(reopened_store, ai, FakeKeychain("embedding-secret")).initialize()
    recovered = reopened_store.read_json(RAG_TASKS_INDEX)["items"]
    assert recovered[unavailable_id]["status"] == "cancelled"
    assert isinstance(recovered[unavailable_id]["cancelResolvedAt"], str)
    assert len(ai.created_payloads) == create_count


@pytest.mark.anyio
@pytest.mark.parametrize("terminal_status", ["succeeded", "failed", "cancelled"])
async def test_unknown_cancel_uses_terminal_get_without_calling_cancel(
    local_store: LocalStore,
    tmp_path: Path,
    terminal_status: str,
) -> None:
    service, ai, child_id, generation_id = await seed_unknown_global_child(
        local_store, tmp_path
    )
    ai.outputs[child_id] = task_output(
        child_id,
        generation_id,
        "global",
        terminal_status,
        ready=terminal_status == "succeeded",
        error_code="rag_index_failed" if terminal_status == "failed" else None,
    )

    result = await service.cancel_task(child_id)
    assert result.status == terminal_status
    assert ai.cancelled_task_ids == []
    persisted = local_store.read_json(RAG_TASKS_INDEX)["items"][child_id]
    assert isinstance(persisted["cancelResolvedAt"], str)
    if terminal_status == "succeeded":
        generations = local_store.read_json(RAG_GENERATIONS_INDEX)
        assert generations["active"]["global"] == generation_id
    public = result.model_dump(by_alias=True, mode="json")
    assert "cancelRequestedAt" not in public
    assert "cancelResolvedAt" not in public
    assert "deliveryStatus" not in public


@pytest.mark.anyio
@pytest.mark.parametrize("terminal_status", ["succeeded", "failed", "cancelled"])
async def test_cancel_conflict_reconciles_terminal_status_on_second_get(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    terminal_status: str,
) -> None:
    service, ai, child_id, generation_id = await seed_unknown_global_child(
        local_store, tmp_path
    )
    running = task_output(child_id, generation_id, "global", "running")
    terminal = task_output(
        child_id,
        generation_id,
        "global",
        terminal_status,
        ready=terminal_status == "succeeded",
        error_code="rag_index_failed" if terminal_status == "failed" else None,
    )
    get_count = 0

    async def sequenced_get(_task_id: str) -> RagIndexTaskInternalOut:
        nonlocal get_count
        get_count += 1
        return running if get_count == 1 else terminal

    async def conflict_cancel(task_id: str) -> RagIndexTaskInternalOut:
        ai.cancelled_task_ids.append(task_id)
        raise AiServiceError(
            "任务已经结束",
            code="rag_task_not_cancellable",
            status_code=409,
            structured_response=True,
        )

    monkeypatch.setattr(ai, "get_rag_index_task", sequenced_get)
    monkeypatch.setattr(ai, "cancel_rag_index_task", conflict_cancel)
    result = await service.cancel_task(child_id)

    assert result.status == terminal_status
    assert get_count == 2
    assert ai.cancelled_task_ids == [child_id]
    persisted = local_store.read_json(RAG_TASKS_INDEX)["items"][child_id]
    assert isinstance(persisted["cancelResolvedAt"], str)
    if terminal_status == "succeeded":
        generations = local_store.read_json(RAG_GENERATIONS_INDEX)
        assert generations["active"]["global"] == generation_id


@pytest.mark.anyio
async def test_cancel_conflict_second_get_unknown_remains_recoverable_until_list(
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, ai, child_id, generation_id = await seed_unknown_global_child(
        local_store, tmp_path
    )
    running = task_output(child_id, generation_id, "global", "running")
    succeeded = task_output(
        child_id,
        generation_id,
        "global",
        "succeeded",
        ready=True,
    )
    get_count = 0

    async def get_then_network_unknown(_task_id: str) -> RagIndexTaskInternalOut:
        nonlocal get_count
        get_count += 1
        if get_count == 1:
            return running
        raise AiServiceError(
            "对账网络未知",
            code="rag_service_unavailable",
            status_code=503,
        )

    async def conflict_cancel(task_id: str) -> RagIndexTaskInternalOut:
        ai.cancelled_task_ids.append(task_id)
        raise AiServiceError(
            "任务已经结束",
            code="rag_task_not_cancellable",
            status_code=409,
            structured_response=True,
        )

    monkeypatch.setattr(ai, "get_rag_index_task", get_then_network_unknown)
    monkeypatch.setattr(ai, "cancel_rag_index_task", conflict_cancel)
    with pytest.raises(ApiError) as captured:
        await service.cancel_task(child_id)
    assert captured.value.status_code == 503
    pending = local_store.read_json(RAG_TASKS_INDEX)["items"][child_id]
    assert pending["status"] == "queued"
    assert pending["deliveryStatus"] == "unknown"
    assert isinstance(pending["cancelRequestedAt"], str)
    assert pending.get("cancelResolvedAt") is None
    create_count = len(ai.created_payloads)

    async def terminal_get(_task_id: str) -> RagIndexTaskInternalOut:
        return succeeded

    monkeypatch.setattr(ai, "get_rag_index_task", terminal_get)
    page = await service.list_tasks(cursor=None, limit=50, status=None, kind=None)
    recovered = local_store.read_json(RAG_TASKS_INDEX)["items"][child_id]
    assert recovered["status"] == "succeeded"
    assert isinstance(recovered["cancelResolvedAt"], str)
    assert len(ai.created_payloads) == create_count
    assert local_store.read_json(RAG_GENERATIONS_INDEX)["active"]["global"] == (
        generation_id
    )
    public_child = next(item for item in page.items if item.id == child_id)
    assert "cancelRequestedAt" not in public_child.model_dump(
        by_alias=True, mode="json"
    )


@pytest.mark.anyio
async def test_startup_marks_running_interrupted_and_resumes_checkpoint(
    local_store: LocalStore,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    task = await service.reindex(RagReindexIn(scope="global"))
    checkpoint = {
        "version": "rag-checkpoint-v1",
        "cursor": "source-1",
        "lastContentSha256": "a" * 64,
        "generationKey": local_store.read_json(RAG_TASKS_INDEX)["items"][task.id][
            "generationKey"
        ],
        "fileHashes": {"source-1": "a" * 64},
        "updatedAt": datetime.now(UTC),
    }
    ai.outputs[task.id] = task_output(
        task.id,
        task.generation_id or "",
        "global",
        "interrupted",
        resumable=True,
        checkpoint=checkpoint,
    )

    restarted = RagService(local_store, ai, keychain)
    await restarted.initialize()
    assert len(ai.created_payloads) == 2
    assert ai.created_payloads[-1]["resumeCheckpoint"]["cursor"] == "source-1"
    assert local_store.read_json(RAG_TASKS_INDEX)["items"][task.id]["status"] == (
        "interrupted"
    )


@pytest.mark.anyio
async def test_startup_repairs_task_generation_tails_and_keeps_interrupted_when_ai_down(
    local_store: LocalStore,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    task = await service.reindex(RagReindexIn(scope="global"))
    with local_store.path(RAG_TASKS_EVENTS).open("ab") as handle:
        handle.write(b'{"broken":')
    with local_store.path(RAG_GENERATIONS_EVENTS).open("ab") as handle:
        handle.write(b"not-json")
    local_store.path(RAG_TASKS_INDEX).write_text("{}", encoding="utf-8")
    local_store.path(RAG_GENERATIONS_INDEX).write_text("{}", encoding="utf-8")
    ai.get_error = AiServiceError(
        "private upstream detail",
        code="rag_service_unavailable",
        status_code=503,
    )

    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    await RagService(reopened_store, ai, keychain).initialize()
    persisted = reopened_store.read_json(RAG_TASKS_INDEX)["items"][task.id]
    generations = reopened_store.read_json(RAG_GENERATIONS_INDEX)
    assert persisted["status"] == "interrupted"
    assert task.generation_id in generations["items"]
    repairs = list(reopened_store.path("repair").glob("*.bad.jsonl"))
    assert any("rag_tasks_events" in path.name for path in repairs)
    assert any("rag_generations_events" in path.name for path in repairs)
    assert b"private upstream detail" not in store_bytes(reopened_store)


@pytest.mark.anyio
async def test_task_error_uses_fixed_chinese_summary_and_never_persists_ai_body(
    local_store: LocalStore,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await service.update_settings(settings_request())
    task = await service.reindex(RagReindexIn(scope="global"))
    ai.outputs[task.id] = task_output(
        task.id,
        task.generation_id or "",
        "global",
        "failed",
        error_code="upstream_private_failure",
        error_message="Bearer super-secret /Users/private/source.txt",
    )

    failed = await service.get_task(task.id)
    assert failed.error_message == "RAG 索引任务失败。"
    assert failed.error_code == "upstream_private_failure"
    persisted = store_bytes(local_store)
    assert b"super-secret" not in persisted
    assert b"/Users/private/source.txt" not in persisted


def test_internal_capabilities_schema_is_strict_and_keeps_local_models_empty() -> None:
    capabilities = RagCapabilitiesInternalOut.model_validate(
        {
            "available": True,
            "vectorStore": "chroma_embedded",
            "supportedSourceTypes": ["text/plain"],
            "supportedLocalModels": [],
            "maxFiles": 50_000,
            "maxChunks": 500_000,
            "checkpointVersion": "rag-checkpoint-v1",
        }
    )
    assert capabilities.supported_local_models == []
    with pytest.raises(ValueError):
        RagCapabilitiesInternalOut.model_validate(
            {
                **capabilities.model_dump(by_alias=True, mode="json"),
                "workspacePath": "/private/path",
            }
        )


@pytest.mark.anyio
async def test_rag_public_routes_and_safe_ai_starting_mapping(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    keychain = FakeKeychain()
    ai = FakeRagAiClient()
    service = RagService(local_store, ai, keychain)
    await service.initialize()
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="conv-api", title="API")
    )
    source = tmp_path / "route.md"
    source.write_text("路由测试", encoding="utf-8")
    app.dependency_overrides[get_store] = lambda: local_store
    app.dependency_overrides[get_rag_service] = lambda: service

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        put_settings = await client.put(
            "/api/v1/rag/settings",
            json=settings_request().model_dump(by_alias=True, mode="json"),
        )
        get_settings = await client.get("/api/v1/rag/settings")
        status = await client.get("/api/v1/rag/status")
        created = await client.post(
            "/api/v1/rag/sources",
            json={
                "localPath": str(source),
                "displayName": source.name,
                "expectedSize": len(source.read_bytes()),
                "expectedSha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            },
        )
        listed = await client.get("/api/v1/rag/sources")
        task_response = await client.post(
            "/api/v1/rag/reindex", json={"scope": "global"}
        )
        task_id = task_response.json()["id"]
        tasks = await client.get("/api/v1/rag/tasks")
        detail = await client.get(f"/api/v1/rag/tasks/{task_id}")
        cancelled = await client.post(f"/api/v1/rag/tasks/{task_id}/cancel")
        terminal_cancel = await client.post(f"/api/v1/rag/tasks/{task_id}/cancel")
        conversation = await client.put(
            "/api/v1/conversations/conv-api/rag-settings",
            json={"enabled": False},
        )
        deleted = await client.delete(f"/api/v1/rag/sources/{created.json()['id']}")
        deleted_again = await client.delete(
            f"/api/v1/rag/sources/{created.json()['id']}"
        )

    assert put_settings.status_code == get_settings.status_code == 200
    assert status.status_code == 200
    assert created.status_code == 201
    assert listed.status_code == 200
    assert listed.json()["items"][0]["displayName"] == source.name
    assert task_response.status_code == 202
    assert tasks.json()["items"][0]["id"] == task_id
    assert detail.json()["id"] == task_id
    assert cancelled.json()["status"] == "cancelled"
    assert terminal_cancel.status_code == 409
    assert terminal_cancel.json()["code"] == "rag_task_not_cancellable"
    assert conversation.json()["conversationId"] == "conv-api"
    assert conversation.json()["enabled"] is False
    assert deleted.status_code == deleted_again.status_code == 204

    public_payload = json.dumps(
        {
            "settings": put_settings.json(),
            "source": created.json(),
            "task": task_response.json(),
            "status": status.json(),
        },
        ensure_ascii=False,
    )
    for private in (
        str(source),
        "storedRelativePath",
        "generationKey",
        "expectedActiveGenerationId",
        "embedding-secret",
    ):
        assert private not in public_payload

    ai.create_error = AiServiceError(
        "private startup body",
        code="rag_service_starting",
        status_code=503,
    )
    changed_settings = settings_request(None).model_copy(
        update={"online_model": "embed-v2"}
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        changed = await client.put(
            "/api/v1/rag/settings",
            json=changed_settings.model_dump(by_alias=True, mode="json"),
        )
        starting = await client.post(
            "/api/v1/rag/reindex",
            json={"scope": "global", "reason": "repair"},
        )
    assert changed.status_code == 200
    assert starting.status_code == 503
    assert starting.json() == {
        "code": "rag_service_starting",
        "message": "RAG 服务正在启动，请稍后手动重试。",
        "detail": None,
    }
    assert "private startup body" not in starting.text
    assert ai.created_payloads[-1]["taskId"] != task_id
    assert (
        local_store.read_json(RAG_TASKS_INDEX)["items"][
            ai.created_payloads[-1]["taskId"]
        ]["status"]
        == "failed"
    )

    ai.create_error = AiServiceError(
        "private size detail",
        code="rag_scale_limit_exceeded",
        status_code=413,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        scale = await client.post(
            "/api/v1/rag/reindex",
            json={"scope": "global", "reason": "manual"},
        )
    assert scale.status_code == 413
    assert scale.json()["code"] == "rag_scale_limit_exceeded"
    assert "private size detail" not in scale.text


@pytest.mark.anyio
async def test_chat_rag_payload_sanitization_citation_persistence_and_disabled(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    rag_keychain = FakeKeychain()
    ai = FakeRagAiClient()
    rag = RagService(local_store, ai, rag_keychain)
    await rag.initialize()
    await rag.update_settings(settings_request())
    history = ChatHistoryService(local_store)
    await history.create_conversation(ConversationCreateIn(id="conv-rag", title="RAG"))
    generations = {
        "schemaVersion": 1,
        "revision": 1,
        "active": {"global": "raggen_active", "workspaces": {}},
        "items": {
            "raggen_active": {
                "id": "raggen_active",
                "scope": "global",
                "workspaceId": None,
                "status": "active",
                "fileCount": 1,
                "chunkCount": 1,
                "updatedAt": utc_now(),
            }
        },
    }
    local_store.write_json(RAG_GENERATIONS_INDEX, generations)

    citation = {
        "citationId": "citation-1",
        "sourceId": "source-1",
        "sourceScope": "global",
        "displayName": "手册.md",
        "relativePath": None,
        "page": None,
        "lineStart": 1,
        "lineEnd": 2,
        "section": None,
        "chunkId": "chunk-1",
        "contentSha256": "a" * 64,
        "score": 0.9,
        "excerpt": "安全摘要",
        "sourceHandle": "private-handle",
        "workspacePath": str(tmp_path),
        "content": "不应公开的正文",
    }
    ai.chat_events = [
        encode_sse(
            "message",
            {
                "kind": "rag_retrieval_completed",
                "requestId": "__RAG_REQUEST_ID__",
                "retrievalId": "retrieval-1",
                "used": True,
                "citations": [citation],
                "candidateCount": 1,
                "injectedChunkCount": 1,
                "elapsedMs": 3,
                "workspacePath": str(tmp_path),
            },
        ),
        encode_sse("delta", {"delta": "回答"}),
        encode_sse("done", {}),
    ]
    model_keychain = FakeKeychain("chat-secret")
    settings_service = SettingsService(
        tmp_path / "settings.json",
        model_keychain,
        SettingsFile(
            baseUrl="https://model.test/v1",
            model="chat-model",
            temperature=0.2,
        ),
    )
    app.dependency_overrides[get_store] = lambda: local_store
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_rag_service] = lambda: rag
    key_reads_before_chat = rag_keychain.get_calls
    await history.create_message(
        "conv-rag",
        MessageCreateIn(id="user-1", role="user", content="问答"),
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-rag",
                "messages": [{"id": "user-1", "role": "user", "content": "问答"}],
            },
        )
        restarted_for_pending = LocalStore(local_store.data_dir)
        await restarted_for_pending.initialize()
        created = await ChatHistoryService(restarted_for_pending).create_message(
            "conv-rag",
            MessageCreateIn(id="assistant-1", role="assistant", content="回答"),
        )
        await history.create_message(
            "conv-rag",
            MessageCreateIn(id="user-failed", role="user", content="失败问答"),
        )
        ai.chat_events = [
            encode_sse(
                "message",
                {
                    "kind": "rag_retrieval_completed",
                    "requestId": "__RAG_REQUEST_ID__",
                    "retrievalId": "failed-retrieval",
                    "used": True,
                    "citations": [citation],
                    "candidateCount": 1,
                    "injectedChunkCount": 1,
                    "elapsedMs": 3,
                },
            ),
            encode_sse(
                "error",
                {"code": "model_failed", "message": "模型调用失败。"},
            ),
        ]
        failed_stream = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-rag",
                "messages": [
                    {"id": "user-failed", "role": "user", "content": "失败问答"}
                ],
            },
        )
        failed_message = await history.create_message(
            "conv-rag",
            MessageCreateIn(
                id="assistant-failed",
                role="assistant",
                content="模型调用失败。",
            ),
        )
        await history.create_message(
            "conv-rag",
            MessageCreateIn(id="user-aborted", role="user", content="中止问答"),
        )
        ai.chat_events = [
            encode_sse(
                "message",
                {
                    "kind": "rag_retrieval_completed",
                    "requestId": "__RAG_REQUEST_ID__",
                    "retrievalId": "aborted-retrieval",
                    "used": True,
                    "citations": [citation],
                    "candidateCount": 1,
                    "injectedChunkCount": 1,
                    "elapsedMs": 3,
                },
            ),
            encode_sse("abort", {"code": "cancelled"}),
        ]
        aborted_stream = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-rag",
                "messages": [
                    {
                        "id": "user-aborted",
                        "role": "user",
                        "content": "中止问答",
                    }
                ],
            },
        )
        aborted_message = await history.create_message(
            "conv-rag",
            MessageCreateIn(
                id="assistant-aborted",
                role="assistant",
                content="已停止生成。",
            ),
        )
        await history.create_message(
            "conv-rag",
            MessageCreateIn(id="user-2", role="user", content="降级问答"),
        )
        ai.chat_events = [
            encode_sse(
                "message",
                {
                    "kind": "rag_retrieval_degraded",
                    "requestId": "__RAG_REQUEST_ID__",
                    "code": "rag_service_unavailable",
                    "message": "/private/upstream/body",
                    "apiKey": "private-key",
                    "retryable": True,
                },
            ),
            encode_sse("delta", {"delta": "普通回答继续"}),
            encode_sse("done", {}),
        ]
        degraded = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-rag",
                "messages": [{"id": "user-2", "role": "user", "content": "降级问答"}],
            },
        )
        degraded_message = await history.create_message(
            "conv-rag",
            MessageCreateIn(
                id="assistant-2",
                role="assistant",
                content="普通回答继续",
            ),
        )
        await history.create_message(
            "conv-rag",
            MessageCreateIn(id="user-3", role="user", content="不检索"),
        )
        ai.chat_events = [
            encode_sse(
                "message",
                {
                    "kind": "rag_retrieval_completed",
                    "requestId": "disabled-event",
                    "retrievalId": "disabled-retrieval",
                    "used": True,
                    "citations": [citation],
                    "candidateCount": 1,
                    "injectedChunkCount": 1,
                    "elapsedMs": 3,
                },
            ),
            encode_sse("delta", {"delta": "禁用回答"}),
            encode_sse("done", {}),
        ]
        disabled = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-rag",
                "ragMode": "disabled",
                "messages": [{"id": "user-3", "role": "user", "content": "不检索"}],
            },
        )
        disabled_message = await history.create_message(
            "conv-rag",
            MessageCreateIn(
                id="assistant-3",
                role="assistant",
                content="禁用回答",
            ),
        )

    assert response.status_code == 200
    assert "private-handle" not in response.text
    assert str(tmp_path) not in response.text
    assert "不应公开的正文" not in response.text
    assert "rag_retrieval_completed" in response.text
    assert ai.chat_payloads[0]["rag"]["generationIds"] == ["raggen_active"]
    assert ai.chat_payloads[0]["rag"]["embedding"] == {
        "provider": "online",
        "baseUrl": "https://embedding.test/v1",
        "model": "embed-v1",
        "dimensions": 768,
        "apiKey": "embedding-secret",
        "batchSize": 64,
        "timeoutSeconds": 30,
    }
    assert "rag_retrieval_degraded" in degraded.text
    assert "普通回答继续" in degraded.text
    assert "/private/upstream/body" not in degraded.text
    assert "private-key" not in degraded.text
    assert "event: error" in failed_stream.text
    assert "event: abort" in aborted_stream.text
    assert "rag" in ai.chat_payloads[1]
    assert "rag" in ai.chat_payloads[2]
    assert "rag" in ai.chat_payloads[3]
    assert "rag" not in ai.chat_payloads[4]
    assert rag_keychain.get_calls == key_reads_before_chat + 4
    assert "embedding-secret" not in response.text
    assert '"embedding"' not in response.text
    assert "https://embedding.test/v1" not in response.text
    assert b"embedding-secret" not in store_bytes(local_store)
    assert b'"apiKey"' not in store_bytes(local_store)
    assert "rag_retrieval_completed" not in disabled.text
    assert disabled.status_code == 200
    assert len(created.rag_citations) == 1
    assert failed_message.rag_citations == []
    assert aborted_message.rag_citations == []
    assert degraded_message.rag_citations == []
    assert disabled_message.rag_citations == []
    conversation = next(
        item
        for item in (await history.list_conversations()).conversations
        if item.id == "conv-rag"
    )
    assert conversation.rag_enabled is True

    reopened_store = LocalStore(local_store.data_dir)
    await reopened_store.initialize()
    reloaded = await ChatHistoryService(reopened_store).list_messages("conv-rag")
    reloaded_assistant = next(
        item for item in reloaded.messages if item.id == "assistant-1"
    )
    assert reloaded_assistant.rag_citations[0].excerpt == "安全摘要"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("missing_key", "expected_code"),
    [
        (True, "rag_embedding_not_configured"),
        (False, "rag_service_unavailable"),
    ],
)
async def test_chat_embedding_runtime_failure_degrades_to_normal_chat(
    local_store: LocalStore,
    tmp_path: Path,
    missing_key: bool,
    expected_code: str,
) -> None:
    ai = FakeRagAiClient()
    keychain = FakeKeychain()
    rag = RagService(local_store, ai, keychain)
    await rag.initialize()
    await rag.update_settings(settings_request(None if missing_key else "secret-value"))
    if not missing_key:
        keychain.fail_get = True
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="conv-runtime-degraded", title="RAG 降级")
    )
    await history.create_message(
        "conv-runtime-degraded",
        MessageCreateIn(id="user-runtime-degraded", role="user", content="继续聊天"),
    )
    local_store.write_json(
        RAG_GENERATIONS_INDEX,
        {
            "schemaVersion": 1,
            "revision": 1,
            "active": {"global": "raggen_runtime", "workspaces": {}},
            "items": {
                "raggen_runtime": {
                    "id": "raggen_runtime",
                    "scope": "global",
                    "workspaceId": None,
                    "status": "active",
                    "updatedAt": utc_now(),
                }
            },
        },
    )
    ai.chat_events = [
        encode_sse("delta", {"delta": "普通聊天已继续"}),
        encode_sse("done", {}),
    ]
    settings_service = SettingsService(
        tmp_path / f"settings-{expected_code}.json",
        FakeKeychain("chat-secret"),
        SettingsFile(
            baseUrl="https://model.test/v1",
            model="chat-model",
            temperature=0.2,
        ),
    )
    app.dependency_overrides[get_store] = lambda: local_store
    app.dependency_overrides[get_ai_service_client] = lambda: ai
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_rag_service] = lambda: rag

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-runtime-degraded",
                "messages": [
                    {
                        "id": "user-runtime-degraded",
                        "role": "user",
                        "content": "继续聊天",
                    }
                ],
            },
        )

    assert response.status_code == 200
    assert "rag_retrieval_degraded" in response.text
    assert expected_code in response.text
    assert "普通聊天已继续" in response.text
    assert "event: error" not in response.text
    assert "rag" not in ai.chat_payloads[-1]
    assert "secret-value" not in response.text
    assert "读取失败" not in response.text
    assert b"secret-value" not in store_bytes(local_store)
    assert b'"apiKey"' not in store_bytes(local_store)


@pytest.mark.anyio
async def test_first_chat_after_runtime_restart_injects_embedding_and_persists_citation(
    local_store: LocalStore,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    setup_keychain = FakeKeychain()
    setup_service = RagService(local_store, FakeRagAiClient(), setup_keychain)
    await setup_service.initialize()
    await setup_service.update_settings(settings_request())
    setup_history = ChatHistoryService(local_store)
    await setup_history.create_conversation(
        ConversationCreateIn(id="conv-rag-restart", title="RAG 重启")
    )
    await setup_history.create_message(
        "conv-rag-restart",
        MessageCreateIn(id="user-rag-restart", role="user", content="重启后问答"),
    )
    local_store.write_json(
        RAG_GENERATIONS_INDEX,
        {
            "schemaVersion": 1,
            "revision": 1,
            "active": {"global": "raggen_restart", "workspaces": {}},
            "items": {
                "raggen_restart": {
                    "id": "raggen_restart",
                    "scope": "global",
                    "workspaceId": None,
                    "status": "active",
                    "updatedAt": utc_now(),
                }
            },
        },
    )

    restarted_store = LocalStore(local_store.data_dir)
    await restarted_store.initialize()
    restarted_ai = FakeRagAiClient()
    restarted_keychain = FakeKeychain("embedding-secret")
    restarted_rag = RagService(restarted_store, restarted_ai, restarted_keychain)
    await restarted_rag.initialize()
    restarted_ai.chat_events = [
        encode_sse(
            "message",
            {
                "kind": "rag_retrieval_completed",
                "requestId": "__RAG_REQUEST_ID__",
                "retrievalId": "retrieval-restart",
                "used": True,
                "citations": [
                    {
                        "citationId": "citation-restart",
                        "sourceId": "source-restart",
                        "sourceScope": "global",
                        "displayName": "重启知识.md",
                        "relativePath": None,
                        "page": None,
                        "lineStart": 1,
                        "lineEnd": 1,
                        "section": None,
                        "chunkId": "chunk-restart",
                        "contentSha256": "c" * 64,
                        "score": 0.95,
                        "excerpt": "重启后引用摘要",
                    }
                ],
                "candidateCount": 1,
                "injectedChunkCount": 1,
                "elapsedMs": 2,
            },
        ),
        encode_sse("delta", {"delta": "重启后回答"}),
        encode_sse("done", {}),
    ]
    settings_service = SettingsService(
        tmp_path / "settings-rag-restart.json",
        FakeKeychain("chat-secret"),
        SettingsFile(
            baseUrl="https://model.test/v1",
            model="chat-model",
            temperature=0.2,
        ),
    )
    app.dependency_overrides[get_store] = lambda: restarted_store
    app.dependency_overrides[get_ai_service_client] = lambda: restarted_ai
    app.dependency_overrides[get_settings_service] = lambda: settings_service
    app.dependency_overrides[get_rag_service] = lambda: restarted_rag

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/chat/stream",
            json={
                "conversationId": "conv-rag-restart",
                "messages": [
                    {
                        "id": "user-rag-restart",
                        "role": "user",
                        "content": "重启后问答",
                    }
                ],
            },
        )

    created = await ChatHistoryService(restarted_store).create_message(
        "conv-rag-restart",
        MessageCreateIn(
            id="assistant-rag-restart",
            role="assistant",
            content="重启后回答",
        ),
    )
    reloaded_store = LocalStore(local_store.data_dir)
    await reloaded_store.initialize()
    reloaded = await ChatHistoryService(reloaded_store).list_messages(
        "conv-rag-restart"
    )
    reloaded_assistant = next(
        item for item in reloaded.messages if item.id == "assistant-rag-restart"
    )

    assert response.status_code == 200
    assert restarted_ai.chat_payloads[0]["rag"]["embedding"]["apiKey"] == (
        "embedding-secret"
    )
    assert restarted_keychain.get_calls == 1
    assert created.rag_citations[0].excerpt == "重启后引用摘要"
    assert reloaded_assistant.rag_citations[0].excerpt == "重启后引用摘要"
    assert "embedding-secret" not in response.text
    assert '"embedding"' not in response.text
    assert "embedding-secret" not in caplog.text
    assert "https://embedding.test/v1" not in caplog.text
    assert b"embedding-secret" not in store_bytes(reloaded_store)
    assert b'"apiKey"' not in store_bytes(reloaded_store)


@pytest.mark.anyio
async def test_chat_rag_degraded_event_keeps_normal_stream(
    local_store: LocalStore,
) -> None:
    service = RagService(local_store, FakeRagAiClient(), FakeKeychain())
    await service.initialize()
    safe = await service.sanitize_rag_message(
        {
            "kind": "rag_retrieval_degraded",
            "requestId": "request-2",
            "code": "unknown-private-error",
            "message": "/private/secret",
            "retryable": True,
            "apiKey": "secret",
        },
        conversation_id=None,
    )
    assert safe == {
        "kind": "rag_retrieval_degraded",
        "requestId": "request-2",
        "code": "rag_service_unavailable",
        "message": "知识检索暂不可用，本次已继续普通聊天。",
        "retryable": True,
    }
    assert "/private/secret" not in json.dumps(safe, ensure_ascii=False)
    assert "secret" not in json.dumps(safe, ensure_ascii=False)


@pytest.mark.anyio
async def test_pending_citation_requires_matching_request_target_and_clears_mismatch(
    local_store: LocalStore,
) -> None:
    service = RagService(local_store, FakeRagAiClient(), FakeKeychain())
    await service.initialize()
    history = ChatHistoryService(local_store)
    await history.create_conversation(
        ConversationCreateIn(id="conv-binding", title="引用绑定")
    )
    await history.create_message(
        "conv-binding",
        MessageCreateIn(id="user-old", role="user", content="旧问题"),
    )
    citation = {
        "citationId": "citation-binding",
        "sourceId": "source-binding",
        "sourceScope": "global",
        "displayName": "知识.md",
        "relativePath": None,
        "page": None,
        "lineStart": 1,
        "lineEnd": 1,
        "section": None,
        "chunkId": "chunk-binding",
        "contentSha256": "b" * 64,
        "score": 0.8,
        "excerpt": "绑定摘要",
    }
    completed = {
        "kind": "rag_retrieval_completed",
        "requestId": "ragreq_expected",
        "retrievalId": "retrieval-binding",
        "used": True,
        "citations": [citation],
        "candidateCount": 1,
        "injectedChunkCount": 1,
        "elapsedMs": 1,
    }
    await service.sanitize_rag_message(
        completed,
        conversation_id="conv-binding",
        expected_request_id="ragreq_expected",
        target_user_message_id="user-old",
    )
    await history.create_message(
        "conv-binding",
        MessageCreateIn(id="user-new", role="user", content="新问题"),
    )
    assistant = await history.create_message(
        "conv-binding",
        MessageCreateIn(id="assistant-new", role="assistant", content="新回答"),
    )
    assert assistant.rag_citations == []
    assert not local_store.path(pending_citations_relative("conv-binding")).exists()

    mismatched = await service.sanitize_rag_message(
        completed,
        conversation_id="conv-binding",
        expected_request_id="ragreq_other",
        target_user_message_id="user-new",
    )
    assert mismatched["kind"] == "rag_retrieval_degraded"
    assert not local_store.path(pending_citations_relative("conv-binding")).exists()


@pytest.mark.anyio
async def test_legacy_conversation_uses_default_rag_value_and_backfills_on_write(
    local_store: LocalStore,
) -> None:
    await RagService(local_store, FakeRagAiClient(), FakeKeychain()).initialize()
    settings = local_store.read_json(RAG_SETTINGS)
    settings["defaultConversationEnabled"] = False
    local_store.write_json(RAG_SETTINGS, settings)
    local_store.write_items(
        "conversations/index.json",
        [
            {
                "id": "legacy-conversation",
                "title": "旧会话",
                "folder_id": None,
                "workspace_id": None,
                "workspace_path": None,
                "workspace_platform": "macos",
                "context_length": "infinite",
                "tool_approval_mode": "ask",
                "branched_from_conversation_id": None,
                "branched_from_message_id": None,
                "created_at": 1,
                "updated_at": 1,
                "deleted_at": None,
            }
        ],
    )
    history = ChatHistoryService(local_store)
    listed = await history.list_conversations()
    assert listed.conversations[0].rag_enabled is False
    assert "rag_enabled" not in local_store.read_items("conversations/index.json")[0]

    await history.update_conversation_rag_settings("legacy-conversation", False)
    assert local_store.read_items("conversations/index.json")[0]["rag_enabled"] is False
