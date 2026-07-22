from __future__ import annotations

import asyncio
import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import PurePath
from typing import Any, Protocol, cast
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from app.errors import ApiError
from app.schemas.mcp import (
    McpCapabilityPageOut,
    McpCapabilityType,
    McpHttpConfigIn,
    McpHttpConfigOut,
    McpHttpRuntimeInternalIn,
    McpProbeOut,
    McpRuntimeContextIn,
    McpRuntimeSnapshotResult,
    McpSecretStateOut,
    McpSecretValueIn,
    McpServerCreateIn,
    McpServerDetailOut,
    McpServerManagementInternalIn,
    McpServerOut,
    McpServerPageOut,
    McpServerRuntimeInternalIn,
    McpServerUpdateIn,
    McpStdioConfigIn,
    McpStdioConfigOut,
    McpStdioRuntimeInternalIn,
)
from app.schemas.skills import AgentExtensionsSnapshotInternalIn
from app.services.ai_client import AiServiceError
from app.services.extensions import (
    MCP_REPAIR_MARKER,
    MCP_RUNTIME_EVENTS,
    MCP_RUNTIME_INDEX,
    MCP_SERVERS_EVENTS,
    MCP_SERVERS_INDEX,
    bump_registry_revision,
    registry_revision,
)
from app.services.keychain import KeychainError, McpSecretStore
from app.store import JsonObject, LocalStore, StoreTransactionCommitError, now_ms

WORKSPACES_INDEX = "workspaces/index.json"
SCHEMA_LIMIT = 256 * 1024
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ENV_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
HEADER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,127}$")
SHELL_META_PATTERN = re.compile(r"[|&;<>()$`\n\r\x00]")


class McpAiClient(Protocol):
    async def probe_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut: ...

    async def restart_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut: ...

    async def delete_mcp_connection(self, server_id: str) -> None: ...

    async def list_mcp_capabilities(
        self,
        server_id: str,
        payload: dict[str, Any],
        *,
        cursor: str | None,
        limit: int,
        capability_type: McpCapabilityType,
    ) -> McpCapabilityPageOut: ...


Resolver = Callable[[str, int], Awaitable[list[str]]]


class McpService:
    def __init__(
        self,
        store: LocalStore,
        ai_client: McpAiClient,
        secrets: McpSecretStore,
        *,
        resolver: Resolver | None = None,
    ) -> None:
        self._store = store
        self._ai = ai_client
        self._secrets = secrets
        self._resolver = resolver or self._resolve_host

    async def initialize(self) -> None:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                server_index = self._server_index()
                self._store.write_json(MCP_SERVERS_INDEX, server_index)
                runtime_events = self._store.read_jsonl(MCP_RUNTIME_EVENTS)
                runtime = self._rebuild_runtime(runtime_events)
                changed = False
                for item in cast(dict[str, JsonObject], runtime["items"]).values():
                    if item.get("runtimeStatus") in {"connected", "starting"}:
                        item["runtimeStatus"] = "unknown"
                        item["lastErrorCode"] = None
                        item["lastCheckedAt"] = now_ms()
                        self._append_runtime_event(item, "runtime_reconciled")
                        changed = True
                if runtime_events or changed:
                    runtime["revision"] = len(
                        self._store.read_jsonl(MCP_RUNTIME_EVENTS)
                    )
                    self._store.write_json(MCP_RUNTIME_INDEX, runtime)

    async def list_servers(
        self,
        *,
        cursor: str | None,
        limit: int,
    ) -> McpServerPageOut:
        async with self._store.transaction():
            records = [
                record
                for record in self._server_records()
                if record.get("deletedAt") is None
            ]
            runtime = self._runtime_records()
        records.sort(
            key=lambda item: (int(item["updatedAt"]), str(item["id"])),
            reverse=True,
        )
        boundary = self._decode_cursor(cursor) if cursor else None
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
            next_cursor = self._encode_cursor(last)
            page = page[:limit]
        return McpServerPageOut(
            items=[self._out(item, runtime.get(str(item["id"]))) for item in page],
            nextCursor=next_cursor,
        )

    async def create_server(self, request: McpServerCreateIn) -> McpServerOut:
        server_id = f"mcp_{uuid4().hex}"
        normalized = await self._normalize_create(request)
        timestamp = now_ms()
        async with self._store.mcp_lock:
            async with self._store.transaction():
                self._ensure_slug_available(str(normalized["slug"]))
            configured = {item.name for item in request.secret_values}
            declared = self._declared_secret_names(normalized)
            if len(configured) != len(request.secret_values) or not configured.issubset(
                declared
            ):
                raise ApiError(400, "mcp_config_invalid", "MCP secret 名称无效或重复。")
            self._validate_secret_values(request.secret_values)
            if request.enabled and not declared.issubset(configured):
                raise ApiError(
                    422, "mcp_secret_missing", "启用 MCP 服务前必须配置全部 secret。"
                )
            record = {
                "id": server_id,
                **normalized,
                "enabled": request.enabled,
                "secretStates": [
                    {"name": name, "configured": name in configured}
                    for name in sorted(declared)
                ],
                "configRevision": 1,
                "createdAt": timestamp,
                "updatedAt": timestamp,
                "deletedAt": None,
            }
            record["configSha256"] = self._config_sha(record)
            updates = {item.name: item.value for item in request.secret_values}
            await self._commit_with_secret_compensation(
                server_id=server_id,
                old_record=None,
                new_record=record,
                updates=updates,
                deletes=set(),
                event_kind="server_created",
            )
            return self._out(record, None)

    async def get_server(self, server_id: str) -> McpServerDetailOut:
        async with self._store.transaction():
            record = self._require_server(server_id)
            runtime = self._runtime_records().get(server_id)
        return McpServerDetailOut.model_validate(
            self._out(record, runtime).model_dump(by_alias=True)
        )

    async def update_server(
        self, server_id: str, request: McpServerUpdateIn
    ) -> McpServerOut:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                current = self._require_server(server_id)
            normalized = await self._normalize_update(current, request)
            self._ensure_slug_available(
                str(normalized["slug"]),
                excluding=server_id,
            )
            old_states = {
                str(item["name"]): bool(item.get("configured"))
                for item in cast(list[JsonObject], current.get("secretStates", []))
                if isinstance(item, dict) and isinstance(item.get("name"), str)
            }
            declared = self._declared_secret_names(normalized)
            updates = {item.name: item.value for item in request.secret_values}
            if len(updates) != len(request.secret_values):
                raise ApiError(400, "mcp_config_invalid", "MCP secret 名称不能重复。")
            self._validate_secret_values(request.secret_values)
            unknown_updates = set(updates) - declared
            unknown_clears = set(request.clear_secret_names) - set(old_states)
            if unknown_updates or unknown_clears:
                raise ApiError(400, "mcp_config_invalid", "MCP secret 名称无效。")
            deletes = (set(old_states) - declared) | set(request.clear_secret_names)
            configured = {
                name
                for name in declared
                if (old_states.get(name, False) and name not in deletes)
                or name in updates
            }
            if bool(normalized["enabled"]) and not declared.issubset(configured):
                raise ApiError(
                    422, "mcp_secret_missing", "启用 MCP 服务前必须配置全部 secret。"
                )
            record = {
                **current,
                **normalized,
                "secretStates": [
                    {"name": name, "configured": name in configured}
                    for name in sorted(declared)
                ],
                "configRevision": int(current["configRevision"]) + 1,
                "updatedAt": now_ms(),
            }
            record["configSha256"] = self._config_sha(record)
            await self._commit_with_secret_compensation(
                server_id=server_id,
                old_record=current,
                new_record=record,
                updates=updates,
                deletes=deletes,
                event_kind="server_updated",
            )
            await self._mark_runtime_unknown(server_id, record)
        if not await self._close_connection_best_effort(server_id):
            await self._mark_connection_error_if_current(record)
        return self._out(record, self._runtime_records().get(server_id))

    async def delete_server(self, server_id: str) -> None:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                current = self._require_server(server_id)
            names = {
                str(item["name"])
                for item in cast(list[JsonObject], current.get("secretStates", []))
                if isinstance(item, dict)
                and item.get("configured") is True
                and isinstance(item.get("name"), str)
            }
            record = {**current, "deletedAt": now_ms(), "updatedAt": now_ms()}
            await self._commit_with_secret_compensation(
                server_id=server_id,
                old_record=current,
                new_record=record,
                updates={},
                deletes=names,
                event_kind="server_deleted",
            )
            await self._mark_runtime_unknown(server_id, record, status="stopped")
        if not await self._close_connection_best_effort(server_id):
            await self._mark_runtime_unknown(
                server_id,
                record,
                status="stopped",
                error_code="mcp_runtime_unavailable",
                orphan_cleanup=True,
            )

    async def probe_server(
        self, server_id: str, context: McpRuntimeContextIn
    ) -> McpProbeOut:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                record = self._require_server(server_id)
                runtime = self._runtime_records().get(server_id)
            workspace_id, workspace_path = await self._management_workspace(
                record, context.workspace_id
            )
            if (
                runtime is not None
                and runtime.get("lastProbeRevision") == record["configRevision"]
                and runtime.get("runtimeStatus")
                in {"starting", "connected", "degraded", "stopped"}
            ):
                return self._probe_from_runtime(server_id, runtime)
            try:
                result = await self._ai.probe_mcp_server(
                    server_id,
                    await self._management_payload(
                        record, workspace_id, workspace_path
                    ),
                )
            except AiServiceError as error:
                raise self._map_ai_error(error) from None
            await self._save_probe(record, result, probe=True)
            return result

    async def restart_server(
        self, server_id: str, context: McpRuntimeContextIn
    ) -> McpProbeOut:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                record = self._require_server(server_id)
            if record.get("enabled") is not True:
                raise ApiError(
                    409, "mcp_server_disabled", "未启用的 MCP 服务不能重启。"
                )
            workspace_id, workspace_path = await self._management_workspace(
                record, context.workspace_id
            )
            try:
                result = await self._ai.restart_mcp_server(
                    server_id,
                    await self._management_payload(
                        record, workspace_id, workspace_path
                    ),
                )
            except AiServiceError as error:
                raise self._map_ai_error(error) from None
            await self._save_probe(record, result, probe=False)
            return result

    async def list_capabilities(
        self,
        server_id: str,
        *,
        cursor: str | None,
        limit: int,
        capability_type: McpCapabilityType,
        workspace_id: str | None,
    ) -> McpCapabilityPageOut:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                record = self._require_server(server_id)
            resolved_workspace_id, workspace_path = await self._management_workspace(
                record, workspace_id
            )
            try:
                page = await self._ai.list_mcp_capabilities(
                    server_id,
                    await self._management_payload(
                        record, resolved_workspace_id, workspace_path
                    ),
                    cursor=cursor,
                    limit=limit,
                    capability_type=capability_type,
                )
            except AiServiceError as error:
                raise self._map_ai_error(error) from None
        for item in page.items:
            if item.type != capability_type:
                raise ApiError(502, "mcp_protocol_error", "MCP 服务返回了无效能力。")
            if item.input_schema is not None:
                size = len(
                    json.dumps(
                        item.input_schema,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode("utf-8")
                )
                if size > SCHEMA_LIMIT:
                    raise ApiError(
                        413, "mcp_result_too_large", "MCP 能力 schema 超过安全上限。"
                    )
        return page

    async def build_runtime_snapshot(
        self, disabled_mcp_server_ids: list[str] | None = None
    ) -> McpRuntimeSnapshotResult:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                records = [
                    item
                    for item in self._server_records()
                    if item.get("enabled") is True
                    and item.get("deletedAt") is None
                    and item.get("id") not in set(disabled_mcp_server_ids or [])
                ]
            records.sort(key=lambda item: str(item["id"]))
            servers: list[McpServerRuntimeInternalIn] = []
            degraded: list[dict[str, str]] = []
            for record in records:
                try:
                    servers.append(await self._runtime_model(record))
                except (KeychainError, ApiError):
                    degraded.append(
                        {
                            "serverId": str(record["id"]),
                            "code": "mcp_secret_missing",
                            "message": "MCP 服务缺少可用凭据，本次已跳过。",
                        }
                    )
            return McpRuntimeSnapshotResult(
                revision=registry_revision(self._store),
                servers=servers,
                degradedReasons=degraded,
            )

    async def extend_snapshot(
        self,
        snapshot: AgentExtensionsSnapshotInternalIn,
        disabled_mcp_server_ids: list[str] | None = None,
    ) -> AgentExtensionsSnapshotInternalIn:
        runtime = await self.build_runtime_snapshot(disabled_mcp_server_ids)
        body = {
            "registryRevision": snapshot.registry_revision,
            "skills": [
                {
                    "id": item.id,
                    "revision": item.revision,
                    "contentSha256": item.content_sha256,
                    "explicitlySelected": item.explicitly_selected,
                }
                for item in snapshot.skills
            ],
            "mcpServers": [
                {
                    "id": item.id,
                    "configRevision": item.config_revision,
                    "configSha256": item.config_sha256,
                }
                for item in runtime.servers
            ],
        }
        digest = hashlib.sha256(
            json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return AgentExtensionsSnapshotInternalIn(
            schemaVersion=2,
            registryRevision=snapshot.registry_revision,
            snapshotSha256=digest,
            skills=snapshot.skills,
            mcpServers=runtime.servers,
            degradedReasons=runtime.degraded_reasons,
        )

    async def _normalize_create(self, request: McpServerCreateIn) -> JsonObject:
        return await self._normalize_config(
            name=request.name,
            slug=request.slug,
            transport=request.transport,
            enabled=request.enabled,
            stdio=request.stdio,
            http=request.http,
        )

    async def _normalize_update(
        self, current: JsonObject, request: McpServerUpdateIn
    ) -> JsonObject:
        fields = request.model_fields_set
        stdio = (
            request.stdio
            if "stdio" in fields
            else (
                McpStdioConfigIn.model_validate(current["stdio"])
                if isinstance(current.get("stdio"), dict)
                else None
            )
        )
        http = (
            request.http
            if "http" in fields
            else (
                McpHttpConfigIn.model_validate(current["http"])
                if isinstance(current.get("http"), dict)
                else None
            )
        )
        return await self._normalize_config(
            name=request.name if request.name is not None else str(current["name"]),
            slug=request.slug if request.slug is not None else str(current["slug"]),
            transport=(
                request.transport
                if request.transport is not None
                else str(current["transport"])
            ),
            enabled=(
                request.enabled
                if request.enabled is not None
                else bool(current["enabled"])
            ),
            stdio=stdio,
            http=http,
        )

    async def _normalize_config(
        self,
        *,
        name: str,
        slug: str,
        transport: str,
        enabled: bool,
        stdio: McpStdioConfigIn | None,
        http: McpHttpConfigIn | None,
    ) -> JsonObject:
        normalized_name = name.strip()
        normalized_slug = slug.strip()
        if not normalized_name or len(normalized_name) > 128:
            raise ApiError(400, "mcp_config_invalid", "MCP 名称无效。")
        if not SLUG_PATTERN.fullmatch(normalized_slug):
            raise ApiError(400, "mcp_config_invalid", "MCP slug 无效。")
        if transport not in {"stdio", "streamable_http"}:
            raise ApiError(
                400, "mcp_transport_unsupported", "仅支持 stdio 与 Streamable HTTP。"
            )
        if transport == "stdio":
            if stdio is None or http is not None:
                raise ApiError(400, "mcp_config_invalid", "stdio 配置不完整。")
            normalized_stdio = self._validate_stdio(stdio)
            return {
                "name": normalized_name,
                "slug": normalized_slug,
                "transport": transport,
                "enabled": enabled,
                "stdio": normalized_stdio,
                "http": None,
            }
        if http is None or stdio is not None:
            raise ApiError(400, "mcp_config_invalid", "HTTP 配置不完整。")
        normalized_http = await self._validate_http(http)
        return {
            "name": normalized_name,
            "slug": normalized_slug,
            "transport": transport,
            "enabled": enabled,
            "stdio": None,
            "http": normalized_http,
        }

    def _validate_stdio(self, config: McpStdioConfigIn) -> JsonObject:
        command = config.command.strip()
        if (
            not command
            or len(command) > 1024
            or (
                not PurePath(command).is_absolute()
                and any(character.isspace() for character in command)
            )
            or SHELL_META_PATTERN.search(command)
        ):
            raise ApiError(400, "mcp_config_invalid", "MCP executable 无效。")
        if any(
            not isinstance(argument, str) or len(argument) > 4096 or "\x00" in argument
            for argument in config.args
        ):
            raise ApiError(400, "mcp_config_invalid", "MCP 参数无效。")
        self._validate_named_values(config.env, ENV_PATTERN, "环境变量")
        secret_names = self._validate_names(config.secret_env_names, ENV_PATTERN)
        if set(config.env) & set(secret_names):
            raise ApiError(400, "mcp_config_invalid", "公开与秘密环境变量不能重名。")
        return {
            "command": command,
            "args": list(config.args),
            "env": dict(config.env),
            "secretEnvNames": secret_names,
            "networkAccess": config.network_access,
        }

    async def _validate_http(self, config: McpHttpConfigIn) -> JsonObject:
        parsed = urlsplit(config.url.strip())
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
        ):
            raise ApiError(400, "mcp_config_invalid", "MCP HTTP 地址无效。")
        host = parsed.hostname.rstrip(".").lower()
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError as error:
            raise ApiError(400, "mcp_config_invalid", "MCP HTTP 端口无效。") from error
        addresses = await self._resolver(host, port)
        if not addresses:
            raise ApiError(403, "mcp_target_forbidden", "MCP 目标无法安全解析。")
        try:
            loopback = all(ipaddress.ip_address(item).is_loopback for item in addresses)
        except ValueError as error:
            raise ApiError(
                403, "mcp_target_forbidden", "MCP 目标无法安全解析。"
            ) from error
        if parsed.scheme == "http" and not loopback:
            raise ApiError(403, "mcp_target_forbidden", "远程 MCP 必须使用 HTTPS。")
        if any(
            not self._address_allowed(item, allow_loopback=loopback)
            for item in addresses
        ):
            raise ApiError(403, "mcp_target_forbidden", "MCP 目标地址被安全策略拒绝。")
        self._validate_named_values(config.headers, HEADER_PATTERN, "HTTP Header")
        secret_names = self._validate_names(
            config.secret_header_names, HEADER_PATTERN, casefold=True
        )
        public_names = {name.casefold() for name in config.headers}
        if public_names & {name.casefold() for name in secret_names}:
            raise ApiError(400, "mcp_config_invalid", "公开与秘密 Header 不能重名。")
        normalized_url = urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, "")
        )
        return {
            "url": normalized_url,
            "headers": dict(config.headers),
            "secretHeaderNames": secret_names,
        }

    async def _runtime_model(self, record: JsonObject) -> McpServerRuntimeInternalIn:
        secret_values: dict[str, str] = {}
        for state in cast(list[JsonObject], record.get("secretStates", [])):
            if state.get("configured") is not True:
                raise ApiError(422, "mcp_secret_missing", "MCP secret 未配置。")
            name = str(state["name"])
            value = await self._secrets.get(self._account(str(record["id"]), name))
            if value is None:
                raise ApiError(422, "mcp_secret_missing", "MCP secret 未配置。")
            secret_values[name] = value
        stdio = None
        http = None
        if isinstance(record.get("stdio"), dict):
            config = cast(JsonObject, record["stdio"])
            env = {
                str(key): str(value)
                for key, value in cast(dict[str, Any], config["env"]).items()
            }
            env.update(secret_values)
            stdio = McpStdioRuntimeInternalIn(
                command=str(config["command"]),
                args=[str(item) for item in cast(list[Any], config["args"])],
                env=env,
                networkAccess=bool(config["networkAccess"]),
            )
        if isinstance(record.get("http"), dict):
            config = cast(JsonObject, record["http"])
            headers = {
                str(key): str(value)
                for key, value in cast(dict[str, Any], config["headers"]).items()
            }
            headers.update(secret_values)
            http = McpHttpRuntimeInternalIn(url=str(config["url"]), headers=headers)
        return McpServerRuntimeInternalIn(
            id=str(record["id"]),
            name=str(record["name"]),
            slug=str(record["slug"]),
            transport=cast(Any, record["transport"]),
            configRevision=int(record["configRevision"]),
            configSha256=str(record["configSha256"]),
            stdio=stdio,
            http=http,
        )

    async def _management_payload(
        self,
        record: JsonObject,
        workspace_id: str | None,
        workspace_path: str | None,
    ) -> dict[str, Any]:
        wrapper = McpServerManagementInternalIn(
            server=await self._runtime_model(record),
            workspaceId=workspace_id,
            workspacePath=workspace_path,
        )
        return wrapper.model_dump(by_alias=True)

    async def _management_workspace(
        self,
        record: JsonObject,
        workspace_id: str | None,
    ) -> tuple[str | None, str | None]:
        if record.get("transport") == "streamable_http":
            return None, None
        if workspace_id is None:
            raise ApiError(
                409,
                "mcp_workspace_required",
                "测试本地 MCP 服务前必须选择工作区。",
            )
        async with self._store.transaction():
            workspace = next(
                (
                    item
                    for item in self._store.read_items(WORKSPACES_INDEX)
                    if item.get("id") == workspace_id
                ),
                None,
            )
        if workspace is None:
            raise self._workspace_target_error()
        raw_path = workspace.get("path")
        if not isinstance(raw_path, str):
            raise self._workspace_target_error()
        workspace_path = await asyncio.to_thread(
            self._validate_management_workspace_path,
            raw_path,
            workspace_id,
        )
        return workspace_id, workspace_path

    @classmethod
    def _validate_management_workspace_path(
        cls, raw_path: str, workspace_id: str
    ) -> str:
        if not os.path.isabs(raw_path):
            raise cls._workspace_target_error()
        canonical_path = os.path.realpath(raw_path)
        if (
            not os.path.exists(canonical_path)
            or not os.path.isdir(canonical_path)
            or not os.access(canonical_path, os.R_OK)
        ):
            raise cls._workspace_target_error()
        expected_workspace_id = (
            "ws_" + hashlib.sha256(canonical_path.encode("utf-8")).hexdigest()[:16]
        )
        if expected_workspace_id != workspace_id:
            raise cls._workspace_target_error()
        return canonical_path

    @staticmethod
    def _workspace_target_error() -> ApiError:
        return ApiError(
            403,
            "mcp_target_forbidden",
            "MCP 工作区不可用或绑定已变化。",
        )

    async def _commit_with_secret_compensation(
        self,
        *,
        server_id: str,
        old_record: JsonObject | None,
        new_record: JsonObject,
        updates: dict[str, str],
        deletes: set[str],
        event_kind: str,
    ) -> None:
        touched = set(updates) | deletes
        old_values: dict[str, str | None] = {}
        try:
            for name in touched:
                old_values[name] = await self._secrets.get(
                    self._account(server_id, name)
                )
            for name, value in updates.items():
                await self._secrets.set(self._account(server_id, name), value)
            for name in deletes - set(updates):
                await self._secrets.delete(self._account(server_id, name))
            async with self._store.transaction():
                if old_record is not None:
                    current = self._require_server(server_id)
                    if current.get("configRevision") != old_record.get(
                        "configRevision"
                    ):
                        raise RuntimeError("MCP 配置状态在事务内发生变化。")
                self._write_server_record(new_record)
                self._store.append_jsonl(
                    MCP_SERVERS_EVENTS,
                    self._safe_server_event(new_record, event_kind),
                )
        except StoreTransactionCommitError as error:
            if error.committed and MCP_SERVERS_INDEX in error.write_set:
                raise ApiError(
                    503,
                    "mcp_runtime_unavailable",
                    "MCP 配置正在完成本地恢复，请稍后重新加载。",
                ) from error
            await self._restore_or_raise_compensation(
                server_id, old_values, touched, error
            )
        except Exception as error:
            if isinstance(error, ApiError) and not touched:
                raise
            await self._restore_or_raise_compensation(
                server_id, old_values, touched, error
            )

    async def _restore_or_raise_compensation(
        self,
        server_id: str,
        old_values: dict[str, str | None],
        touched: set[str],
        error: Exception,
    ) -> None:
        try:
            await self._restore_secrets(server_id, old_values)
        except KeychainError as restore_error:
            self._store.write_durable_json(
                MCP_REPAIR_MARKER,
                {
                    "serverId": server_id,
                    "secretNames": sorted(touched),
                    "createdAt": now_ms(),
                    "code": "mcp_secret_compensation_failed",
                },
            )
            raise ApiError(
                503,
                "mcp_runtime_unavailable",
                "MCP secret 状态需要人工重试，请勿重复提交。",
            ) from restore_error
        if isinstance(error, ApiError):
            raise error
        raise ApiError(
            503, "mcp_runtime_unavailable", "MCP 配置保存失败，请稍后重试。"
        ) from error

    async def _restore_secrets(
        self, server_id: str, old_values: dict[str, str | None]
    ) -> None:
        for name, value in old_values.items():
            account = self._account(server_id, name)
            if value is None:
                await self._secrets.delete(account)
            else:
                await self._secrets.set(account, value)

    async def _save_probe(
        self, record: JsonObject, result: McpProbeOut, *, probe: bool
    ) -> None:
        runtime = {
            "serverId": str(record["id"]),
            "configRevision": int(record["configRevision"]),
            "runtimeStatus": result.runtime_status,
            "negotiatedProtocolVersion": result.negotiated_protocol_version,
            "toolCount": result.tool_count,
            "resourceCount": result.resource_count,
            "promptCount": result.prompt_count,
            "lastErrorCode": result.error_code,
            "lastCheckedAt": now_ms(),
            "lastProbeRevision": int(record["configRevision"]) if probe else None,
        }
        async with self._store.transaction():
            self._write_runtime_record(
                runtime, "probe_completed" if probe else "restart_completed"
            )

    async def _mark_runtime_unknown(
        self,
        server_id: str,
        record: JsonObject,
        *,
        status: str = "unknown",
        error_code: str | None = None,
        orphan_cleanup: bool = False,
    ) -> None:
        runtime = {
            "serverId": server_id,
            "configRevision": int(record["configRevision"]),
            "runtimeStatus": status,
            "negotiatedProtocolVersion": None,
            "toolCount": 0,
            "resourceCount": 0,
            "promptCount": 0,
            "lastErrorCode": error_code,
            "lastCheckedAt": now_ms(),
            "lastProbeRevision": None,
            "orphanCleanup": orphan_cleanup,
        }
        async with self._store.transaction():
            self._write_runtime_record(runtime, "runtime_invalidated")

    async def _mark_connection_error_if_current(self, record: JsonObject) -> None:
        async with self._store.mcp_lock:
            async with self._store.transaction():
                current = next(
                    (
                        item
                        for item in self._server_records()
                        if item.get("id") == record.get("id")
                    ),
                    None,
                )
            if current is None or current.get("configRevision") != record.get(
                "configRevision"
            ):
                return
            await self._mark_runtime_unknown(
                str(record["id"]),
                record,
                error_code="mcp_runtime_unavailable",
            )

    async def _close_connection_best_effort(self, server_id: str) -> bool:
        try:
            await self._ai.delete_mcp_connection(server_id)
        except AiServiceError:
            return False
        return True

    def _write_runtime_record(self, record: JsonObject, kind: str) -> None:
        index = self._runtime_index()
        cast(dict[str, JsonObject], index["items"])[str(record["serverId"])] = dict(
            record
        )
        index["revision"] = int(index.get("revision", 0)) + 1
        self._append_runtime_event(record, kind)
        self._store.write_json(MCP_RUNTIME_INDEX, index)

    def _append_runtime_event(self, record: JsonObject, kind: str) -> None:
        self._store.append_jsonl(
            MCP_RUNTIME_EVENTS,
            {
                "eventId": f"mcprtevt_{uuid4().hex}",
                "kind": kind,
                "record": dict(record),
                "createdAt": now_ms(),
            },
        )

    def _write_server_record(self, record: JsonObject) -> None:
        index = self._server_index()
        cast(dict[str, JsonObject], index["items"])[str(record["id"])] = dict(record)
        index["revision"] = int(index.get("revision", 0)) + 1
        self._store.write_json(MCP_SERVERS_INDEX, index)
        bump_registry_revision(self._store)

    def _safe_server_event(self, record: JsonObject, kind: str) -> JsonObject:
        return {
            "eventId": f"mcpsevt_{uuid4().hex}",
            "kind": kind,
            "serverId": record["id"],
            "name": record["name"],
            "slug": record["slug"],
            "transport": record["transport"],
            "enabled": record["enabled"],
            "secretStates": record["secretStates"],
            "configRevision": record["configRevision"],
            "configSha256": record["configSha256"],
            "deletedAt": record.get("deletedAt"),
            "createdAt": now_ms(),
        }

    def _server_index(self) -> JsonObject:
        return self._normalized_index(self._store.read_json(MCP_SERVERS_INDEX, {}))

    def _runtime_index(self) -> JsonObject:
        return self._normalized_index(self._store.read_json(MCP_RUNTIME_INDEX, {}))

    @staticmethod
    def _normalized_index(raw: Any) -> JsonObject:
        if not isinstance(raw, dict):
            raw = {}
        items = raw.get("items", {})
        if not isinstance(items, dict):
            items = {}
        return {
            "schemaVersion": 1,
            "revision": int(raw.get("revision", 0)),
            "items": {
                str(key): dict(value)
                for key, value in items.items()
                if isinstance(value, dict)
            },
        }

    def _server_records(self) -> list[JsonObject]:
        return list(cast(dict[str, JsonObject], self._server_index()["items"]).values())

    def _runtime_records(self) -> dict[str, JsonObject]:
        return cast(dict[str, JsonObject], self._runtime_index()["items"])

    @staticmethod
    def _rebuild_runtime(events: list[JsonObject]) -> JsonObject:
        items: dict[str, JsonObject] = {}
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
            server_id = record.get("serverId")
            if isinstance(server_id, str):
                items[server_id] = dict(record)
                seen.add(event_id)
        return {"schemaVersion": 1, "revision": len(seen), "items": items}

    def _require_server(self, server_id: str) -> JsonObject:
        record = next(
            (
                item
                for item in self._server_records()
                if item.get("id") == server_id and item.get("deletedAt") is None
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "mcp_server_not_found", "MCP 服务不存在。")
        return record

    def _ensure_slug_available(
        self, slug: str, *, excluding: str | None = None
    ) -> None:
        if any(
            item.get("slug") == slug
            and item.get("deletedAt") is None
            and item.get("id") != excluding
            for item in self._server_records()
        ):
            raise ApiError(400, "mcp_config_invalid", "已存在相同全局 MCP slug。")

    def _out(self, record: JsonObject, runtime: JsonObject | None) -> McpServerOut:
        stdio = None
        http = None
        if isinstance(record.get("stdio"), dict):
            config = cast(JsonObject, record["stdio"])
            command = PurePath(str(config["command"])).name
            stdio = McpStdioConfigOut(
                command=command,
                args=[],
                env={str(key): "***" for key in cast(dict[str, Any], config["env"])},
                secretEnvNames=list(config["secretEnvNames"]),
                networkAccess=bool(config["networkAccess"]),
            )
        if isinstance(record.get("http"), dict):
            config = cast(JsonObject, record["http"])
            parsed = urlsplit(str(config["url"]))
            origin = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
            http = McpHttpConfigOut(
                url=origin,
                headers={
                    str(key): "***" for key in cast(dict[str, Any], config["headers"])
                },
                secretHeaderNames=list(config["secretHeaderNames"]),
            )
        runtime = runtime or {}
        return McpServerOut(
            id=str(record["id"]),
            name=str(record["name"]),
            slug=str(record["slug"]),
            transport=cast(Any, record["transport"]),
            enabled=bool(record["enabled"]),
            stdio=stdio,
            http=http,
            secretStates=[
                McpSecretStateOut.model_validate(item)
                for item in cast(list[JsonObject], record.get("secretStates", []))
            ],
            configRevision=int(record["configRevision"]),
            configSha256=str(record["configSha256"]),
            runtimeStatus=cast(Any, runtime.get("runtimeStatus", "unknown")),
            negotiatedProtocolVersion=runtime.get("negotiatedProtocolVersion"),
            toolCount=int(runtime.get("toolCount", 0)),
            resourceCount=int(runtime.get("resourceCount", 0)),
            promptCount=int(runtime.get("promptCount", 0)),
            lastErrorCode=runtime.get("lastErrorCode"),
            lastCheckedAt=runtime.get("lastCheckedAt"),
            createdAt=int(record["createdAt"]),
            updatedAt=int(record["updatedAt"]),
        )

    @staticmethod
    def _config_sha(record: JsonObject) -> str:
        body = {
            "name": record["name"],
            "slug": record["slug"],
            "transport": record["transport"],
            "enabled": record["enabled"],
            "stdio": record.get("stdio"),
            "http": record.get("http"),
            "secretStates": record["secretStates"],
            "configRevision": record["configRevision"],
        }
        return hashlib.sha256(
            json.dumps(
                body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()

    @staticmethod
    def _declared_secret_names(record: JsonObject) -> set[str]:
        if isinstance(record.get("stdio"), dict):
            return set(cast(JsonObject, record["stdio"])["secretEnvNames"])
        if isinstance(record.get("http"), dict):
            return set(cast(JsonObject, record["http"])["secretHeaderNames"])
        return set()

    @staticmethod
    def _account(server_id: str, name: str) -> str:
        digest = hashlib.sha256(name.encode("utf-8")).hexdigest()
        return f"uikana.mcp.{server_id}.{digest}"

    @staticmethod
    def _validate_names(
        values: list[str], pattern: re.Pattern[str], *, casefold: bool = False
    ) -> list[str]:
        normalized = [item.strip() for item in values]
        keys = [item.casefold() if casefold else item for item in normalized]
        if any(not pattern.fullmatch(item) for item in normalized) or len(keys) != len(
            set(keys)
        ):
            raise ApiError(400, "mcp_config_invalid", "MCP 配置名称无效或重复。")
        return normalized

    def _validate_named_values(
        self, values: dict[str, str], pattern: re.Pattern[str], label: str
    ) -> None:
        self._validate_names(list(values), pattern, casefold=label == "HTTP Header")
        if any("\x00" in value or len(value) > 8192 for value in values.values()):
            raise ApiError(400, "mcp_config_invalid", f"MCP {label}值无效。")

    @staticmethod
    def _validate_secret_values(values: list[McpSecretValueIn]) -> None:
        if any(not item.value or len(item.value) > 65536 for item in values):
            raise ApiError(400, "mcp_config_invalid", "MCP secret 值无效。")

    @staticmethod
    def _address_allowed(value: str, *, allow_loopback: bool) -> bool:
        address = ipaddress.ip_address(value)
        if address.is_loopback:
            return allow_loopback
        return not (
            address.is_private
            or address.is_link_local
            or address.is_multicast
            or address.is_unspecified
            or address.is_reserved
        )

    @staticmethod
    async def _resolve_host(host: str, port: int) -> list[str]:
        try:
            values = await asyncio.to_thread(
                socket.getaddrinfo,
                host,
                port,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as error:
            raise ApiError(
                403, "mcp_target_forbidden", "MCP 目标无法安全解析。"
            ) from error
        return sorted({str(item[4][0]) for item in values})

    @staticmethod
    def _encode_cursor(record: JsonObject) -> str:
        payload = json.dumps(
            {
                "updatedAt": record["updatedAt"],
                "id": record["id"],
            },
            separators=(",", ":"),
        ).encode()
        return base64.urlsafe_b64encode(payload).decode().rstrip("=")

    @staticmethod
    def _decode_cursor(cursor: str) -> tuple[int, str]:
        try:
            padding = "=" * (-len(cursor) % 4)
            data = json.loads(base64.urlsafe_b64decode(cursor + padding))
            return int(data["updatedAt"]), str(data["id"])
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
            raise ApiError(400, "invalid_mcp_cursor", "MCP 分页游标无效。") from error

    @staticmethod
    def _map_ai_error(error: AiServiceError) -> ApiError:
        allowed = {
            "mcp_runtime_starting": 503,
            "mcp_runtime_unavailable": 503,
            "mcp_timeout": 504,
            "mcp_protocol_error": 502,
            "mcp_result_too_large": 413,
        }
        code = error.code if error.code in allowed else "mcp_runtime_unavailable"
        messages = {
            "mcp_runtime_starting": "MCP 运行时正在启动，请稍后手动重试。",
            "mcp_runtime_unavailable": "MCP 运行时暂不可用，请稍后手动重试。",
            "mcp_timeout": "MCP 服务响应超时，请稍后手动重试。",
            "mcp_protocol_error": "MCP 服务返回了无效协议响应。",
            "mcp_result_too_large": "MCP 服务响应超过安全上限。",
        }
        return ApiError(allowed[code], code, messages[code])

    @staticmethod
    def _probe_from_runtime(server_id: str, runtime: JsonObject) -> McpProbeOut:
        return McpProbeOut(
            serverId=server_id,
            runtimeStatus=runtime.get("runtimeStatus", "unknown"),
            negotiatedProtocolVersion=runtime.get("negotiatedProtocolVersion"),
            toolCount=int(runtime.get("toolCount", 0)),
            resourceCount=int(runtime.get("resourceCount", 0)),
            promptCount=int(runtime.get("promptCount", 0)),
            errorCode=runtime.get("lastErrorCode"),
            message=None,
        )


class McpOrphanCleanupWorker:
    """应用 ready 后有界清理 AI runtime 遗留连接。"""

    def __init__(
        self,
        service: McpService,
        *,
        max_concurrency: int = 3,
        item_timeout: float = 2.0,
        overall_timeout: float = 6.0,
    ) -> None:
        self._service = service
        self._max_concurrency = max(1, max_concurrency)
        self._item_timeout = item_timeout
        self._overall_timeout = overall_timeout
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._run_bounded(), name="mcp-orphan-cleanup"
            )

    async def wait(self) -> None:
        task = self._task
        if task is not None:
            await task

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    async def _run_bounded(self) -> None:
        try:
            async with asyncio.timeout(self._overall_timeout):
                await self._run_batch()
        except TimeoutError:
            return
        except Exception:
            return

    async def _run_batch(self) -> None:
        candidates = await self._candidates()
        semaphore = asyncio.Semaphore(self._max_concurrency)

        async def cleanup(server_id: str, config_revision: int) -> None:
            async with semaphore:
                await self._cleanup_one(server_id, config_revision)

        await asyncio.gather(
            *(cleanup(server_id, revision) for server_id, revision in candidates)
        )

    async def _candidates(self) -> list[tuple[str, int]]:
        store = self._service._store
        async with store.mcp_lock:
            async with store.transaction():
                runtime = self._service._runtime_records()
                return [
                    (str(item["serverId"]), int(item["configRevision"]))
                    for item in runtime.values()
                    if item.get("orphanCleanup") is True
                    and isinstance(item.get("serverId"), str)
                    and isinstance(item.get("configRevision"), int)
                ]

    async def _cleanup_one(self, server_id: str, config_revision: int) -> None:
        try:
            async with asyncio.timeout(self._item_timeout):
                await self._service._ai.delete_mcp_connection(server_id)
        except (AiServiceError, TimeoutError):
            return
        store = self._service._store
        async with store.mcp_lock:
            async with store.transaction():
                current = self._service._runtime_records().get(server_id)
                server = next(
                    (
                        item
                        for item in self._service._server_records()
                        if item.get("id") == server_id
                    ),
                    None,
                )
                if (
                    current is None
                    or server is None
                    or current.get("orphanCleanup") is not True
                    or current.get("configRevision") != config_revision
                    or server.get("configRevision") != config_revision
                ):
                    return
                cleaned = {
                    **current,
                    "orphanCleanup": False,
                    "lastErrorCode": None,
                    "lastCheckedAt": now_ms(),
                }
                self._service._write_runtime_record(cleaned, "orphan_cleanup_completed")
