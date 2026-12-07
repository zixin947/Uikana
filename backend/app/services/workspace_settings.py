from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.errors import ApiError
from app.schemas.agent_runtime import (
    SessionPermissionMode,
    ToolAuditEventOut,
    ToolAuditEventsOut,
    ToolPermissionRuleCreateIn,
    ToolPermissionRuleOut,
    ToolPermissionRulesOut,
    ToolSettingsOut,
    WorkspaceAccessOut,
    WorkspaceAccessStatus,
    WorkspaceBindingMode,
    WorkspaceIn,
    WorkspaceOut,
    session_permission_mode,
)
from app.services.kernel_migration import current_error_code, current_owner
from app.store import JsonObject, LocalStore, now_ms

CONVERSATIONS_INDEX = "conversations/index.json"
WORKSPACES_INDEX = "workspaces/index.json"
FOLDERS_INDEX = "folders/index.json"
RULES_INDEX = "agent/tool-permission-rules.json"
TOOL_AUDIT = "agent/tool-audit.jsonl"
TOOL_AUDIT_INDEX = "agent/tool-audit-index.json"
TOOL_AUDIT_ARCHIVE = "agent/tool-audit-archive"
TOOL_AUDIT_ARCHIVE_BYTES = 25 * 1024 * 1024
TOOL_AUDIT_ARCHIVE_LINES = 50_000


def workspace_access_status(path: Path) -> WorkspaceAccessStatus:
    try:
        if not stat.S_ISDIR(path.stat().st_mode):
            return "missing"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except OSError:
        return "denied"
    if not os.access(path, os.R_OK | os.X_OK):
        return "denied"
    return "ok" if os.access(path, os.W_OK) else "partial"


_WORKSPACE_ACCESS_ERRORS = {
    "missing": ("workspace_missing", "工作文件夹不存在。"),
    "denied": ("workspace_permission_denied", "工作文件夹不可读取。"),
    "partial": ("workspace_read_only", "工作文件夹当前为只读。"),
}


def canonical_workspace_path(value: str) -> str:
    raw = value.strip()
    if not raw or "\x00" in raw:
        raise ApiError(400, "invalid_workspace_path", "请选择可读取的现有目录。")
    path = os.path.realpath(os.path.expanduser(raw))
    if workspace_access_status(Path(path)) not in {"ok", "partial"}:
        raise ApiError(400, "invalid_workspace_path", "请选择可读取的现有目录。")
    return path


def workspace_key(path: str) -> str:
    return "ws_" + hashlib.sha256(path.encode()).hexdigest()[:16]


def find_workspace_folder(
    folders: list[JsonObject], workspace_id: str
) -> JsonObject | None:
    return next(
        (
            folder
            for folder in folders
            if folder.get("workspace_id") == workspace_id
            and folder.get("deleted_at") is None
        ),
        None,
    )


def register_workspace(store: LocalStore, path: str, timestamp: int) -> JsonObject:
    workspaces = store.read_items(WORKSPACES_INDEX)
    workspace_id = workspace_key(path)
    workspace = next((item for item in workspaces if item["id"] == workspace_id), None)
    if workspace is None:
        workspace = {
            "id": workspace_id,
            "access_status": "unknown",
            "access_error_code": None,
            "access_checked_at": None,
            "runtime_owner": None,
            "created_at": timestamp,
        }
        workspaces.append(workspace)
    workspace.update(
        path=path, name=Path(path).name or path, missing=False, updated_at=timestamp
    )
    store.write_items(WORKSPACES_INDEX, workspaces)
    return workspace


def require_idle_workspace(store: LocalStore, conversation_id: str) -> None:
    runtime = store.kernel_runtime
    if runtime is not None and runtime.workspace_busy(conversation_id):
        raise ApiError(409, "kernel_turn_busy", "请在本轮结束后更换工作文件夹。")


def _audit_relative_path(value: str | None) -> str | None:
    if value is None or Path(value).is_absolute() or ".." in Path(value).parts:
        return None
    return value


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
            "relative_path": _audit_relative_path(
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


class WorkspaceSettingsService:
    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def check_workspace_access(self, conversation_id: str) -> WorkspaceAccessOut:
        workspace = await self.get_workspace(conversation_id)
        if not workspace.workspace_path:
            raise ApiError(400, "workspace_required", "请先为会话绑定工作区。")
        status = workspace.access_status
        code, message = _WORKSPACE_ACCESS_ERRORS.get(status, (None, None))
        return await self._save_workspace_access(
            conversation_id,
            workspace.workspace_id,
            workspace.workspace_path,
            status=status,
            runtime_owner="kernel",
            error_code=code,
            message=message,
        )

    async def get_workspace(self, conversation_id: str) -> WorkspaceOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            workspace = self._workspace_record(conversation)
            result = self._workspace_out(conversation, workspace)
            if workspace is not None and workspace.get("missing") != result.missing:
                timestamp = now_ms()
                workspace.update(
                    missing=result.missing,
                    access_status=result.access_status,
                    access_error_code=result.access_error_code,
                    access_checked_at=timestamp,
                    updated_at=timestamp,
                )
                workspaces = self._store.read_items(WORKSPACES_INDEX)
                current = self._find(workspaces, cast(str, workspace["id"]))
                if current is not None:
                    current.update(workspace)
                    self._store.write_items(WORKSPACES_INDEX, workspaces)
                result.access_checked_at = timestamp
            return result

    async def save_workspace(
        self, conversation_id: str, request: WorkspaceIn
    ) -> WorkspaceOut:
        if request.workspace_platform != "macos":
            raise ApiError(400, "unsupported_workspace_platform", "暂只支持 macOS。")
        async with self._store.transaction():
            timestamp = now_ms()
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(conversation_id, conversations)
            if conversation.get("mode") == "chat":
                raise ApiError(400, "chat_mode_project", "纯对话不能绑定工作目录。")
            if conversation.get("parent_id"):
                raise ApiError(
                    409, "child_workspace_inherited", "子会话使用父会话的工作目录。"
                )
            require_idle_workspace(self._store, conversation_id)
            workspace: JsonObject | None = None
            if request.binding_mode == "project":
                folders = self._store.read_items(FOLDERS_INDEX)
                folder_id = cast(str | None, conversation.get("folder_id"))
                folder = self._find(folders, folder_id) if folder_id else None
                if folder is None or folder.get("deleted_at") is not None:
                    raise ApiError(409, "project_required", "请先将会话移入项目。")
                path = cast(str | None, folder.get("workspace_path"))
                if path is not None:
                    if canonical_workspace_path(path) != path:
                        raise ApiError(409, "workspace_changed", "请重新关联项目目录。")
                    workspace = register_workspace(self._store, path, timestamp)
            else:
                path = canonical_workspace_path(cast(str, request.workspace_path))
                workspace = register_workspace(self._store, path, timestamp)
                if request.binding_mode is None:
                    conversation["folder_id"] = self._legacy_workspace_folder(
                        workspace, timestamp
                    )

            conversation.update(
                workspace_id=workspace["id"] if workspace else None,
                workspace_path=path,
                workspace_platform="macos",
                workspace_binding_mode=request.binding_mode or "explicit",
                updated_at=timestamp,
            )
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._workspace_out(conversation, workspace)

    def _legacy_workspace_folder(self, workspace: JsonObject, timestamp: int) -> str:
        folders = self._store.read_items(FOLDERS_INDEX)
        workspace_id = cast(str, workspace["id"])
        folder = find_workspace_folder(folders, workspace_id)
        if folder is None:
            folder_id = f"folder_ws_{workspace_id}"
            folder = self._find(folders, folder_id)
            if folder is None or folder.get("workspace_id") != workspace_id:
                if folder is not None:
                    folder_id = f"folder_{uuid4().hex}"
                folder = {"id": folder_id, "created_at": timestamp}
                folders.append(folder)
            folder.update(name=workspace["name"], deleted_at=None)
        folder.update(
            kind="workspace",
            workspace_id=workspace_id,
            workspace_path=workspace["path"],
            updated_at=timestamp,
        )
        self._store.write_items(FOLDERS_INDEX, folders)
        return cast(str, folder["id"])

    async def get_tool_settings(self, conversation_id: str) -> ToolSettingsOut:
        async with self._store.transaction():
            row = self._require_conversation(conversation_id)
            return ToolSettingsOut(
                conversationId=conversation_id,
                toolApprovalMode=session_permission_mode(row.get("tool_approval_mode")),
            )

    async def save_tool_settings(
        self, conversation_id: str, mode: SessionPermissionMode
    ) -> ToolSettingsOut:
        async with self._store.transaction():
            records = self._store.read_items(CONVERSATIONS_INDEX)
            row = self._require_conversation(conversation_id, records)
            row["tool_approval_mode"] = mode
            row["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, records)
            return ToolSettingsOut(
                conversationId=conversation_id,
                toolApprovalMode=mode,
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
        folder_id = cast(str | None, conversation.get("folder_id"))
        status = (
            workspace_access_status(Path(workspace_path))
            if workspace_path
            else "unknown"
        )
        error_code, _ = _WORKSPACE_ACCESS_ERRORS.get(status, (None, None))
        binding_mode: WorkspaceBindingMode
        if conversation.get("workspace_binding_mode") == "project":
            binding_mode = "project"
        else:
            binding_mode = "explicit" if workspace_path else "isolated"
        return WorkspaceOut(
            conversationId=cast(str, conversation["id"]),
            workspaceId=workspace_id or "",
            workspaceName=(
                (Path(workspace_path).name or workspace_path) if workspace_path else ""
            ),
            folderId=(folder_id or "") if workspace_path else "",
            workspacePath=workspace_path,
            workspacePlatform="macos",
            bindingMode=binding_mode,
            missing=status == "missing",
            accessStatus=status,
            runtimeOwner=current_owner(
                workspace.get("runtime_owner") if workspace else None
            ),
            accessCheckedAt=(workspace.get("access_checked_at") if workspace else None),
            accessErrorCode=current_error_code(error_code),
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

    def _require_conversation(
        self, conversation_id: str, records: list[JsonObject] | None = None
    ) -> JsonObject:
        record = self._find(
            records or self._store.read_items(CONVERSATIONS_INDEX), conversation_id
        )
        if record is None or record.get("deleted_at") is not None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        return record

    @staticmethod
    def _find(records: list[JsonObject], record_id: str) -> JsonObject | None:
        return next((item for item in records if item.get("id") == record_id), None)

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
