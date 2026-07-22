from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from app.errors import ApiError
from app.schemas.extensions import (
    ConversationExtensionOverridesIn,
    ConversationExtensionOverridesOut,
)
from app.store import JsonObject, LocalStore, now_ms

EXTENSIONS_MANIFEST = "extensions/manifest.json"
SKILLS_INDEX = "extensions/skills/index.json"
SKILLS_EVENTS = "extensions/skills/events.jsonl"
MCP_SERVERS_INDEX = "extensions/mcp/servers/index.json"
MCP_SERVERS_EVENTS = "extensions/mcp/servers/events.jsonl"
MCP_RUNTIME_INDEX = "extensions/mcp/runtime/index.json"
MCP_RUNTIME_EVENTS = "extensions/mcp/runtime/events.jsonl"
MCP_REPAIR_MARKER = "extensions/mcp/repair/secret-compensation.json"
LEGACY_SKILLS_ROOT = "agent/skills"
LEGACY_MCP_ROOT = "agent/mcp"
LEGACY_MCP_INDEX = "agent/mcp/servers/index.json"
CONVERSATIONS_INDEX = "conversations/index.json"


class ExtensionSecretStore(Protocol):
    async def delete(self, account: str) -> None: ...


def bump_registry_revision(store: LocalStore) -> int:
    manifest = store.read_json(EXTENSIONS_MANIFEST, {})
    if not isinstance(manifest, dict):
        raise RuntimeError("全局扩展清单损坏。")
    revision = int(manifest.get("registryRevision", 1)) + 1
    manifest["schemaVersion"] = 1
    manifest["registryRevision"] = revision
    manifest.setdefault("createdAt", now_ms())
    manifest["updatedAt"] = now_ms()
    store.write_json(EXTENSIONS_MANIFEST, manifest)
    return revision


def registry_revision(store: LocalStore) -> int:
    manifest = store.read_json(EXTENSIONS_MANIFEST, {})
    if not isinstance(manifest, dict):
        return 1
    return max(1, int(manifest.get("registryRevision", 1)))


class ExtensionRegistryService:
    def __init__(
        self,
        store: LocalStore,
        secrets: ExtensionSecretStore | None = None,
    ) -> None:
        self._store = store
        self._secrets = secrets

    async def initialize(self) -> None:
        async with self._store.extensions_lock:
            pending = self._pending_reset_journals()
            if pending:
                for journal_path in pending:
                    await self._complete_reset(journal_path)
                return
            if self._store.path(EXTENSIONS_MANIFEST).exists():
                async with self._store.transaction():
                    self._ensure_registry_files()
                return
            await self._start_reset()

    async def get_overrides(
        self, conversation_id: str
    ) -> ConversationExtensionOverridesOut:
        async with self._store.transaction():
            conversation = self._require_conversation(conversation_id)
            active_skills = self._active_ids(SKILLS_INDEX)
            active_mcp = self._active_ids(MCP_SERVERS_INDEX)
            disabled_skills = sorted(
                item
                for item in self._string_list(
                    conversation.get("disabled_skill_ids", [])
                )
                if item in active_skills
            )
            disabled_mcp = sorted(
                item
                for item in self._string_list(
                    conversation.get("disabled_mcp_server_ids", [])
                )
                if item in active_mcp
            )
            updated_raw = conversation.get(
                "extension_overrides_updated_at",
                conversation.get("updated_at", 0),
            )
            updated_at = int(updated_raw) if isinstance(updated_raw, (int, str)) else 0
            return ConversationExtensionOverridesOut(
                conversationId=conversation_id,
                disabledSkillIds=disabled_skills,
                disabledMcpServerIds=disabled_mcp,
                revision=max(
                    1, int(conversation.get("extension_overrides_revision", 1))
                ),
                updatedAt=updated_at,
            )

    async def put_overrides(
        self,
        conversation_id: str,
        request: ConversationExtensionOverridesIn,
    ) -> ConversationExtensionOverridesOut:
        disabled_skills = self._unique_ids(request.disabled_skill_ids)
        disabled_mcp = self._unique_ids(request.disabled_mcp_server_ids)
        async with self._store.extensions_lock:
            async with self._store.transaction():
                conversations = self._store.read_items(CONVERSATIONS_INDEX)
                conversation = self._require_conversation(
                    conversation_id, conversations
                )
                current_revision = max(
                    1, int(conversation.get("extension_overrides_revision", 1))
                )
                if request.expected_revision != current_revision:
                    raise ApiError(
                        409,
                        "extension_overrides_revision_conflict",
                        "会话扩展设置已更新，请重新加载后再试。",
                        {"currentRevision": current_revision},
                    )
                if not set(disabled_skills).issubset(
                    self._active_ids(SKILLS_INDEX)
                ) or not set(disabled_mcp).issubset(
                    self._active_ids(MCP_SERVERS_INDEX)
                ):
                    raise ApiError(
                        400,
                        "extension_override_invalid",
                        "会话扩展设置包含不存在的扩展。",
                    )
                timestamp = now_ms()
                conversation["disabled_skill_ids"] = disabled_skills
                conversation["disabled_mcp_server_ids"] = disabled_mcp
                conversation["extension_overrides_revision"] = current_revision + 1
                conversation["extension_overrides_updated_at"] = timestamp
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                return ConversationExtensionOverridesOut(
                    conversationId=conversation_id,
                    disabledSkillIds=disabled_skills,
                    disabledMcpServerIds=disabled_mcp,
                    revision=current_revision + 1,
                    updatedAt=timestamp,
                )

    async def _start_reset(self) -> None:
        operation_id = uuid4().hex
        journal_relative = f"extensions/journal/pending/reset-{operation_id}.json"
        journal: JsonObject = {
            "schemaVersion": 1,
            "operationId": operation_id,
            "kind": "extensions_destructive_reset",
            "state": "secrets_pending",
            "legacySecrets": self._legacy_secret_refs(),
            "skillsTrash": (f"extensions/journal/pending/reset-{operation_id}-skills"),
            "mcpTrash": f"extensions/journal/pending/reset-{operation_id}-mcp",
            "createdAt": now_ms(),
        }
        async with self._store.transaction():
            self._store.write_durable_json(journal_relative, journal)
        await self._complete_reset(self._store.path(journal_relative))

    async def _complete_reset(self, journal_path: Path) -> None:
        try:
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
            if not isinstance(journal, dict):
                raise ValueError
            refs = journal.get("legacySecrets", [])
            if not isinstance(refs, list):
                raise ValueError
            if refs and self._secrets is None:
                raise RuntimeError("缺少 MCP secret 清理能力。")
            if self._secrets is not None:
                for item in refs:
                    if not isinstance(item, dict):
                        raise ValueError
                    server_id = item.get("serverId")
                    names = item.get("secretNames")
                    if not isinstance(server_id, str) or not isinstance(names, list):
                        raise ValueError
                    for name in names:
                        if not isinstance(name, str):
                            raise ValueError
                        account = self._secret_account(server_id, name)
                        await self._secrets.delete(account)
            journal["state"] = "secrets_deleted"
            async with self._store.transaction():
                self._store.write_durable_json(
                    self._store_relative(journal_path), journal
                )
            async with self._store.transaction():
                await asyncio.to_thread(self._move_legacy_to_trash, journal)
                self._ensure_registry_files(empty=True)
            await asyncio.to_thread(self._cleanup_reset_sync, journal)
            async with self._store.transaction():
                self._store.delete(self._store_relative(journal_path))
        except ApiError:
            raise
        except Exception as error:
            raise ApiError(
                503,
                "extensions_reset_failed",
                "全局扩展初始化失败，请重启应用后重试。",
            ) from error

    def _ensure_registry_files(self, *, empty: bool = False) -> None:
        timestamp = now_ms()
        if empty or not self._store.path(EXTENSIONS_MANIFEST).exists():
            self._store.write_json(
                EXTENSIONS_MANIFEST,
                {
                    "schemaVersion": 1,
                    "registryRevision": 1,
                    "createdAt": timestamp,
                    "updatedAt": timestamp,
                },
            )
        for relative in (SKILLS_INDEX, MCP_SERVERS_INDEX, MCP_RUNTIME_INDEX):
            if empty or not self._store.path(relative).exists():
                self._store.write_json(
                    relative,
                    {"schemaVersion": 1, "revision": 0, "items": {}},
                )

    def _move_legacy_to_trash(self, journal: JsonObject) -> None:
        pairs = (
            (LEGACY_SKILLS_ROOT, str(journal["skillsTrash"])),
            (LEGACY_MCP_ROOT, str(journal["mcpTrash"])),
        )
        for source_relative, trash_relative in pairs:
            source = self._store.path(source_relative)
            trash = self._store.path(trash_relative)
            if source.exists() and not trash.exists():
                trash.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, trash)
                LocalStore._fsync_directory(source.parent)
                LocalStore._fsync_directory(trash.parent)

    def _cleanup_reset_sync(self, journal: JsonObject) -> None:
        for key in ("skillsTrash", "mcpTrash"):
            relative = journal.get(key)
            if isinstance(relative, str):
                target = self._store.path(relative)
                if target.exists():
                    shutil.rmtree(target)

    def _legacy_secret_refs(self) -> list[JsonObject]:
        raw = self._store.read_json(LEGACY_MCP_INDEX, {})
        if not isinstance(raw, dict):
            return []
        items = raw.get("items", {})
        values: list[Any]
        if isinstance(items, dict):
            values = list(items.values())
        elif isinstance(items, list):
            values = items
        else:
            return []
        refs: list[JsonObject] = []
        for record in values:
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                continue
            names = [
                str(item["name"])
                for item in record.get("secretStates", [])
                if isinstance(item, dict)
                and item.get("configured") is True
                and isinstance(item.get("name"), str)
            ]
            if names:
                refs.append({"serverId": record["id"], "secretNames": sorted(names)})
        return refs

    def _pending_reset_journals(self) -> list[Path]:
        return sorted(
            self._store.path("extensions/journal/pending").glob("reset-*.json")
        )

    def _active_ids(self, relative: str) -> set[str]:
        raw = self._store.read_json(relative, {})
        if not isinstance(raw, dict):
            return set()
        items = raw.get("items", {})
        if isinstance(items, dict):
            values = list(items.values())
        elif isinstance(items, list):
            values = items
        else:
            return set()
        return {
            str(item["id"])
            for item in values
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item.get("deletedAt") is None
        }

    def _require_conversation(
        self,
        conversation_id: str,
        records: list[JsonObject] | None = None,
    ) -> JsonObject:
        record = next(
            (
                item
                for item in (
                    records
                    if records is not None
                    else self._store.read_items(CONVERSATIONS_INDEX)
                )
                if item.get("id") == conversation_id and item.get("deleted_at") is None
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        return record

    @staticmethod
    def _string_list(value: Any) -> list[str]:
        return (
            [item for item in value if isinstance(item, str)]
            if isinstance(value, list)
            else []
        )

    @staticmethod
    def _unique_ids(values: list[str]) -> list[str]:
        if len(values) != len(set(values)) or any(not item for item in values):
            raise ApiError(
                400,
                "extension_override_invalid",
                "会话扩展设置包含重复或无效标识。",
            )
        return sorted(values)

    @staticmethod
    def _secret_account(server_id: str, name: str) -> str:
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
        return f"uikana.mcp.{server_id}.{digest}"

    def _store_relative(self, path: Path) -> str:
        return path.resolve().relative_to(self._store.root.resolve()).as_posix()
