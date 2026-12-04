from __future__ import annotations

import asyncio
import base64
import binascii
import gzip
import hashlib
import json
import logging
import os
import re
import shlex
import weakref
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.errors import ApiError, FileChangeApiError
from app.schemas.agent_loop import AgentLoopSummaryOut
from app.schemas.agent_runtime import (
    AgentRunOut,
    ApprovalDecisionIn,
    ApprovalOut,
    CommandJobOut,
    CommandJobOutputOut,
    CommandJobRerunIn,
    ConversationAgentRunOut,
    ConversationAgentRunsOut,
    ToolApprovalMode,
    ToolAuditEventOut,
    ToolAuditEventsOut,
    ToolPermissionRuleCreateIn,
    ToolPermissionRuleOut,
    ToolPermissionRulesOut,
    ToolSettingsIn,
    ToolSettingsOut,
    WorkspaceAccessOut,
    WorkspaceAccessStatus,
    WorkspaceIn,
    WorkspaceOut,
)
from app.schemas.file_changes import AgentFileChangeSummaryOut
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.context_compression import record_context_stage_change
from app.services.file_changes import (
    PRIVATE_FILE_CHANGE_KINDS,
    PUBLIC_FILE_CHANGE_KINDS,
    PUBLIC_TOOL_EVENT_KINDS,
    FileChangeLedger,
    FileChangeService,
    parse_private_file_change_event,
    strip_public_tool_event,
)
from app.services.turn_anchors import (
    RESTORES,
    REWIND_HISTORY_MODES,
    anchor_start,
    turn_end,
)
from app.sse import iter_sse_events
from app.store import JsonObject, LocalStore, now_ms

logger = logging.getLogger(__name__)

CONVERSATIONS_INDEX = "conversations/index.json"
WORKSPACES_INDEX = "workspaces/index.json"
FOLDERS_INDEX = "folders/index.json"
RUNS_INDEX = "agent/runs/index.json"
RUN_EVENTS = "agent/runs/events.jsonl"
APPROVALS_INDEX = "agent/approvals/index.json"
APPROVAL_EVENTS = "agent/approvals/events.jsonl"
JOBS_INDEX = "agent/command-jobs/index.json"
JOB_EVENTS = "agent/command-jobs/events.jsonl"
RULES_INDEX = "agent/tool-permission-rules.json"
RUNTIME_STATE = "agent/runtime-state.json"
TOOL_AUDIT = "agent/tool-audit.jsonl"
TOOL_AUDIT_INDEX = "agent/tool-audit-index.json"
TOOL_AUDIT_ARCHIVE = "agent/tool-audit-archive"
TOOL_AUDIT_ARCHIVE_BYTES = 25 * 1024 * 1024
TOOL_AUDIT_ARCHIVE_LINES = 50_000
OUTPUT_BUFFER_LIMIT = 1024 * 1024
JOB_EVENT_MAX_COUNT = 10_000
JOB_EVENT_MAX_BYTES = 4 * 1024 * 1024
JOB_SUBSCRIBER_QUEUE_SIZE = 256
JOB_HEARTBEAT_SECONDS = 15.0
COMMAND_PREVIEW_VERSION = 1
COMMAND_PREVIEW_MAX_LENGTH = 512
PROTECTED_COMMAND_PREVIEW = "受保护的命令"
ACTIVE_RUN_STATUSES = ("running", "waiting_host", "waiting_approval")
TERMINAL_RUN_STATUSES = ("completed", "failed", "cancelled", "interrupted")
TERMINAL_JOB_STATUSES = ("succeeded", "failed", "killed", "interrupted")


class CommandJobEventBroker:
    """仅负责事务提交后的进程内通知，不持有任务事实。"""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[JsonObject]] = set()

    def subscribe(self) -> asyncio.Queue[JsonObject]:
        queue: asyncio.Queue[JsonObject] = asyncio.Queue(
            maxsize=JOB_SUBSCRIBER_QUEUE_SIZE
        )
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[JsonObject]) -> None:
        self._subscribers.discard(queue)

    def publish(self, payload: JsonObject) -> None:
        for queue in tuple(self._subscribers):
            try:
                queue.put_nowait(dict(payload))
            except asyncio.QueueFull:
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait({"kind": "__command_job_stream_overflow__"})


_COMMAND_JOB_BROKERS: weakref.WeakKeyDictionary[LocalStore, CommandJobEventBroker] = (
    weakref.WeakKeyDictionary()
)


def command_job_event_broker(store: LocalStore) -> CommandJobEventBroker:
    broker = _COMMAND_JOB_BROKERS.get(store)
    if broker is None:
        broker = CommandJobEventBroker()
        _COMMAND_JOB_BROKERS[store] = broker
    return broker


class ToolAuditLedger:
    """维护工具审计 JSONL 事实与可重建安全索引。"""

    def __init__(self, store: LocalStore) -> None:
        self._store = store

    def append(self, fact: JsonObject) -> None:
        index = self.ensure_index()
        items = cast(list[JsonObject], index["items"])
        normalized = self._normalize_fact(fact)
        if any(item.get("id") == normalized["id"] for item in items):
            return
        self._store.append_jsonl(TOOL_AUDIT, normalized)
        items.append(self._public_item(normalized))
        archive_names = list(
            cast(dict[str, Any], index["source"]).get("archiveNames", [])
        )
        active = self._store.read_bytes(TOOL_AUDIT) or b""
        active_facts = self._decode_active(active)
        if (
            len(active) >= TOOL_AUDIT_ARCHIVE_BYTES
            or len(active_facts) >= TOOL_AUDIT_ARCHIVE_LINES
        ):
            first = cast(int, active_facts[0]["created_at"])
            last = cast(int, active_facts[-1]["created_at"])
            archive_name = self._unique_archive_name(first, last, archive_names)
            self._store.write_bytes(
                f"{TOOL_AUDIT_ARCHIVE}/{archive_name}",
                gzip.compress(active, mtime=0),
            )
            self._store.write_bytes(TOOL_AUDIT, b"")
            archive_names.append(archive_name)
        self._write_index(items, archive_names)

    def ensure_index(self) -> JsonObject:
        raw_index = self._store.read_json(TOOL_AUDIT_INDEX)
        if isinstance(raw_index, dict) and self._index_is_current(raw_index):
            return raw_index
        return self.rebuild_index()

    def rebuild_index(self) -> JsonObject:
        archive_names = self._archive_names()
        facts: list[JsonObject] = []
        for name in archive_names:
            facts.extend(self._store.read_gzip_jsonl(f"{TOOL_AUDIT_ARCHIVE}/{name}"))
        facts.extend(self._store.read_jsonl(TOOL_AUDIT))
        items: list[JsonObject] = []
        seen: set[str] = set()
        for fact in facts:
            normalized = self._normalize_fact(fact)
            audit_id = cast(str, normalized["id"])
            if audit_id in seen:
                continue
            seen.add(audit_id)
            items.append(self._public_item(normalized))
        return self._write_index(items, archive_names)

    def _write_index(
        self, items: list[JsonObject], archive_names: list[str]
    ) -> JsonObject:
        active = self._store.read_bytes(TOOL_AUDIT) or b""
        source: JsonObject = {
            "activeSize": len(active),
            "activeSha256": hashlib.sha256(active).hexdigest(),
            "archiveNames": sorted(archive_names),
            "eventCount": len(items),
            "lastIndexedId": items[-1]["id"] if items else None,
        }
        index: JsonObject = {
            "schemaVersion": 1,
            "source": source,
            "updatedAt": now_ms(),
            "items": items,
        }
        self._store.write_json(TOOL_AUDIT_INDEX, index)
        return index

    def _index_is_current(self, index: JsonObject) -> bool:
        if index.get("schemaVersion") != 1:
            return False
        source = index.get("source")
        items = index.get("items")
        if not isinstance(source, dict) or not isinstance(items, list):
            return False
        active = self._store.read_bytes(TOOL_AUDIT) or b""
        if (
            source.get("activeSize") != len(active)
            or source.get("activeSha256") != hashlib.sha256(active).hexdigest()
        ):
            return False
        if source.get("archiveNames") != self._archive_names():
            return False
        if source.get("eventCount") != len(items):
            return False
        ids: list[str] = []
        try:
            for item in items:
                if not isinstance(item, dict):
                    return False
                validated = ToolAuditEventOut.model_validate(item)
                ids.append(validated.id)
        except ValidationError:
            return False
        if len(ids) != len(set(ids)):
            return False
        expected_last = items[-1].get("id") if items else None
        return source.get("lastIndexedId") == expected_last

    def _normalize_fact(self, raw: JsonObject) -> JsonObject:
        record_type = raw.get("record_type", "tool_execution")
        event = raw.get("event")
        if event == "tool_call_started":
            event = "started"
        elif event == "tool_call_done":
            event = "done"
        normalized: JsonObject = {
            "schema_version": 2,
            "id": raw.get("id"),
            "record_type": record_type,
            "event": event,
            "run_id": raw.get("run_id"),
            "conversation_id": raw.get("conversation_id"),
            "workspace_id": raw.get("workspace_id"),
            "approval_id": raw.get("approval_id"),
            "relative_path": AgentRuntimeService._audit_relative_path(
                raw.get("relative_path")
                if isinstance(raw.get("relative_path"), str)
                else None
            ),
            "tool_name": raw.get("tool_name"),
            "decision": raw.get("decision"),
            "decision_scope": raw.get("decision_scope"),
            "mode": raw.get("mode", "ask"),
            "status": raw.get("status"),
            "error_code": raw.get("error_code"),
            "byte_count": raw.get("byte_count"),
            "content_sha256": raw.get("content_sha256"),
            "created_at": raw.get("created_at"),
        }
        validated = ToolAuditEventOut.model_validate(
            {key: value for key, value in normalized.items() if key != "schema_version"}
        )
        return {
            "schema_version": 2,
            **validated.model_dump(mode="json", by_alias=False),
        }

    @staticmethod
    def _public_item(fact: JsonObject) -> JsonObject:
        validated = ToolAuditEventOut.model_validate(
            {key: value for key, value in fact.items() if key != "schema_version"}
        )
        return validated.model_dump(mode="json", by_alias=True)

    def _archive_names(self) -> list[str]:
        directory = self._store.path(TOOL_AUDIT_ARCHIVE)
        if not directory.exists():
            return []
        return sorted(path.name for path in directory.glob("*.jsonl.gz"))

    @staticmethod
    def _decode_active(payload: bytes) -> list[JsonObject]:
        facts: list[JsonObject] = []
        for line in payload.splitlines():
            if not line:
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise RuntimeError("工具审计事实格式无效。")
            facts.append(value)
        return facts

    @staticmethod
    def _unique_archive_name(first: int, last: int, existing: list[str]) -> str:
        base = f"{first}-{last}"
        candidate = f"{base}.jsonl.gz"
        suffix = 1
        while candidate in existing:
            candidate = f"{base}-{suffix}.jsonl.gz"
            suffix += 1
        return candidate


class AgentRuntimeService:
    def __init__(
        self, store: LocalStore, ai_client: AiServiceClient | None = None
    ) -> None:
        self._store = store
        self._ai_client = ai_client
        self._job_broker = command_job_event_broker(store)

    async def get_workspace(self, conversation_id: str) -> WorkspaceOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            workspace = self._workspace_record(conversation)
            if workspace is not None:
                workspace_path = cast(str, workspace["path"])
                missing = not Path(workspace_path).is_dir()
                if workspace.get("missing") != missing:
                    timestamp = now_ms()
                    workspace["missing"] = missing
                    workspace["access_status"] = "missing" if missing else "unknown"
                    workspace["access_error_code"] = (
                        "workspace_missing" if missing else None
                    )
                    workspace["access_checked_at"] = timestamp
                    workspace["updated_at"] = timestamp
                    workspaces = self._store.read_items(WORKSPACES_INDEX)
                    current = self._find(workspaces, cast(str, workspace["id"]))
                    if current is not None:
                        current.update(workspace)
                        self._store.write_items(WORKSPACES_INDEX, workspaces)
            return self._workspace_out(conversation, workspace)

    async def save_workspace(
        self, conversation_id: str, request: WorkspaceIn
    ) -> WorkspaceOut:
        if request.workspace_platform != "macos":
            raise ApiError(400, "unsupported_workspace_platform", "暂只支持 macOS。")
        canonical_path = self._canonical_workspace_path(request.workspace_path)
        workspace_id = "ws_" + hashlib.sha256(canonical_path.encode()).hexdigest()[:16]
        folder_id = f"folder_ws_{workspace_id}"
        async with self._store.transaction():
            timestamp = now_ms()
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(conversation_id, conversations)
            conversation["workspace_id"] = workspace_id
            conversation["workspace_path"] = canonical_path
            conversation["workspace_platform"] = "macos"
            conversation["folder_id"] = folder_id
            conversation["updated_at"] = timestamp

            workspaces = self._store.read_items(WORKSPACES_INDEX)
            workspace = self._find(workspaces, workspace_id)
            if workspace is None:
                workspace = {
                    "id": workspace_id,
                    "path": canonical_path,
                    "name": Path(canonical_path).name,
                    "missing": False,
                    "access_status": "unknown",
                    "access_error_code": None,
                    "access_checked_at": None,
                    "runtime_owner": None,
                    "created_at": timestamp,
                    "updated_at": timestamp,
                }
                workspaces.append(workspace)
            else:
                workspace.update(
                    {
                        "path": canonical_path,
                        "name": Path(canonical_path).name,
                        "missing": False,
                        "updated_at": timestamp,
                    }
                )

            folders = self._store.read_items(FOLDERS_INDEX)
            folder = self._find(folders, folder_id)
            if folder is None:
                folder = {
                    "id": folder_id,
                    "name": Path(canonical_path).name,
                    "kind": "workspace",
                    "workspace_id": workspace_id,
                    "workspace_path": canonical_path,
                    "created_at": timestamp,
                    "updated_at": timestamp,
                    "deleted_at": None,
                }
                folders.append(folder)
            elif folder.get("deleted_at") is not None:
                folder.update(
                    {
                        "name": Path(canonical_path).name,
                        "kind": "workspace",
                        "workspace_id": workspace_id,
                        "workspace_path": canonical_path,
                        "updated_at": timestamp,
                        "deleted_at": None,
                    }
                )
            else:
                folder.update(
                    {
                        "kind": "workspace",
                        "workspace_id": workspace_id,
                        "workspace_path": canonical_path,
                        "updated_at": timestamp,
                    }
                )

            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._store.write_items(WORKSPACES_INDEX, workspaces)
            self._store.write_items(FOLDERS_INDEX, folders)
            return self._workspace_out(conversation, workspace)

    async def check_workspace_access(
        self,
        conversation_id: str,
    ) -> WorkspaceAccessOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            workspace = self._workspace_record(conversation)
            workspace_id = cast(str | None, conversation.get("workspace_id"))
            workspace_path = cast(str | None, conversation.get("workspace_path"))
            if workspace is None or workspace_id is None or workspace_path is None:
                raise ApiError(400, "workspace_required", "请先为会话绑定工作区。")
            workspace_platform = cast(
                str,
                conversation.get("workspace_platform", "macos"),
            )

        if not Path(workspace_path).is_dir():
            return await self._save_workspace_access(
                conversation_id,
                workspace_id,
                workspace_path,
                status="missing",
                runtime_owner=None,
                error_code="workspace_missing",
                message="工作区不存在，请重新选择目录。",
            )

        if self._ai_client is None:
            error = AiServiceError(
                "AI 编排服务不可用，请确认本地服务已启动。",
                code="ai_service_unavailable",
                status_code=503,
            )
            await self._save_workspace_access_failure(
                conversation_id,
                workspace_id,
                workspace_path,
                error,
            )
            raise ApiError(error.status_code, error.code, str(error))

        try:
            result = await self._ai_client.preflight_workspace(
                workspace_path=workspace_path,
                workspace_platform=workspace_platform,
            )
        except AiServiceError as error:
            await self._save_workspace_access_failure(
                conversation_id,
                workspace_id,
                workspace_path,
                error,
            )
            raise ApiError(error.status_code, error.code, str(error)) from error

        return await self._save_workspace_access(
            conversation_id,
            workspace_id,
            workspace_path,
            status=cast(WorkspaceAccessStatus, result["accessStatus"]),
            runtime_owner=cast(str, result["runtimeOwner"]),
            error_code=cast(str | None, result.get("errorCode")),
            message=cast(str | None, result.get("message")),
        )

    async def get_tool_settings(self, conversation_id: str) -> ToolSettingsOut:
        async with self._store.transaction():
            row = self._require_conversation(conversation_id)
            return ToolSettingsOut(
                conversationId=conversation_id,
                toolApprovalMode=cast(
                    ToolApprovalMode, row.get("tool_approval_mode", "ask")
                ),
            )

    async def save_tool_settings(
        self, conversation_id: str, request: ToolSettingsIn
    ) -> ToolSettingsOut:
        async with self._store.transaction():
            records = self._store.read_items(CONVERSATIONS_INDEX)
            row = self._require_conversation(conversation_id, records)
            row["tool_approval_mode"] = request.tool_approval_mode
            row["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, records)
            return ToolSettingsOut(
                conversationId=conversation_id,
                toolApprovalMode=request.tool_approval_mode,
            )

    async def list_tool_permission_rules(
        self, conversation_id: str
    ) -> ToolPermissionRulesOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            rows = self._matching_rule_rows(conversation_id, conversation)
            rows.sort(key=lambda item: cast(int, item.get("created_at", 0)))
            return ToolPermissionRulesOut(rules=[self._rule_out(item) for item in rows])

    async def runtime_permission_rules(
        self, conversation_id: str
    ) -> list[dict[str, Any]]:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            return self._runtime_permission_rule_payloads(conversation_id, conversation)

    async def create_tool_permission_rule(
        self, conversation_id: str, request: ToolPermissionRuleCreateIn
    ) -> ToolPermissionRuleOut:
        try:
            return await self._create_tool_permission_rule(conversation_id, request)
        except ApiError:
            raise
        except (OSError, RuntimeError) as error:
            raise ApiError(
                503,
                "local_store_unavailable",
                "本地存储暂不可用，请稍后重试。",
            ) from error

    async def _create_tool_permission_rule(
        self, conversation_id: str, request: ToolPermissionRuleCreateIn
    ) -> ToolPermissionRuleOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            workspace_path = cast(str | None, conversation.get("workspace_path"))
            workspace_id = cast(str | None, conversation.get("workspace_id"))
            if request.scope == "workspace" and workspace_path is None:
                raise ApiError(400, "workspace_required", "请先为会话绑定工作区。")
            records = self._store.read_items(RULES_INDEX)
            owner = (
                conversation_id
                if request.scope == "conversation"
                else workspace_id or workspace_path
            )
            duplicate = next(
                (
                    item
                    for item in records
                    if item.get("deleted_at") is None
                    and item.get("scope") == request.scope
                    and (
                        item.get("conversation_id")
                        if request.scope == "conversation"
                        else item.get("workspace_id") or item.get("workspace_path")
                    )
                    == owner
                    and item.get("tool_name") == request.tool_name
                    and item.get("subject") == request.subject
                    and item.get("match_type") == request.match_type
                    and item.get("decision") == request.decision
                ),
                None,
            )
            if duplicate is not None:
                raise ApiError(
                    409,
                    "tool_permission_rule_exists",
                    "相同权限规则已存在。",
                )
            timestamp = now_ms()
            record: JsonObject = {
                "id": str(uuid4()),
                "conversation_id": (
                    conversation_id if request.scope == "conversation" else None
                ),
                "workspace_path": (
                    workspace_path if request.scope == "workspace" else None
                ),
                "workspace_id": (
                    workspace_id if request.scope == "workspace" else None
                ),
                "scope": request.scope,
                "tool_name": request.tool_name,
                "subject": request.subject,
                "match_type": request.match_type,
                "decision": request.decision,
                "created_from": "user",
                "created_at": timestamp,
                "updated_at": timestamp,
                "deleted_at": None,
            }
            records.append(record)
            self._store.write_items(RULES_INDEX, records)
            return self._rule_out(record)

    async def list_tool_audit_events(
        self,
        *,
        conversation_id: str | None,
        tool_name: str | None,
        relative_path: str | None,
        status: str | None,
        mode: str | None,
        created_from: int | None,
        created_to: int | None,
        cursor: str | None,
        limit: int,
    ) -> ToolAuditEventsOut:
        filters = self._normalize_tool_audit_filters(
            conversation_id=conversation_id,
            tool_name=tool_name,
            relative_path=relative_path,
            status=status,
            mode=mode,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
        )
        filter_hash = self._tool_audit_filter_hash(filters)
        boundary = self._decode_tool_audit_cursor(cursor, filter_hash)
        async with self._store.transaction():
            if conversation_id is not None:
                self._require_conversation(conversation_id)
            try:
                index = ToolAuditLedger(self._store).ensure_index()
            except (OSError, RuntimeError, ValidationError, ValueError) as error:
                raise ApiError(
                    503,
                    "tool_audit_unavailable",
                    "工具审计暂不可用，请稍后重试。",
                ) from error
            raw_items = cast(list[JsonObject], index["items"])
            items = [
                item for item in raw_items if self._tool_audit_matches(item, filters)
            ]
            items.sort(
                key=lambda item: (
                    cast(int, item["createdAt"]),
                    cast(str, item["id"]),
                ),
                reverse=True,
            )
            if boundary is not None:
                if not any(
                    (item.get("createdAt"), item.get("id")) == boundary
                    for item in items
                ):
                    raise ApiError(
                        400,
                        "invalid_tool_audit_cursor",
                        "工具审计游标无效，请重新加载第一页。",
                    )
                items = [
                    item
                    for item in items
                    if (
                        cast(int, item["createdAt"]),
                        cast(str, item["id"]),
                    )
                    < boundary
                ]
            page = items[:limit]
            next_cursor = None
            if len(items) > limit:
                last = page[-1]
                next_cursor = self._encode_tool_audit_cursor(
                    created_at=cast(int, last["createdAt"]),
                    audit_id=cast(str, last["id"]),
                    filter_hash=filter_hash,
                )
            return ToolAuditEventsOut(
                items=[ToolAuditEventOut.model_validate(item) for item in page],
                nextCursor=next_cursor,
            )

    async def delete_tool_permission_rule(self, rule_id: UUID) -> None:
        try:
            await self._delete_tool_permission_rule(rule_id)
        except ApiError:
            raise
        except (OSError, RuntimeError) as error:
            raise ApiError(
                503,
                "local_store_unavailable",
                "本地存储暂不可用，请稍后重试。",
            ) from error

    async def _delete_tool_permission_rule(self, rule_id: UUID) -> None:
        async with self._store.transaction():
            records = self._store.read_items(RULES_INDEX)
            record = self._find(records, str(rule_id))
            if record is None or record.get("deleted_at") is not None:
                raise ApiError(
                    404, "tool_permission_rule_not_found", "权限规则不存在。"
                )
            record["deleted_at"] = now_ms()
            self._store.write_items(RULES_INDEX, records)

    async def get_agent_run(self, run_id: UUID) -> AgentRunOut:
        await self.reconcile_runtime()
        async with self._store.transaction():
            run = self._require_run(run_id)
            if run.get("input_protocol") == 1 and run.get("finished_at") is not None:
                from app.services.run_inputs import RunInputs

                RunInputs(self._store, str(run_id)).journal(run).settle_terminal()
            return self._run_out(run)

    async def get_agent_run_snapshot(self, run_id: UUID) -> AgentRunOut:
        async with self._store.transaction():
            return self._run_out(self._require_run(run_id))

    async def list_conversation_agent_runs(
        self,
        conversation_id: str,
        *,
        has_file_changes: bool | None,
        limit: int,
        cursor: str | None,
    ) -> ConversationAgentRunsOut:
        async with self._store.transaction():
            self._require_conversation(conversation_id)
            boundary = self._decode_agent_run_cursor(
                cursor,
                conversation_id=conversation_id,
                has_file_changes=has_file_changes,
            )
            runs = [
                row
                for row in self._store.read_items(RUNS_INDEX)
                if row.get("conversation_id") == conversation_id
            ]
            run_ids = {cast(str, row["id"]) for row in runs}
            summaries = {
                run_id: {
                    "pending": 0,
                    "accepted": 0,
                    "rejected": 0,
                    "reverted": 0,
                }
                for run_id in run_ids
            }
            recovery_required: set[str] = set()
            for record in FileChangeLedger(self._store).read_index().items:
                run_id = str(record.run_id)
                if record.conversation_id != conversation_id or run_id not in run_ids:
                    continue
                if record.ingest_state == "recovery_required":
                    recovery_required.add(run_id)
                elif record.ingest_state == "complete" and record.status is not None:
                    summaries[run_id][record.status] += 1

            enriched: list[
                tuple[
                    JsonObject,
                    AgentFileChangeSummaryOut,
                    bool,
                ]
            ] = []
            for row in runs:
                run_id = cast(str, row["id"])
                counts = summaries[run_id]
                summary = AgentFileChangeSummaryOut(
                    **counts,
                    total=sum(counts.values()),
                )
                needs_recovery = run_id in recovery_required
                has_changes = summary.total > 0 or needs_recovery
                if has_file_changes is not None and has_changes != has_file_changes:
                    continue
                enriched.append((row, summary, needs_recovery))

            enriched.sort(
                key=lambda item: (
                    cast(int, item[0]["created_at"]),
                    cast(str, item[0]["id"]),
                ),
                reverse=True,
            )
            if boundary is not None:
                enriched = [
                    item
                    for item in enriched
                    if (
                        cast(int, item[0]["created_at"]),
                        cast(str, item[0]["id"]),
                    )
                    < boundary
                ]

            page = enriched[:limit]
            next_cursor = None
            if len(enriched) > limit:
                last = page[-1][0]
                next_cursor = self._encode_agent_run_cursor(
                    conversation_id=conversation_id,
                    has_file_changes=has_file_changes,
                    created_at=cast(int, last["created_at"]),
                    run_id=cast(str, last["id"]),
                )
            return ConversationAgentRunsOut(
                conversationId=conversation_id,
                items=[
                    self._conversation_run_out(row, summary, needs_recovery)
                    for row, summary, needs_recovery in page
                ],
                nextCursor=next_cursor,
            )

    async def resolve_approval(
        self, run_id: UUID, approval_id: UUID, request: ApprovalDecisionIn
    ) -> ApprovalOut:
        async with self._store.transaction():
            runs = self._store.read_items(RUNS_INDEX)
            run = self._require_run(run_id, runs)
            approvals = self._store.read_items(APPROVALS_INDEX)
            approval = self._find(approvals, str(approval_id))
            if approval is None or approval.get("run_id") != str(run_id):
                raise ApiError(404, "approval_not_found", "审批不存在。")
            if approval.get("status") == "pending":
                if (
                    approval.get("approval_scope") == "once"
                    and request.decision == "approved"
                ):
                    if request.decision_scope not in {None, "once"}:
                        raise ApiError(
                            409,
                            "agent_team_approval_scope",
                            "合入子任务改动仅支持本次审批。",
                        )
                    request = request.model_copy(update={"decision_scope": "once"})
                if approval.get("team_project_id") and request.decision == "approved":
                    self._team_mutation_grant(
                        run, approval["team_project_id"], verify_permissions=True
                    )
                if self._ai_client is not None:
                    await self._resolve_approval_in_runtime(
                        run_id, approval_id, request
                    )
                timestamp = now_ms()
                approval.update(
                    {
                        "status": request.decision,
                        "decision_scope": request.decision_scope,
                        "reason": request.reason,
                        "resolved_at": timestamp,
                    }
                )
                if request.decision == "approved":
                    self._upsert_rule_from_approval(
                        approval, run, request.decision_scope
                    )
                run.update(
                    {
                        "status": "running",
                        "updated_at": timestamp,
                        "finished_at": None,
                    }
                )
                self._store.write_items(APPROVALS_INDEX, approvals)
                self._store.write_items(RUNS_INDEX, runs)
                self._append_approval_event(approval)
                self._append_approval_audit(approval, run)
                self._append_run_event(run)
            elif approval.get("status") != request.decision:
                raise ApiError(409, "approval_already_resolved", "审批已处理。")
            return self._approval_out(approval)

    async def list_command_jobs(self, conversation_id: str) -> list[CommandJobOut]:
        async with self._store.transaction():
            self._require_conversation(conversation_id)
        await self.reconcile_runtime()
        async with self._store.transaction():
            all_rows = self._store.read_items(JOBS_INDEX)
            rows = [
                item
                for item in all_rows
                if item.get("conversation_id") == conversation_id
            ]
            for item in rows:
                self._refresh_job_projection(item)
            self._store.write_items(JOBS_INDEX, all_rows)
            rows.sort(
                key=lambda item: (
                    -cast(int, item.get("updated_at", 0)),
                    str(item["id"]),
                )
            )
            return [self._job_out(item) for item in rows]

    async def get_command_job(self, job_id: str) -> CommandJobOut:
        await self.reconcile_runtime()
        async with self._store.transaction():
            job = self._require_job(job_id)
            self._refresh_job_projection(job)
            self._write_job(job)
            return self._job_out(job)

    async def get_command_job_output(
        self, job_id: str, cursor: int
    ) -> CommandJobOutputOut:
        if cursor < 0:
            raise ApiError(400, "invalid_output_cursor", "输出游标不能为负数。")
        async with self._store.transaction():
            job = self._require_job(job_id)
            start = cast(int, job.get("output_start_offset", 0))
            end = cast(int, job.get("output_end_offset", 0))
            chunks = self._store.read_jsonl(self._output_relative(job_id))
            buffer = "".join(cast(str, item.get("output", "")) for item in chunks)
            if cursor < start:
                output, truncated = buffer, True
            elif cursor > end:
                output, truncated = "", False
            else:
                output, truncated = buffer[cursor - start :], False
            return CommandJobOutputOut(
                jobId=job_id,
                cursor=end,
                output=output,
                truncated=truncated or bool(job.get("output_truncated", False)),
            )

    async def stream_command_jobs(
        self,
        conversation_id: str,
        cursor: int,
    ) -> AsyncGenerator[tuple[str, JsonObject | None], None]:
        queue = self._job_broker.subscribe()
        current_cursor = max(0, cursor)
        try:
            async with self._store.transaction():
                self._require_conversation(conversation_id)
                records = self._store.read_jsonl(JOB_EVENTS)
                latest_cursor = self._latest_job_event_cursor(records)
                retained_start = self._retained_job_event_start(records)
                reset = (
                    cursor == 0
                    or not records
                    or (retained_start is not None and cursor < retained_start)
                )
                if reset:
                    initial = self._command_jobs_snapshot(
                        conversation_id,
                        latest_cursor,
                    )
                    replay: list[JsonObject] = []
                    current_cursor = latest_cursor
                else:
                    initial = None
                    replay = [
                        dict(item)
                        for item in records
                        if item.get("conversationId") == conversation_id
                        and cast(int, item.get("eventCursor", 0)) > cursor
                    ]
            if initial is not None:
                yield "message", initial
            for item in replay:
                event_cursor = cast(int, item.get("eventCursor", 0))
                if event_cursor <= current_cursor:
                    continue
                current_cursor = event_cursor
                yield "message", item

            while True:
                try:
                    payload = await asyncio.wait_for(
                        queue.get(), timeout=JOB_HEARTBEAT_SECONDS
                    )
                except TimeoutError:
                    yield "heartbeat", None
                    continue
                if payload.get("kind") == "__command_job_stream_overflow__":
                    yield "error", {
                        "code": "command_job_stream_overflow",
                        "message": "命令任务事件积压过多，请重新获取任务列表和输出。",
                    }
                    return
                if payload.get("conversationId") != conversation_id:
                    continue
                event_cursor = cast(int, payload.get("eventCursor", 0))
                if event_cursor <= current_cursor:
                    continue
                current_cursor = event_cursor
                yield "message", payload
        finally:
            self._job_broker.unsubscribe(queue)

    async def validate_command_job_stream(self, conversation_id: str) -> None:
        async with self._store.transaction():
            self._require_conversation(conversation_id)

    def _command_jobs_snapshot(
        self,
        conversation_id: str,
        event_cursor: int,
    ) -> JsonObject:
        all_jobs = self._store.read_items(JOBS_INDEX)
        jobs = [
            item for item in all_jobs if item.get("conversation_id") == conversation_id
        ]
        for item in jobs:
            self._refresh_job_projection(item)
        self._store.write_items(JOBS_INDEX, all_jobs)
        jobs.sort(
            key=lambda item: (
                -cast(int, item.get("updated_at", 0)),
                str(item.get("id", "")),
            )
        )
        return {
            "kind": "command_jobs_snapshot",
            "conversationId": conversation_id,
            "jobs": [
                self._job_out(item).model_dump(by_alias=True, mode="json")
                for item in jobs
            ],
            "eventCursor": event_cursor,
            "reset": True,
        }

    def _latest_job_event_cursor(self, records: list[JsonObject]) -> int:
        event_max = max(
            (cast(int, item.get("eventCursor", 0)) for item in records),
            default=0,
        )
        job_max = max(
            (
                cast(int, item.get("public_event_cursor", 0))
                for item in self._store.read_items(JOBS_INDEX)
            ),
            default=0,
        )
        return max(event_max, job_max)

    @staticmethod
    def _retained_job_event_start(records: list[JsonObject]) -> int | None:
        cursors = [
            cast(int, item["eventCursor"])
            for item in records
            if isinstance(item.get("eventCursor"), int)
        ]
        return min(cursors) if cursors else None

    async def kill_command_job(self, job_id: str) -> CommandJobOut:
        delivery: JsonObject | None = None
        async with self._store.transaction():
            job = self._require_job(job_id)
            if job.get("status") == "running":
                await self._kill_runtime_job(job_id)
                timestamp = now_ms()
                job.update(
                    {
                        "status": "killed",
                        "updated_at": timestamp,
                        "finished_at": timestamp,
                    }
                )
                self._write_job(job)
                self._refresh_job_projection(job)
                delivery = self._append_job_delivery("command_job_status", {"job": job})
            response = self._job_out(job)
        if delivery is not None:
            self._job_broker.publish(delivery)
        return response

    async def rerun_command_job(
        self,
        job_id: str,
        request: CommandJobRerunIn,
    ) -> CommandJobOut:
        request_id = str(request.request_id)
        async with self._store.transaction():
            jobs = self._store.read_items(JOBS_INDEX)
            existing = self._rerun_job_for_request(jobs, request_id, job_id)
            if existing is not None:
                return self._job_out(existing)
            source = self._find(jobs, job_id)
            if source is None:
                raise ApiError(404, "command_job_not_found", "命令任务不存在。")
            if source.get("status") == "running":
                raise ApiError(409, "command_job_running", "运行中的任务不能重新运行。")
            conversation = self._require_conversation(
                cast(str, source.get("conversation_id", ""))
            )
            reason = self._job_rerun_block_reason(
                source,
                conversation,
                allowed_pending_request_id=request_id,
            )
            if reason is not None:
                code = (
                    "command_job_workspace_changed"
                    if reason
                    in {
                        "会话工作区已发生变化。",
                        "命令工作目录已失效。",
                    }
                    else "command_job_not_rerunnable"
                )
                raise ApiError(409, code, reason)
            pending = source.get("rerun_pending_request_id")
            if pending is not None and pending != request_id:
                raise ApiError(
                    400,
                    "invalid_command_job_rerun_request",
                    "该任务已有不同的重新运行请求正在处理。",
                )
            source["rerun_pending_request_id"] = request_id
            source["rerun_pending_at"] = now_ms()
            self._refresh_job_projection(source)
            self._store.write_items(JOBS_INDEX, jobs)
            run_id = cast(str, source["run_id"])
            workspace_path = cast(str, conversation["workspace_path"])
            command = cast(str, source["command"])
            cwd = cast(str, source["cwd"])
            mode = cast(ToolApprovalMode, conversation.get("tool_approval_mode", "ask"))
            permission_rules = self._runtime_permission_rule_payloads(
                cast(str, source["conversation_id"]), conversation
            )

        if self._ai_client is None:
            await self._clear_rerun_pending(job_id, request_id)
            raise ApiError(
                503,
                "ai_service_unavailable",
                "AI 运行时暂不可用，无法重新运行命令任务。",
            )
        try:
            result = await self._ai_client.rerun_command_job(
                request_id=request_id,
                source_job_id=job_id,
                run_id=run_id,
                conversation_id=cast(str, source["conversation_id"]),
                workspace_path=workspace_path,
                cwd=cwd,
                command=command,
                tool_approval_mode=mode,
                permission_rules=permission_rules,
                confirmed=request.confirmed,
            )
        except AiServiceError as error:
            if error.code != "ai_service_unavailable" or error.request_not_sent:
                await self._clear_rerun_pending(job_id, request_id)
            raise self._rerun_api_error(error) from error

        delivery: JsonObject | None = None
        async with self._store.transaction():
            jobs = self._store.read_items(JOBS_INDEX)
            existing = self._rerun_job_for_request(jobs, request_id, job_id)
            if existing is not None:
                source = self._find(jobs, job_id)
                if source is not None:
                    source.pop("rerun_pending_request_id", None)
                    source.pop("rerun_pending_at", None)
                    self._refresh_job_projection(source)
                    self._store.write_items(JOBS_INDEX, jobs)
                return self._job_out(existing)
            source = self._find(jobs, job_id)
            if source is None:
                raise ApiError(404, "command_job_not_found", "命令任务不存在。")
            if source.get("rerun_pending_request_id") != request_id:
                raise ApiError(
                    400,
                    "invalid_command_job_rerun_request",
                    "重新运行请求状态已发生变化。",
                )
            timestamp = now_ms()
            new_job = self._new_job(
                cast(str, source["conversation_id"]),
                cast(str, result["jobId"]),
                cast(str, source["command"]),
                cast(str, source["cwd"]),
                UUID(cast(str, source["run_id"])),
                True,
                timestamp,
                rerun_request_id=request_id,
                rerun_from_job_id=job_id,
            )
            source.pop("rerun_pending_request_id", None)
            source.pop("rerun_pending_at", None)
            self._refresh_job_projection(source)
            self._refresh_job_projection(new_job)
            jobs.append(new_job)
            self._store.write_items(JOBS_INDEX, jobs)
            delivery = self._append_job_delivery(
                "command_job_started", {"job": new_job}
            )
            response = self._job_out(new_job)
        if delivery is not None:
            self._job_broker.publish(delivery)
        return response

    async def _clear_rerun_pending(self, job_id: str, request_id: str) -> None:
        async with self._store.transaction():
            jobs = self._store.read_items(JOBS_INDEX)
            source = self._find(jobs, job_id)
            if source is None or source.get("rerun_pending_request_id") != request_id:
                return
            source.pop("rerun_pending_request_id", None)
            source.pop("rerun_pending_at", None)
            self._refresh_job_projection(source)
            self._store.write_items(JOBS_INDEX, jobs)

    @staticmethod
    def _rerun_api_error(error: AiServiceError) -> ApiError:
        allowed: dict[str, tuple[int, str]] = {
            "invalid_command_job_rerun_request": (400, "重新运行请求无效。"),
            "command_job_rerun_denied": (403, "当前权限策略禁止重新运行该命令。"),
            "workspace_tcc_permission_denied": (
                403,
                "AI 运行时无权访问当前工作区。",
            ),
            "command_job_confirmation_required": (409, "该命令需要用户确认。"),
            "command_job_workspace_changed": (409, "工作区或命令目录已发生变化。"),
            "command_job_limit_reached": (409, "当前会话活动任务已达上限。"),
            "sandbox_unavailable": (503, "macOS 沙箱不可用，已禁止重新运行。"),
            "ai_service_unavailable": (
                503,
                "AI 运行时暂不可用，无法重新运行命令任务。",
            ),
        }
        status, message = allowed.get(
            error.code,
            (503, "AI 运行时暂不可用，无法重新运行命令任务。"),
        )
        code = error.code if error.code in allowed else "ai_service_unavailable"
        return ApiError(status, code, message)

    @staticmethod
    def _rerun_job_for_request(
        jobs: list[JsonObject], request_id: str, source_job_id: str
    ) -> JsonObject | None:
        existing = next(
            (item for item in jobs if item.get("rerun_request_id") == request_id),
            None,
        )
        if existing is not None and existing.get("rerun_from_job_id") != source_job_id:
            raise ApiError(
                400,
                "invalid_command_job_rerun_request",
                "requestId 已用于不同的重新运行请求。",
            )
        pending_source = next(
            (
                item
                for item in jobs
                if item.get("rerun_pending_request_id") == request_id
            ),
            None,
        )
        if pending_source is not None and pending_source.get("id") != source_job_id:
            raise ApiError(
                400,
                "invalid_command_job_rerun_request",
                "requestId 已用于不同的重新运行请求。",
            )
        return existing

    async def append_command_job_output(self, job_id: str, chunk: str) -> None:
        delivery: JsonObject | None = None
        async with self._store.transaction():
            job = self._require_job(job_id)
            end = cast(int, job.get("output_end_offset", 0)) + len(chunk)
            self._append_output(job, chunk, end)
            self._write_job(job)
            delivery = self._append_job_delivery(
                "command_job_output",
                {
                    "job": job,
                    "output": chunk,
                    "output_cursor": end,
                    "truncated": bool(job.get("output_truncated", False)),
                },
            )
        if delivery is not None:
            self._job_broker.publish(delivery)

    async def reconcile_runtime(self) -> None:
        deliveries: list[JsonObject] = []
        async with self._store.transaction():
            try:
                ToolAuditLedger(self._store).ensure_index()
            except (OSError, RuntimeError, ValidationError, ValueError):
                logger.warning("工具审计索引恢复失败，查询将暂时不可用。")
            runs = self._store.read_items(RUNS_INDEX)
            jobs = self._store.read_items(JOBS_INDEX)
            active_runs = [
                item for item in runs if item.get("status") in ACTIVE_RUN_STATUSES
            ]
            active_jobs = [item for item in jobs if item.get("status") == "running"]
        if not active_runs and not active_jobs:
            return
        try:
            health = (
                await self._ai_client.get_runtime_health() if self._ai_client else None
            )
        except AiServiceError:
            health = None
        async with self._store.transaction():
            runs = self._store.read_items(RUNS_INDEX)
            jobs = self._store.read_items(JOBS_INDEX)
            timestamp = now_ms()
            if not health:
                active_job_ids = {
                    cast(str, item["id"])
                    for item in jobs
                    if item.get("status") == "running"
                }
                self._interrupt_active(
                    runs, jobs, "AI 运行时不可用，活动任务已标记为中断。"
                )
                for item in jobs:
                    if item.get("id") in active_job_ids:
                        self._refresh_job_projection(item)
                        deliveries.append(
                            self._append_job_delivery(
                                "command_job_status", {"job": item}
                            )
                        )
            else:
                known_runs = set(self._string_list(health.get("activeRunIds")))
                known_jobs = set(self._string_list(health.get("activeJobIds")))
                for item in runs:
                    if item.get("status") in ACTIVE_RUN_STATUSES and (
                        (
                            item.get("id") not in known_runs
                            and item.get("id") not in self._store.active_agent_streams
                        )
                        or (
                            item.get("runtime_instance_id") is not None
                            and (
                                item.get("runtime_instance_id"),
                                item.get("runtime_epoch"),
                            )
                            != (
                                health.get("runtimeInstanceId"),
                                health.get("runtimeEpoch"),
                            )
                        )
                    ):
                        self._finish_record(
                            item, "interrupted", timestamp, "AI 运行时未找到活动 run。"
                        )
                for item in jobs:
                    if (
                        item.get("status") == "running"
                        and item.get("id") not in known_jobs
                    ):
                        self._finish_record(
                            item, "interrupted", timestamp, "AI 运行时未找到活动命令。"
                        )
                        self._refresh_job_projection(item)
                        deliveries.append(
                            self._append_job_delivery(
                                "command_job_status", {"job": item}
                            )
                        )
                self._store.write_json(RUNTIME_STATE, health)
            self._store.write_items(RUNS_INDEX, runs)
            self._store.write_items(JOBS_INDEX, jobs)
        for delivery in deliveries:
            self._job_broker.publish(delivery)

    async def create_agent_run_record(
        self,
        conversation_id: str,
        *,
        model: str,
        trigger_message_id: str | None = None,
        trigger_message_text: str | None = None,
        run_id: UUID | None = None,
        input_protocol: bool = False,
        team_tree: bool = False,
        team_source_rules: list[JsonObject] | None = None,
        follow_up_message_id: str | None = None,
        option: JsonObject | None = None,
    ) -> UUID:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            workspace_path = cast(str | None, conversation.get("workspace_path"))
            run_id = run_id or uuid4()
            timestamp = now_ms()
            if any(
                r["state"] == "applying"
                and (
                    (workspace_path and r.get("workspace_path") == workspace_path)
                    or (
                        r["conversation_id"] == conversation_id
                        and r.get("mode") in REWIND_HISTORY_MODES
                    )
                )
                for r in self._store.read_items(RESTORES)
            ):
                raise ApiError(409, "turn_restore_conflict", "此工作区正在恢复回合。")
            if option is not None:
                from app.services.run_options import RunOptions, execution_step

                options = RunOptions(self._store, conversation_id)
                claimed = options.claim_in_transaction(option, run_id)
                project = options.prior_project_snapshot(claimed)
                file_step = (
                    execution_step(claimed, claimed["turns_used"]).get("path")
                    if claimed["auto_continue"]
                    else None
                )
            else:
                claimed = None
                project = None
                file_step = None
            if follow_up_message_id is not None and any(
                old.get("conversation_id") == conversation_id
                and old.get("follow_up_message_id") == follow_up_message_id
                for old in self._store.read_items(RUNS_INDEX)
            ):
                raise ApiError(
                    409, "agent_input_conflict", "这条补充已经启动了后续回合。"
                )
            record: JsonObject = {
                **(
                    {
                        "project_check_keys": {
                            key: v["commandKey"] for key, v in project["checks"].items()
                        },
                        "project_check_exits": {
                            key: v["expectedExitCode"]
                            for key, v in project["checks"].items()
                        },
                        "project_seen_manifest": project["seenManifest"],
                    }
                    if project is not None
                    else {}
                ),
                **(
                    {
                        "run_options_id": claimed["id"],
                        "project_checks_enabled": claimed["project_checks"],
                        "read_only_subtasks": claimed.get("read_only_subtasks", False),
                        "team_mode": claimed.get("team_mode"),
                        "team_projects": claimed.get("team_projects", []),
                        "continue_subtask_id": claimed.get("continue_subtask_id"),
                        "managed_goal_scope": (
                            "final"
                            if claimed["auto_continue"]
                            and claimed["turns_used"] == len(claimed["steps"])
                            else "step" if claimed["auto_continue"] else None
                        ),
                        "managed_goal_id": claimed["goal_id"],
                        **({"goal_file_path": file_step} if file_step else {}),
                    }
                    if claimed is not None
                    else {}
                ),
                **(
                    {"follow_up_message_id": follow_up_message_id}
                    if follow_up_message_id
                    else {}
                ),
                **({"input_protocol": 1} if input_protocol else {}),
                **(
                    {"team_tree": True, "team_source_rules": team_source_rules or []}
                    if team_tree
                    else {}
                ),
                "id": str(run_id),
                "conversation_id": conversation_id,
                "trigger_message_id": self._persisted_trigger_message_id(
                    conversation_id, trigger_message_id
                ),
                "status": "running",
                "workspace_path": workspace_path,
                "workspace_platform": conversation.get("workspace_platform", "macos"),
                "tool_approval_mode": conversation.get("tool_approval_mode", "ask"),
                "model": model,
                "runtime_instance_id": None,
                "runtime_epoch": None,
                "failure_reason": None,
                "interrupted_reason": None,
                "created_at": timestamp,
                "updated_at": timestamp,
                "started_at": timestamp,
                "finished_at": None,
            }
            records = self._store.read_items(RUNS_INDEX)
            if (
                trigger_message_id
                and trigger_message_text is not None
                and (claimed is None or claimed["turns_used"] <= 1)
            ):
                anchor_start(
                    self._store,
                    record,
                    records,
                    trigger_message_id,
                    trigger_message_text,
                )
            records.append(record)
            self._store.write_items(RUNS_INDEX, records)
            self._append_run_event(record)
            return run_id

    async def conversation_workspace_id(self, conversation_id: str) -> str:
        """返回可用于显式 Skill 选择的稳定 workspace id。"""
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            workspace_id = conversation.get("workspace_id")
            if not isinstance(workspace_id, str) or not workspace_id:
                raise ApiError(400, "skill_invalid", "请先为会话绑定可用工作区。")
            workspace = self._find(
                self._store.read_items(WORKSPACES_INDEX), workspace_id
            )
            if workspace is None or workspace.get("missing") is True:
                raise ApiError(400, "skill_invalid", "会话绑定的工作区当前不可用。")
            if workspace.get("access_status") in {"missing", "denied", "partial"}:
                raise ApiError(400, "skill_invalid", "会话绑定的工作区当前不可用。")
            return workspace_id

    async def create_command_job_record(
        self,
        conversation_id: str,
        *,
        job_id: str,
        command: str,
        cwd: str,
        run_id: UUID | None = None,
        run_in_background: bool = True,
    ) -> None:
        async with self._store.transaction():
            self._require_conversation(conversation_id)
            records = self._store.read_items(JOBS_INDEX)
            if self._find(records, job_id) is not None:
                return
            timestamp = now_ms()
            records.append(
                self._new_job(
                    conversation_id,
                    job_id,
                    command,
                    cwd,
                    run_id,
                    run_in_background,
                    timestamp,
                )
            )
            self._store.write_items(JOBS_INDEX, records)

    async def apply_ai_sse_event(
        self,
        event: str,
        payload: dict[str, Any],
        *,
        default_run_id: UUID | None = None,
        default_conversation_id: str | None = None,
    ) -> dict[str, Any]:
        delivery: JsonObject | None = None
        async with self._store.transaction():
            data = dict(payload)
            run_id = self._read_uuid(data.get("runId")) or default_run_id
            conversation_id = (
                self._read_string(data.get("conversationId")) or default_conversation_id
            )
            if run_id is not None:
                data.setdefault("runId", str(run_id))
            if conversation_id is not None:
                data.setdefault("conversationId", conversation_id)
            if event == "message":
                kind = self._read_string(data.get("kind"))
                project_revision = self._read_int(data.get("projectEffectRevision"))
                if kind in PRIVATE_FILE_CHANGE_KINDS | PUBLIC_FILE_CHANGE_KINDS:
                    raise FileChangeApiError(
                        503,
                        "file_change_persistence_failed",
                        "文件变更事件必须经过持久化处理后再转发。",
                    )
                if kind in PUBLIC_TOOL_EVENT_KINDS:
                    if kind == "tool_call_done" and run_id is not None:
                        self._bind_command_result(data, run_id)
                    data = strip_public_tool_event(data)
                applied = self._apply_message_event(
                    data, run_id, conversation_id, project_revision=project_revision
                )
                if kind in {
                    "command_job_started",
                    "command_job_output",
                    "command_job_status",
                }:
                    if applied is not None:
                        delivery = self._append_job_delivery(kind, applied)
                        data = dict(delivery)
                    else:
                        data = self._safe_command_event(kind, data)
            elif event == "done":
                status = self._read_string(data.get("status"))
                if status in {"waiting_approval", "waiting_host"}:
                    self._update_run(run_id, status)
                elif status == "goal_waiting_confirmation":
                    self._update_run(run_id, "waiting_host")
                    data["status"] = "waiting_host"
                elif status in ("failed", "cancelled", "interrupted"):
                    self._finish_run(run_id, status, "AI 运行未完成。")
                elif status in {"completed", "plan_ready"} or (
                    status is None
                    and "status" not in data
                    and "loop" not in data
                    and (
                        run_id is None
                        or self._find(self._store.read_items(RUNS_INDEX), str(run_id))
                        is None
                        or self._require_run(run_id).get("runtime_instance_id") is None
                    )
                ):
                    self._finish_run(run_id, "completed")
                else:
                    raise ApiError(502, "agent_protocol_invalid", "运行终态无效。")
            elif event == "error":
                self._finish_run(
                    run_id,
                    "failed",
                    self._read_string(data.get("message")) or "AI 运行失败。",
                )
            elif event == "abort":
                self._finish_run(run_id, "cancelled")
        if delivery is not None:
            self._job_broker.publish(delivery)
        return data

    async def process_ai_sse_event(
        self,
        event: str,
        payload: dict[str, Any],
        *,
        default_run_id: UUID | None = None,
        default_conversation_id: str | None = None,
    ) -> list[tuple[str, dict[str, Any]]]:
        data = dict(payload)
        if event != "message":
            return [
                (
                    event,
                    await self.apply_ai_sse_event(
                        event,
                        data,
                        default_run_id=default_run_id,
                        default_conversation_id=default_conversation_id,
                    ),
                )
            ]
        kind = self._read_string(data.get("kind"))
        if kind in PUBLIC_FILE_CHANGE_KINDS:
            raise FileChangeApiError(
                503,
                "file_change_persistence_failed",
                "AI 编排服务不得直接生成公开文件变更事件。",
            )
        if kind not in PRIVATE_FILE_CHANGE_KINDS:
            return [
                (
                    event,
                    await self.apply_ai_sse_event(
                        event,
                        data,
                        default_run_id=default_run_id,
                        default_conversation_id=default_conversation_id,
                    ),
                )
            ]
        if self._ai_client is None:
            raise FileChangeApiError(
                503,
                "file_change_persistence_failed",
                "AI 文件快照客户端不可用。",
            )
        try:
            private_event = parse_private_file_change_event(data)
            workspace_id = await self._file_change_workspace_id(private_event)
            public_payloads = await FileChangeLedger(self._store).ingest_private_event(
                data,
                workspace_id=workspace_id,
                ai_client=self._ai_client,
            )
            return [("message", item) for item in public_payloads]
        except (
            ValidationError,
            AiServiceError,
            FileChangeApiError,
            OSError,
            RuntimeError,
        ) as error:
            logger.warning(
                "文件变更持久化失败，run=%s kind=%s",
                data.get("runId"),
                kind,
            )
            raise FileChangeApiError(
                503,
                "file_change_persistence_failed",
                "文件变更持久化失败，需要恢复服务状态。",
            ) from error

    async def _file_change_workspace_id(self, event: Any) -> str:
        async with self._store.transaction():
            run = self._find(self._store.read_items(RUNS_INDEX), str(event.run_id))
            if run is None:
                raise FileChangeApiError(
                    404,
                    "agent_run_not_found",
                    "Agent 运行记录不存在。",
                )
            if run.get("conversation_id") != event.conversation_id:
                raise FileChangeApiError(
                    409,
                    "file_change_event_conflict",
                    "文件变更事件不属于该 Agent 运行。",
                )
            if event.project_id:
                grant = self._team_mutation_grant(
                    run,
                    event.project_id,
                    verify_permissions=event.kind == "_file_change_prepare",
                )
                tool_hash = hashlib.sha256(event.tool_call_id.encode()).hexdigest()
                approved = any(
                    approval.get("run_id") == str(event.run_id)
                    and approval.get("team_project_id") == event.project_id
                    and approval.get("tool_call_hash") == tool_hash
                    and approval.get("status") == "approved"
                    and approval.get("decision_scope") == "once"
                    and approval.get("args", {}).get("relativePath")
                    == event.relative_path
                    for approval in self._store.read_items(APPROVALS_INDEX)
                )
                if not approved or event.tool_name != "write_file":
                    raise FileChangeApiError(
                        409,
                        "file_change_event_conflict",
                        "跨项目改动缺少本次合入审批。",
                    )
                await asyncio.to_thread(
                    FileChangeService(self._store).validate_ingest_path,
                    {**run, "workspace_path": grant["workspacePath"]},
                    event.relative_path,
                )
                return cast(str, grant["workspaceId"])
            workspace_path = run.get("workspace_path")
            if not isinstance(workspace_path, str) or not workspace_path:
                raise FileChangeApiError(
                    503,
                    "file_change_recovery_required",
                    "Agent 运行缺少工作区快照。",
                )
            workspace_hash = hashlib.sha256(workspace_path.encode()).hexdigest()[:16]
            workspace_id = f"ws_{workspace_hash}"
            workspace = self._find(
                self._store.read_items(WORKSPACES_INDEX),
                workspace_id,
            )
            if workspace is None or workspace.get("path") != workspace_path:
                raise FileChangeApiError(
                    503,
                    "file_change_recovery_required",
                    "Agent 运行工作区记录不可用。",
                )
            await asyncio.to_thread(
                FileChangeService(self._store).validate_ingest_path,
                run,
                event.relative_path,
            )
            return workspace_id

    def _team_mutation_grant(
        self, run: JsonObject, project_id: str, *, verify_permissions: bool
    ) -> JsonObject:
        from app.services.team_projects import verify_project

        grant = next(
            (
                project
                for project in run.get("team_projects", [])
                if project["projectId"] == project_id
            ),
            None,
        )
        if not grant or run.get("team_mode") != "write" or run.get("parent_run_id"):
            raise FileChangeApiError(
                409, "file_change_event_conflict", "该项目没有本回合的编辑授权。"
            )
        try:
            if verify_permissions:
                source = self._require_conversation(run["conversation_id"])
                if (
                    source.get("workspace_path") != run["workspace_path"]
                    or source.get("tool_approval_mode", "ask")
                    != run["tool_approval_mode"]
                    or self._runtime_permission_rule_payloads(
                        run["conversation_id"], source
                    )
                    != run.get("team_source_rules")
                ):
                    raise ApiError(
                        409,
                        "agent_team_scope_conflict",
                        "源工作区权限已变化，请重新委派。",
                    )
            verify_project(self._store, grant, permissions=verify_permissions)
        except ApiError as error:
            raise FileChangeApiError(
                409, "file_change_event_conflict", error.message
            ) from error
        return cast(JsonObject, grant)

    async def mark_run_failed(self, run_id: UUID | None, reason: str) -> None:
        await mark_run_terminal_in_store(self._store, run_id, "failed", reason=reason)

    async def mark_run_cancelled(self, run_id: UUID | None) -> None:
        await mark_run_terminal_in_store(self._store, run_id, "cancelled")

    def _apply_message_event(
        self,
        payload: dict[str, Any],
        run_id: UUID | None,
        conversation_id: str | None,
        *,
        project_revision: int | None = None,
    ) -> JsonObject | None:
        kind = self._read_string(payload.get("kind"))
        if kind in {"tool_call_started", "tool_call_done"}:
            self._append_tool_audit(payload, run_id, conversation_id, kind)
        if kind == "tool_call_started" and run_id is not None:
            runs = self._store.read_items(RUNS_INDEX)
            run = self._find(runs, str(run_id))
            if run is not None:
                tool_call_id = self._read_string(payload.get("toolCallId"))
                run["current_tool_call_hash"] = (
                    hashlib.sha256(tool_call_id.encode()).hexdigest()
                    if tool_call_id
                    else None
                )
                if (
                    run.get("project_checks_enabled")
                    and project_revision is not None
                    and tool_call_id
                    and payload.get("toolName") == "bash"
                ):
                    revisions = run.setdefault("project_call_revisions", {})
                    revisions.setdefault(
                        run["current_tool_call_hash"], project_revision
                    )
                self._store.write_items(RUNS_INDEX, runs)
        if kind == "run_status":
            status = self._read_string(payload.get("status"))
            if status in TERMINAL_RUN_STATUSES and status != "completed":
                self._finish_run(run_id, status)
            elif status in ACTIVE_RUN_STATUSES:
                self._update_run(run_id, status, payload)
        elif kind == "approval_requested":
            self._upsert_approval(payload, run_id, conversation_id)
            self._update_run(run_id, "waiting_approval")
        elif kind == "approval_resolved":
            self._resolve_approval_event(payload, run_id)
        elif kind == "command_job_started":
            return self._upsert_job(payload, run_id, conversation_id)
        elif kind == "command_job_output":
            return self._apply_output_event(payload)
        elif kind == "command_job_status":
            return self._apply_job_status(payload)
        return None

    def _bind_command_result(self, payload: dict[str, Any], run_id: UUID) -> None:
        if payload.get("toolName") in {"bash", "wait", "bash_output", "kill_shell"}:
            result = self._read_dict(payload.get("result"))
            job_id = self._read_string(result.get("jobId"))
            call_id = self._read_string(payload.get("toolCallId"))
            if job_id is not None and call_id is not None:
                jobs = self._store.read_items(JOBS_INDEX)
                job = self._find(jobs, job_id)
                run = self._find(self._store.read_items(RUNS_INDEX), str(run_id))
                if (
                    job is not None
                    and run is not None
                    and (
                        job.get("run_id") == str(run_id)
                        or (
                            payload.get("toolName") != "bash"
                            and job.get("conversation_id") == run.get("conversation_id")
                        )
                    )
                ):
                    checks = self._string_list(job.get("verification_calls"))
                    call_hash = (
                        f"{run_id}:" + hashlib.sha256(call_id.encode()).hexdigest()
                    )
                    if call_hash not in checks and len(checks) < 128:
                        job["verification_calls"] = [*checks, call_hash]
                        self._store.write_items(JOBS_INDEX, jobs)

    def _upsert_approval(
        self, payload: dict[str, Any], run_id: UUID | None, conversation_id: str | None
    ) -> None:
        approval_id = self._read_uuid(payload.get("approvalId")) or self._read_uuid(
            payload.get("id")
        )
        if approval_id is None or run_id is None or conversation_id is None:
            return
        records = self._store.read_items(APPROVALS_INDEX)
        if self._find(records, str(approval_id)) is not None:
            return
        run = self._find(self._store.read_items(RUNS_INDEX), str(run_id))
        records.append(
            {
                "id": str(approval_id),
                "run_id": str(run_id),
                "conversation_id": conversation_id,
                "tool_name": self._read_string(payload.get("toolName")) or "bash",
                "tool_call_hash": run.get("current_tool_call_hash") if run else None,
                "subject": self._read_string(payload.get("subject")) or "",
                "args": self._read_dict(payload.get("args")),
                "status": "pending",
                "decision_scope": None,
                "approval_scope": (
                    "once" if payload.get("approvalScope") == "once" else None
                ),
                "team_project_id": self._read_string(payload.get("teamProjectId")),
                "reason": None,
                "created_at": now_ms(),
                "resolved_at": None,
            }
        )
        self._store.write_items(APPROVALS_INDEX, records)
        self._append_approval_event(records[-1])

    def _resolve_approval_event(
        self, payload: dict[str, Any], run_id: UUID | None
    ) -> None:
        approval_id = self._read_uuid(payload.get("approvalId")) or self._read_uuid(
            payload.get("id")
        )
        decision = self._read_string(payload.get("decision")) or self._read_string(
            payload.get("status")
        )
        if approval_id is None or decision not in ("approved", "denied", "expired"):
            return
        records = self._store.read_items(APPROVALS_INDEX)
        approval = self._find(records, str(approval_id))
        if approval is not None and approval.get("status") == "pending":
            approval.update(
                {
                    "status": decision,
                    "decision_scope": self._read_string(payload.get("decisionScope")),
                    "reason": self._read_string(payload.get("reason")),
                    "resolved_at": now_ms(),
                }
            )
            self._store.write_items(APPROVALS_INDEX, records)
            self._append_approval_event(approval)
            run = (
                self._find(self._store.read_items(RUNS_INDEX), str(run_id))
                if run_id is not None
                else None
            )
            if decision == "approved" and run is not None:
                self._upsert_rule_from_approval(
                    approval,
                    run,
                    self._read_string(payload.get("decisionScope")),
                )
            self._append_approval_audit(approval, run)
        if decision == "approved":
            self._update_run(run_id, "running")
        elif decision == "denied":
            self._finish_run(run_id, "cancelled")

    def _upsert_job(
        self, payload: dict[str, Any], run_id: UUID | None, conversation_id: str | None
    ) -> JsonObject | None:
        job_id = self._job_id(payload)
        if job_id is None or conversation_id is None:
            return None
        records = self._store.read_items(JOBS_INDEX)
        job = self._find(records, job_id)
        started_already_delivered = bool(
            job is not None and job.get("public_started", False)
        )
        event_cursor = self._read_int(payload.get("eventCursor"))
        if (
            job is not None
            and event_cursor is not None
            and event_cursor <= cast(int, job.get("ai_output_cursor", 0))
        ):
            return None
        timestamp = now_ms()
        if job is None:
            job = self._new_job(
                conversation_id,
                job_id,
                self._read_string(payload.get("command")) or "",
                self._read_string(payload.get("cwd")) or "",
                self._read_uuid(payload.get("runId")) or run_id,
                bool(payload.get("runInBackground", True)),
                timestamp,
                rerun_request_id=self._read_string(payload.get("requestId")),
                rerun_from_job_id=self._read_string(payload.get("rerunFromJobId")),
            )
            records.append(job)
            run = self._find(self._store.read_items(RUNS_INDEX), str(run_id))
            if run is not None:
                job["tool_call_hash"] = run.get("current_tool_call_hash")
        origin = payload.get("projectOrigin")
        if isinstance(origin, dict) and job["run_id"] == str(run_id):
            origin_call = self._read_string(origin.get("toolCallId"))
            origin_revision = self._read_int(origin.get("effectRevision"))
            if origin_call and origin_revision is not None and origin_revision >= 0:
                job.setdefault(
                    "project_origin",
                    {
                        "call_hash": hashlib.sha256(origin_call.encode()).hexdigest(),
                        "effect_revision": origin_revision,
                    },
                )
        job.update(
            {
                "pid": self._read_int(payload.get("pid")),
                "process_group_id": self._read_int(payload.get("processGroupId")),
                "runtime_instance_id": self._read_string(
                    payload.get("runtimeInstanceId")
                ),
                "runtime_epoch": self._read_int(payload.get("runtimeEpoch")),
                "updated_at": timestamp,
            }
        )
        self._set_event_cursor(job, event_cursor)
        self._clear_source_rerun_pending(job, records)
        self._refresh_job_projection(job)
        self._store.write_items(JOBS_INDEX, records)
        return None if started_already_delivered else {"job": job}

    def _apply_output_event(self, payload: dict[str, Any]) -> JsonObject | None:
        job_id, output = self._job_id(payload), self._read_string(payload.get("output"))
        if job_id is None or output is None:
            return None
        job = self._require_job(job_id)
        current_end = cast(int, job.get("output_end_offset", 0))
        event_cursor = self._read_int(payload.get("eventCursor"))
        if event_cursor is not None and event_cursor <= cast(
            int, job.get("ai_output_cursor", 0)
        ):
            return None
        output_start = self._read_int(payload.get("outputStartOffset"))
        output_end = (
            self._read_int(payload.get("outputEndOffset"))
            or self._read_int(payload.get("outputCursor"))
            or self._read_int(payload.get("cursor"))
        )
        if output_end is not None and output_end <= current_end:
            self._set_event_cursor(job, event_cursor)
            self._write_job(job)
            return None
        if output_start is not None and output_end is not None:
            if output_start < current_end:
                output = output[current_end - output_start :]
            new_end = output_end
        else:
            new_end = current_end + len(output)
        self._append_output(job, output, new_end)
        self._set_event_cursor(job, event_cursor)
        self._write_job(job)
        return {
            "job": job,
            "output": output,
            "output_cursor": new_end,
            "truncated": bool(job.get("output_truncated", False)),
        }

    def _apply_job_status(self, payload: dict[str, Any]) -> JsonObject | None:
        job_id, status = self._job_id(payload), self._read_string(payload.get("status"))
        if job_id is None or status not in ("running", *TERMINAL_JOB_STATUSES):
            return None
        job = self._require_job(job_id)
        status_already_delivered = job.get("public_status") == status
        event_cursor = self._read_int(payload.get("eventCursor"))
        if event_cursor is not None and event_cursor <= cast(
            int, job.get("ai_output_cursor", 0)
        ):
            return None
        timestamp = now_ms()
        job.update(
            {
                "status": status,
                "exit_code": self._read_int(payload.get("exitCode")),
                "runtime_instance_id": self._read_string(
                    payload.get("runtimeInstanceId")
                ),
                "runtime_epoch": self._read_int(payload.get("runtimeEpoch")),
                "interrupted_reason": self._read_string(
                    payload.get("interruptedReason")
                ),
                "updated_at": timestamp,
            }
        )
        self._set_event_cursor(job, event_cursor)
        if status in TERMINAL_JOB_STATUSES:
            job["finished_at"] = timestamp
        self._refresh_job_projection(job)
        self._write_job(job)
        return None if status_already_delivered else {"job": job}

    def _append_job_delivery(
        self,
        kind: str,
        applied: JsonObject,
    ) -> JsonObject:
        job = cast(JsonObject, applied["job"])
        records = self._store.read_jsonl(JOB_EVENTS)
        cursor = self._next_job_event_cursor(records)
        if kind == "command_job_output":
            delivery: JsonObject = {
                "kind": kind,
                "conversationId": job["conversation_id"],
                "jobId": job["id"],
                "eventCursor": cursor,
                "job": None,
                "output": cast(str, applied.get("output", "")),
                "outputCursor": cast(int, applied.get("output_cursor", 0)),
                "truncated": bool(applied.get("truncated", False)),
            }
        else:
            delivery = {
                "kind": kind,
                "conversationId": job["conversation_id"],
                "jobId": job["id"],
                "eventCursor": cursor,
                "job": self._job_out(job).model_dump(by_alias=True, mode="json"),
                "output": "",
                "outputCursor": cast(int, job.get("output_end_offset", 0)),
                "truncated": bool(job.get("output_truncated", False)),
            }
        records.append(delivery)
        self._store._rewrite_jsonl(JOB_EVENTS, self._bounded_job_events(records))
        job["public_event_cursor"] = cursor
        if kind == "command_job_started":
            job["public_started"] = True
        elif kind == "command_job_status":
            job["public_status"] = job.get("status")
        self._write_job(job)
        return delivery

    def _safe_command_event(self, kind: str, payload: JsonObject) -> JsonObject:
        job_id = self._job_id(payload)
        job = self._find(
            self._store.read_items(JOBS_INDEX),
            job_id or "",
        )
        conversation_id = (
            cast(str, job.get("conversation_id"))
            if job is not None
            else self._read_string(payload.get("conversationId")) or ""
        )
        event_cursor = (
            cast(int, job.get("public_event_cursor", 0)) if job is not None else 0
        )
        return {
            "kind": kind,
            "conversationId": conversation_id,
            "jobId": job_id or "",
            "eventCursor": event_cursor,
            "job": (
                self._job_out(job).model_dump(by_alias=True, mode="json")
                if job is not None and kind != "command_job_output"
                else None
            ),
            "output": "",
            "outputCursor": (
                cast(int, job.get("output_end_offset", 0)) if job is not None else 0
            ),
            "truncated": bool(job.get("output_truncated", False)) if job else False,
        }

    def _next_job_event_cursor(self, records: list[JsonObject]) -> int:
        event_max = max(
            (cast(int, item.get("eventCursor", 0)) for item in records),
            default=0,
        )
        job_max = max(
            (
                cast(int, item.get("public_event_cursor", 0))
                for item in self._store.read_items(JOBS_INDEX)
            ),
            default=0,
        )
        return max(event_max, job_max) + 1

    @staticmethod
    def _bounded_job_events(records: list[JsonObject]) -> list[JsonObject]:
        sizes = [
            len(
                json.dumps(
                    item,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            )
            + 1
            for item in records
        ]
        total = sum(sizes)
        start = 0
        while start < len(records) and (
            len(records) - start > JOB_EVENT_MAX_COUNT or total > JOB_EVENT_MAX_BYTES
        ):
            total -= sizes[start]
            start += 1
        return records[start:]

    def _clear_source_rerun_pending(
        self,
        job: JsonObject,
        records: list[JsonObject] | None = None,
    ) -> None:
        request_id = job.get("rerun_request_id")
        source_id = job.get("rerun_from_job_id")
        if not isinstance(request_id, str) or not isinstance(source_id, str):
            return
        jobs = records if records is not None else self._store.read_items(JOBS_INDEX)
        source = self._find(jobs, source_id)
        if source is not None and source.get("rerun_pending_request_id") == request_id:
            source.pop("rerun_pending_request_id", None)
            source.pop("rerun_pending_at", None)
            self._refresh_job_projection(source)
            if records is None:
                self._store.write_items(JOBS_INDEX, jobs)

    def _append_output(self, job: JsonObject, output: str, new_end: int) -> None:
        job_id = cast(str, job["id"])
        records = self._store.read_jsonl(self._output_relative(job_id))
        if output:
            records.append(
                {"output": output, "endOffset": new_end, "createdAt": now_ms()}
            )
        total_bytes = sum(
            len(cast(str, item.get("output", "")).encode("utf-8")) for item in records
        )
        truncated = bool(job.get("output_truncated", False))
        while records and total_bytes > OUTPUT_BUFFER_LIMIT:
            first = cast(str, records[0].get("output", ""))
            first_bytes = first.encode("utf-8")
            overflow = total_bytes - OUTPUT_BUFFER_LIMIT
            if overflow < len(first_bytes):
                trimmed = first_bytes[overflow:].decode("utf-8", errors="ignore")
                records[0]["output"] = trimmed
                total_bytes -= len(first_bytes) - len(trimmed.encode("utf-8"))
                truncated = True
                break
            records.pop(0)
            total_bytes -= len(first_bytes)
            truncated = True
        self._store._rewrite_jsonl(self._output_relative(job_id), records)
        retained_characters = sum(
            len(cast(str, item.get("output", ""))) for item in records
        )
        job.update(
            {
                "output_start_offset": new_end - retained_characters,
                "output_end_offset": new_end,
                "output_truncated": truncated,
                "updated_at": now_ms(),
            }
        )

    def _update_run(
        self, run_id: UUID | None, status: str, payload: dict[str, Any] | None = None
    ) -> None:
        if run_id is None:
            return
        records = self._store.read_items(RUNS_INDEX)
        run = self._find(records, str(run_id))
        if run is None or run.get("status") in TERMINAL_RUN_STATUSES:
            return
        run.update({"status": status, "updated_at": now_ms(), "finished_at": None})
        if payload:
            instance = self._read_string(payload.get("runtimeInstanceId"))
            epoch = self._read_int(payload.get("runtimeEpoch"))
            if run.get("runtime_instance_id") is not None and (
                (instance is not None and instance != run["runtime_instance_id"])
                or (epoch is not None and epoch != run.get("runtime_epoch"))
            ):
                raise ApiError(502, "agent_protocol_invalid", "运行实例不匹配。")
            run["runtime_instance_id"] = self._read_string(
                payload.get("runtimeInstanceId")
            ) or run.get("runtime_instance_id")
            run["runtime_epoch"] = self._read_int(
                payload.get("runtimeEpoch")
            ) or run.get("runtime_epoch")
        self._store.write_items(RUNS_INDEX, records)
        self._append_run_event(run)

    def _finish_run(
        self,
        run_id: UUID | None,
        status: str,
        reason: str | None = None,
        *,
        completion_verified: bool = False,
    ) -> None:
        if run_id is None:
            return
        records = self._store.read_items(RUNS_INDEX)
        run = self._find(records, str(run_id))
        if run is None or run.get("status") in TERMINAL_RUN_STATUSES:
            return
        if (
            run.get("status") in {"waiting_approval", "waiting_host"}
            and status == "completed"
            and not completion_verified
        ):
            return
        timestamp = now_ms()
        run.update(
            {"status": status, "updated_at": timestamp, "finished_at": timestamp}
        )
        if status == "failed":
            run["failure_reason"] = reason
        if status == "interrupted":
            run["interrupted_reason"] = reason
        loop = run.get("loop")
        if isinstance(loop, dict) and (
            loop.get("phase") != "terminal"
            or (
                loop.get("outcome") != status
                and not (
                    status == "failed"
                    and loop.get("outcome") in {"blocked", "budget_exhausted"}
                )
            )
        ):
            loop.update(
                phase="terminal",
                outcome=status,
                revision=loop["revision"] + 1,
                checkpointId=None,
            )
        self._store.write_items(RUNS_INDEX, records)
        self._append_run_event(run)

    def _append_run_event(self, run: JsonObject) -> None:
        self._store.append_jsonl(
            RUN_EVENTS,
            {
                "runId": run.get("id"),
                "status": run.get("status"),
                "at": now_ms(),
            },
        )

    def _append_approval_event(self, approval: JsonObject) -> None:
        self._store.append_jsonl(
            APPROVAL_EVENTS,
            {
                "approvalId": approval.get("id"),
                "runId": approval.get("run_id"),
                "status": approval.get("status"),
                "at": now_ms(),
            },
        )

    def _upsert_rule_from_approval(
        self, approval: JsonObject, run: JsonObject, scope: str | None
    ) -> None:
        if scope not in ("conversation", "workspace"):
            return
        records = self._store.read_items(RULES_INDEX)
        conversation_id = (
            approval.get("conversation_id") if scope == "conversation" else None
        )
        workspace_path = run.get("workspace_path") if scope == "workspace" else None
        conversation = self._find(
            self._store.read_items(CONVERSATIONS_INDEX),
            cast(str, approval.get("conversation_id")),
        )
        workspace_id = (
            conversation.get("workspace_id")
            if scope == "workspace" and conversation is not None
            else None
        )
        key = (
            scope,
            conversation_id,
            workspace_id or workspace_path,
            approval.get("tool_name"),
            approval.get("subject"),
            "literal",
            "allow",
        )
        record = next(
            (
                item
                for item in records
                if (
                    item.get("scope"),
                    item.get("conversation_id"),
                    item.get("workspace_id") or item.get("workspace_path"),
                    item.get("tool_name"),
                    item.get("subject"),
                    item.get("match_type"),
                    item.get("decision"),
                )
                == key
                and item.get("deleted_at") is None
            ),
            None,
        )
        timestamp = now_ms()
        if record is None:
            records.append(
                {
                    "id": str(uuid4()),
                    "conversation_id": conversation_id,
                    "workspace_path": workspace_path,
                    "workspace_id": workspace_id,
                    "scope": scope,
                    "tool_name": approval.get("tool_name"),
                    "subject": approval.get("subject"),
                    "match_type": "literal",
                    "decision": "allow",
                    "created_from": "approval",
                    "created_at": timestamp,
                    "updated_at": timestamp,
                    "deleted_at": None,
                }
            )
        else:
            record["updated_at"] = timestamp
        self._store.write_items(RULES_INDEX, records)

    def _workspace_record(self, conversation: JsonObject) -> JsonObject | None:
        workspace_id = cast(str | None, conversation.get("workspace_id"))
        if workspace_id is None:
            return None
        return self._find(self._store.read_items(WORKSPACES_INDEX), workspace_id)

    def _workspace_out(
        self,
        conversation: JsonObject,
        workspace: JsonObject | None = None,
    ) -> WorkspaceOut:
        workspace_path = cast(str | None, conversation.get("workspace_path"))
        workspace_id = cast(str | None, conversation.get("workspace_id"))
        if workspace_path and workspace_id:
            name = cast(
                str,
                (
                    workspace.get("name", Path(workspace_path).name)
                    if workspace is not None
                    else Path(workspace_path).name
                ),
            )
            folder_id = cast(str, conversation["folder_id"])
            missing = (
                bool(workspace.get("missing", False))
                if workspace is not None
                else not Path(workspace_path).is_dir()
            )
        else:
            workspace_id, name, folder_id, missing = "", "", "", False
        return WorkspaceOut(
            conversationId=cast(str, conversation["id"]),
            workspaceId=workspace_id,
            workspaceName=name,
            folderId=folder_id,
            workspacePath=workspace_path,
            workspacePlatform="macos",
            missing=missing,
            accessStatus=cast(
                WorkspaceAccessStatus,
                (
                    workspace.get("access_status", "unknown")
                    if workspace is not None
                    else "unknown"
                ),
            ),
            runtimeOwner=(workspace.get("runtime_owner") if workspace else None),
            accessCheckedAt=(workspace.get("access_checked_at") if workspace else None),
            accessErrorCode=(workspace.get("access_error_code") if workspace else None),
        )

    async def _save_workspace_access_failure(
        self,
        conversation_id: str,
        workspace_id: str,
        workspace_path: str,
        error: AiServiceError,
    ) -> None:
        await self._save_workspace_access(
            conversation_id,
            workspace_id,
            workspace_path,
            status="unknown",
            runtime_owner=None,
            error_code=error.code,
            message=str(error),
        )

    async def _save_workspace_access(
        self,
        conversation_id: str,
        workspace_id: str,
        workspace_path: str,
        *,
        status: WorkspaceAccessStatus,
        runtime_owner: str | None,
        error_code: str | None,
        message: str | None,
    ) -> WorkspaceAccessOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            if (
                conversation.get("workspace_id") != workspace_id
                or conversation.get("workspace_path") != workspace_path
            ):
                raise ApiError(
                    409,
                    "workspace_changed",
                    "工作区已发生变化，请重新检测。",
                )
            workspaces = self._store.read_items(WORKSPACES_INDEX)
            workspace = self._find(workspaces, workspace_id)
            if workspace is None:
                raise ApiError(409, "workspace_changed", "工作区记录已发生变化。")
            timestamp = now_ms()
            workspace.update(
                {
                    "missing": status == "missing",
                    "access_status": status,
                    "access_error_code": error_code,
                    "access_checked_at": timestamp,
                    "runtime_owner": runtime_owner,
                    "updated_at": timestamp,
                }
            )
            self._store.write_items(WORKSPACES_INDEX, workspaces)
            return WorkspaceAccessOut(
                conversationId=conversation_id,
                workspaceId=workspace_id,
                workspacePath=workspace_path,
                accessStatus=status,
                runtimeOwner=runtime_owner,
                checkedAt=timestamp,
                errorCode=error_code,
                message=message,
            )

    def _append_tool_audit(
        self,
        payload: JsonObject,
        run_id: UUID | None,
        conversation_id: str | None,
        kind: str,
    ) -> None:
        tool_call_id = self._read_string(payload.get("toolCallId"))
        tool_name = self._read_string(payload.get("toolName"))
        if tool_call_id is None or tool_name is None:
            return
        run = (
            self._find(self._store.read_items(RUNS_INDEX), str(run_id))
            if run_id is not None
            else None
        )
        effective_conversation_id = conversation_id or (
            self._read_string(run.get("conversation_id")) if run else None
        )
        conversation = (
            self._find(
                self._store.read_items(CONVERSATIONS_INDEX),
                effective_conversation_id,
            )
            if effective_conversation_id is not None
            else None
        )
        args = payload.get("args")
        result = payload.get("result")
        safe_args = args if isinstance(args, dict) else {}
        safe_result = result if isinstance(result, dict) else {}
        error_code = self._read_string(safe_result.get("code"))
        result_status = self._read_string(safe_result.get("status"))
        has_error = self._read_string(payload.get("error")) is not None
        if kind == "tool_call_started":
            phase, status, decision = "started", "started", None
        elif error_code in {"tool_denied", "path_escape_denied"}:
            phase, status, decision = "done", "denied", "deny"
        elif (
            safe_result.get("ok", True) is False
            or result_status in {"failed", "killed", "interrupted"}
            or has_error
        ):
            phase, status, decision = "done", "failed", "allow"
            error_code = error_code or "tool_execution_failed"
        else:
            phase, status, decision = "done", "succeeded", "allow"
        audit_id = f"{run_id or 'none'}:{tool_call_id}:{phase}"
        ToolAuditLedger(self._store).append(
            {
                "schema_version": 2,
                "id": audit_id,
                "record_type": "tool_execution",
                "event": phase,
                "run_id": str(run_id) if run_id is not None else None,
                "conversation_id": effective_conversation_id,
                "workspace_id": (
                    conversation.get("workspace_id") if conversation else None
                ),
                "approval_id": None,
                "relative_path": self._audit_relative_path(
                    self._read_string(
                        safe_args.get("relativePath") or safe_args.get("path")
                    )
                ),
                "tool_name": tool_name,
                "decision": decision,
                "decision_scope": None,
                "mode": (
                    run.get("tool_approval_mode")
                    if run is not None
                    else (
                        conversation.get("tool_approval_mode", "ask")
                        if conversation
                        else "ask"
                    )
                ),
                "status": status,
                "error_code": error_code,
                "byte_count": (
                    safe_result.get("size")
                    if isinstance(safe_result.get("size"), int)
                    else None
                ),
                "content_sha256": self._read_string(safe_result.get("sha256")),
                "created_at": now_ms(),
            },
        )

    def _append_approval_audit(
        self, approval: JsonObject, run: JsonObject | None
    ) -> None:
        status = self._read_string(approval.get("status"))
        if status not in {"approved", "denied", "expired"}:
            return
        approval_id = self._read_string(approval.get("id"))
        tool_name = self._read_string(approval.get("tool_name"))
        if approval_id is None or tool_name is None:
            return
        conversation_id = self._read_string(approval.get("conversation_id"))
        conversation = (
            self._find(self._store.read_items(CONVERSATIONS_INDEX), conversation_id)
            if conversation_id is not None
            else None
        )
        scope = self._read_string(approval.get("decision_scope")) or "once"
        if scope not in {"once", "conversation", "workspace"}:
            scope = "once"
        subject = self._read_string(approval.get("subject"))
        relative_path = (
            self._audit_relative_path(subject)
            if tool_name in {"read_file", "write_file", "edit_file"}
            else None
        )
        ToolAuditLedger(self._store).append(
            {
                "schema_version": 2,
                "id": f"approval:{approval_id}:{status}",
                "record_type": "approval_decision",
                "event": "approval_resolved",
                "run_id": run.get("id") if run is not None else approval.get("run_id"),
                "conversation_id": conversation_id,
                "workspace_id": (
                    conversation.get("workspace_id")
                    if conversation is not None
                    else None
                ),
                "approval_id": approval_id,
                "relative_path": relative_path,
                "tool_name": tool_name,
                "decision": "allow" if status == "approved" else "deny",
                "decision_scope": scope,
                "mode": (
                    run.get("tool_approval_mode")
                    if run is not None
                    else (
                        conversation.get("tool_approval_mode", "ask")
                        if conversation is not None
                        else "ask"
                    )
                ),
                "status": status,
                "error_code": None,
                "byte_count": None,
                "content_sha256": None,
                "created_at": cast(int, approval.get("resolved_at") or now_ms()),
            }
        )

    @staticmethod
    def _audit_relative_path(value: str | None) -> str | None:
        if value is None:
            return None
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            return None
        return value

    def _canonical_workspace_path(self, value: str) -> str:
        canonical = os.path.realpath(os.path.expanduser(value.strip()))
        path = Path(canonical)
        if (
            not value.strip()
            or not path.exists()
            or not path.is_dir()
            or not os.access(path, os.R_OK)
        ):
            raise ApiError(
                400, "invalid_workspace_path", "工作区路径必须是可读取的现有目录。"
            )
        return canonical

    def _require_conversation(
        self, conversation_id: str, records: list[JsonObject] | None = None
    ) -> JsonObject:
        record = self._find(
            records or self._store.read_items(CONVERSATIONS_INDEX), conversation_id
        )
        if record is None or record.get("deleted_at") is not None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        return record

    def _require_run(
        self, run_id: UUID, records: list[JsonObject] | None = None
    ) -> JsonObject:
        record = self._find(records or self._store.read_items(RUNS_INDEX), str(run_id))
        if record is None:
            raise ApiError(404, "agent_run_not_found", "Agent 运行记录不存在。")
        return record

    def _require_job(self, job_id: str) -> JsonObject:
        record = self._find(self._store.read_items(JOBS_INDEX), job_id)
        if record is None:
            raise ApiError(404, "command_job_not_found", "命令任务不存在。")
        return record

    def _write_job(self, job: JsonObject) -> None:
        records = self._store.read_items(JOBS_INDEX)
        current = self._find(records, cast(str, job["id"]))
        previous_status = current.get("status") if current else None
        if current is None:
            records.append(job)
        elif current is not job:
            current.clear()
            current.update(job)
        self._store.write_items(JOBS_INDEX, records)
        record_context_stage_change(
            self._store,
            str(job["conversation_id"]),
            source=f"command:{job['id']}",
            previous=previous_status,
            current=job.get("status"),
            reason="long_task_finished",
            qualifies=(
                previous_status not in TERMINAL_JOB_STATUSES
                and job.get("status") in TERMINAL_JOB_STATUSES
                and int(job.get("finished_at") or 0)
                - int(job.get("started_at") or job.get("created_at") or 0)
                >= 30_000
            ),
            terminal=job.get("status") in TERMINAL_JOB_STATUSES,
        )

    def _persisted_trigger_message_id(
        self, conversation_id: str, message_id: str | None
    ) -> str | None:
        if message_id is None:
            return None
        safe = self._store.opaque_component(conversation_id)
        for event in self._store.read_jsonl(f"conversations/{safe}/messages.jsonl"):
            message = event.get("message")
            if (
                event.get("op") != "delete"
                and isinstance(message, dict)
                and message.get("id") == message_id
            ):
                return message_id
        return None

    @staticmethod
    def _find(records: list[JsonObject], record_id: str) -> JsonObject | None:
        return next((item for item in records if item.get("id") == record_id), None)

    @staticmethod
    def _new_job(
        conversation_id: str,
        job_id: str,
        command: str,
        cwd: str,
        run_id: UUID | None,
        background: bool,
        timestamp: int,
        *,
        rerun_request_id: str | None = None,
        rerun_from_job_id: str | None = None,
    ) -> JsonObject:
        return {
            "id": job_id,
            "run_id": str(run_id) if run_id else None,
            "conversation_id": conversation_id,
            "command": command,
            "cwd": cwd,
            "pid": None,
            "process_group_id": None,
            "status": "running",
            "exit_code": None,
            "run_in_background": background,
            "output_start_offset": 0,
            "output_end_offset": 0,
            "ai_output_cursor": 0,
            "output_truncated": False,
            "runtime_instance_id": None,
            "runtime_epoch": None,
            "interrupted_reason": None,
            "display_command": AgentRuntimeService._safe_display_command(command),
            "command_preview": AgentRuntimeService._safe_command_preview(command),
            "command_preview_version": COMMAND_PREVIEW_VERSION,
            "cwd_relative": None,
            "can_rerun": False,
            "rerun_block_reason": "任务运行中。",
            "rerun_request_id": rerun_request_id,
            "rerun_from_job_id": rerun_from_job_id,
            "public_event_cursor": 0,
            "created_at": timestamp,
            "updated_at": timestamp,
            "started_at": timestamp,
            "finished_at": None,
        }

    def _rule_out(self, row: JsonObject) -> ToolPermissionRuleOut:
        workspace_id = row.get("workspace_id")
        if workspace_id is None and isinstance(row.get("workspace_path"), str):
            workspace = next(
                (
                    item
                    for item in self._store.read_items(WORKSPACES_INDEX)
                    if item.get("path") == row.get("workspace_path")
                ),
                None,
            )
            workspace_id = workspace.get("id") if workspace is not None else None
        return ToolPermissionRuleOut(
            id=UUID(cast(str, row["id"])),
            conversationId=row.get("conversation_id"),
            workspaceId=workspace_id,
            scope=row["scope"],
            toolName=row["tool_name"],
            subject=row["subject"],
            matchType=row["match_type"],
            decision=row["decision"],
            createdFrom=row["created_from"],
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
        )

    def _matching_rule_rows(
        self, conversation_id: str, conversation: JsonObject
    ) -> list[JsonObject]:
        workspace_id = conversation.get("workspace_id")
        workspace_path = conversation.get("workspace_path")
        return [
            item
            for item in self._store.read_items(RULES_INDEX)
            if item.get("deleted_at") is None
            and (
                item.get("conversation_id") == conversation_id
                or (
                    item.get("scope") == "workspace"
                    and workspace_path is not None
                    and (
                        item.get("workspace_id") == workspace_id
                        or (
                            item.get("workspace_id") is None
                            and item.get("workspace_path") == workspace_path
                        )
                    )
                )
            )
        ]

    def _runtime_permission_rule_payloads(
        self,
        conversation_id: str,
        conversation: JsonObject,
    ) -> list[dict[str, Any]]:
        return [
            {
                "id": item["id"],
                "conversationId": item.get("conversation_id"),
                "workspacePath": item.get("workspace_path"),
                "scope": item["scope"],
                "toolName": item["tool_name"],
                "subject": item["subject"],
                "matchType": item["match_type"],
                "decision": item["decision"],
                "createdFrom": item["created_from"],
            }
            for item in self._matching_rule_rows(conversation_id, conversation)
        ]

    @staticmethod
    def _normalize_tool_audit_filters(
        *,
        conversation_id: str | None,
        tool_name: str | None,
        relative_path: str | None,
        status: str | None,
        mode: str | None,
        created_from: int | None,
        created_to: int | None,
        limit: int,
    ) -> JsonObject:
        normalized_tool = tool_name.strip() if tool_name is not None else None
        normalized_path = relative_path.strip() if relative_path is not None else None
        invalid_path = False
        if normalized_path is not None:
            path = Path(normalized_path)
            invalid_path = (
                not normalized_path
                or path.is_absolute()
                or ".." in path.parts
                or "\\" in normalized_path
            )
            normalized_path = normalized_path.rstrip("/")
        if (
            limit < 1
            or limit > 100
            or (normalized_tool is not None and not 1 <= len(normalized_tool) <= 64)
            or invalid_path
            or status
            not in {
                None,
                "started",
                "succeeded",
                "failed",
                "denied",
                "approved",
                "expired",
            }
            or mode not in {None, "ask", "auto", "yolo"}
            or (created_from is not None and created_from < 0)
            or (created_to is not None and created_to < 0)
            or (
                created_from is not None
                and created_to is not None
                and created_to < created_from
            )
        ):
            raise ApiError(
                400,
                "invalid_tool_audit_filter",
                "工具审计筛选条件无效。",
            )
        return {
            "conversationId": conversation_id,
            "toolName": normalized_tool,
            "relativePath": normalized_path,
            "status": status,
            "mode": mode,
            "createdFrom": created_from,
            "createdTo": created_to,
        }

    @staticmethod
    def _tool_audit_matches(item: JsonObject, filters: JsonObject) -> bool:
        relative_filter = cast(str | None, filters["relativePath"])
        relative_value = item.get("relativePath")
        return (
            (
                filters["conversationId"] is None
                or item.get("conversationId") == filters["conversationId"]
            )
            and (
                filters["toolName"] is None
                or item.get("toolName") == filters["toolName"]
            )
            and (
                relative_filter is None
                or (
                    isinstance(relative_value, str)
                    and (
                        relative_value == relative_filter
                        or relative_value.startswith(f"{relative_filter}/")
                    )
                )
            )
            and (filters["status"] is None or item.get("status") == filters["status"])
            and (filters["mode"] is None or item.get("mode") == filters["mode"])
            and (
                filters["createdFrom"] is None
                or cast(int, item.get("createdAt", -1)) >= filters["createdFrom"]
            )
            and (
                filters["createdTo"] is None
                or cast(int, item.get("createdAt", -1)) <= filters["createdTo"]
            )
        )

    @staticmethod
    def _tool_audit_filter_hash(filters: JsonObject) -> str:
        payload = json.dumps(
            filters,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _encode_tool_audit_cursor(
        *, created_at: int, audit_id: str, filter_hash: str
    ) -> str:
        payload = json.dumps(
            {
                "v": 1,
                "createdAt": created_at,
                "id": audit_id,
                "filterHash": filter_hash,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    @staticmethod
    def _decode_tool_audit_cursor(
        cursor: str | None, filter_hash: str
    ) -> tuple[int, str] | None:
        if cursor is None:
            return None
        try:
            padding = "=" * (-len(cursor) % 4)
            decoded = base64.b64decode(
                cursor + padding,
                altchars=b"-_",
                validate=True,
            )
            payload = json.loads(decoded.decode("utf-8"))
            if (
                not isinstance(payload, dict)
                or set(payload) != {"v", "createdAt", "id", "filterHash"}
                or payload.get("v") != 1
                or not isinstance(payload.get("createdAt"), int)
                or not isinstance(payload.get("id"), str)
                or payload.get("filterHash") != filter_hash
            ):
                raise ValueError("invalid cursor")
            return cast(int, payload["createdAt"]), cast(str, payload["id"])
        except (
            ValueError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            binascii.Error,
        ) as error:
            raise ApiError(
                400,
                "invalid_tool_audit_cursor",
                "工具审计游标无效，请重新加载第一页。",
            ) from error

    @staticmethod
    def _encode_agent_run_cursor(
        *,
        conversation_id: str,
        has_file_changes: bool | None,
        created_at: int,
        run_id: str,
    ) -> str:
        payload = json.dumps(
            {
                "conversationId": conversation_id,
                "hasFileChanges": has_file_changes,
                "createdAt": created_at,
                "id": run_id,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")

    @staticmethod
    def _decode_agent_run_cursor(
        cursor: str | None,
        *,
        conversation_id: str,
        has_file_changes: bool | None,
    ) -> tuple[int, str] | None:
        if cursor is None:
            return None
        try:
            encoded = cursor.encode("ascii")
            decoded = base64.b64decode(
                encoded + b"=" * (-len(encoded) % 4),
                altchars=b"-_",
                validate=True,
            )
            payload = json.loads(decoded.decode("utf-8"))
            if not isinstance(payload, dict) or set(payload) != {
                "conversationId",
                "hasFileChanges",
                "createdAt",
                "id",
            }:
                raise ValueError("游标字段无效。")
            cursor_conversation = payload["conversationId"]
            cursor_filter = payload["hasFileChanges"]
            created_at = payload["createdAt"]
            run_id = payload["id"]
            if (
                not isinstance(cursor_conversation, str)
                or (cursor_filter is not None and type(cursor_filter) is not bool)
                or type(created_at) is not int
                or created_at < 0
                or not isinstance(run_id, str)
                or str(UUID(run_id)) != run_id
                or cursor_conversation != conversation_id
                or cursor_filter != has_file_changes
            ):
                raise ValueError("游标绑定信息无效。")
            return created_at, run_id
        except (
            UnicodeEncodeError,
            UnicodeDecodeError,
            binascii.Error,
            json.JSONDecodeError,
            ValueError,
        ) as error:
            raise ApiError(
                400,
                "invalid_agent_run_cursor",
                "Agent 运行记录游标无效。",
            ) from error

    @staticmethod
    def _conversation_run_out(
        row: JsonObject,
        summary: AgentFileChangeSummaryOut,
        recovery_required: bool,
    ) -> ConversationAgentRunOut:
        anchor = turn_end(row)
        harness_fields: JsonObject = {}
        if anchor is not None:
            harness_fields["turnEnd"] = anchor
        if row.get("finished_at") is not None and (start := row.get("turn_start")):
            harness_fields["turnStartMessageId"] = start["message_id"]
        if row.get("parent_run_id"):
            harness_fields.update(
                parentRunId=row["parent_run_id"],
                inputEnabled=row.get("input_protocol") == 1,
            )
        harness_fields.update(AgentRuntimeService._team_run_fields(row))
        if row.get("subtask_profile"):
            harness_fields.update(
                subtaskProfile=row["subtask_profile"],
                subtaskWritable=row["subtask_writable"],
            )
        return ConversationAgentRunOut(
            **harness_fields,
            id=UUID(cast(str, row["id"])),
            loop=(
                AgentLoopSummaryOut.model_validate(row["loop"])
                if row.get("loop")
                else None
            ),
            conversationId=row["conversation_id"],
            triggerMessageId=row.get("trigger_message_id"),
            status=row["status"],
            hasFileChanges=summary.total > 0 or recovery_required,
            fileChangeSummary=summary,
            fileChangeRecoveryRequired=recovery_required,
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
            finishedAt=row.get("finished_at"),
        )

    def _run_out(self, row: JsonObject) -> AgentRunOut:
        from app.services.run_inputs import RunInputs

        return AgentRunOut(
            **self._team_run_fields(row),
            turnEnd=turn_end(row),
            parentRunId=row.get("parent_run_id"),
            projectChecks=row.get("project_checks"),
            inputs=(
                list(RunInputs(self._store, row["id"]).journal(row).receipts.values())
                if row.get("input_protocol") == 1
                else None
            ),
            id=UUID(cast(str, row["id"])),
            loop=(
                AgentLoopSummaryOut.model_validate(row["loop"])
                if row.get("loop")
                else None
            ),
            conversationId=row["conversation_id"],
            triggerMessageId=row.get("trigger_message_id"),
            status=row["status"],
            workspacePath=row["workspace_path"] or "",
            workspacePlatform=row["workspace_platform"],
            toolApprovalMode=row["tool_approval_mode"],
            model=row["model"],
            runtimeInstanceId=row.get("runtime_instance_id"),
            runtimeEpoch=row.get("runtime_epoch"),
            failureReason=row.get("failure_reason"),
            interruptedReason=row.get("interrupted_reason"),
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
            startedAt=row.get("started_at"),
            finishedAt=row.get("finished_at"),
        )

    @staticmethod
    def _team_run_fields(row: JsonObject) -> JsonObject:
        fields: JsonObject = {}
        if grant := row.get("team_target"):
            fields.update(
                teamProjectId=grant["projectId"], teamProjectTitle=grant["title"]
            )
        if row.get("team_session_id") and row.get("status") == "completed":
            fields["teamSessionId"] = row["team_session_id"]
        return fields

    def _approval_out(self, row: JsonObject) -> ApprovalOut:
        return ApprovalOut(
            id=UUID(cast(str, row["id"])),
            runId=UUID(cast(str, row["run_id"])),
            conversationId=row["conversation_id"],
            toolName=row["tool_name"],
            subject=row["subject"],
            args=row.get("args", {}),
            approvalScope=row.get("approval_scope"),
            teamProjectId=row.get("team_project_id"),
            status=row["status"],
            decisionScope=row.get("decision_scope"),
            reason=row.get("reason"),
            createdAt=row["created_at"],
            resolvedAt=row.get("resolved_at"),
        )

    def _job_out(self, row: JsonObject) -> CommandJobOut:
        self._refresh_job_projection(row)
        started_at = self._read_int(row.get("started_at"))
        finished_at = self._read_int(row.get("finished_at"))
        updated_at = self._read_int(row.get("updated_at"))
        duration_ms = (
            max(0, (finished_at or updated_at or started_at) - started_at)
            if started_at is not None
            else None
        )
        return CommandJobOut(
            id=row["id"],
            runId=UUID(row["run_id"]) if row.get("run_id") else None,
            conversationId=row["conversation_id"],
            displayCommand=row.get("display_command", "命令任务"),
            commandPreview=row.get("command_preview", PROTECTED_COMMAND_PREVIEW),
            cwdRelative=row.get("cwd_relative"),
            status=row["status"],
            exitCode=row.get("exit_code"),
            runInBackground=row["run_in_background"],
            outputStartOffset=row.get("output_start_offset", 0),
            outputEndOffset=row.get("output_end_offset", 0),
            outputTruncated=row.get("output_truncated", False),
            interruptedReason=row.get("interrupted_reason"),
            durationMs=duration_ms,
            canStop=row.get("status") == "running",
            canRerun=bool(row.get("can_rerun", False)),
            rerunBlockReason=row.get("rerun_block_reason"),
            rerunFromJobId=row.get("rerun_from_job_id"),
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
            startedAt=row.get("started_at"),
            finishedAt=row.get("finished_at"),
        )

    def _refresh_job_projection(self, row: JsonObject) -> None:
        command = row.get("command")
        row["display_command"] = self._safe_display_command(
            command if isinstance(command, str) else ""
        )
        preview = row.get("command_preview")
        if (
            row.get("command_preview_version") != COMMAND_PREVIEW_VERSION
            or not isinstance(preview, str)
            or not preview
            or len(preview) > COMMAND_PREVIEW_MAX_LENGTH
        ):
            row["command_preview"] = self._safe_command_preview(
                command if isinstance(command, str) else ""
            )
            row["command_preview_version"] = COMMAND_PREVIEW_VERSION
        conversation = self._find(
            self._store.read_items(CONVERSATIONS_INDEX),
            cast(str, row.get("conversation_id", "")),
        )
        workspace_path = (
            conversation.get("workspace_path") if conversation is not None else None
        )
        cwd = row.get("cwd")
        row["cwd_relative"] = self._relative_cwd(cwd, workspace_path)
        reason = self._job_rerun_block_reason(row, conversation)
        row["can_rerun"] = reason is None
        row["rerun_block_reason"] = reason

    def _job_rerun_block_reason(
        self,
        row: JsonObject,
        conversation: JsonObject | None = None,
        *,
        allowed_pending_request_id: str | None = None,
    ) -> str | None:
        if row.get("status") == "running":
            return "任务仍在运行。"
        if row.get("status") not in TERMINAL_JOB_STATUSES:
            return "任务状态不支持重新运行。"
        pending_request_id = row.get("rerun_pending_request_id")
        if (
            pending_request_id is not None
            and pending_request_id != allowed_pending_request_id
        ):
            return "重新运行请求正在处理中。"
        if not isinstance(row.get("command"), str) or not row["command"]:
            return "任务缺少原始命令信息。"
        if not isinstance(row.get("cwd"), str) or not row["cwd"]:
            return "任务缺少工作目录信息。"
        run_id = row.get("run_id")
        try:
            UUID(run_id) if isinstance(run_id, str) else None
        except ValueError:
            return "任务缺少有效的 Agent 运行信息。"
        if not isinstance(run_id, str):
            return "任务缺少有效的 Agent 运行信息。"
        if conversation is None:
            conversation = self._find(
                self._store.read_items(CONVERSATIONS_INDEX),
                cast(str, row.get("conversation_id", "")),
            )
        if conversation is None or conversation.get("deleted_at") is not None:
            return "任务所属会话不存在。"
        workspace_path = conversation.get("workspace_path")
        if not isinstance(workspace_path, str) or not workspace_path:
            return "会话未绑定工作区。"
        run = self._find(self._store.read_items(RUNS_INDEX), run_id)
        if run is None or run.get("conversation_id") != row.get("conversation_id"):
            return "Agent 运行记录不可用。"
        if run.get("workspace_path") != workspace_path:
            return "会话工作区已发生变化。"
        if self._relative_cwd(row.get("cwd"), workspace_path) is None:
            return "命令工作目录已失效。"
        return None

    @staticmethod
    def _safe_display_command(command: str) -> str:
        try:
            tokens = shlex.split(command, posix=True)
        except ValueError:
            return "命令任务"
        if not tokens:
            return "命令任务"
        executable = Path(tokens[0]).name
        safe_executables = {
            "awk",
            "black",
            "bun",
            "cargo",
            "cat",
            "cmake",
            "deno",
            "find",
            "git",
            "go",
            "gradle",
            "grep",
            "java",
            "javac",
            "ls",
            "make",
            "mvn",
            "mypy",
            "node",
            "npm",
            "pnpm",
            "printf",
            "pytest",
            "python",
            "python3",
            "rg",
            "ruff",
            "sed",
            "swift",
            "uv",
            "xcodebuild",
            "yarn",
        }
        if executable not in safe_executables:
            return "命令任务"
        safe = executable
        safe_subcommands = {
            "build",
            "check",
            "diff",
            "format",
            "lint",
            "list",
            "log",
            "run",
            "status",
            "test",
            "typecheck",
            "version",
        }
        if len(tokens) > 1 and tokens[1] in safe_subcommands:
            safe = f"{safe} {tokens[1]}"
        if len(tokens) > 1 and (len(tokens) > 2 or tokens[1] not in safe_subcommands):
            safe = f"{safe} …"
        return safe

    @classmethod
    def _safe_command_preview(cls, command: str) -> str:
        if (
            not command
            or len(command) > 64 * 1024
            or "\x00" in command
            or "$(`" in command
            or "$(" in command
            or "`" in command
            or "<<" in command
            or re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]", command) is not None
            or re.search(r"(?<!\\)\\\\", command) is not None
            or any(ord(char) < 32 and char not in "\t\r\n" for char in command)
        ):
            return PROTECTED_COMMAND_PREVIEW
        try:
            lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;()<>")
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
        except ValueError:
            return PROTECTED_COMMAND_PREVIEW
        if not tokens:
            return PROTECTED_COMMAND_PREVIEW

        sanitized: list[str] = []
        redact_next = False
        header_next = False
        url_next = False
        for token in tokens:
            if redact_next:
                if token == "=":
                    sanitized.append(token)
                    continue
                sanitized.append("***")
                redact_next = False
                continue
            if header_next:
                sanitized.append(cls._safe_header_preview(token))
                header_next = False
                continue
            if url_next:
                if cls._absolute_path(token):
                    return PROTECTED_COMMAND_PREVIEW
                try:
                    parsed_url = urlsplit(token)
                except ValueError:
                    parsed_url = None
                if (
                    parsed_url is None
                    or parsed_url.scheme.lower() not in {"http", "https"}
                    or not parsed_url.netloc
                ):
                    return PROTECTED_COMMAND_PREVIEW
                sanitized.append(cls._safe_url_preview(token))
                url_next = False
                continue

            try:
                parsed_token = urlsplit(token)
            except ValueError:
                parsed_token = None
            if parsed_token is not None and parsed_token.scheme:
                if parsed_token.scheme.lower() not in {"http", "https"}:
                    return PROTECTED_COMMAND_PREVIEW
                if not parsed_token.netloc:
                    return PROTECTED_COMMAND_PREVIEW
                sanitized.append(cls._safe_url_preview(token))
                continue

            option, separator, value = token.partition("=")
            if separator and cls._absolute_path(value):
                return PROTECTED_COMMAND_PREVIEW
            if separator and option in {
                "-u",
                "--user",
                "--proxy-user",
                "--user-password",
            }:
                sanitized.append(f"{option}=***")
                continue
            if separator and cls._sensitive_name(option):
                sanitized.append(f"{option}=***")
                continue
            assignment = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", token)
            if assignment is not None and cls._sensitive_name(assignment.group(1)):
                sanitized.append(f"{assignment.group(1)}=***")
                continue
            if token in {"-H", "--header"}:
                sanitized.append(token)
                header_next = True
                continue
            if token in {"-u", "--user", "--user-agent-password"}:
                sanitized.append(token)
                redact_next = True
                continue
            if token.startswith("-u") and len(token) > 2:
                sanitized.append("-u***")
                continue
            if token in {"--url", "--endpoint", "--base-url", "--baseUrl"}:
                sanitized.append(token)
                url_next = True
                continue
            if cls._sensitive_name(token):
                sanitized.append(token)
                redact_next = True
                continue
            if cls._absolute_path(token):
                return PROTECTED_COMMAND_PREVIEW
            if cls._looks_like_header(token):
                sanitized.append(cls._safe_header_preview(token))
                continue
            if cls._contains_sensitive_assignment(token) or cls._credential_value(
                token
            ):
                sanitized.append("***")
                continue
            sanitized.append(cls._safe_url_preview(token))

        if redact_next or header_next or url_next:
            return PROTECTED_COMMAND_PREVIEW
        preview = shlex.join(sanitized)
        if not preview:
            return PROTECTED_COMMAND_PREVIEW
        if len(preview) > COMMAND_PREVIEW_MAX_LENGTH:
            preview = preview[: COMMAND_PREVIEW_MAX_LENGTH - 1] + "…"
        return preview

    @staticmethod
    def _sensitive_name(value: str) -> bool:
        normalized = re.sub(r"[^a-z0-9]", "", value.lower().lstrip("-"))
        sensitive_names = {
            "apikey",
            "accesstoken",
            "authtoken",
            "authorization",
            "bearer",
            "clientsecret",
            "cookie",
            "credential",
            "credentials",
            "password",
            "passwd",
            "privatekey",
            "secret",
            "secretkey",
            "sessiontoken",
            "token",
        }
        return normalized in sensitive_names or any(
            normalized.endswith(name)
            for name in {
                "apikey",
                "accesstoken",
                "authtoken",
                "clientsecret",
                "cookie",
                "password",
                "passwd",
                "privatekey",
                "secret",
                "secretkey",
                "sessiontoken",
                "token",
            }
        )

    @classmethod
    def _contains_sensitive_assignment(cls, value: str) -> bool:
        return bool(
            re.search(
                r"(?i)[\"']?(api[-_ ]?key|access[-_ ]?token|authorization|cookie|"
                r"password|passwd|private[-_ ]?key|secret|token)[\"']?\s*[:=]",
                value,
            )
        )

    @staticmethod
    def _credential_value(value: str) -> bool:
        return bool(
            re.fullmatch(r"(?i)(?:sk|pk)-[A-Za-z0-9_-]{12,}", value)
            or re.fullmatch(r"gh[pousr]_[A-Za-z0-9_]{12,}", value)
            or re.fullmatch(r"github_pat_[A-Za-z0-9_]{12,}", value)
            or re.fullmatch(r"AKIA[A-Z0-9]{16}", value)
            or re.fullmatch(
                r"[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
                value,
            )
        )

    @staticmethod
    def _absolute_path(value: str) -> bool:
        return bool(
            value.startswith(("/", "~/", "\\\\", "//"))
            or re.match(r"^[A-Za-z]:[\\/]", value) is not None
        )

    @staticmethod
    def _looks_like_header(value: str) -> bool:
        name, separator, _content = value.partition(":")
        return bool(separator and re.fullmatch(r"[A-Za-z0-9-]+", name))

    @staticmethod
    def _safe_header_preview(value: str) -> str:
        name, separator, _content = value.partition(":")
        if not separator or not re.fullmatch(r"[A-Za-z0-9-]+", name):
            return "***"
        return f"{name}: ***"

    @staticmethod
    def _safe_url_preview(value: str) -> str:
        try:
            parsed = urlsplit(value)
        except ValueError:
            return "***" if "://" in value else value
        if not parsed.scheme or not parsed.netloc:
            return value
        try:
            host = parsed.hostname
            port = parsed.port
        except ValueError:
            return "***"
        if host is None:
            return "***"
        display_host = f"[{host}]" if ":" in host else host
        if port is not None:
            display_host = f"{display_host}:{port}"
        if parsed.username is not None or parsed.password is not None:
            display_host = f"***@{display_host}"
        query = "…" if parsed.query else ""
        fragment = "…" if parsed.fragment else ""
        return urlunsplit((parsed.scheme, display_host, parsed.path, query, fragment))

    @staticmethod
    def _relative_cwd(cwd: Any, workspace_path: Any) -> str | None:
        if not isinstance(cwd, str) or not isinstance(workspace_path, str):
            return None
        canonical_workspace = os.path.realpath(workspace_path)
        canonical_cwd = os.path.realpath(cwd)
        try:
            inside = (
                os.path.commonpath((canonical_workspace, canonical_cwd))
                == canonical_workspace
            )
        except ValueError:
            inside = False
        if (
            not inside
            or not os.path.isdir(canonical_workspace)
            or not os.path.isdir(canonical_cwd)
        ):
            return None
        relative = os.path.relpath(canonical_cwd, canonical_workspace)
        return "." if relative == "." else Path(relative).as_posix()

    @staticmethod
    def _output_relative(job_id: str) -> str:
        safe = LocalStore.opaque_component(job_id)
        return f"agent/command-jobs/output/{safe}.jsonl"

    @staticmethod
    def _read_string(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _read_int(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @staticmethod
    def _read_uuid(value: Any) -> UUID | None:
        try:
            return UUID(value) if isinstance(value, str) else None
        except ValueError:
            return None

    @staticmethod
    def _read_dict(value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _string_list(value: Any) -> list[str]:
        return (
            [item for item in value if isinstance(item, str)]
            if isinstance(value, list)
            else []
        )

    @staticmethod
    def _job_id(payload: dict[str, Any]) -> str | None:
        value = payload.get("jobId") or payload.get("id")
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _set_event_cursor(job: JsonObject, cursor: int | None) -> None:
        if cursor is not None and cursor > cast(int, job.get("ai_output_cursor", 0)):
            job["ai_output_cursor"] = cursor

    async def _resolve_approval_in_runtime(
        self, run_id: UUID, approval_id: UUID, request: ApprovalDecisionIn
    ) -> None:
        if self._ai_client is None:
            return
        try:
            await self._ai_client.resolve_approval(
                run_id=str(run_id),
                approval_id=str(approval_id),
                decision=request.decision,
                decision_scope=request.decision_scope,
                reason=request.reason,
            )
        except AiServiceError as error:
            raise ApiError(
                502, "approval_runtime_failed", "AI 运行时审批失败。"
            ) from error

    async def _kill_runtime_job(self, job_id: str) -> None:
        if self._ai_client is None:
            raise ApiError(503, "ai_service_unavailable", "AI 运行时不可用。")
        try:
            await self._ai_client.kill_command_job(job_id)
        except AiServiceError as error:
            raise ApiError(
                503, "ai_service_unavailable", "AI 运行时不可用，无法终止任务。"
            ) from error

    def _interrupt_active(
        self, runs: list[JsonObject], jobs: list[JsonObject], reason: str
    ) -> None:
        timestamp = now_ms()
        for item in runs:
            if item.get("status") in ACTIVE_RUN_STATUSES:
                self._finish_record(item, "interrupted", timestamp, reason)
        for item in jobs:
            if item.get("status") == "running":
                self._finish_record(item, "interrupted", timestamp, reason)

    @staticmethod
    def _finish_record(
        record: JsonObject, status: str, timestamp: int, reason: str
    ) -> None:
        record.update(
            {
                "status": status,
                "updated_at": timestamp,
                "finished_at": timestamp,
                "interrupted_reason": reason,
            }
        )
        if isinstance(record.get("loop"), dict):
            record["loop"].update(
                phase="terminal",
                outcome=status,
                checkpointId=None,
                revision=record["loop"]["revision"] + 1,
            )


class CommandJobEventSyncer:
    def __init__(self, store: LocalStore, ai_client: AiServiceClient) -> None:
        self._store = store
        self._ai_client = ai_client
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        self._stopping.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def run_forever(self) -> None:
        backoff = 1.0
        while not self._stopping.is_set():
            try:
                await self.run_once()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except (AiServiceError, ValueError, ApiError) as error:
                logger.warning("命令任务事件同步暂时失败：%s", error)
                await self._sleep(backoff)
                backoff = min(backoff * 2, 30.0)

    async def run_once(self) -> None:
        async with self._store.transaction():
            state = self._store.read_json(RUNTIME_STATE, {})
            since = state.get("eventCursor") if isinstance(state, dict) else None
        async for event, payload in iter_sse_events(
            self._ai_client.stream_command_job_events(
                since=str(since) if since is not None else None
            )
        ):
            try:
                await AgentRuntimeService(
                    self._store, self._ai_client
                ).apply_ai_sse_event(event, payload)
                cursor = payload.get("eventCursor")
                if isinstance(cursor, int):
                    async with self._store.transaction():
                        current = self._store.read_json(RUNTIME_STATE, {})
                        if not isinstance(current, dict):
                            current = {}
                        current["eventCursor"] = cursor
                        self._store.write_json(RUNTIME_STATE, current)
            except asyncio.CancelledError:
                raise
            except (ValueError, ApiError) as error:
                logger.warning("忽略无效命令任务事件并继续：%s", error)

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stopping.wait(), timeout=seconds)
        except TimeoutError:
            pass


async def mark_run_terminal_in_store(
    store: LocalStore,
    run_id: UUID | None,
    status: str,
    *,
    reason: str | None = None,
) -> None:
    if run_id is None:
        return
    async with store.transaction():
        AgentRuntimeService(store)._finish_run(run_id, status, reason)
