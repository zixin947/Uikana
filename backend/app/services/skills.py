from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import io
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import stat
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast
from urllib.parse import urljoin, urlsplit, urlunsplit
from uuid import uuid4

import httpx
from anyio import CancelScope, to_thread

from app.errors import ApiError
from app.schemas.skills import (
    AgentExtensionsSnapshotInternalIn,
    SkillCreateIn,
    SkillDetailOut,
    SkillImportLocalIn,
    SkillImportUrlIn,
    SkillOut,
    SkillPageOut,
    SkillResourceContentOut,
    SkillResourceOut,
    SkillResourcePageOut,
    SkillResourceRuntimeInternalIn,
    SkillRuntimeInternalIn,
    SkillUpdateIn,
    SkillValidationErrorOut,
    SkillValidationOut,
)
from app.services.extensions import (
    SKILLS_EVENTS,
    SKILLS_INDEX,
    bump_registry_revision,
    registry_revision,
)
from app.services.network_proxy import NetworkProxy
from app.services.vault_files import open_directory
from app.store import JsonObject, LocalStore, now_ms

SKILL_MD_LIMIT = 256 * 1024
RESOURCE_LIMIT = 1024 * 1024
PACKAGE_LIMIT = 5 * 1024 * 1024
REMOTE_SKILL_MAX_REDIRECTS = 3
REMOTE_SKILL_TIMEOUT_SECONDS = 20.0
REMOTE_SKILL_MAX_FILES = 256
MAX_GLOBAL_SKILLS = 50
MAX_CONTEXT_LINES = 1000
MAX_CONTEXT_TOKENS = 5000
ALLOWED_RESOURCE_ROOTS = {"references", "assets", "scripts", "modules"}
ALLOWED_ROOT_RESOURCE_FILES = {"README.md", "requirements.txt"}
IGNORED_PACKAGE_FILENAMES = {".DS_Store", "_meta.json"}
IGNORED_PACKAGE_DIRECTORIES = {"__MACOSX"}


@dataclass(frozen=True)
class PackageValidation:
    name: str
    description: str
    license: str | None
    compatibility: str | None
    metadata: dict[str, str]
    allowed_tools: list[str]
    version: str | None
    instructions: str
    content_sha256: str
    errors: list[SkillValidationErrorOut]
    resources: list[SkillResourceOut]
    total_bytes: int

    @property
    def status(self) -> Literal["valid", "invalid"]:
        return "invalid" if self.errors else "valid"


ConfirmPackage = Callable[[PackageValidation], Awaitable[None]]


class SkillService:
    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def initialize(self) -> None:
        async with self._store.skill_lock:
            await self._recover_journals_unlocked()
            await asyncio.to_thread(self._migrate_legacy_content_sync)
            async with self._store.transaction():
                events = self._store.read_jsonl(SKILLS_EVENTS)
                if events:
                    self._store.write_json(SKILLS_INDEX, self._rebuild_index(events))

    async def list_skills(
        self,
        *,
        cursor: str | None,
        limit: int,
        enabled: bool | None,
    ) -> SkillPageOut:
        if limit < 1 or limit > 100:
            raise ApiError(422, "invalid_skill_limit", "Skill 分页大小无效。")
        async with self._store.transaction():
            records = [
                item
                for item in self._records()
                if item.get("deletedAt") is None
                and (enabled is None or item.get("enabled") is enabled)
            ]
        records.sort(
            key=lambda item: (int(item["updatedAt"]), str(item["id"])), reverse=True
        )
        boundary = self._decode_cursor(cursor, enabled) if cursor else None
        if boundary is not None:
            records = [
                item
                for item in records
                if (int(item["updatedAt"]), str(item["id"])) < boundary
            ]
        page = records[: limit + 1]
        next_cursor = None
        if len(page) > limit:
            last = page[limit - 1]
            next_cursor = self._encode_cursor(enabled, last)
            page = page[:limit]
        return SkillPageOut(
            items=[self._out(item) for item in page], nextCursor=next_cursor
        )

    async def create_skill(self, request: SkillCreateIn) -> SkillOut:
        skill_id = f"skill_{uuid4().hex}"
        stage = await asyncio.to_thread(
            self._stage_from_request_sync, skill_id, request
        )
        try:
            validation = await asyncio.to_thread(self._validate_package_sync, stage)
            timestamp = now_ms()
            record = self._record_from_validation(
                skill_id=skill_id,
                validation=validation,
                enabled=request.enabled and not validation.errors,
                revision=1,
                created_at=timestamp,
                updated_at=timestamp,
            )
            await self._commit_record(
                operation="created",
                record=record,
                stage=stage,
                precondition=lambda records: self._validate_create(
                    records, validation.name
                ),
            )
            return self._out(record)
        except Exception:
            await asyncio.to_thread(self._cleanup_unreferenced_stage_sync, stage)
            raise

    async def import_local_skill(self, request: SkillImportLocalIn) -> SkillOut:
        skill_id = f"skill_{uuid4().hex}"
        stage = await asyncio.to_thread(
            self._stage_from_local_path_sync,
            skill_id,
            request.path,
        )
        return await self._register_import(skill_id, stage, request.enabled, "imported")

    async def import_workspace_skill(
        self, root: Path, parts: tuple[str, ...], confirm: ConfirmPackage
    ) -> SkillOut:
        skill_id = f"skill_{uuid4().hex}"
        stage = await to_thread.run_sync(
            self._stage_from_workspace_sync, skill_id, root, parts
        )
        return await self._register_import(skill_id, stage, True, "imported", confirm)

    async def import_url_skill(
        self, request: SkillImportUrlIn, *, confirm: ConfirmPackage | None = None
    ) -> SkillOut:
        skill_id = f"skill_{uuid4().hex}"
        body, final_url = await self._download_remote_skill(request.url)
        stage = await to_thread.run_sync(
            self._stage_from_remote_bytes_sync, skill_id, body, final_url
        )
        return await self._register_import(
            skill_id, stage, request.enabled, "imported_remote", confirm
        )

    async def _register_import(
        self,
        skill_id: str,
        stage: Path,
        enabled: bool,
        operation: str,
        confirm: ConfirmPackage | None = None,
    ) -> SkillOut:
        try:
            validation = await asyncio.to_thread(self._validate_package_sync, stage)
            if confirm is not None:
                if validation.errors:
                    raise ApiError(422, "skill_invalid", "Skill 校验未通过，未安装。")
                await confirm(validation)
            timestamp = now_ms()
            record = self._record_from_validation(
                skill_id=skill_id,
                validation=validation,
                enabled=enabled and not validation.errors,
                revision=1,
                created_at=timestamp,
                updated_at=timestamp,
            )
            await self._commit_record(
                operation=operation,
                record=record,
                stage=stage,
                precondition=lambda records: self._validate_create(
                    records, validation.name
                ),
            )
            return self._out(record)
        except (Exception, asyncio.CancelledError):
            with CancelScope(shield=True):
                await to_thread.run_sync(self._cleanup_unreferenced_stage_sync, stage)
            raise

    async def get_skill(self, skill_id: str) -> SkillDetailOut:
        async with self._store.transaction():
            record = self._require_skill(skill_id)
        validation = await asyncio.to_thread(
            self._validate_package_sync, self._content_path(skill_id)
        )
        return self._detail(record, validation)

    async def update_skill(
        self, skill_id: str, request: SkillUpdateIn
    ) -> SkillDetailOut:
        async with self._store.transaction():
            current = dict(self._require_skill(skill_id))
        stage = await asyncio.to_thread(self._stage_existing_sync, skill_id)
        try:
            current_validation = await asyncio.to_thread(
                self._validate_package_sync, stage
            )
            values = self._merged_values(current, current_validation, request)
            await asyncio.to_thread(self._write_skill_md_sync, stage, values)
            validation = await asyncio.to_thread(self._validate_package_sync, stage)
            revision = int(current.get("revision", 1)) + 1
            enabled = cast(bool, values["enabled"]) and not validation.errors
            record = self._record_from_validation(
                skill_id=skill_id,
                validation=validation,
                enabled=enabled,
                revision=revision,
                created_at=int(current["createdAt"]),
                updated_at=now_ms(),
            )

            def precondition(records: list[JsonObject]) -> None:
                latest = self._require_skill(skill_id, records)
                if (
                    int(latest.get("revision", 1)) != int(current.get("revision", 1))
                    or int(latest.get("revision", 1)) != request.expected_revision
                ):
                    raise ApiError(
                        409,
                        "skill_revision_conflict",
                        "Skill 已被其他操作更新，请重新加载后再试。",
                        {"currentRevision": int(latest.get("revision", 1))},
                    )
                self._validate_name_available(
                    records,
                    validation.name,
                    except_id=skill_id,
                )

            await self._commit_record(
                operation="updated",
                record=record,
                stage=stage,
                precondition=precondition,
            )
            return self._detail(record, validation)
        except Exception:
            await asyncio.to_thread(self._cleanup_unreferenced_stage_sync, stage)
            raise

    async def delete_skill(self, skill_id: str) -> None:
        async with self._store.transaction():
            current = dict(self._require_skill(skill_id))
        record = dict(current)
        record["enabled"] = False
        record["deletedAt"] = now_ms()
        record["updatedAt"] = record["deletedAt"]
        record["revision"] = int(record.get("revision", 1)) + 1

        def precondition(records: list[JsonObject]) -> None:
            self._require_skill(skill_id, records)

        await self._commit_record(
            operation="deleted",
            record=record,
            stage=None,
            precondition=precondition,
        )

    async def validate_skill(self, skill_id: str) -> SkillValidationOut:
        async with self._store.skill_lock:
            async with self._store.transaction():
                current = dict(self._require_skill(skill_id))
            await self._after_validate_read(skill_id, current)
            validation = await asyncio.to_thread(
                self._validate_package_sync, self._content_path(skill_id)
            )
            record = self._record_from_validation(
                skill_id=skill_id,
                validation=validation,
                enabled=bool(current["enabled"]) and not validation.errors,
                revision=int(current.get("revision", 1)),
                created_at=int(current["createdAt"]),
                updated_at=now_ms(),
            )

            def precondition(records: list[JsonObject]) -> None:
                latest = self._require_skill(skill_id, records)
                if int(latest.get("revision", 1)) != int(
                    current.get("revision", 1)
                ) or latest.get("contentSha256") != current.get("contentSha256"):
                    raise ApiError(
                        409,
                        "skill_revision_conflict",
                        "Skill 已被其他操作更新，请重新加载后再试。",
                        {"currentRevision": int(latest.get("revision", 1))},
                    )

            await self._commit_record_unlocked(
                operation="validated",
                record=record,
                stage=None,
                precondition=precondition,
                replace_content=False,
            )
        return SkillValidationOut(
            skillId=skill_id,
            validationStatus=validation.status,
            validationErrors=validation.errors,
            contentSha256=validation.content_sha256,
            resourceCount=len(validation.resources),
            totalBytes=validation.total_bytes,
        )

    async def list_resources(
        self, skill_id: str, *, cursor: str | None, limit: int
    ) -> SkillResourcePageOut:
        if limit < 1 or limit > 100:
            raise ApiError(422, "invalid_skill_limit", "Skill 分页大小无效。")
        async with self._store.transaction():
            self._require_skill(skill_id)
        validation = await asyncio.to_thread(
            self._validate_package_sync, self._content_path(skill_id)
        )
        resources = sorted(validation.resources, key=lambda item: item.relative_path)
        boundary = self._decode_resource_cursor(cursor, skill_id) if cursor else None
        if boundary is not None:
            resources = [item for item in resources if item.relative_path > boundary]
        page = resources[: limit + 1]
        next_cursor = None
        if len(page) > limit:
            last = page[limit - 1]
            next_cursor = self._encode_resource_cursor(skill_id, last.relative_path)
            page = page[:limit]
        return SkillResourcePageOut(items=page, nextCursor=next_cursor)

    async def read_resource(
        self, skill_id: str, relative_path: str
    ) -> SkillResourceContentOut:
        async with self._store.transaction():
            self._require_skill(skill_id)
        normalized = self._normalize_resource_path(relative_path)
        validation = await asyncio.to_thread(
            self._validate_package_sync, self._content_path(skill_id)
        )
        resource = next(
            (item for item in validation.resources if item.relative_path == normalized),
            None,
        )
        if resource is None:
            raise ApiError(404, "skill_resource_not_found", "Skill 资源不存在。")
        content = None
        if not resource.binary:
            content = await asyncio.to_thread(
                self._read_text_resource_sync,
                self._content_path(skill_id),
                normalized,
            )
        return SkillResourceContentOut(**resource.model_dump(), content=content)

    async def build_snapshot(
        self,
        *,
        selected_skill_ids: list[str],
        disabled_skill_ids: list[str] | None = None,
    ) -> AgentExtensionsSnapshotInternalIn:
        async with self._store.skill_lock:
            return await self._build_snapshot_unlocked(
                selected_skill_ids=selected_skill_ids,
                disabled_skill_ids=disabled_skill_ids or [],
            )

    async def _build_snapshot_unlocked(
        self,
        *,
        selected_skill_ids: list[str],
        disabled_skill_ids: list[str],
    ) -> AgentExtensionsSnapshotInternalIn:
        async with self._store.transaction():
            records = [
                dict(item) for item in self._records() if item.get("deletedAt") is None
            ]
            current_registry_revision = registry_revision(self._store)
        await self._after_snapshot_index_read()
        disabled = set(disabled_skill_ids)
        explicitly_selected_ids = set(selected_skill_ids)
        selected = [
            item
            for item in records
            if item.get("enabled") is True
            and item.get("validationStatus") == "valid"
            and item.get("id") not in disabled
        ]
        selected.sort(key=lambda item: str(item["id"]))
        by_id = {str(item["id"]): item for item in selected}
        for skill_id in selected_skill_ids:
            if skill_id in disabled:
                raise ApiError(
                    400,
                    "skill_disabled_for_conversation",
                    "所选 Skill 已在当前会话中关闭。",
                )
            if skill_id not in by_id:
                raise ApiError(
                    400,
                    "skill_invalid",
                    "所选 Skill 不存在、未启用或校验失败。",
                )
        skills: list[SkillRuntimeInternalIn] = []
        for record in selected:
            try:
                validation = await asyncio.to_thread(
                    self._validate_package_sync,
                    self._content_path(str(record["id"])),
                )
            except ApiError:
                if str(record["id"]) in explicitly_selected_ids:
                    raise ApiError(
                        400, "skill_invalid", "Skill 内容校验失败。"
                    ) from None
                continue
            if validation.errors or validation.content_sha256 != record.get(
                "contentSha256"
            ):
                if str(record["id"]) in explicitly_selected_ids:
                    raise ApiError(400, "skill_invalid", "Skill 内容校验失败。")
                continue
            resources: list[SkillResourceRuntimeInternalIn] = []
            for resource in validation.resources:
                content = None
                if not resource.binary:
                    content = await asyncio.to_thread(
                        self._read_text_resource_sync,
                        self._content_path(str(record["id"])),
                        resource.relative_path,
                    )
                resources.append(
                    SkillResourceRuntimeInternalIn(
                        relativePath=resource.relative_path,
                        mediaType=resource.media_type,
                        size=resource.size,
                        content=content,
                    )
                )
            skills.append(
                SkillRuntimeInternalIn(
                    id=str(record["id"]),
                    revision=int(record["revision"]),
                    name=validation.name,
                    description=validation.description,
                    version=validation.version,
                    contentSha256=validation.content_sha256,
                    basePath=str(
                        self._content_path(str(record["id"])).resolve(strict=True)
                    ),
                    instructions=validation.instructions,
                    allowedTools=validation.allowed_tools,
                    resources=resources,
                    explicitlySelected=(str(record["id"]) in explicitly_selected_ids),
                )
            )
        snapshot_body = {
            "registryRevision": current_registry_revision,
            "skills": [
                {
                    "id": item.id,
                    "revision": item.revision,
                    "contentSha256": item.content_sha256,
                    "explicitlySelected": item.explicitly_selected,
                }
                for item in skills
            ],
            "mcpServers": [],
        }
        digest = hashlib.sha256(
            json.dumps(snapshot_body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return AgentExtensionsSnapshotInternalIn(
            schemaVersion=2,
            registryRevision=current_registry_revision,
            snapshotSha256=digest,
            skills=skills,
            mcpServers=[],
            degradedReasons=[],
        )

    async def _after_validate_read(self, _skill_id: str, _record: JsonObject) -> None:
        """测试接缝：validate 已读 revision 且仍持有 Skill 锁。"""
        return None

    async def _after_snapshot_index_read(self) -> None:
        """测试接缝：snapshot 已读投影且仍持有 Skill 锁。"""
        return None

    async def _commit_record(
        self,
        *,
        operation: str,
        record: JsonObject,
        stage: Path | None,
        precondition: Any,
        replace_content: bool = True,
    ) -> None:
        async with self._store.skill_lock:
            await self._commit_record_unlocked(
                operation=operation,
                record=record,
                stage=stage,
                precondition=precondition,
                replace_content=replace_content,
            )

    async def _commit_record_unlocked(
        self,
        *,
        operation: str,
        record: JsonObject,
        stage: Path | None,
        precondition: Any,
        replace_content: bool = True,
    ) -> None:
        operation_id = uuid4().hex
        journal_relative = f"extensions/skills/journal/{operation_id}.json"
        target_data_relative = f"skills/{record['id']}"
        backup_data_relative = f"archive/{operation_id}"
        event = {
            "eventId": f"skillevt_{uuid4().hex}",
            "operation": operation,
            "skillId": record["id"],
            "record": record,
            "createdAt": now_ms(),
        }
        journal: JsonObject = {
            "operationId": operation_id,
            "operation": operation,
            "record": record,
            "event": event,
            "targetDataRelative": target_data_relative,
            "stageRelative": (
                self._store_relative(stage) if stage is not None else None
            ),
            "backupDataRelative": backup_data_relative,
            "replaceContent": replace_content,
        }
        async with self._store.transaction():
            records = self._records()
            precondition(records)
            self._store.write_durable_json(journal_relative, journal)
            if replace_content:
                await asyncio.to_thread(self._apply_content_operation_sync, journal)
            self._apply_event_to_index(event)
            self._store.append_jsonl(SKILLS_EVENTS, event)
        await self._finish_journal(journal_relative, journal)

    async def _recover_journals_unlocked(self) -> None:
        journal_dir = self._store.path("extensions/skills/journal")
        for path in sorted(journal_dir.glob("*.json")):
            try:
                journal = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise RuntimeError("Skill 恢复日志损坏。") from error
            if not isinstance(journal, dict):
                raise RuntimeError("Skill 恢复日志损坏。")
            relative = self._store_relative(path)
            if journal.get("replaceContent") is True:
                await asyncio.to_thread(self._apply_content_operation_sync, journal)
            async with self._store.transaction():
                event = journal.get("event")
                if not isinstance(event, dict):
                    raise RuntimeError("Skill 恢复日志损坏。")
                if not self._event_exists(str(event.get("eventId"))):
                    self._apply_event_to_index(event)
                    self._store.append_jsonl(SKILLS_EVENTS, event)
            await self._finish_journal(relative, journal)

    async def _finish_journal(self, relative: str, journal: JsonObject) -> None:
        async with self._store.transaction():
            self._store.delete(relative)
        backup = self._journal_content_path(journal, "backup")
        if backup is not None:
            await asyncio.to_thread(shutil.rmtree, backup, True)
        stage = journal.get("stageRelative")
        if isinstance(stage, str):
            await asyncio.to_thread(shutil.rmtree, self._store.path(stage).parent, True)

    def _apply_content_operation_sync(self, journal: JsonObject) -> None:
        target = self._journal_content_path(journal, "target")
        backup = self._journal_content_path(journal, "backup")
        if target is None or backup is None:
            raise RuntimeError("Skill 恢复路径缺失。")
        stage_raw = journal.get("stageRelative")
        operation = str(journal["operation"])
        record = cast(JsonObject, journal["record"])
        backup.parent.mkdir(parents=True, exist_ok=True)
        if operation == "deleted":
            if target.exists() and not backup.exists():
                os.replace(target, backup)
                self._store._fsync_directory(target.parent)
            return
        expected = str(record["contentSha256"])
        if target.is_dir() and self._package_sha256_sync(target) == expected:
            return
        stage = self._store.path(str(stage_raw)) if isinstance(stage_raw, str) else None
        if stage is None or not stage.is_dir():
            raise RuntimeError("Skill 恢复内容缺失。")
        if target.exists() and not backup.exists():
            os.replace(target, backup)
        elif target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage, target)
        self._store._fsync_directory(target.parent)

    def _apply_event_to_index(self, event: JsonObject) -> None:
        record = event.get("record")
        if not isinstance(record, dict):
            raise RuntimeError("Skill 事件格式无效。")
        index = self._index()
        items = cast(dict[str, JsonObject], index["items"])
        previous = items.get(str(record["id"]))
        items[str(record["id"])] = dict(record)
        index["revision"] = int(index.get("revision", 0)) + 1
        self._store.write_json(SKILLS_INDEX, index)
        if previous is None or self._snapshot_record(previous) != self._snapshot_record(
            record
        ):
            bump_registry_revision(self._store)

    def _event_exists(self, event_id: str) -> bool:
        return any(
            item.get("eventId") == event_id
            for item in self._store.read_jsonl(SKILLS_EVENTS)
        )

    def _rebuild_index(self, events: list[JsonObject]) -> JsonObject:
        items: dict[str, JsonObject] = {}
        revision = 0
        seen: set[str] = set()
        for event in events:
            event_id = event.get("eventId")
            record = event.get("record")
            if (
                not isinstance(event_id, str)
                or event_id in seen
                or not isinstance(record, dict)
            ):
                continue
            seen.add(event_id)
            if isinstance(record.get("id"), str):
                items[str(record["id"])] = dict(record)
                revision += 1
        return {"schemaVersion": 1, "revision": revision, "items": items}

    def _index(self) -> JsonObject:
        raw = self._store.read_json(
            SKILLS_INDEX, {"schemaVersion": 1, "revision": 0, "items": {}}
        )
        if not isinstance(raw, dict):
            return {"schemaVersion": 1, "revision": 0, "items": {}}
        items = raw.get("items")
        if isinstance(items, list):
            items = {
                str(item["id"]): item
                for item in items
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            }
        if not isinstance(items, dict):
            items = {}
        return {
            "schemaVersion": 1,
            "revision": int(raw.get("revision", 0)),
            "items": items,
        }

    def _records(self) -> list[JsonObject]:
        return [
            dict(item)
            for item in cast(dict[str, JsonObject], self._index()["items"]).values()
            if isinstance(item, dict)
        ]

    @staticmethod
    def _snapshot_record(record: JsonObject) -> tuple[Any, ...]:
        return (
            record.get("id"),
            record.get("revision"),
            record.get("name"),
            record.get("description"),
            record.get("enabled"),
            record.get("version"),
            record.get("contentSha256"),
            record.get("validationStatus"),
            record.get("allowedTools"),
            record.get("deletedAt"),
        )

    def _require_skill(
        self, skill_id: str, records: list[JsonObject] | None = None
    ) -> JsonObject:
        record = next(
            (
                item
                for item in (records if records is not None else self._records())
                if item.get("id") == skill_id and item.get("deletedAt") is None
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "skill_not_found", "Skill 不存在。")
        return record

    def _validate_create(self, records: list[JsonObject], name: str) -> None:
        if (
            sum(1 for item in records if item.get("deletedAt") is None)
            >= MAX_GLOBAL_SKILLS
        ):
            raise ApiError(413, "skill_package_too_large", "全局 Skill 数量已达上限。")
        self._validate_name_available(records, name)

    def _validate_name_available(
        self,
        records: list[JsonObject],
        name: str,
        *,
        except_id: str | None = None,
    ) -> None:
        if self._name_exists(records, name, except_id=except_id):
            raise ApiError(400, "skill_name_conflict", "已存在同名全局 Skill。")

    @staticmethod
    def _name_exists(
        records: list[JsonObject],
        name: str,
        *,
        except_id: str | None = None,
    ) -> bool:
        return any(
            item.get("name") == name
            and item.get("deletedAt") is None
            and item.get("id") != except_id
            for item in records
        )

    def _stage_from_request_sync(self, skill_id: str, request: SkillCreateIn) -> Path:
        stage = self._new_stage(skill_id)
        self._write_skill_md_sync(stage, request.model_dump(by_alias=False))
        return stage

    def _stage_from_local_path_sync(self, skill_id: str, raw_path: str) -> Path:
        source = Path(raw_path).expanduser()
        try:
            source = source.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise ApiError(
                404,
                "skill_import_source_not_found",
                "Skill 导入路径不存在。",
            ) from error
        stage = self._new_stage(skill_id)
        try:
            if source.is_file():
                if source.name != "SKILL.md":
                    raise ApiError(
                        400,
                        "skill_import_invalid_source",
                        "请选择 SKILL.md，或选择包含 SKILL.md 的文件夹。",
                    )
                shutil.copy2(source, stage / "SKILL.md", follow_symlinks=False)
            elif source.is_dir():
                if source.is_symlink():
                    raise ApiError(400, "skill_invalid", "Skill 不允许包含符号链接。")
                if not (source / "SKILL.md").is_file():
                    raise ApiError(
                        400,
                        "skill_import_invalid_source",
                        "所选文件夹必须包含 SKILL.md。",
                    )
                shutil.rmtree(stage)
                shutil.copytree(source, stage, symlinks=True)
            else:
                raise ApiError(
                    400,
                    "skill_import_invalid_source",
                    "Skill 导入路径必须是 SKILL.md 或文件夹。",
                )
            self._validate_package_sync(stage)
            self._fsync_tree(stage)
            return stage
        except Exception:
            shutil.rmtree(stage.parent, ignore_errors=True)
            raise

    def _stage_from_workspace_sync(
        self, skill_id: str, root: Path, parts: tuple[str, ...]
    ) -> Path:
        stage = self._new_stage(skill_id)
        try:
            if parts[-1] == "SKILL.md":
                with open_directory(root.joinpath(*parts[:-1])) as directory:
                    content = self._read_package_file_sync(
                        directory, "SKILL.md", SKILL_MD_LIMIT
                    )
                (stage / "SKILL.md").write_bytes(content)
            else:
                with open_directory(root.joinpath(*parts)) as directory:
                    self._copy_workspace_package(directory, stage)
            self._fsync_tree(stage)
            return stage
        except Exception:
            shutil.rmtree(stage.parent, ignore_errors=True)
            raise

    def _copy_workspace_package(self, directory: int, stage: Path) -> None:
        remaining = PACKAGE_LIMIT
        entries_left = REMOTE_SKILL_MAX_FILES

        def copy(source: int, target: Path, depth: int) -> None:
            nonlocal remaining, entries_left
            with os.scandir(source) as entries:
                for entry in entries:
                    entries_left -= 1
                    if entries_left < 0 or depth >= 16:
                        raise ApiError(
                            413,
                            "skill_package_too_large",
                            "Skill 包的层级或条目数超过限制。",
                        )
                    if (
                        entry.name
                        in IGNORED_PACKAGE_FILENAMES | IGNORED_PACKAGE_DIRECTORIES
                    ):
                        continue
                    destination = target / entry.name
                    relative = destination.relative_to(stage).as_posix()
                    if entry.is_dir(follow_symlinks=False):
                        if relative.split("/", 1)[0] not in ALLOWED_RESOURCE_ROOTS:
                            raise ApiError(
                                400, "skill_invalid", "Skill 包含不支持的资源目录。"
                            )
                        fd = os.open(
                            entry.name,
                            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=source,
                        )
                        try:
                            destination.mkdir()
                            copy(fd, destination, depth + 1)
                        finally:
                            os.close(fd)
                        continue
                    if relative != "SKILL.md" and not self._resource_path_allowed(
                        relative
                    ):
                        raise ApiError(400, "skill_invalid", "Skill 资源路径无效。")
                    limit = SKILL_MD_LIMIT if relative == "SKILL.md" else RESOURCE_LIMIT
                    content = self._read_package_file_sync(
                        source, entry.name, min(limit, remaining)
                    )
                    destination.write_bytes(content)
                    remaining -= len(content)

        copy(directory, stage, 0)

    async def _download_remote_skill(self, raw_url: str) -> tuple[bytes, str]:
        headers = {
            "Accept": "application/zip, text/markdown, text/plain, */*",
            "Accept-Encoding": "identity",
        }
        network = NetworkProxy(self._store)
        try:
            async with asyncio.timeout(REMOTE_SKILL_TIMEOUT_SECONDS):
                current_url = await asyncio.to_thread(
                    self._validate_remote_url, raw_url
                )
                for _ in range(REMOTE_SKILL_MAX_REDIRECTS + 1):
                    proxy = await network.route(current_url)
                    async with (
                        httpx.AsyncClient(
                            timeout=REMOTE_SKILL_TIMEOUT_SECONDS,
                            follow_redirects=False,
                            trust_env=False,
                            proxy=proxy,
                            headers=headers,
                        ) as client,
                        client.stream("GET", current_url) as response,
                    ):
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location:
                                raise ApiError(
                                    502,
                                    "skill_remote_redirect_invalid",
                                    "Skill 下载重定向缺少目标地址。",
                                )
                            current_url = await asyncio.to_thread(
                                self._validate_remote_url,
                                urljoin(current_url, location),
                            )
                            continue
                        if response.status_code >= 400:
                            raise ApiError(
                                502,
                                "skill_remote_download_failed",
                                "Skill 下载地址返回了错误响应。",
                            )
                        if (
                            response.headers.get("content-encoding", "identity").lower()
                            != "identity"
                        ):
                            raise ApiError(
                                502,
                                "skill_remote_download_failed",
                                "远程地址返回了不支持的传输编码。",
                            )
                        content_length = response.headers.get("content-length", "")
                        if (
                            content_length.isascii()
                            and content_length.isdecimal()
                            and (
                                len(content_length) > 12
                                or int(content_length) > PACKAGE_LIMIT
                            )
                        ):
                            raise ApiError(
                                413,
                                "skill_remote_package_too_large",
                                "远程 Skill 包超过 5 MiB 大小限制。",
                            )
                        body = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
                            if len(body) + len(chunk) > PACKAGE_LIMIT:
                                raise ApiError(
                                    413,
                                    "skill_remote_package_too_large",
                                    "远程 Skill 包超过 5 MiB 大小限制。",
                                )
                            body.extend(chunk)
                        return bytes(body), current_url
        except ApiError:
            raise
        except (httpx.HTTPError, OSError, TimeoutError, ValueError) as error:
            raise ApiError(
                502,
                "skill_remote_download_failed",
                "Skill 下载失败，请检查 HTTPS 地址后重试。",
            ) from error
        raise ApiError(
            502,
            "skill_remote_redirect_invalid",
            "Skill 下载重定向次数超过限制。",
        )

    @classmethod
    def _validate_remote_url(cls, raw_url: str) -> str:
        parsed = urlsplit(raw_url.strip())
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ApiError(
                400,
                "skill_remote_url_invalid",
                "Skill 下载地址必须是无凭据的 HTTPS URL。",
            )
        host = parsed.hostname.rstrip(".").lower()
        try:
            port = parsed.port or 443
        except ValueError as error:
            raise ApiError(
                400,
                "skill_remote_url_invalid",
                "Skill 下载地址端口无效。",
            ) from error
        try:
            addresses = socket.getaddrinfo(
                host,
                port,
                type=socket.SOCK_STREAM,
            )
        except OSError as error:
            raise ApiError(
                502,
                "skill_remote_target_unavailable",
                "Skill 下载地址无法解析。",
            ) from error
        if not addresses:
            raise ApiError(
                502,
                "skill_remote_target_unavailable",
                "Skill 下载地址无法解析。",
            )
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address[4][0])
            except ValueError as error:
                raise ApiError(
                    502,
                    "skill_remote_target_unavailable",
                    "Skill 下载地址解析结果无效。",
                ) from error
            if not ip.is_global:
                raise ApiError(
                    403,
                    "skill_remote_target_forbidden",
                    "为保护本机安全，Skill 下载不允许访问内网或本机地址。",
                )
        return urlunsplit(
            (
                "https",
                parsed.netloc,
                parsed.path or "/",
                parsed.query,
                "",
            )
        )

    def _stage_from_remote_bytes_sync(
        self,
        skill_id: str,
        body: bytes,
        source_url: str,
    ) -> Path:
        stage = self._new_stage(skill_id)
        try:
            archive_stream = io.BytesIO(body)
            if zipfile.is_zipfile(archive_stream):
                unpack = stage.parent / f"{skill_id}-unpack"
                unpack.mkdir(parents=True, exist_ok=False)
                try:
                    with zipfile.ZipFile(archive_stream) as archive:
                        infos = archive.infolist()
                        if len(infos) > REMOTE_SKILL_MAX_FILES:
                            raise ApiError(
                                413,
                                "skill_remote_archive_too_many_files",
                                "远程 Skill 压缩包文件数量超过限制。",
                            )
                        total_size = sum(max(0, info.file_size) for info in infos)
                        if total_size > PACKAGE_LIMIT:
                            raise ApiError(
                                413,
                                "skill_remote_package_too_large",
                                "远程 Skill 解压后超过 5 MiB 大小限制。",
                            )
                        for info in infos:
                            relative = PurePosixPath(info.filename)
                            if (
                                relative.is_absolute()
                                or not relative.parts
                                or ".." in relative.parts
                            ):
                                raise ApiError(
                                    400,
                                    "skill_remote_archive_unsafe",
                                    "远程 Skill 压缩包包含不安全路径。",
                                )
                            mode = (info.external_attr >> 16) & 0o170000
                            if mode == stat.S_IFLNK:
                                raise ApiError(
                                    400,
                                    "skill_remote_archive_unsafe",
                                    "远程 Skill 压缩包不允许包含符号链接。",
                                )
                            target = unpack.joinpath(*relative.parts)
                            if info.is_dir():
                                target.mkdir(parents=True, exist_ok=True)
                                continue
                            target.parent.mkdir(parents=True, exist_ok=True)
                            with (
                                archive.open(info) as source,
                                target.open("wb") as dest,
                            ):
                                shutil.copyfileobj(source, dest)
                    candidates = list(unpack.rglob("SKILL.md"))
                    if len(candidates) != 1:
                        raise ApiError(
                            400,
                            "skill_remote_archive_invalid",
                            "远程 Skill 压缩包必须包含唯一的 SKILL.md。",
                        )
                    source_root = candidates[0].parent
                    shutil.rmtree(stage)
                    shutil.copytree(source_root, stage, symlinks=False)
                finally:
                    shutil.rmtree(unpack, ignore_errors=True)
            else:
                stage.joinpath("SKILL.md").write_bytes(body)
            self._fsync_tree(stage)
            return stage
        except Exception:
            shutil.rmtree(stage.parent, ignore_errors=True)
            raise

    def _stage_existing_sync(self, skill_id: str) -> Path:
        source = self._content_path(skill_id)
        self._validate_package_sync(source)
        stage = self._new_stage(skill_id)
        shutil.rmtree(stage)
        shutil.copytree(source, stage, symlinks=True)
        self._fsync_tree(stage)
        return stage

    def _new_stage(self, skill_id: str) -> Path:
        parent = self._store.path(f"extensions/skills/staging/{uuid4().hex}")
        stage = parent / skill_id
        stage.mkdir(parents=True, exist_ok=False)
        return stage

    def _content_path(self, skill_id: str) -> Path:
        if not re.fullmatch(r"skill_[0-9a-f]{32}", skill_id):
            raise ApiError(404, "skill_not_found", "Skill 不存在。")
        return self._extensions_path(f"skills/{skill_id}")

    def _extensions_path(self, relative: str) -> Path:
        root = (self._store.data_dir / "extensions").resolve()
        candidate = (root / relative).resolve()
        if os.path.commonpath((str(root), str(candidate))) != str(root):
            raise RuntimeError("Skill 扩展目录路径越界。")
        return candidate

    def _journal_content_path(self, journal: JsonObject, prefix: str) -> Path | None:
        data_relative = journal.get(f"{prefix}DataRelative")
        if isinstance(data_relative, str):
            return self._extensions_path(data_relative)
        legacy_relative = journal.get(f"{prefix}Relative")
        if isinstance(legacy_relative, str):
            return self._store.path(legacy_relative)
        return None

    def _migrate_legacy_content_sync(self) -> None:
        """把旧版内部 Skill 内容原子迁移到应用级 extensions 目录。"""
        legacy_root = self._store.path("extensions/skills/content")
        if not legacy_root.is_dir():
            return
        target_root = self._extensions_path("skills")
        target_root.mkdir(parents=True, exist_ok=True)
        for source in sorted(legacy_root.iterdir()):
            if not source.is_dir() or not re.fullmatch(
                r"skill_[0-9a-f]{32}", source.name
            ):
                continue
            target = target_root / source.name
            if target.exists():
                if self._package_sha256_sync(source) == self._package_sha256_sync(
                    target
                ):
                    shutil.rmtree(source)
                continue
            try:
                os.replace(source, target)
            except OSError:
                shutil.copytree(source, target, symlinks=False)
                self._fsync_tree(target)
                shutil.rmtree(source)
        self._store._fsync_directory(target_root)

    def _write_skill_md_sync(self, root: Path, values: dict[str, Any]) -> None:
        name = str(values.get("name", "")).strip()
        frontmatter: dict[str, Any] = {
            "name": name,
            "description": str(values.get("description", "")).strip(),
        }
        for key in ("license", "compatibility"):
            if values.get(key) is not None:
                frontmatter[key] = str(values[key])
        metadata = values.get("metadata") or {}
        if metadata:
            frontmatter["metadata"] = metadata
        tools = values.get("allowed_tools") or values.get("allowedTools") or []
        if tools:
            frontmatter["allowed-tools"] = tools
        payload = (
            "---\n"
            + self._dump_safe_frontmatter(frontmatter)
            + "---\n"
            + str(values.get("instructions", ""))
        )
        encoded = payload.encode("utf-8")
        if len(encoded) > SKILL_MD_LIMIT:
            raise ApiError(
                413, "skill_package_too_large", "SKILL.md 超过 256 KiB 上限。"
            )
        path = root / "SKILL.md"
        path.write_bytes(encoded)
        self._fsync_tree(root)

    def _validate_package_sync(self, root: Path) -> PackageValidation:
        if not root.is_dir() or root.is_symlink():
            raise ApiError(400, "skill_invalid", "Skill 内容目录无效。")
        files: list[tuple[str, bytes, bool]] = []
        total = 0
        for current, directories, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            for directory in list(directories):
                path = current_path / directory
                if directory in IGNORED_PACKAGE_DIRECTORIES:
                    directories.remove(directory)
                    continue
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode):
                    raise ApiError(400, "skill_invalid", "Skill 不允许包含符号链接。")
                relative = path.relative_to(root).as_posix()
                if relative.split("/", 1)[0] not in ALLOWED_RESOURCE_ROOTS:
                    raise ApiError(400, "skill_invalid", "Skill 包含不支持的资源目录。")
            for filename in filenames:
                path = current_path / filename
                if filename in IGNORED_PACKAGE_FILENAMES:
                    continue
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ApiError(
                        400, "skill_invalid", "Skill 不允许包含链接或非常规文件。"
                    )
                relative = path.relative_to(root).as_posix()
                normalized = self._normalize_package_path(relative)
                if normalized != "SKILL.md" and not self._resource_path_allowed(
                    normalized
                ):
                    raise ApiError(400, "skill_invalid", "Skill 资源路径无效。")
                limit = SKILL_MD_LIMIT if normalized == "SKILL.md" else RESOURCE_LIMIT
                if info.st_size > limit:
                    raise ApiError(
                        413, "skill_package_too_large", "Skill 资源超过大小上限。"
                    )
                content = self._read_package_file_sync(root, normalized, limit)
                if len(content) > limit:
                    raise ApiError(
                        413, "skill_package_too_large", "Skill 资源超过大小上限。"
                    )
                total += len(content)
                if total > PACKAGE_LIMIT:
                    raise ApiError(
                        413, "skill_package_too_large", "Skill 包超过 5 MiB 上限。"
                    )
                binary = b"\x00" in content
                if not binary:
                    try:
                        content.decode("utf-8")
                    except UnicodeDecodeError:
                        binary = True
                files.append((normalized, content, binary))
        skill_file = next((item for item in files if item[0] == "SKILL.md"), None)
        if skill_file is None or skill_file[2]:
            raise ApiError(400, "skill_invalid", "SKILL.md 缺失或不是 UTF-8 文本。")
        parsed, instructions = self._parse_skill_md(skill_file[1])
        errors = self._frontmatter_errors(parsed, instructions)
        resources = [
            SkillResourceOut(
                relativePath=relative,
                mediaType=mimetypes.guess_type(relative)[0],
                size=len(content),
                binary=binary,
            )
            for relative, content, binary in sorted(files)
            if relative != "SKILL.md"
        ]
        metadata_raw = parsed.get("metadata", {})
        metadata = (
            {str(key): str(value) for key, value in metadata_raw.items()}
            if isinstance(metadata_raw, dict)
            else {}
        )
        author = parsed.get("author")
        if isinstance(author, str) and author:
            metadata.setdefault("author", author)
        tools_raw = parsed.get("allowed-tools", [])
        allowed_tools = (
            [str(item) for item in tools_raw]
            if isinstance(tools_raw, list)
            else str(tools_raw).split()
        )
        version = metadata.get("version")
        return PackageValidation(
            name=str(parsed.get("name", "")),
            description=str(parsed.get("description", "")),
            license=self._optional_string(parsed.get("license")),
            compatibility=self._optional_string(parsed.get("compatibility")),
            metadata=metadata,
            allowed_tools=allowed_tools,
            version=version,
            instructions=instructions,
            content_sha256=self._package_sha256(files),
            errors=errors,
            resources=resources,
            total_bytes=total,
        )

    def _parse_skill_md(self, content: bytes) -> tuple[dict[str, Any], str]:
        text = content.decode("utf-8")
        if not text.startswith("---\n"):
            raise ApiError(400, "skill_invalid", "SKILL.md 缺少 YAML frontmatter。")
        marker = text.find("\n---\n", 4)
        if marker < 0:
            raise ApiError(400, "skill_invalid", "SKILL.md frontmatter 未闭合。")
        source = text[4:marker]
        parsed = self._parse_safe_frontmatter(source)
        return parsed, text[marker + 5 :]

    @staticmethod
    def _dump_safe_frontmatter(values: dict[str, Any]) -> str:
        """输出冻结字段的 JSON-compatible YAML，避免对象 tag 与 alias。"""
        lines: list[str] = []
        for key, value in values.items():
            lines.append(
                f"{key}: {json.dumps(value, ensure_ascii=False, separators=(',', ':'))}"
            )
        return "\n".join(lines) + "\n"

    def _parse_safe_frontmatter(self, source: str) -> dict[str, Any]:
        """解析冻结 frontmatter 的安全 YAML 子集，不构造任意 Python 对象。"""
        allowed = {
            "name",
            "description",
            "author",
            "license",
            "compatibility",
            "metadata",
            "allowed-tools",
        }
        result: dict[str, Any] = {}
        lines = source.splitlines()
        index = 0
        while index < len(lines):
            raw = lines[index]
            index += 1
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            if raw.startswith((" ", "\t")) or ":" not in raw:
                raise ApiError(400, "skill_invalid", "Skill YAML 格式无效。")
            key, raw_value = raw.split(":", 1)
            key = key.strip()
            if key not in allowed or key in result or key == "<<":
                raise ApiError(400, "skill_invalid", "Skill YAML 字段无效。")
            value = raw_value.strip()
            if value:
                result[key] = self._parse_safe_yaml_value(value)
                continue
            nested: dict[str, str] | list[str]
            nested = [] if key == "allowed-tools" else {}
            while index < len(lines) and lines[index].startswith("  "):
                child = lines[index][2:]
                index += 1
                if child.startswith("-"):
                    if not isinstance(nested, list):
                        raise ApiError(
                            400, "skill_invalid", "Skill YAML 嵌套结构无效。"
                        )
                    parsed_item = self._parse_safe_yaml_value(child[1:].strip())
                    if not isinstance(parsed_item, str):
                        raise ApiError(400, "skill_invalid", "Skill YAML 列表项无效。")
                    nested.append(parsed_item)
                    continue
                if not isinstance(nested, dict) or ":" not in child:
                    raise ApiError(400, "skill_invalid", "Skill YAML 嵌套结构无效。")
                child_key, child_value = child.split(":", 1)
                child_key = child_key.strip()
                parsed_value = self._parse_safe_yaml_value(child_value.strip())
                if (
                    not child_key
                    or child_key in nested
                    or not isinstance(parsed_value, str)
                ):
                    raise ApiError(400, "skill_invalid", "Skill YAML metadata 无效。")
                nested[child_key] = parsed_value
            result[key] = nested
        return result

    @staticmethod
    def _parse_safe_yaml_value(value: str) -> Any:
        stripped = value.strip()
        if not stripped:
            return ""
        if stripped.startswith(("!", "&", "*")) or stripped == "<<":
            raise ApiError(400, "skill_invalid", "Skill YAML 包含不安全结构。")
        if stripped[0] in {'"', "[", "{"}:
            try:
                return json.loads(stripped)
            except json.JSONDecodeError as error:
                raise ApiError(400, "skill_invalid", "Skill YAML 值无效。") from error
        if stripped.startswith("'"):
            if len(stripped) < 2 or not stripped.endswith("'"):
                raise ApiError(400, "skill_invalid", "Skill YAML 值无效。")
            return stripped[1:-1].replace("''", "'")
        if stripped in {"null", "~"}:
            return None
        return stripped

    def _frontmatter_errors(
        self, parsed: dict[str, Any], instructions: str
    ) -> list[SkillValidationErrorOut]:
        errors: list[SkillValidationErrorOut] = []
        name = parsed.get("name")
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 128
            or any(ord(character) < 32 for character in name)
        ):
            errors.append(
                self._validation_error(
                    "skill_name_invalid", "Skill 名称格式无效。", "name"
                )
            )
        description = parsed.get("description")
        if not isinstance(description, str) or not 1 <= len(description) <= 1024:
            errors.append(
                self._validation_error(
                    "skill_description_invalid", "Skill 描述长度无效。", "description"
                )
            )
        compatibility = parsed.get("compatibility")
        if compatibility is not None and (
            not isinstance(compatibility, str) or len(compatibility) > 500
        ):
            errors.append(
                self._validation_error(
                    "skill_compatibility_invalid",
                    "Skill compatibility 长度无效。",
                    "compatibility",
                )
            )
        author = parsed.get("author")
        if author is not None and (not isinstance(author, str) or len(author) > 200):
            errors.append(
                self._validation_error(
                    "skill_author_invalid",
                    "Skill author 长度无效。",
                    "author",
                )
            )
        metadata = parsed.get("metadata", {})
        if not isinstance(metadata, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in metadata.items()
        ):
            errors.append(
                self._validation_error(
                    "skill_metadata_invalid",
                    "Skill metadata 必须是字符串映射。",
                    "metadata",
                )
            )
        tools = parsed.get("allowed-tools", [])
        if not (
            isinstance(tools, str)
            or (
                isinstance(tools, list)
                and all(isinstance(item, str) and item for item in tools)
            )
        ):
            errors.append(
                self._validation_error(
                    "skill_allowed_tools_invalid",
                    "Skill allowed-tools 格式无效。",
                    "allowedTools",
                )
            )
        estimated_tokens = max(1, len(instructions) // 4)
        if (
            len(instructions.splitlines()) > MAX_CONTEXT_LINES
            or estimated_tokens > MAX_CONTEXT_TOKENS
        ):
            errors.append(
                self._validation_error(
                    "skill_context_too_large",
                    "Skill 指令超过可激活上限，请精简后重试。",
                    "instructions",
                )
            )
        return errors

    @staticmethod
    def _validation_error(
        code: str, message: str, field: str
    ) -> SkillValidationErrorOut:
        return SkillValidationErrorOut(code=code, message=message, field=field)

    def _record_from_validation(
        self,
        *,
        skill_id: str,
        validation: PackageValidation,
        enabled: bool,
        revision: int,
        created_at: int,
        updated_at: int,
    ) -> JsonObject:
        return {
            "id": skill_id,
            "name": validation.name,
            "description": validation.description,
            "enabled": enabled,
            "license": validation.license,
            "compatibility": validation.compatibility,
            "metadata": validation.metadata,
            "allowedTools": validation.allowed_tools,
            "version": validation.version,
            "contentRelativePath": f"extensions/skills/{skill_id}",
            "contentSha256": validation.content_sha256,
            "validationStatus": validation.status,
            "validationErrors": [item.model_dump() for item in validation.errors],
            "resourceCount": len(validation.resources),
            "totalBytes": validation.total_bytes,
            "revision": revision,
            "createdAt": created_at,
            "updatedAt": updated_at,
            "deletedAt": None,
        }

    def _out(self, record: JsonObject) -> SkillOut:
        return SkillOut.model_validate(
            {
                key: value
                for key, value in record.items()
                if key not in {"contentRelativePath", "deletedAt"}
            }
        )

    def _detail(
        self, record: JsonObject, validation: PackageValidation
    ) -> SkillDetailOut:
        return SkillDetailOut(
            **self._out(record).model_dump(),
            instructions=validation.instructions,
            resources=validation.resources,
        )

    def _merged_values(
        self,
        current: JsonObject,
        validation: PackageValidation,
        request: SkillUpdateIn,
    ) -> dict[str, Any]:
        values = self._validation_values(validation, enabled=bool(current["enabled"]))
        for field in request.model_fields_set:
            if field == "expected_revision":
                continue
            value = getattr(request, field)
            values[field] = value
        return values

    @staticmethod
    def _validation_values(
        validation: PackageValidation, *, enabled: bool
    ) -> dict[str, Any]:
        return {
            "name": validation.name,
            "description": validation.description,
            "instructions": validation.instructions,
            "license": validation.license,
            "compatibility": validation.compatibility,
            "metadata": validation.metadata,
            "allowed_tools": validation.allowed_tools,
            "enabled": enabled,
        }

    @staticmethod
    def _normalize_package_path(value: str) -> str:
        path = PurePosixPath(value)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ApiError(400, "skill_invalid", "Skill 资源路径无效。")
        return path.as_posix()

    def _normalize_resource_path(self, value: str) -> str:
        normalized = self._normalize_package_path(value)
        if normalized == "SKILL.md" or not self._resource_path_allowed(normalized):
            raise ApiError(400, "skill_invalid", "Skill 资源路径无效。")
        return normalized

    @staticmethod
    def _resource_path_allowed(normalized: str) -> bool:
        root = normalized.split("/", 1)[0]
        return root in ALLOWED_RESOURCE_ROOTS or root in ALLOWED_ROOT_RESOURCE_FILES

    @staticmethod
    def _package_sha256(files: list[tuple[str, bytes, bool]]) -> str:
        digest = hashlib.sha256()
        for relative, content, _binary in sorted(files):
            digest.update(relative.encode("utf-8"))
            digest.update(b"\0")
            digest.update(content)
            digest.update(b"\0")
        return digest.hexdigest()

    def _package_sha256_sync(self, root: Path) -> str:
        return self._validate_package_sync(root).content_sha256

    def _read_text_resource_sync(self, root: Path, relative: str) -> str:
        content = self._read_package_file_sync(root, relative, RESOURCE_LIMIT)
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ApiError(
                400, "skill_invalid", "Skill 资源不是 UTF-8 文本。"
            ) from error

    @staticmethod
    def _read_package_file_sync(root: Path | int, relative: str, limit: int) -> bytes:
        """从 package 根 fd 逐级 nofollow 打开，避免链接替换逃逸。"""
        parts = PurePosixPath(relative).parts
        descriptors: list[int] = []
        try:
            current = (
                os.dup(root)
                if isinstance(root, int)
                else os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            )
            descriptors.append(current)
            for component in parts[:-1]:
                current = os.open(
                    component,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=current,
                )
                descriptors.append(current)
            file_descriptor = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=current,
            )
            descriptors.append(file_descriptor)
            info = os.fstat(file_descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise OSError("invalid skill resource")
            if info.st_size > limit:
                raise ApiError(
                    413, "skill_package_too_large", "Skill 资源超过大小上限。"
                )
            chunks: list[bytes] = []
            received = 0
            while True:
                chunk = os.read(file_descriptor, min(64 * 1024, limit + 1 - received))
                if not chunk:
                    break
                chunks.append(chunk)
                received += len(chunk)
                if received > limit:
                    raise ApiError(
                        413, "skill_package_too_large", "Skill 资源超过大小上限。"
                    )
            return b"".join(chunks)
        except ApiError:
            raise
        except OSError as error:
            raise ApiError(400, "skill_invalid", "Skill 资源读取失败。") from error
        finally:
            for descriptor in reversed(descriptors):
                os.close(descriptor)

    @staticmethod
    def _optional_string(value: Any) -> str | None:
        return value if isinstance(value, str) else None

    @staticmethod
    def _fsync_tree(root: Path) -> None:
        for path in sorted(root.rglob("*"), reverse=True):
            if path.is_file():
                with path.open("rb") as handle:
                    os.fsync(handle.fileno())
            elif path.is_dir():
                LocalStore._fsync_directory(path)
        LocalStore._fsync_directory(root)
        LocalStore._fsync_directory(root.parent)

    def _cleanup_unreferenced_stage_sync(self, stage: Path) -> None:
        relative = self._store_relative(stage)
        for journal_path in self._store.path("extensions/skills/journal").glob(
            "*.json"
        ):
            try:
                journal = json.loads(journal_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(journal, dict):
                if journal.get("stageRelative") == relative:
                    return
                entries = journal.get("entries")
                if isinstance(entries, list) and any(
                    isinstance(entry, dict) and entry.get("stageRelative") == relative
                    for entry in entries
                ):
                    return
        shutil.rmtree(stage.parent, ignore_errors=True)

    def _store_relative(self, path: Path) -> str:
        """统一按 canonical store root 计算 journal 相对路径。"""
        return (
            path.resolve(strict=False)
            .relative_to(self._store.root.resolve())
            .as_posix()
        )

    @staticmethod
    def _encode_cursor(enabled: bool | None, record: JsonObject) -> str:
        payload = {
            "enabled": enabled,
            "updatedAt": record["updatedAt"],
            "id": record["id"],
        }
        return (
            base64.urlsafe_b64encode(
                json.dumps(payload, separators=(",", ":")).encode()
            )
            .decode()
            .rstrip("=")
        )

    @staticmethod
    def _decode_cursor(cursor: str, enabled: bool | None) -> tuple[int, str]:
        try:
            payload = json.loads(
                base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            )
            if not isinstance(payload, dict):
                raise ValueError
            if payload.get("enabled") is not enabled:
                raise ValueError
            return int(payload["updatedAt"]), str(payload["id"])
        except (
            ValueError,
            TypeError,
            KeyError,
            UnicodeDecodeError,
            binascii.Error,
            json.JSONDecodeError,
        ) as error:
            raise ApiError(
                400, "invalid_skill_cursor", "Skill 分页游标无效。"
            ) from error

    @staticmethod
    def _encode_resource_cursor(skill_id: str, relative_path: str) -> str:
        payload = {"skillId": skill_id, "relativePath": relative_path}
        return (
            base64.urlsafe_b64encode(
                json.dumps(payload, separators=(",", ":")).encode()
            )
            .decode()
            .rstrip("=")
        )

    @staticmethod
    def _decode_resource_cursor(cursor: str, skill_id: str) -> str:
        try:
            payload = json.loads(
                base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
            )
            if not isinstance(payload, dict):
                raise ValueError
            if payload.get("skillId") != skill_id:
                raise ValueError
            return str(payload["relativePath"])
        except (
            ValueError,
            TypeError,
            KeyError,
            UnicodeDecodeError,
            binascii.Error,
            json.JSONDecodeError,
        ) as error:
            raise ApiError(
                400, "invalid_skill_cursor", "Skill 分页游标无效。"
            ) from error
