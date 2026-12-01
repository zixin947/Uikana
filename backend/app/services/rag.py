from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from pydantic import SecretStr, ValidationError

from app.errors import ApiError
from app.schemas.context_compression import ContextEmbeddingInternalIn
from app.schemas.rag import (
    RagCapabilitiesInternalOut,
    RagCitationOut,
    RagGenerationSummaryOut,
    RagIndexTaskInternalOut,
    RagLimitsOut,
    RagReindexIn,
    RagSettingsIn,
    RagSettingsOut,
    RagSourceCreateIn,
    RagSourceOut,
    RagSourcePageOut,
    RagStatusOut,
    RagTaskOut,
    RagTaskPageOut,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.keychain import ApiKeyStore, KeychainError
from app.store import JsonObject, LocalStore

RAG_SETTINGS = "rag/settings.json"
RAG_SOURCES_INDEX = "rag/sources/index.json"
RAG_SOURCES_EVENTS = "rag/sources/events.jsonl"
RAG_TASKS_INDEX = "rag/tasks/index.json"
RAG_TASKS_EVENTS = "rag/tasks/events.jsonl"
RAG_GENERATIONS_INDEX = "rag/generations/index.json"
RAG_GENERATIONS_EVENTS = "rag/generations/events.jsonl"
RAG_JOURNAL_PENDING = "rag/journal/pending"
RAG_JOURNAL_ARCHIVE = "rag/journal/archive"
WORKSPACES_INDEX = "workspaces/index.json"
DESKTOP_STATE = "desktop-state.json"
MAX_TEXT_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
MAX_FILES = 50_000
MAX_CHUNKS = 500_000
CHUNKER_VERSION = "uikana-rag-chunker-v1"
FILTER_POLICY_VERSION = "uikana-rag-filter-v1"
SUPPORTED_MEDIA = {
    ".txt": "text/plain",
    ".text": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".mdx": "text/markdown",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
CODE_SUFFIXES = {
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".vue",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cc",
    ".cpp",
    ".h",
    ".hpp",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".sh",
    ".zsh",
    ".css",
    ".html",
    ".sql",
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def pending_citations_relative(conversation_id: str) -> str:
    component = hashlib.sha256(conversation_id.encode("utf-8")).hexdigest()
    return f"rag/pending-citations/{component}.json"


class RagService:
    def __init__(
        self,
        store: LocalStore,
        ai_client: AiServiceClient,
        keychain: ApiKeyStore | None,
        env_api_key: str | None = None,
    ) -> None:
        self._store = store
        self._ai = ai_client
        self._keychain = keychain
        self._env_api_key = (env_api_key or "").strip()

    async def initialize(self) -> None:
        async with self._store.transaction():
            self._ensure_defaults()
            self._recover_source_journals()
            self._rebuild_projection(
                RAG_SOURCES_EVENTS,
                RAG_SOURCES_INDEX,
                self._empty_index(),
            )
            self._rebuild_projection(
                RAG_TASKS_EVENTS,
                RAG_TASKS_INDEX,
                self._empty_index(),
            )
            self._rebuild_generations()
            tasks = self._index_items(RAG_TASKS_INDEX)
            changed = False
            for task in tasks.values():
                if task.get("status") == "running":
                    task["status"] = "interrupted"
                    task["updatedAt"] = utc_now()
                    self._append_record_event(RAG_TASKS_EVENTS, "interrupted", task)
                    changed = True
            if changed:
                self._write_index(RAG_TASKS_INDEX, tasks)
        await self._reconcile_pending_cancellations()
        await self._redeliver_queued_children()
        await self._reconcile_interrupted()

    async def get_settings(self) -> RagSettingsOut:
        async with self._store.transaction():
            settings = self._settings()
        try:
            has_key = bool(await self._require_keychain().get() or self._env_api_key)
        except KeychainError as error:
            raise ApiError(
                503, "rag_service_unavailable", "读取 Embedding 密钥失败。"
            ) from error
        settings["hasOnlineApiKey"] = has_key
        return self._settings_out(settings)

    async def update_settings(self, request: RagSettingsIn) -> RagSettingsOut:
        normalized = self._validated_settings(request)
        try:
            if request.clear_online_api_key:
                await self._require_keychain().delete()
            elif request.online_api_key is not None:
                value = request.online_api_key.get_secret_value().strip()
                if value:
                    await self._require_keychain().set(value)
        except KeychainError as error:
            raise ApiError(
                503, "rag_service_unavailable", "保存 Embedding 密钥失败。"
            ) from error
        try:
            key = await self._require_keychain().get()
        except KeychainError as error:
            raise ApiError(
                503, "rag_service_unavailable", "读取 Embedding 密钥失败。"
            ) from error
        normalized["hasOnlineApiKey"] = bool(key or self._env_api_key)
        async with self._store.transaction():
            self._store.write_json(RAG_SETTINGS, normalized)
        return self._settings_out(normalized)

    async def status(self) -> RagStatusOut:
        # 状态页是用户判断索引是否“卡住”的入口；先收敛一次运行时任务，
        # 避免 /status 长期返回本地 JSON 中的 queued/0 旧快照。
        await self._converge_tasks_for_list()
        async with self._store.transaction():
            settings = self._settings()
            tasks = list(self._index_items(RAG_TASKS_INDEX).values())
            generations = self._generation_index()
            state = self._store.read_json(DESKTOP_STATE, {})
            workspace_id = (
                state.get("recentWorkspaceId") if isinstance(state, dict) else None
            )
            global_id = generations["active"].get("global")
            workspace_id_value = workspace_id if isinstance(workspace_id, str) else None
            workspace_generation_id = generations["active"]["workspaces"].get(
                workspace_id_value
            )
            global_record = generations["items"].get(global_id)
            workspace_record = generations["items"].get(workspace_generation_id)
            running = next(
                (item for item in tasks if item.get("status") == "running"), None
            )
            queued = sum(item.get("status") == "queued" for item in tasks)
            source_count = sum(
                item.get("status") != "deleted"
                for item in self._index_items(RAG_SOURCES_INDEX).values()
            )
            chunk_count = sum(
                int(item.get("chunkCount", 0))
                for item in (global_record, workspace_record)
                if isinstance(item, dict)
            )
        availability: Literal[
            "disabled", "not_ready", "ready", "degraded", "unavailable"
        ]
        reason: str | None = None
        if not settings["enabled"]:
            availability = "disabled"
        elif global_record or workspace_record:
            availability = "ready"
        elif running or queued:
            availability = "not_ready"
            reason = "rag_index_building"
        else:
            availability = "not_ready"
            reason = "rag_index_missing"
        return RagStatusOut(
            availability=availability,
            reasonCode=reason,
            activeWorkspaceId=workspace_id_value,
            globalGeneration=self._generation_out(global_record),
            workspaceGeneration=self._generation_out(workspace_record),
            queuedTaskCount=queued,
            runningTask=self._task_out(running) if running else None,
            indexedFileCount=source_count,
            indexedChunkCount=chunk_count,
            limits=RagLimitsOut(maxFiles=MAX_FILES, maxChunks=MAX_CHUNKS),
            updatedAt=datetime.now(UTC),
        )

    async def list_sources(
        self,
        *,
        cursor: str | None,
        limit: int,
        status: str | None,
    ) -> RagSourcePageOut:
        async with self._store.transaction():
            records = list(self._index_items(RAG_SOURCES_INDEX).values())
        if status is not None:
            if status not in {"pending", "indexed", "failed", "deleted"}:
                raise ApiError(
                    422, "invalid_rag_source_status", "知识来源状态筛选无效。"
                )
            records = [item for item in records if item.get("status") == status]
        else:
            records = [item for item in records if item.get("status") != "deleted"]
        records.sort(
            key=lambda item: (str(item["createdAt"]), str(item["id"])), reverse=True
        )
        records = self._after_cursor(records, cursor, "sources", status)
        page = records[: limit + 1]
        next_cursor = (
            self._encode_cursor(page[limit - 1], "sources", status)
            if len(page) > limit
            else None
        )
        return RagSourcePageOut(
            items=[self._source_out(item) for item in page[:limit]],
            nextCursor=next_cursor,
        )

    async def create_source(self, request: RagSourceCreateIn) -> RagSourceOut:
        content, suffix, media_type = await asyncio.to_thread(
            self._read_source_file, request
        )
        source_id = f"src_{uuid4().hex}"
        transaction_id = f"ragtx_{uuid4().hex}"
        created_at = utc_now()
        stored_relative = f"rag/sources/content/{source_id}/source{suffix}"
        staged_relative = f"rag/journal/staging/{transaction_id}.content"
        pending_relative = f"{RAG_JOURNAL_PENDING}/{transaction_id}.json"
        digest = hashlib.sha256(content).hexdigest()
        record: JsonObject = {
            "id": source_id,
            "scope": "global",
            "displayName": request.display_name.strip(),
            "storedRelativePath": stored_relative,
            "mediaType": media_type,
            "size": len(content),
            "contentSha256": digest,
            "status": "pending",
            "errorCode": None,
            "createdAt": created_at,
            "updatedAt": created_at,
            "deletedAt": None,
        }
        journal = {
            "schemaVersion": 1,
            "transactionId": transaction_id,
            "source": record,
            "stagedRelativePath": staged_relative,
        }
        async with self._store.transaction():
            self._store.write_bytes(staged_relative, content)
            self._store.write_json(pending_relative, journal)
        async with self._store.transaction():
            self._finalize_source_journal(journal, pending_relative)
        return self._source_out(record)

    async def delete_source(self, source_id: str) -> None:
        async with self._store.transaction():
            items = self._index_items(RAG_SOURCES_INDEX)
            record = items.get(source_id)
            if record is None:
                raise ApiError(404, "rag_source_not_found", "知识来源不存在。")
            if record.get("status") == "deleted":
                return
            record["status"] = "deleted"
            record["deletedAt"] = utc_now()
            record["updatedAt"] = record["deletedAt"]
            stored = record.get("storedRelativePath")
            if isinstance(stored, str):
                self._store.delete(stored)
            self._append_record_event(RAG_SOURCES_EVENTS, "delete", record)
            self._write_index(RAG_SOURCES_INDEX, items)
            self._queue_global_rebuild_after_delete()

    async def reindex(self, request: RagReindexIn) -> RagTaskOut:
        settings, key = await self._runtime_settings()
        if request.scope == "all":
            return await self._reindex_all(request, settings, key)
        return await self._reindex_one(request, settings, key)

    async def _reindex_one(
        self,
        request: RagReindexIn,
        settings: JsonObject,
        key: str,
    ) -> RagTaskOut:
        generation_key = self._generation_key(request, settings)
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            existing = next(
                (
                    item
                    for item in tasks.values()
                    if item.get("status") in {"queued", "running"}
                    and item.get("scope") == request.scope
                    and item.get("workspaceId") == request.workspace_id
                    and item.get("generationKey") == generation_key
                ),
                None,
            )
            if existing is not None:
                return self._task_out(existing)
            task_id = f"ragtask_{uuid4().hex}"
            generation_id = f"raggen_{uuid4().hex}"
            now = utc_now()
            task: JsonObject = {
                "id": task_id,
                "kind": "repair" if request.reason == "repair" else "rebuild",
                "scope": request.scope,
                "workspaceId": request.workspace_id,
                "generationId": generation_id,
                "generationKey": generation_key,
                "status": "queued",
                "progress": self._empty_progress(),
                "checkpoint": None,
                "errorCode": None,
                "errorMessage": None,
                "resumable": False,
                "createdAt": now,
                "startedAt": None,
                "finishedAt": None,
                "updatedAt": now,
                "expectedActiveGenerationId": self._active_generation_id(request),
            }
            tasks[task_id] = task
            self._append_record_event(RAG_TASKS_EVENTS, "queued", task)
            self._write_index(RAG_TASKS_INDEX, tasks)
            self._create_generation_record(task, settings)
        try:
            internal_payload = await self._internal_task_payload(task, settings, key)
            output = await self._ai.create_rag_index_task(internal_payload)
        except AiServiceError as error:
            await self._mark_task_failed(task_id, error.code, "RAG 服务暂不可用。")
            raise self._ai_error(error) from error
        return await self._sync_task_output(task_id, output)

    async def _reindex_all(
        self,
        request: RagReindexIn,
        settings: JsonObject,
        key: str,
    ) -> RagTaskOut:
        workspace_ids = await self._resolve_all_workspace_ids(request.workspace_id)
        coordinator_workspace_id = workspace_ids[0] if len(workspace_ids) == 1 else None
        generation_key = self._all_generation_key(workspace_ids, settings)
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            existing = next(
                (
                    item
                    for item in tasks.values()
                    if item.get("scope") == "all"
                    and item.get("workspaceIds") == workspace_ids
                    and item.get("generationKey") == generation_key
                    and item.get("status") in {"queued", "running", "interrupted"}
                ),
                None,
            )
            if existing is not None:
                return self._task_out(existing)

            now = utc_now()
            coordinator_id = f"ragtask_{uuid4().hex}"
            global_request = RagReindexIn(
                scope="global",
                workspaceId=None,
                reason=request.reason,
            )
            global_task = self._new_task_record(
                global_request,
                settings,
                now=now,
                parent_task_id=coordinator_id,
            )
            workspace_tasks = [
                self._new_task_record(
                    RagReindexIn(
                        scope="workspace",
                        workspaceId=workspace_id,
                        reason=request.reason,
                    ),
                    settings,
                    now=now,
                    parent_task_id=coordinator_id,
                )
                for workspace_id in workspace_ids
            ]
            child_tasks = [global_task, *workspace_tasks]
            coordinator: JsonObject = {
                "id": coordinator_id,
                "kind": "repair" if request.reason == "repair" else "rebuild",
                "scope": "all",
                "workspaceId": coordinator_workspace_id,
                "workspaceIds": workspace_ids,
                "generationId": None,
                "generationKey": generation_key,
                "status": "queued",
                "progress": self._empty_progress(),
                "checkpoint": None,
                "errorCode": None,
                "errorMessage": None,
                "resumable": False,
                "createdAt": now,
                "startedAt": None,
                "finishedAt": None,
                "updatedAt": now,
                "childTaskIds": [task["id"] for task in child_tasks],
            }
            for task in (coordinator, *child_tasks):
                tasks[cast(str, task["id"])] = task
                self._append_record_event(RAG_TASKS_EVENTS, "queued", task)
            self._write_index(RAG_TASKS_INDEX, tasks)
            self._create_generation_record(global_task, settings)
            for workspace_task in workspace_tasks:
                self._create_generation_record(workspace_task, settings)

        first_error: AiServiceError | ApiError | None = None
        for child in child_tasks:
            try:
                await self._deliver_child_task(cast(str, child["id"]), settings, key)
            except AiServiceError as error:
                first_error = first_error or error
            except ApiError as error:
                first_error = first_error or error
        result = await self._refresh_coordinator(coordinator_id)
        if isinstance(first_error, AiServiceError):
            raise self._ai_error(first_error) from first_error
        if isinstance(first_error, ApiError):
            raise first_error
        return result

    async def _resolve_all_workspace_ids(
        self,
        requested_workspace_id: str | None,
    ) -> list[str]:
        async with self._store.transaction():
            workspaces = {
                cast(str, item["id"]): item
                for item in self._store.read_items(WORKSPACES_INDEX)
                if isinstance(item.get("id"), str)
                and isinstance(item.get("path"), str)
                and item.get("missing") is not True
            }
            if requested_workspace_id is not None:
                if requested_workspace_id not in workspaces:
                    raise ApiError(
                        403,
                        "rag_workspace_out_of_bounds",
                        "当前工作区不可用。",
                    )
                return [requested_workspace_id]
            state = self._store.read_json(DESKTOP_STATE, {})
            recent = state.get("recentWorkspaceId") if isinstance(state, dict) else None
            if isinstance(recent, str) and recent in workspaces:
                return [recent]
            if workspaces:
                return sorted(workspaces)
        raise ApiError(400, "rag_invalid_settings", "当前没有可索引的工作区。")

    def _new_task_record(
        self,
        request: RagReindexIn,
        settings: JsonObject,
        *,
        now: str,
        parent_task_id: str | None = None,
    ) -> JsonObject:
        task: JsonObject = {
            "id": f"ragtask_{uuid4().hex}",
            "kind": "repair" if request.reason == "repair" else "rebuild",
            "scope": request.scope,
            "workspaceId": request.workspace_id,
            "generationId": f"raggen_{uuid4().hex}",
            "generationKey": self._generation_key(request, settings),
            "status": "queued",
            "progress": self._empty_progress(),
            "checkpoint": None,
            "errorCode": None,
            "errorMessage": None,
            "resumable": False,
            "createdAt": now,
            "startedAt": None,
            "finishedAt": None,
            "updatedAt": now,
            "expectedActiveGenerationId": self._active_generation_id(request),
        }
        if parent_task_id is not None:
            task["parentTaskId"] = parent_task_id
            task["deliveryStatus"] = "undelivered"
            task["deliveryAttemptedAt"] = None
            task["deliveredAt"] = None
        return task

    @staticmethod
    def _delivery_status(task: JsonObject) -> str:
        status = task.get("deliveryStatus")
        if status in {"undelivered", "unknown", "delivered"}:
            return cast(str, status)
        if isinstance(task.get("parentTaskId"), str) and task.get("status") == "queued":
            return "undelivered"
        return "delivered"

    async def _deliver_child_task(
        self,
        task_id: str,
        settings: JsonObject,
        key: str,
    ) -> RagTaskOut:
        async with self._store.rag_task_lock(task_id):
            async with self._store.transaction():
                tasks = self._index_items(RAG_TASKS_INDEX)
                task = tasks.get(task_id)
                if task is None:
                    raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
                if task.get("status") in {"succeeded", "failed", "cancelled"}:
                    return self._task_out(task)
                delivery_status = self._delivery_status(task)
                if delivery_status == "delivered":
                    return self._task_out(task)
                task["deliveryStatus"] = delivery_status
                task["deliveryAttemptedAt"] = utc_now()
                task["updatedAt"] = task["deliveryAttemptedAt"]
                self._append_record_event(RAG_TASKS_EVENTS, "delivery_attempted", task)
                self._write_index(RAG_TASKS_INDEX, tasks)
                task_snapshot = dict(task)
            if delivery_status == "unknown":
                try:
                    output = await self._ai.get_rag_index_task(task_id)
                except AiServiceError as error:
                    if not self._is_ai_task_not_found(error):
                        await self._mark_delivery_recoverable(task_id, "unknown")
                        raise
                else:
                    return await self._sync_task_output(
                        task_id,
                        output,
                        mark_delivered=True,
                    )
            try:
                payload = await self._internal_task_payload(
                    task_snapshot, settings, key
                )
                output = await self._ai.create_rag_index_task(payload)
            except AiServiceError as error:
                if error.request_not_sent:
                    await self._mark_delivery_recoverable(task_id, "undelivered")
                elif self._is_terminal_create_rejection(error):
                    await self._mark_task_failed(
                        task_id,
                        error.code,
                        "RAG 服务暂不可用。",
                    )
                else:
                    await self._mark_delivery_recoverable(task_id, "unknown")
                raise
            return await self._sync_task_output(
                task_id,
                output,
                mark_delivered=True,
            )

    @staticmethod
    def _is_ai_task_not_found(error: AiServiceError) -> bool:
        return error.structured_response and error.status_code == 404

    @staticmethod
    def _is_terminal_create_rejection(error: AiServiceError) -> bool:
        return (
            error.structured_response
            and 400 <= error.status_code < 500
            and error.code not in {"rag_service_starting", "rag_service_unavailable"}
        )

    async def _mark_delivery_recoverable(
        self,
        task_id: str,
        delivery_status: Literal["undelivered", "unknown"],
    ) -> None:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task = tasks.get(task_id)
            if task is None or task.get("status") in {
                "succeeded",
                "failed",
                "cancelled",
            }:
                return
            task.update(
                {
                    "status": "queued",
                    "deliveryStatus": delivery_status,
                    "errorCode": None,
                    "errorMessage": None,
                    "finishedAt": None,
                    "updatedAt": utc_now(),
                }
            )
            self._append_record_event(RAG_TASKS_EVENTS, "delivery_pending", task)
            self._write_index(RAG_TASKS_INDEX, tasks)

    async def _redeliver_queued_children(self) -> None:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task_ids = [
                cast(str, task["id"])
                for task in tasks.values()
                if isinstance(task.get("id"), str)
                and isinstance(task.get("parentTaskId"), str)
                and task.get("status") == "queued"
                and not isinstance(task.get("cancelRequestedAt"), str)
                and self._delivery_status(task) in {"undelivered", "unknown"}
            ]
        if not task_ids:
            return
        try:
            settings, key = await self._runtime_settings()
        except ApiError:
            return
        for task_id in task_ids:
            try:
                await self._deliver_child_task(task_id, settings, key)
            except (AiServiceError, ApiError):
                continue

    @staticmethod
    def _all_generation_key(
        workspace_ids: list[str],
        settings: JsonObject,
    ) -> str:
        parts = [
            "all",
            *workspace_ids,
            str(settings["embeddingProvider"]),
            str(settings["onlineModel"]),
            str(settings["embeddingDimensions"]),
            CHUNKER_VERSION,
            FILTER_POLICY_VERSION,
        ]
        return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()

    async def _refresh_coordinator(self, task_id: str) -> RagTaskOut:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            coordinator = tasks.get(task_id)
            if coordinator is None:
                raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
            child_ids = coordinator.get("childTaskIds")
            children = (
                [
                    tasks[child_id]
                    for child_id in child_ids
                    if isinstance(child_id, str) and child_id in tasks
                ]
                if isinstance(child_ids, list)
                else []
            )
            if not children:
                raise ApiError(409, "rag_generation_conflict", "RAG 子任务记录不完整。")

            statuses = {str(child.get("status")) for child in children}
            delivery_pending = any(
                child.get("status") == "queued"
                and self._delivery_status(child) in {"undelivered", "unknown"}
                for child in children
            )
            active_statuses = statuses & {"queued", "running", "interrupted"}
            if delivery_pending:
                status = "queued"
            elif "running" in active_statuses or "queued" in active_statuses:
                status = "running"
            elif "interrupted" in active_statuses:
                status = "interrupted"
            elif "failed" in statuses:
                status = "failed"
            elif "cancelled" in statuses:
                status = "cancelled"
            else:
                status = "succeeded"
            progress: JsonObject = {
                key: sum(
                    int(child.get("progress", {}).get(key, 0))
                    for child in children
                    if isinstance(child.get("progress"), dict)
                )
                for key in (
                    "scannedFiles",
                    "indexedFiles",
                    "skippedFiles",
                    "chunks",
                    "bytes",
                )
            }
            progress["phase"] = "delivery_pending" if delivery_pending else status
            estimates = [
                child["progress"].get("totalEstimate")
                for child in children
                if isinstance(child.get("progress"), dict)
                and isinstance(child["progress"].get("totalEstimate"), int)
            ]
            progress["totalEstimate"] = sum(estimates) if estimates else None
            failed = next(
                (child for child in children if child.get("status") == "failed"),
                None,
            )
            started = sorted(
                cast(str, child["startedAt"])
                for child in children
                if isinstance(child.get("startedAt"), str)
            )
            finished = sorted(
                cast(str, child["finishedAt"])
                for child in children
                if isinstance(child.get("finishedAt"), str)
            )
            now = utc_now()
            coordinator.update(
                {
                    "status": status,
                    "progress": progress,
                    "errorCode": failed.get("errorCode") if failed else None,
                    "errorMessage": failed.get("errorMessage") if failed else None,
                    "resumable": any(
                        bool(child.get("resumable")) for child in children
                    ),
                    "startedAt": started[0] if started else None,
                    "finishedAt": (
                        finished[-1]
                        if status in {"succeeded", "failed", "cancelled"} and finished
                        else None
                    ),
                    "updatedAt": now,
                }
            )
            self._append_record_event(RAG_TASKS_EVENTS, "aggregate", coordinator)
            self._write_index(RAG_TASKS_INDEX, tasks)
            return self._task_out(coordinator)

    async def list_tasks(
        self,
        *,
        cursor: str | None,
        limit: int,
        status: str | None,
        kind: str | None,
    ) -> RagTaskPageOut:
        await self._converge_tasks_for_list()
        async with self._store.transaction():
            records = list(self._index_items(RAG_TASKS_INDEX).values())
        if status is not None:
            records = [item for item in records if item.get("status") == status]
        if kind is not None:
            records = [item for item in records if item.get("kind") == kind]
        binding = json.dumps({"status": status, "kind": kind}, sort_keys=True)
        records.sort(
            key=lambda item: (str(item["createdAt"]), str(item["id"])), reverse=True
        )
        records = self._after_cursor(records, cursor, "tasks", binding)
        page = records[: limit + 1]
        next_cursor = (
            self._encode_cursor(page[limit - 1], "tasks", binding)
            if len(page) > limit
            else None
        )
        return RagTaskPageOut(
            items=[self._task_out(item) for item in page[:limit]],
            nextCursor=next_cursor,
        )

    async def _converge_tasks_for_list(self) -> None:
        await self._reconcile_pending_cancellations()
        await self._redeliver_queued_children()
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            child_ids = [
                cast(str, task["id"])
                for task in tasks.values()
                if isinstance(task.get("id"), str)
                and isinstance(task.get("parentTaskId"), str)
                and task.get("status") in {"queued", "running", "interrupted"}
                and self._delivery_status(task) == "delivered"
            ]
            coordinator_ids = [
                cast(str, task["id"])
                for task in tasks.values()
                if isinstance(task.get("id"), str)
                and task.get("scope") == "all"
                and task.get("status") in {"queued", "running", "interrupted"}
            ]
        for task_id in child_ids:
            try:
                output = await self._ai.get_rag_index_task(task_id)
                await self._sync_task_output(task_id, output)
            except (AiServiceError, ApiError, KeyError):
                continue
        for coordinator_id in coordinator_ids:
            try:
                await self._refresh_coordinator(coordinator_id)
            except ApiError:
                continue

    async def get_task(self, task_id: str) -> RagTaskOut:
        async with self._store.transaction():
            record = self._index_items(RAG_TASKS_INDEX).get(task_id)
            if record is None:
                raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
            status = record.get("status")
            child_ids = record.get("childTaskIds")
        if record.get("scope") == "all" and isinstance(child_ids, list):
            for child_id in child_ids:
                if not isinstance(child_id, str):
                    continue
                try:
                    await self.get_task(child_id)
                except ApiError:
                    continue
            return await self._refresh_coordinator(task_id)
        if status in {"queued", "running", "interrupted"}:
            try:
                output = await self._ai.get_rag_index_task(task_id)
                return await self._sync_task_output(task_id, output)
            except AiServiceError:
                pass
        return self._task_out(record)

    async def cancel_task(self, task_id: str) -> RagTaskOut:
        async with self._store.transaction():
            record = self._index_items(RAG_TASKS_INDEX).get(task_id)
            if record is None:
                raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
            if record.get("status") in {"succeeded", "failed", "cancelled"}:
                raise ApiError(
                    409, "rag_task_not_cancellable", "RAG 索引任务已经结束。"
                )
            child_ids = record.get("childTaskIds")
        if record.get("scope") == "all" and isinstance(child_ids, list):
            first_error: ApiError | None = None
            for child_id in child_ids:
                if not isinstance(child_id, str):
                    continue
                async with self._store.transaction():
                    child = self._index_items(RAG_TASKS_INDEX).get(child_id)
                    child_status = child.get("status") if child else None
                if child_status in {"succeeded", "failed", "cancelled"}:
                    continue
                try:
                    await self.cancel_task(child_id)
                except ApiError as error:
                    first_error = first_error or error
            result = await self._refresh_coordinator(task_id)
            if first_error is not None:
                raise first_error
            return result
        return await self._cancel_child_task(task_id)

    async def _cancel_child_task(self, task_id: str) -> RagTaskOut:
        async with self._store.rag_task_lock(task_id):
            async with self._store.transaction():
                tasks = self._index_items(RAG_TASKS_INDEX)
                task = tasks.get(task_id)
                if task is None:
                    raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
                if task.get("status") in {"succeeded", "failed", "cancelled"}:
                    raise ApiError(
                        409, "rag_task_not_cancellable", "RAG 索引任务已经结束。"
                    )
                delivery_status = self._delivery_status(task)
                if delivery_status in {"unknown", "delivered"}:
                    task["cancelRequestedAt"] = (
                        task.get("cancelRequestedAt") or utc_now()
                    )
                    task["updatedAt"] = utc_now()
                    self._append_record_event(
                        RAG_TASKS_EVENTS, "cancel_requested", task
                    )
                    self._write_index(RAG_TASKS_INDEX, tasks)
            if delivery_status == "undelivered":
                return await self._cancel_local_task(task_id)
            if delivery_status == "unknown":
                try:
                    reconciled = await self._ai.get_rag_index_task(task_id)
                except AiServiceError as error:
                    if self._is_ai_task_not_found(error):
                        return await self._cancel_local_task(task_id)
                    await self._mark_delivery_recoverable(task_id, "unknown")
                    raise self._ai_error(error) from error
                if self._is_terminal_task_output(reconciled):
                    return await self._sync_task_output(task_id, reconciled)
            try:
                output = await self._ai.cancel_rag_index_task(task_id)
            except AiServiceError as error:
                if self._is_cancel_conflict(error):
                    try:
                        reconciled = await self._ai.get_rag_index_task(task_id)
                    except AiServiceError as reconcile_error:
                        await self._mark_delivery_recoverable(task_id, "unknown")
                        raise self._ai_error(reconcile_error) from reconcile_error
                    if self._is_terminal_task_output(reconciled):
                        return await self._sync_task_output(task_id, reconciled)
                    await self._sync_task_output(task_id, reconciled)
                raise self._ai_error(error) from error
            return await self._sync_task_output(task_id, output)

    @staticmethod
    def _is_terminal_task_output(output: RagIndexTaskInternalOut) -> bool:
        return output.status in {"succeeded", "failed", "cancelled"}

    @staticmethod
    def _is_cancel_conflict(error: AiServiceError) -> bool:
        return error.structured_response and error.status_code == 409

    async def _cancel_local_task(self, task_id: str) -> RagTaskOut:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task = tasks.get(task_id)
            if task is None:
                raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
            if task.get("status") in {"succeeded", "failed", "cancelled"}:
                raise ApiError(
                    409, "rag_task_not_cancellable", "RAG 索引任务已经结束。"
                )
            now = utc_now()
            task.update(
                {
                    "status": "cancelled",
                    "cancelRequestedAt": task.get("cancelRequestedAt") or now,
                    "cancelResolvedAt": now,
                    "finishedAt": now,
                    "updatedAt": now,
                    "resumable": False,
                }
            )
            self._append_record_event(RAG_TASKS_EVENTS, "cancelled", task)
            self._write_index(RAG_TASKS_INDEX, tasks)
            self._mark_generation_terminal(task, error_code="cancelled")
            return self._task_out(task)

    async def _reconcile_pending_cancellations(self) -> None:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task_ids = [
                cast(str, task["id"])
                for task in tasks.values()
                if isinstance(task.get("id"), str)
                and isinstance(task.get("parentTaskId"), str)
                and isinstance(task.get("cancelRequestedAt"), str)
                and not isinstance(task.get("cancelResolvedAt"), str)
                and task.get("status") not in {"succeeded", "failed", "cancelled"}
            ]
        for task_id in task_ids:
            try:
                await self._cancel_child_task(task_id)
            except ApiError:
                continue

    async def capabilities(self) -> RagCapabilitiesInternalOut:
        try:
            return await self._ai.get_rag_capabilities()
        except AiServiceError as error:
            raise self._ai_error(error) from error

    async def conversation_chat_rag(
        self,
        conversation_id: str,
        *,
        disabled: bool,
        request_id: str,
    ) -> dict[str, Any] | None:
        if disabled:
            return None
        async with self._store.transaction():
            settings = self._settings()
            conversation = next(
                (
                    item
                    for item in self._store.read_items("conversations/index.json")
                    if item.get("id") == conversation_id
                    and item.get("deleted_at") is None
                ),
                None,
            )
            if conversation is None:
                raise ApiError(404, "conversation_not_found", "会话不存在。")
            enabled = bool(
                conversation.get(
                    "rag_enabled",
                    settings["defaultConversationEnabled"],
                )
            )
            if not settings["enabled"] or not enabled:
                return None
            generations = self._generation_index()
            ids: list[str] = []
            workspace_id = conversation.get("workspace_id")
            workspace_generation = generations["active"]["workspaces"].get(workspace_id)
            global_generation = generations["active"].get("global")
            if isinstance(workspace_generation, str):
                ids.append(workspace_generation)
            if isinstance(global_generation, str):
                ids.append(global_generation)
            if not ids:
                return None
            workspace_id_out = workspace_id if isinstance(workspace_id, str) else None
        runtime_settings, key = await self._runtime_settings()
        return {
            "requestId": request_id,
            "workspaceId": workspace_id_out,
            "generationIds": ids,
            "topK": settings["topK"],
            "scoreThreshold": settings["scoreThreshold"],
            "maxContextChars": settings["maxContextChars"],
            "untrustedContextPolicy": "uikana_v1",
            "embedding": {
                "provider": runtime_settings["embeddingProvider"],
                "baseUrl": runtime_settings["onlineBaseUrl"],
                "model": runtime_settings["onlineModel"],
                "dimensions": runtime_settings["embeddingDimensions"],
                "apiKey": key,
                "batchSize": 64,
                "timeoutSeconds": 30,
            },
        }

    def chat_runtime_degraded(self, request_id: str, code: str) -> dict[str, Any]:
        return self._degraded_payload(
            {
                "requestId": request_id,
                "code": code,
                "retryable": True,
            }
        )

    async def sanitize_rag_message(
        self,
        payload: dict[str, Any],
        *,
        conversation_id: str | None,
        expected_request_id: str | None = None,
        target_user_message_id: str | None = None,
    ) -> dict[str, Any]:
        kind = payload.get("kind")
        request_id = str(payload.get("requestId", ""))
        if expected_request_id is not None and request_id != expected_request_id:
            if conversation_id is not None:
                await self.clear_pending_citations(conversation_id)
            return self._degraded_payload(
                {"requestId": expected_request_id, "retryable": False}
            )
        if kind == "rag_retrieval_started":
            scopes = [
                item
                for item in payload.get("scopes", [])
                if item in {"workspace", "global"}
            ]
            return {
                "kind": kind,
                "requestId": request_id,
                "conversationId": conversation_id
                or str(payload.get("conversationId", "")),
                "scopes": scopes,
            }
        if kind == "rag_retrieval_completed":
            citations: list[RagCitationOut] = []
            if payload.get("used") is True:
                try:
                    citations = [
                        RagCitationOut.model_validate(
                            {
                                key: item.get(key)
                                for key in (
                                    "citationId",
                                    "sourceId",
                                    "sourceScope",
                                    "displayName",
                                    "relativePath",
                                    "page",
                                    "lineStart",
                                    "lineEnd",
                                    "section",
                                    "chunkId",
                                    "contentSha256",
                                    "score",
                                    "excerpt",
                                )
                            }
                        )
                        for item in payload.get("citations", [])
                        if isinstance(item, dict)
                    ]
                except ValidationError:
                    return self._degraded_payload(payload)
            safe = {
                "kind": kind,
                "requestId": request_id,
                "retrievalId": str(payload.get("retrievalId", "")),
                "used": bool(citations),
                "citations": [
                    item.model_dump(by_alias=True, mode="json") for item in citations
                ],
                "candidateCount": max(0, int(payload.get("candidateCount", 0))),
                "injectedChunkCount": len(citations),
                "elapsedMs": max(0, int(payload.get("elapsedMs", 0))),
            }
            if conversation_id is not None and citations:
                async with self._store.transaction():
                    self._store.write_json(
                        pending_citations_relative(conversation_id),
                        {
                            "citations": safe["citations"],
                            "requestId": safe["requestId"],
                            "targetUserMessageId": target_user_message_id,
                        },
                    )
            elif conversation_id is not None:
                await self.clear_pending_citations(conversation_id)
            return safe
        if kind == "rag_retrieval_degraded":
            if conversation_id is not None:
                await self.clear_pending_citations(conversation_id)
            return self._degraded_payload(payload)
        return payload

    async def clear_pending_citations(self, conversation_id: str) -> None:
        async with self._store.transaction():
            self._store.delete(pending_citations_relative(conversation_id))
            conversations = self._store.read_items("conversations/index.json")
            changed = False
            for conversation in conversations:
                if conversation.get("id") != conversation_id:
                    continue
                request_marker = conversation.pop("rag_pending_request_id", None)
                target_marker = conversation.pop(
                    "rag_pending_target_user_message_id",
                    None,
                )
                changed = request_marker is not None or target_marker is not None
                break
            if changed:
                self._store.write_items("conversations/index.json", conversations)

    async def begin_citation_request(
        self,
        conversation_id: str,
        *,
        request_id: str,
        target_user_message_id: str | None,
    ) -> None:
        async with self._store.transaction():
            conversations = self._store.read_items("conversations/index.json")
            conversation = next(
                (
                    item
                    for item in conversations
                    if item.get("id") == conversation_id
                    and item.get("deleted_at") is None
                ),
                None,
            )
            if conversation is None:
                raise ApiError(404, "conversation_not_found", "会话不存在。")
            conversation["rag_pending_request_id"] = request_id
            conversation["rag_pending_target_user_message_id"] = target_user_message_id
            self._store.write_items("conversations/index.json", conversations)

    def _degraded_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        code = payload.get("code")
        if code not in {
            "rag_service_unavailable",
            "rag_index_unavailable",
            "rag_embedding_not_configured",
        }:
            code = "rag_service_unavailable"
        return {
            "kind": "rag_retrieval_degraded",
            "requestId": str(payload.get("requestId", "")),
            "code": code,
            "message": "知识检索暂不可用，本次已继续普通聊天。",
            "retryable": bool(payload.get("retryable", True)),
        }

    async def _runtime_settings(self) -> tuple[JsonObject, str]:
        async with self._store.transaction():
            settings = self._settings()
        try:
            key = await self._require_keychain().get() or self._env_api_key
        except KeychainError as error:
            raise ApiError(
                503, "rag_service_unavailable", "读取 Embedding 密钥失败。"
            ) from error
        if settings["embeddingProvider"] != "online" or not all(
            (
                settings.get("onlineBaseUrl"),
                settings.get("onlineModel"),
                settings.get("embeddingDimensions"),
                key,
            )
        ):
            raise ApiError(
                422, "rag_embedding_not_configured", "Embedding 尚未配置完成。"
            )
        return settings, key

    async def conversation_memory_embedding(self) -> ContextEmbeddingInternalIn | None:
        async with self._store.transaction():
            if not self._settings()["enabled"]:
                return None
        try:
            settings, key = await self._runtime_settings()
        except ApiError:
            return None
        if not settings["enabled"]:
            return None
        try:
            return ContextEmbeddingInternalIn(
                baseUrl=settings["onlineBaseUrl"],
                model=settings["onlineModel"],
                dimensions=settings["embeddingDimensions"],
                apiKey=SecretStr(key),
            )
        except ValidationError:
            return None

    async def _internal_task_payload(
        self,
        task: JsonObject,
        settings: JsonObject,
        key: str,
        resume_checkpoint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        scope = task["scope"]
        if scope not in {"workspace", "global"}:
            raise ApiError(400, "rag_invalid_settings", "RAG 子任务范围无效。")
        workspace = None
        sources: list[dict[str, Any]] = []
        if scope == "workspace":
            workspace_id = task.get("workspaceId")
            async with self._store.transaction():
                record = next(
                    (
                        item
                        for item in self._store.read_items(WORKSPACES_INDEX)
                        if item.get("id") == workspace_id
                    ),
                    None,
                )
            if record is None or not isinstance(record.get("path"), str):
                raise ApiError(403, "rag_workspace_out_of_bounds", "工作区不可用。")
            workspace = {"workspaceId": workspace_id, "workspacePath": record["path"]}
        else:
            async with self._store.transaction():
                records = [
                    item
                    for item in self._index_items(RAG_SOURCES_INDEX).values()
                    if item.get("status") != "deleted"
                ]
                contents = [
                    (
                        item,
                        self._store.read_bytes(cast(str, item["storedRelativePath"])),
                    )
                    for item in records
                ]
            for record, content in contents:
                if content is None:
                    continue
                staged = await self._ai.stage_rag_source(
                    source_id=cast(str, record["id"]),
                    content=content,
                    content_sha256=cast(str, record["contentSha256"]),
                    media_type=cast(str, record["mediaType"]),
                    display_name_b64=base64.urlsafe_b64encode(
                        cast(str, record["displayName"]).encode("utf-8")
                    ).decode("ascii"),
                )
                sources.append(
                    {
                        "sourceId": record["id"],
                        "sourceHandle": staged.source_handle,
                        "contentSha256": record["contentSha256"],
                        "size": record["size"],
                        "mediaType": record["mediaType"],
                        "displayName": record["displayName"],
                    }
                )
        return {
            "taskId": task["id"],
            "generationId": task["generationId"],
            "scope": scope,
            "workspace": workspace,
            "sources": sources,
            "embedding": {
                "provider": "online",
                "baseUrl": settings["onlineBaseUrl"],
                "model": settings["onlineModel"],
                "dimensions": settings["embeddingDimensions"],
                "apiKey": key,
                "batchSize": 64,
                "timeoutSeconds": 30,
            },
            "chunker": {
                "version": CHUNKER_VERSION,
                "targetChars": 1200,
                "overlapChars": 150,
                "filterPolicyVersion": FILTER_POLICY_VERSION,
            },
            "limits": {
                "maxFiles": MAX_FILES,
                "maxChunks": MAX_CHUNKS,
                "maxTextBytes": MAX_TEXT_BYTES,
                "maxDocumentBytes": MAX_DOCUMENT_BYTES,
            },
            "resumeCheckpoint": resume_checkpoint,
        }

    async def _sync_task_output(
        self,
        task_id: str,
        output: RagIndexTaskInternalOut,
        *,
        mark_delivered: bool = False,
    ) -> RagTaskOut:
        activation_error: ApiError | None = None
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task = tasks.get(task_id)
            if task is None:
                raise ApiError(404, "rag_task_not_found", "RAG 索引任务不存在。")
            if mark_delivered or isinstance(task.get("parentTaskId"), str):
                task["deliveryStatus"] = "delivered"
                task["deliveredAt"] = utc_now()
            if self._is_terminal_task_output(output) and isinstance(
                task.get("cancelRequestedAt"), str
            ):
                task["cancelResolvedAt"] = utc_now()
            task.update(
                {
                    "status": output.status,
                    "progress": output.progress.model_dump(by_alias=True, mode="json"),
                    "checkpoint": self._public_checkpoint(output.checkpoint),
                    "errorCode": output.error_code,
                    "errorMessage": self._safe_error(
                        output.error_code,
                        output.error_message,
                    ),
                    "resumable": output.resumable,
                    "startedAt": (
                        output.started_at.isoformat() if output.started_at else None
                    ),
                    "finishedAt": (
                        output.finished_at.isoformat() if output.finished_at else None
                    ),
                    "updatedAt": output.updated_at.isoformat(),
                }
            )
            self._append_record_event(RAG_TASKS_EVENTS, "status", task)
            self._write_index(RAG_TASKS_INDEX, tasks)
            if output.status in {"failed", "cancelled"}:
                self._mark_generation_terminal(
                    task,
                    error_code=output.error_code or output.status,
                )
            if output.status == "succeeded" and output.ready:
                try:
                    self._activate_generation(task)
                except ApiError as error:
                    activation_error = error
                    now = utc_now()
                    task.update(
                        {
                            "status": "failed",
                            "errorCode": "rag_generation_conflict",
                            "errorMessage": "活动索引代次已变化。",
                            "finishedAt": now,
                            "updatedAt": now,
                            "resumable": False,
                        }
                    )
                    self._append_record_event(RAG_TASKS_EVENTS, "failed", task)
                    self._write_index(RAG_TASKS_INDEX, tasks)
                    self._mark_generation_terminal(
                        task,
                        error_code="rag_generation_conflict",
                    )
            result = self._task_out(task)
        if activation_error is not None:
            raise activation_error
        return result

    def _mark_generation_terminal(
        self,
        task: JsonObject,
        *,
        error_code: str,
    ) -> None:
        generation_id = task.get("generationId")
        if not isinstance(generation_id, str):
            return
        generations = self._generation_index()
        generation = generations["items"].get(generation_id)
        if not isinstance(generation, dict) or generation.get("status") == "active":
            return
        generation.update(
            {
                "status": "failed",
                "errorCode": error_code,
                "updatedAt": utc_now(),
            }
        )
        self._append_record_event(
            RAG_GENERATIONS_EVENTS,
            "failed",
            generation,
            generations["active"],
        )
        self._store.write_json(RAG_GENERATIONS_INDEX, generations)

    def _activate_generation(self, task: JsonObject) -> None:
        generations = self._generation_index()
        expected = task.get("expectedActiveGenerationId")
        active = generations["active"]
        workspace_id = task.get("workspaceId")
        current = (
            active["workspaces"].get(workspace_id)
            if task.get("scope") == "workspace" and workspace_id
            else active.get("global")
        )
        if current != expected:
            raise ApiError(409, "rag_generation_conflict", "活动索引代次已变化。")
        generation = generations["items"].get(task.get("generationId"))
        if not isinstance(generation, dict):
            raise ApiError(409, "rag_generation_conflict", "索引代次记录不存在。")
        now = utc_now()
        if isinstance(current, str):
            previous = generations["items"].get(current)
            if isinstance(previous, dict):
                previous["status"] = "retired"
                previous["retiredAt"] = now
                previous["updatedAt"] = now
                self._append_record_event(
                    RAG_GENERATIONS_EVENTS, "retired", previous, active
                )
        generation.update(
            {
                "status": "active",
                "fileCount": task["progress"]["indexedFiles"],
                "chunkCount": task["progress"]["chunks"],
                "activatedAt": now,
                "updatedAt": now,
            }
        )
        if task.get("scope") == "workspace" and workspace_id:
            active["workspaces"][workspace_id] = generation["id"]
        else:
            active["global"] = generation["id"]
            sources = self._index_items(RAG_SOURCES_INDEX)
            for source in sources.values():
                if source.get("status") != "deleted":
                    source["status"] = "indexed"
                    source["updatedAt"] = now
                    self._append_record_event(RAG_SOURCES_EVENTS, "status", source)
            self._write_index(RAG_SOURCES_INDEX, sources)
        self._append_record_event(RAG_GENERATIONS_EVENTS, "active", generation, active)
        self._store.write_json(RAG_GENERATIONS_INDEX, generations)

    async def _reconcile_interrupted(self) -> None:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task_ids = [
                item["id"]
                for item in tasks.values()
                if item.get("status") == "interrupted" and item.get("scope") != "all"
            ]
            coordinator_ids = [
                item["id"]
                for item in tasks.values()
                if item.get("scope") == "all"
                and item.get("status") in {"queued", "running", "interrupted"}
            ]
        for task_id in task_ids:
            try:
                output = await self._ai.get_rag_index_task(cast(str, task_id))
                if (
                    output.status == "interrupted"
                    and output.resumable
                    and output.checkpoint is not None
                ):
                    settings, key = await self._runtime_settings()
                    async with self._store.transaction():
                        task = self._index_items(RAG_TASKS_INDEX).get(
                            cast(str, task_id)
                        )
                    if task is None:
                        continue
                    payload = await self._internal_task_payload(
                        task,
                        settings,
                        key,
                        output.checkpoint.model_dump(by_alias=True, mode="json"),
                    )
                    output = await self._ai.create_rag_index_task(payload)
                await self._sync_task_output(cast(str, task_id), output)
            except (AiServiceError, ApiError):
                continue
        for coordinator_id in coordinator_ids:
            try:
                await self._refresh_coordinator(cast(str, coordinator_id))
            except ApiError:
                continue

    async def _mark_task_failed(self, task_id: str, code: str, message: str) -> None:
        async with self._store.transaction():
            tasks = self._index_items(RAG_TASKS_INDEX)
            task = tasks.get(task_id)
            if task is None:
                return
            now = utc_now()
            task.update(
                {
                    "status": "failed",
                    "errorCode": code,
                    "errorMessage": message,
                    "finishedAt": now,
                    "updatedAt": now,
                    "resumable": False,
                }
            )
            if isinstance(task.get("parentTaskId"), str):
                task["deliveryStatus"] = "delivered"
                task["deliveredAt"] = now
            self._append_record_event(RAG_TASKS_EVENTS, "failed", task)
            self._write_index(RAG_TASKS_INDEX, tasks)
            self._mark_generation_terminal(task, error_code=code)

    def _ensure_defaults(self) -> None:
        if not self._store.path(RAG_SETTINGS).exists():
            self._store.write_json(RAG_SETTINGS, self._default_settings())
        for relative in (RAG_SOURCES_INDEX, RAG_TASKS_INDEX):
            if not self._store.path(relative).exists():
                self._store.write_json(relative, self._empty_index())
        if not self._store.path(RAG_GENERATIONS_INDEX).exists():
            self._store.write_json(RAG_GENERATIONS_INDEX, self._empty_generations())

    def _recover_source_journals(self) -> None:
        directory = self._store.path(RAG_JOURNAL_PENDING)
        directory.mkdir(parents=True, exist_ok=True)
        for path in sorted(directory.glob("*.json")):
            relative = path.relative_to(self._store.root).as_posix()
            payload = self._store.read_json(relative)
            if isinstance(payload, dict):
                self._finalize_source_journal(payload, relative)
            else:
                self._store.delete(relative)

    def _finalize_source_journal(
        self, journal: JsonObject, pending_relative: str
    ) -> None:
        source = journal.get("source")
        staged_relative = journal.get("stagedRelativePath")
        transaction_id = journal.get("transactionId")
        if (
            not isinstance(source, dict)
            or not isinstance(staged_relative, str)
            or not isinstance(transaction_id, str)
        ):
            raise RuntimeError("RAG 来源事务日志格式无效。")
        content = self._store.read_bytes(staged_relative)
        if content is None or hashlib.sha256(content).hexdigest() != source.get(
            "contentSha256"
        ):
            raise RuntimeError("RAG 来源事务暂存内容损坏。")
        items = self._index_items(RAG_SOURCES_INDEX)
        items[cast(str, source["id"])] = source
        self._store.write_bytes(cast(str, source["storedRelativePath"]), content)
        self._append_record_event(RAG_SOURCES_EVENTS, "create", source)
        self._write_index(RAG_SOURCES_INDEX, items)
        self._store.delete(staged_relative)
        self._store.delete(pending_relative)
        self._store.write_json(
            f"{RAG_JOURNAL_ARCHIVE}/{transaction_id}.json",
            {
                "transactionId": transaction_id,
                "sourceId": source["id"],
                "completedAt": utc_now(),
            },
        )

    def _rebuild_projection(
        self, events_relative: str, index_relative: str, default: JsonObject
    ) -> None:
        events = self._store.read_jsonl(events_relative)
        if not events:
            return
        items: dict[str, JsonObject] = {}
        for event in events:
            record = event.get("record")
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                items[cast(str, record["id"])] = record
        projection = dict(default)
        projection["revision"] = len(events)
        projection["items"] = items
        self._store.write_json(index_relative, projection)

    def _rebuild_generations(self) -> None:
        events = self._store.read_jsonl(RAG_GENERATIONS_EVENTS)
        if not events:
            return
        projection = self._empty_generations()
        for event in events:
            record = event.get("record")
            active = event.get("active")
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                projection["items"][record["id"]] = record
            if isinstance(active, dict):
                projection["active"] = active
        projection["revision"] = len(events)
        self._store.write_json(RAG_GENERATIONS_INDEX, projection)

    def _create_generation_record(self, task: JsonObject, settings: JsonObject) -> None:
        generations = self._generation_index()
        now = utc_now()
        record = {
            "id": task["generationId"],
            "generationKey": task["generationKey"],
            "scope": "workspace" if task["scope"] == "workspace" else "global",
            "workspaceId": task.get("workspaceId"),
            "status": "building",
            "embeddingProvider": settings["embeddingProvider"],
            "modelId": settings["onlineModel"],
            "dimensions": settings["embeddingDimensions"],
            "chunkerVersion": CHUNKER_VERSION,
            "filterPolicyVersion": FILTER_POLICY_VERSION,
            "fileCount": 0,
            "chunkCount": 0,
            "contentDigest": "",
            "createdAt": now,
            "updatedAt": now,
            "activatedAt": None,
            "retiredAt": None,
            "errorCode": None,
        }
        generations["items"][record["id"]] = record
        self._append_record_event(
            RAG_GENERATIONS_EVENTS, "building", record, generations["active"]
        )
        self._store.write_json(RAG_GENERATIONS_INDEX, generations)

    def _queue_global_rebuild_after_delete(self) -> None:
        settings = self._settings()
        request = RagReindexIn(
            scope="global",
            workspaceId=None,
            reason="settings_changed",
        )
        generation_key = self._generation_key(request, settings)
        tasks = self._index_items(RAG_TASKS_INDEX)
        if any(
            item.get("scope") == "global"
            and item.get("status") in {"queued", "running"}
            and item.get("generationKey") == generation_key
            for item in tasks.values()
        ):
            return
        now = utc_now()
        task_id = f"ragtask_{uuid4().hex}"
        task: JsonObject = {
            "id": task_id,
            "kind": "rebuild",
            "scope": "global",
            "workspaceId": None,
            "generationId": f"raggen_{uuid4().hex}",
            "generationKey": generation_key,
            "status": "queued",
            "progress": self._empty_progress(),
            "checkpoint": None,
            "errorCode": None,
            "errorMessage": None,
            "resumable": False,
            "createdAt": now,
            "startedAt": None,
            "finishedAt": None,
            "updatedAt": now,
            "expectedActiveGenerationId": self._active_generation_id(request),
        }
        tasks[task_id] = task
        self._append_record_event(RAG_TASKS_EVENTS, "queued", task)
        self._write_index(RAG_TASKS_INDEX, tasks)
        self._create_generation_record(task, settings)

    def _settings(self) -> JsonObject:
        payload = self._store.read_json(RAG_SETTINGS, self._default_settings())
        return payload if isinstance(payload, dict) else self._default_settings()

    def _validated_settings(self, request: RagSettingsIn) -> JsonObject:
        base_url = request.online_base_url.strip() if request.online_base_url else None
        model = request.online_model.strip() if request.online_model else None
        if (
            request.embedding_provider == "online"
            and request.enabled
            and (not base_url or not model or request.embedding_dimensions is None)
        ):
            raise ApiError(400, "rag_invalid_settings", "在线 Embedding 配置不完整。")
        if request.embedding_provider == "local":
            raise ApiError(
                409,
                "rag_local_model_unavailable",
                "当前版本没有已验证的本地 Embedding 模型。",
            )
        return {
            "schemaVersion": 1,
            "enabled": request.enabled,
            "embeddingProvider": request.embedding_provider,
            "onlineBaseUrl": base_url,
            "onlineModel": model,
            "embeddingDimensions": request.embedding_dimensions,
            "hasOnlineApiKey": False,
            "localModelId": request.local_model_id,
            "localModelStatus": "not_downloaded",
            "localModelBytes": None,
            "defaultConversationEnabled": request.default_conversation_enabled,
            "topK": request.top_k,
            "scoreThreshold": request.score_threshold,
            "maxContextChars": request.max_context_chars,
            "chunkerVersion": CHUNKER_VERSION,
            "filterPolicyVersion": FILTER_POLICY_VERSION,
            "updatedAt": utc_now(),
        }

    @staticmethod
    def _default_settings() -> JsonObject:
        return {
            "schemaVersion": 1,
            "enabled": True,
            "embeddingProvider": "online",
            "onlineBaseUrl": None,
            "onlineModel": None,
            "embeddingDimensions": None,
            "hasOnlineApiKey": False,
            "localModelId": None,
            "localModelStatus": "not_downloaded",
            "localModelBytes": None,
            "defaultConversationEnabled": True,
            "topK": 20,
            "scoreThreshold": 0.35,
            "maxContextChars": 24_000,
            "chunkerVersion": CHUNKER_VERSION,
            "filterPolicyVersion": FILTER_POLICY_VERSION,
            "updatedAt": utc_now(),
        }

    @staticmethod
    def _empty_index() -> JsonObject:
        return {"schemaVersion": 1, "revision": 0, "items": {}}

    @staticmethod
    def _empty_generations() -> JsonObject:
        return {
            "schemaVersion": 1,
            "revision": 0,
            "active": {"global": None, "workspaces": {}},
            "items": {},
        }

    def _index_items(self, relative: str) -> dict[str, JsonObject]:
        payload = self._store.read_json(relative, self._empty_index())
        items = payload.get("items") if isinstance(payload, dict) else None
        return (
            {
                key: value
                for key, value in items.items()
                if isinstance(key, str) and isinstance(value, dict)
            }
            if isinstance(items, dict)
            else {}
        )

    def _write_index(self, relative: str, items: dict[str, JsonObject]) -> None:
        current = self._store.read_json(relative, self._empty_index())
        revision = (
            int(current.get("revision", 0)) + 1 if isinstance(current, dict) else 1
        )
        self._store.write_json(
            relative, {"schemaVersion": 1, "revision": revision, "items": items}
        )

    def _generation_index(self) -> JsonObject:
        payload = self._store.read_json(
            RAG_GENERATIONS_INDEX, self._empty_generations()
        )
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("items"), dict)
            or not isinstance(payload.get("active"), dict)
        ):
            return self._empty_generations()
        active = payload["active"]
        if not isinstance(active.get("workspaces"), dict):
            active["workspaces"] = {}
        return payload

    def _append_record_event(
        self,
        relative: str,
        kind: str,
        record: JsonObject,
        active: JsonObject | None = None,
    ) -> None:
        event: JsonObject = {
            "eventId": f"evt_{uuid4().hex}",
            "kind": kind,
            "record": record,
            "at": utc_now(),
        }
        if active is not None:
            event["active"] = active
        self._store.append_jsonl(relative, event)

    def _settings_out(self, settings: JsonObject) -> RagSettingsOut:
        return RagSettingsOut.model_validate(
            {
                key: settings.get(key)
                for key in (
                    "enabled",
                    "embeddingProvider",
                    "onlineBaseUrl",
                    "onlineModel",
                    "embeddingDimensions",
                    "hasOnlineApiKey",
                    "localModelId",
                    "localModelStatus",
                    "localModelBytes",
                    "defaultConversationEnabled",
                    "topK",
                    "scoreThreshold",
                    "maxContextChars",
                    "chunkerVersion",
                    "updatedAt",
                )
            }
        )

    @staticmethod
    def _source_out(record: JsonObject) -> RagSourceOut:
        return RagSourceOut.model_validate(
            {
                key: record.get(key)
                for key in (
                    "id",
                    "scope",
                    "displayName",
                    "mediaType",
                    "size",
                    "contentSha256",
                    "status",
                    "errorCode",
                    "createdAt",
                    "updatedAt",
                )
            }
        )

    def _task_out(self, record: JsonObject) -> RagTaskOut:
        return RagTaskOut.model_validate(
            {
                key: record.get(key)
                for key in (
                    "id",
                    "kind",
                    "scope",
                    "workspaceId",
                    "generationId",
                    "status",
                    "progress",
                    "checkpoint",
                    "errorCode",
                    "errorMessage",
                    "resumable",
                    "createdAt",
                    "startedAt",
                    "finishedAt",
                    "updatedAt",
                )
            }
        )

    @staticmethod
    def _generation_out(record: Any) -> RagGenerationSummaryOut | None:
        if not isinstance(record, dict):
            return None
        return RagGenerationSummaryOut.model_validate(
            {
                key: record.get(key)
                for key in (
                    "id",
                    "scope",
                    "workspaceId",
                    "status",
                    "fileCount",
                    "chunkCount",
                    "updatedAt",
                )
            }
        )

    @staticmethod
    def _empty_progress() -> JsonObject:
        return {
            "phase": "queued",
            "scannedFiles": 0,
            "indexedFiles": 0,
            "skippedFiles": 0,
            "chunks": 0,
            "bytes": 0,
            "totalEstimate": None,
        }

    @staticmethod
    def _public_checkpoint(checkpoint: Any) -> dict[str, object] | None:
        if checkpoint is None:
            return None
        if hasattr(checkpoint, "model_dump"):
            checkpoint = checkpoint.model_dump(by_alias=True, mode="json")
        if not isinstance(checkpoint, dict):
            return None
        return {
            key: checkpoint.get(key)
            for key in ("version", "cursor", "lastContentSha256", "updatedAt")
        }

    @staticmethod
    def _safe_error(code: str | None, message: str | None) -> str | None:
        if code is None and message is None:
            return None
        summaries = {
            "rag_scale_limit_exceeded": "知识索引超过当前版本的规模上限。",
            "rag_checkpoint_incompatible": "RAG 恢复检查点不兼容。",
            "rag_workspace_out_of_bounds": "工作区知识索引不可用。",
            "rag_embedding_not_configured": "Embedding 尚未配置完成。",
            "rag_index_unavailable": "RAG 活动索引不可用。",
        }
        return (
            summaries.get(code, "RAG 索引任务失败。")
            if code is not None
            else "RAG 索引任务失败。"
        )

    def _active_generation_id(self, request: RagReindexIn) -> str | None:
        active = self._generation_index()["active"]
        if request.scope in {"workspace", "all"} and request.workspace_id:
            value = active["workspaces"].get(request.workspace_id)
        else:
            value = active.get("global")
        return value if isinstance(value, str) else None

    @staticmethod
    def _generation_key(request: RagReindexIn, settings: JsonObject) -> str:
        parts = [
            request.scope,
            request.workspace_id or "",
            str(settings["embeddingProvider"]),
            str(settings["onlineModel"]),
            str(settings["embeddingDimensions"]),
            CHUNKER_VERSION,
            FILTER_POLICY_VERSION,
        ]
        return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()

    @staticmethod
    def _read_source_file(request: RagSourceCreateIn) -> tuple[bytes, str, str]:
        try:
            path = Path(request.local_path)
            canonical = path.resolve(strict=True)
            if not path.is_absolute() or canonical != path.absolute():
                raise ApiError(400, "rag_unsupported_source", "知识来源路径无效。")
            status = canonical.stat(follow_symlinks=False)
            if not stat.S_ISREG(status.st_mode):
                raise ApiError(
                    400, "rag_unsupported_source", "知识来源必须是普通文件。"
                )
            if canonical.name != request.display_name.strip():
                raise ApiError(400, "rag_unsupported_source", "知识来源元数据不一致。")
            suffix = canonical.suffix.lower()
            media = SUPPORTED_MEDIA.get(suffix) or (
                "text/plain" if suffix in CODE_SUFFIXES else None
            )
            if media is None:
                raise ApiError(400, "rag_unsupported_source", "知识来源类型不受支持。")
            maximum = (
                MAX_DOCUMENT_BYTES if suffix in {".pdf", ".docx"} else MAX_TEXT_BYTES
            )
            if status.st_size > maximum:
                raise ApiError(
                    400, "rag_source_too_large", "知识来源超过文件大小上限。"
                )
            descriptor = os.open(canonical, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                content = b"".join(iter(lambda: os.read(descriptor, 1024 * 1024), b""))
            finally:
                os.close(descriptor)
            if media.startswith("text/"):
                try:
                    decoded = content.decode("utf-8-sig")
                except UnicodeDecodeError as error:
                    raise ApiError(
                        400,
                        "rag_unsupported_source",
                        "知识来源不是受支持的 UTF-8 文本。",
                    ) from error
                if "\0" in decoded:
                    raise ApiError(
                        400,
                        "rag_unsupported_source",
                        "知识来源不是受支持的文本文件。",
                    )
            digest = hashlib.sha256(content).hexdigest()
            if len(content) != request.expected_size or (
                request.expected_sha256 and digest != request.expected_sha256
            ):
                raise ApiError(
                    400, "rag_unsupported_source", "知识来源大小或哈希不一致。"
                )
            return content, suffix, media
        except ApiError:
            raise
        except PermissionError as error:
            raise ApiError(
                403, "rag_workspace_out_of_bounds", "无法读取知识来源，请检查系统权限。"
            ) from error
        except OSError as error:
            raise ApiError(
                400, "rag_unsupported_source", "知识来源当前不可用。"
            ) from error

    @staticmethod
    def _encode_cursor(record: JsonObject, resource: str, binding: Any) -> str:
        raw = json.dumps(
            {
                "resource": resource,
                "binding": binding,
                "createdAt": record["createdAt"],
                "id": record["id"],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _after_cursor(
        self, records: list[JsonObject], cursor: str | None, resource: str, binding: Any
    ) -> list[JsonObject]:
        if cursor is None:
            return records
        try:
            payload = json.loads(
                base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            )
            if payload.get("resource") != resource or payload.get("binding") != binding:
                raise ValueError
            boundary = (str(payload["createdAt"]), str(payload["id"]))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            raise ApiError(400, "invalid_rag_cursor", "RAG 分页游标无效。") from error
        return [
            item
            for item in records
            if (str(item["createdAt"]), str(item["id"])) < boundary
        ]

    @staticmethod
    def _ai_error(error: AiServiceError) -> ApiError:
        code = (
            error.code
            if error.code
            in {
                "rag_service_starting",
                "rag_service_unavailable",
                "rag_index_unavailable",
                "rag_checkpoint_incompatible",
                "rag_scale_limit_exceeded",
            }
            else "rag_service_unavailable"
        )
        statuses = {
            "rag_checkpoint_incompatible": 409,
            "rag_scale_limit_exceeded": 413,
        }
        messages = {
            "rag_service_starting": "RAG 服务正在启动，请稍后手动重试。",
            "rag_scale_limit_exceeded": "知识索引超过当前版本的规模上限。",
            "rag_checkpoint_incompatible": "RAG 恢复检查点不兼容。",
        }
        status = statuses.get(code, 503)
        message = messages.get(code, "RAG 服务暂不可用。")
        return ApiError(status, code, message)

    def _require_keychain(self) -> ApiKeyStore:
        if self._keychain is None:
            raise ApiError(503, "rag_service_unavailable", "Embedding 密钥服务不可用。")
        return self._keychain
