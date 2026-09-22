from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, cast
from uuid import uuid4

from app.errors import ApiError
from app.schemas.context_compression import (
    ContextCompressionActiveIn,
    ContextCompressionCreateIn,
    ContextCompressionDetailOut,
    ContextCompressionInternalIn,
    ContextCompressionOut,
    ContextCompressionPageOut,
    ContextCompressionSettingsIn,
    ContextCompressionSettingsOut,
    ContextCompressionSnapshotOut,
    ContextEstimateInternalIn,
    ContextEstimateInternalOut,
    ContextSegmentInternalIn,
    ContextTimelineEventOut,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.settings import SettingsService
from app.store import JsonObject, LocalStore, now_ms

CONVERSATIONS_INDEX = "conversations/index.json"
COMPRESSIONS_INDEX = "context-compression/index.json"
COMPRESSIONS_EVENTS = "context-compression/events.jsonl"
SNAPSHOT_LIMIT = 256 * 1024
DEFAULT_STRATEGY = "hybrid"
DEFAULT_COUNTER_VERSION = "uikana-conservative-v1"


class ContextCompressionService:
    def __init__(
        self,
        store: LocalStore,
        ai_client: AiServiceClient | None = None,
        settings_service: SettingsService | None = None,
    ) -> None:
        self._store = store
        self._ai = ai_client
        self._settings = settings_service

    async def initialize(self) -> None:
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            records = self._store.read_items(COMPRESSIONS_INDEX)
            changed = False
            for record in records:
                if record.get("status") == "running":
                    record["status"] = "queued"
                    record["updated_at"] = now_ms()
                    changed = True
            for conversation in conversations:
                if self._ensure_defaults(conversation):
                    changed = True
                active_id = conversation.get("active_context_snapshot_id")
                if not isinstance(active_id, str):
                    continue
                active_record = self._find(records, active_id)
                snapshot = self._read_snapshot(active_id)
                if active_record is None or snapshot is None:
                    if active_record is not None:
                        self._mark_stale_record(active_record, conversation)
                        active_record["error_code"] = (
                            "context_compaction_recovery_required"
                        )
                    if active_record is None:
                        conversation["active_context_snapshot_id"] = None
                        conversation["context_compression_revision"] = (
                            int(conversation.get("context_compression_revision", 1)) + 1
                        )
                    conversation["pending_compression_reason"] = (
                        "context_compaction_recovery_required"
                    )
                    changed = True
            if changed:
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                self._store.write_items(COMPRESSIONS_INDEX, records)

    async def get_settings(self, conversation_id: str) -> ContextCompressionSettingsOut:
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            record = self._require_conversation(conversation_id, conversations)
            if self._ensure_defaults(record):
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._settings_out(record)

    async def update_settings(
        self, conversation_id: str, request: ContextCompressionSettingsIn
    ) -> ContextCompressionSettingsOut:
        async with self._store.context_compression_lock(conversation_id):
            async with self._store.transaction():
                conversations = self._store.read_items(CONVERSATIONS_INDEX)
                record = self._require_conversation(conversation_id, conversations)
                self._ensure_defaults(record)
                current = int(record["context_compression_revision"])
                if current != request.expected_revision:
                    raise ApiError(
                        409,
                        "context_compaction_revision_conflict",
                        "上下文压缩设置已更新，请刷新后重试。",
                        {"currentRevision": current},
                    )
                record.update(
                    {
                        "context_compression_strategy": request.strategy,
                        "context_compression_auto_enabled": request.auto_enabled,
                        "context_compression_summarizer_model": (
                            request.summarizer_model.strip()
                            if request.summarizer_model
                            else None
                        ),
                        "context_compression_revision": current + 1,
                        "updated_at": now_ms(),
                    }
                )
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                return self._settings_out(record)

    async def create_manual(
        self, conversation_id: str, request: ContextCompressionCreateIn
    ) -> ContextCompressionOut:
        if self._ai is None or self._settings is None:
            raise ApiError(
                503,
                "context_compaction_service_unavailable",
                "上下文压缩服务暂不可用。",
            )
        lock = self._store.context_compression_lock(conversation_id)
        async with lock:
            existing = await self._claim_manual(conversation_id, request)
            return await self._execute_claimed(
                conversation_id,
                existing,
                request_id=str(request.request_id),
            )

    async def prepare_chat(
        self,
        conversation_id: str,
        *,
        model: str,
        base_url: str,
        api_key: str,
        messages: list[dict[str, str]],
        extension_schema_bytes: int = 0,
    ) -> tuple[list[JsonObject], JsonObject | None]:
        """在新 run 创建前执行自动压缩，并返回安全公开事件与运行时快照。"""
        if self._ai is None or self._settings is None:
            return [], None
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(
                conversation_id,
                conversations,
            )
            changed = self._ensure_defaults(conversation)
            if changed:
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
            auto_enabled = bool(
                conversation.get("context_compression_auto_enabled", True)
            )
            strategy = cast(
                str,
                conversation.get("context_compression_strategy", DEFAULT_STRATEGY),
            )
            summarizer_model = cast(
                str | None,
                conversation.get("context_compression_summarizer_model"),
            )
            last_compacted_at = cast(
                int | None,
                conversation.get("last_context_compressed_at"),
            )
            time_reference = last_compacted_at or int(
                conversation.get("created_at", now_ms())
            )
            pending_reason = cast(
                str | None,
                conversation.get("pending_compression_reason"),
            )

        events: list[JsonObject] = []
        if auto_enabled:
            estimate_request = ContextEstimateInternalIn(
                conversationId=conversation_id,
                model=model,
                segments=[
                    ContextSegmentInternalIn(
                        kind="message",
                        content=message.get("content", ""),
                    )
                    for message in messages
                ],
                toolSchemaBytes=0,
                extensionSchemaBytes=extension_schema_bytes,
                lastProviderUsage=None,
            )
            try:
                estimate = await self._ai.estimate_context_compression(
                    estimate_request.model_dump(mode="json", by_alias=True)
                )
            except (AiServiceError, AttributeError, TypeError):
                return [self._degraded_event(f"ctxc_degraded_{uuid4().hex}")], (
                    await self.active_runtime_payload(conversation_id)
                )
            trigger: str | None = None
            strength = "standard"
            source_messages = self._source_messages(conversation_id)
            new_messages = self._messages_after_active_snapshot(
                conversation_id,
                source_messages,
            )
            new_user_turns = sum(
                1 for item in new_messages if item.get("role") == "user"
            )
            new_tokens = self._conservative_message_tokens(new_messages)
            if estimate is not None and estimate.usage_ratio > 0.90:
                trigger = "auto_threshold"
                strength = "aggressive"
            elif estimate is not None and estimate.usage_ratio > 0.75:
                trigger = "auto_threshold"
            elif pending_reason and (new_user_turns >= 2 or new_tokens >= 2_000):
                trigger = "stage_change"
            elif now_ms() - time_reference > 10 * 60 * 1000 and (
                new_user_turns >= 4 or new_tokens >= 8_000
            ):
                trigger = "auto_time"

            if (
                trigger is not None
                and not self._busy(conversation_id)
                and sum(1 for item in source_messages if item.get("role") == "user")
                >= 2
            ):
                compression = await self._create_automatic(
                    conversation_id,
                    request_id=f"auto_{uuid4().hex}",
                    strategy=strategy,
                    trigger=trigger,
                    strength=strength,
                    summarizer_model=summarizer_model,
                    model=model,
                    base_url=base_url,
                    api_key=api_key,
                    estimate=estimate,
                )
                if compression is not None:
                    events.append(
                        {
                            "kind": "context_compaction_started",
                            "compressionId": compression.id,
                            "trigger": compression.trigger,
                            "strategy": compression.strategy,
                            "strength": compression.strength,
                        }
                    )
                    if compression.status == "succeeded":
                        timeline = self._timeline_for(compression.id)
                        if timeline is not None:
                            events.append(
                                {
                                    "kind": "context_compaction_completed",
                                    "compressionId": compression.id,
                                    "strategy": compression.strategy,
                                    "strength": compression.strength,
                                    "tokensBefore": compression.tokens_before,
                                    "tokensAfter": compression.tokens_after or 0,
                                    "compressionRatio": (
                                        compression.compression_ratio or 0.0
                                    ),
                                    "timelineEvent": timeline,
                                }
                            )
                    elif compression.status in {"failed", "stale"}:
                        events.append(
                            {
                                "kind": "context_compaction_degraded",
                                "compressionId": compression.id,
                                "code": compression.error_code
                                or "context_compaction_service_unavailable",
                                "message": (
                                    "上下文压缩暂不可用，本轮已使用安全滑动窗口继续。"
                                ),
                                "fallback": "sliding_window",
                            }
                        )

        return events, await self.active_runtime_payload(conversation_id)

    async def active_runtime_payload(
        self,
        conversation_id: str,
    ) -> JsonObject | None:
        async with self._store.context_compression_lock(conversation_id):
            async with self._store.transaction():
                conversations = self._store.read_items(CONVERSATIONS_INDEX)
                conversation = self._require_conversation(
                    conversation_id,
                    conversations,
                )
                active_id = conversation.get("active_context_snapshot_id")
                if not isinstance(active_id, str):
                    return None
                records = self._store.read_items(COMPRESSIONS_INDEX)
                record = self._find(records, active_id)
                snapshot = self._read_snapshot(active_id)
                if (
                    record is None
                    or record.get("status") != "succeeded"
                    or snapshot is None
                ):
                    return None
                through_message_id = record.get("source_through_message_id")
                if not isinstance(through_message_id, str) or self._source_sha256(
                    conversation_id,
                    through_message_id=through_message_id,
                ) != record.get("source_sha256"):
                    self._mark_stale_record(record, conversation)
                    self._store.write_items(COMPRESSIONS_INDEX, records)
                    self._store.write_items(CONVERSATIONS_INDEX, conversations)
                    return None
                try:
                    snapshot_payload = ContextCompressionSnapshotOut.model_validate(
                        snapshot
                    ).model_dump(mode="json", by_alias=True)
                except ValueError:
                    self._mark_stale_record(record, conversation)
                    self._store.write_items(COMPRESSIONS_INDEX, records)
                    self._store.write_items(CONVERSATIONS_INDEX, conversations)
                    return None
                aggressive = record.get("strength") == "aggressive"
                return {
                    "snapshotId": active_id,
                    "snapshot": snapshot_payload,
                    "memoryGenerationId": record.get("memory_generation_id"),
                    "memoryTopK": 6 if aggressive else 12,
                    "memoryMaxContextChars": 4_000 if aggressive else 8_000,
                }

    async def _create_automatic(
        self,
        conversation_id: str,
        *,
        request_id: str,
        strategy: str,
        trigger: str,
        strength: str,
        summarizer_model: str | None,
        model: str,
        base_url: str,
        api_key: str,
        estimate: ContextEstimateInternalOut,
    ) -> ContextCompressionOut | None:
        lock = self._store.context_compression_lock(conversation_id)
        async with lock:
            record = await self._claim_automatic(
                conversation_id,
                request_id=request_id,
                strategy=strategy,
                trigger=trigger,
                strength=strength,
                summarizer_model=summarizer_model,
            )
            if record is None:
                return None
            return await self._execute_claimed(
                conversation_id,
                record,
                request_id=request_id,
                model=model,
                base_url=base_url,
                api_key=api_key,
                estimate_override=estimate,
            )

    async def _execute_claimed(
        self,
        conversation_id: str,
        record: JsonObject,
        *,
        request_id: str,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        estimate_override: ContextEstimateInternalOut | None = None,
    ) -> ContextCompressionOut:
        if record.get("status") != "queued":
            return self._out(record)
        compression_id = cast(str, record["id"])
        running = await self._begin_running(conversation_id, compression_id)
        if running.get("status") != "running":
            return self._out(running)
        try:
            if model is None or base_url is None or api_key is None:
                if self._settings is None:
                    raise ApiError(
                        503,
                        "context_compaction_service_unavailable",
                        "上下文压缩服务暂不可用。",
                    )
                file_settings = await self._settings.load_file()
                model = file_settings.model
                base_url = file_settings.base_url
                api_key = await self._settings.get_api_key()
            if not api_key:
                raise ApiError(
                    503,
                    "context_compaction_service_unavailable",
                    "上下文压缩服务暂不可用。",
                )
            if self._ai is None:
                raise ApiError(
                    503,
                    "context_compaction_service_unavailable",
                    "上下文压缩服务暂不可用。",
                )
            source_messages = self._source_messages(
                conversation_id,
                through_message_id=cast(
                    str,
                    running["source_through_message_id"],
                ),
            )
            estimate_request = ContextEstimateInternalIn(
                conversationId=conversation_id,
                model=model,
                segments=[
                    ContextSegmentInternalIn(
                        kind="message",
                        content=cast(str, item.get("content", "")),
                    )
                    for item in source_messages
                ],
                toolSchemaBytes=0,
                extensionSchemaBytes=0,
                lastProviderUsage=None,
            )
            estimate = estimate_override
            if estimate is None:
                estimate = await self._ai.estimate_context_compression(
                    estimate_request.model_dump(mode="json", by_alias=True)
                )
            compact_request = ContextCompressionInternalIn.model_validate(
                {
                    "requestId": request_id,
                    "conversationId": conversation_id,
                    "strategy": running["strategy"],
                    "strength": running["strength"],
                    "trigger": running["trigger"],
                    "sourceMessages": [
                        {
                            "id": item["id"],
                            "role": item["role"],
                            "content": item.get("content", ""),
                            "createdAt": item["created_at"],
                        }
                        for item in source_messages
                    ],
                    "protectedContext": self._protected_context(conversation_id),
                    "previousSnapshot": self._active_snapshot(conversation_id),
                    "summarizer": {
                        "baseUrl": base_url,
                        "model": running.get("summarizer_model") or model,
                        "apiKey": api_key,
                    },
                    "embedding": None,
                    "tokenBudget": estimate.model_dump(mode="json", by_alias=True),
                }
            )
            result = await self._ai.compact_context(
                compact_request.model_dump(mode="python", by_alias=True)
            )
            return await self._publish(
                conversation_id,
                compression_id,
                estimate.model_dump(mode="python"),
                result.model_dump(mode="python", by_alias=True),
                model,
            )
        except (ApiError, AiServiceError, ValueError) as error:
            return await self._fail_task(
                conversation_id,
                compression_id,
                getattr(error, "code", "context_compaction_service_unavailable"),
            )

    async def list_compressions(
        self, conversation_id: str, *, cursor: str | None, limit: int
    ) -> ContextCompressionPageOut:
        async with self._store.transaction():
            self._require_conversation(
                conversation_id, self._store.read_items(CONVERSATIONS_INDEX)
            )
            rows = [
                row
                for row in self._store.read_items(COMPRESSIONS_INDEX)
                if row.get("conversation_id") == conversation_id
            ]
            rows.sort(
                key=lambda row: (
                    -int(row.get("created_at", 0)),
                    str(row.get("id", "")),
                )
            )
            offset = self._decode_cursor(cursor)
            page = rows[offset : offset + limit]
            next_cursor = (
                self._encode_cursor(offset + len(page))
                if offset + len(page) < len(rows)
                else None
            )
            return ContextCompressionPageOut(
                items=[self._out(row) for row in page], nextCursor=next_cursor
            )

    async def get_compression(
        self, conversation_id: str, compression_id: str
    ) -> ContextCompressionDetailOut:
        async with self._store.transaction():
            record = self._require_task(conversation_id, compression_id)
            snapshot = self._read_snapshot(compression_id)
            return ContextCompressionDetailOut(
                **self._out(record).model_dump(),
                snapshot=(
                    ContextCompressionSnapshotOut.model_validate(snapshot)
                    if snapshot is not None
                    else None
                ),
            )

    async def set_active(
        self, conversation_id: str, request: ContextCompressionActiveIn
    ) -> ContextCompressionSettingsOut:
        async with self._store.context_compression_lock(conversation_id):
            async with self._store.transaction():
                conversations = self._store.read_items(CONVERSATIONS_INDEX)
                conversation = self._require_conversation(
                    conversation_id, conversations
                )
                self._ensure_defaults(conversation)
                current = int(conversation["context_compression_revision"])
                if request.expected_revision != current:
                    raise ApiError(
                        409,
                        "context_compaction_revision_conflict",
                        "上下文压缩设置已更新，请刷新后重试。",
                        {"currentRevision": current},
                    )
                if request.snapshot_id is not None:
                    record = self._require_task(conversation_id, request.snapshot_id)
                    if record.get("status") != "succeeded":
                        raise ApiError(
                            409,
                            "context_compaction_stale",
                            "该压缩快照已失效。",
                        )
                    if self._source_sha256(
                        conversation_id,
                        through_message_id=cast(
                            str,
                            record["source_through_message_id"],
                        ),
                    ) != record.get("source_sha256"):
                        self._mark_stale_record(record, conversation)
                        self._store.write_items(
                            COMPRESSIONS_INDEX,
                            self._replace_task(record),
                        )
                        self._store.write_items(CONVERSATIONS_INDEX, conversations)
                        raise ApiError(
                            409,
                            "context_compaction_stale",
                            "该压缩快照已失效。",
                        )
                conversation["active_context_snapshot_id"] = request.snapshot_id
                conversation["context_compression_revision"] = current + 1
                conversation["updated_at"] = now_ms()
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                return self._settings_out(conversation)

    async def context_events(
        self, conversation_id: str
    ) -> list[ContextTimelineEventOut]:
        async with self._store.transaction():
            return [
                ContextTimelineEventOut.model_validate(item)
                for item in self._store.read_jsonl(
                    context_events_relative(self._store, conversation_id)
                )
            ]

    async def _claim_automatic(
        self,
        conversation_id: str,
        *,
        request_id: str,
        strategy: str,
        trigger: str,
        strength: str,
        summarizer_model: str | None,
    ) -> JsonObject | None:
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(
                conversation_id,
                conversations,
            )
            self._ensure_defaults(conversation)
            records = self._store.read_items(COMPRESSIONS_INDEX)
            active = next(
                (
                    row
                    for row in records
                    if row.get("conversation_id") == conversation_id
                    and row.get("status") in {"queued", "running"}
                ),
                None,
            )
            if active is not None:
                return active
            source = self._source_messages(conversation_id)
            if not source:
                return None
            source_sha = self._source_sha256(conversation_id)
            idempotency = hashlib.sha256(
                (
                    conversation_id
                    + source_sha
                    + strategy
                    + strength
                    + "uikana-context-summary-v1"
                    + str(summarizer_model or "")
                ).encode()
            ).hexdigest()
            existing = next(
                (
                    row
                    for row in records
                    if row.get("conversation_id") == conversation_id
                    and row.get("idempotency_key") == idempotency
                    and row.get("status") == "succeeded"
                ),
                None,
            )
            if existing is not None:
                return existing
            timestamp = now_ms()
            recent_turns = 3 if strength == "aggressive" else 5
            record: JsonObject = {
                "id": f"ctxc_{uuid4().hex}",
                "conversation_id": conversation_id,
                "request_id": request_id,
                "idempotency_key": idempotency,
                "status": "queued",
                "strategy": strategy,
                "trigger": trigger,
                "strength": strength,
                "revision": 1,
                "source_from_message_id": source[0].get("id"),
                "source_through_message_id": source[-1]["id"],
                "source_message_count": len(source),
                "source_sha256": source_sha,
                "summary_sha256": None,
                "token_count_method": "estimated",
                "counter_version": DEFAULT_COUNTER_VERSION,
                "context_window_tokens": 32768,
                "tokens_before": 0,
                "tokens_after": None,
                "compression_ratio": None,
                "recent_raw_turns": recent_turns,
                "key_message_ids": [],
                "memory_generation_id": None,
                "memory_status": "unavailable",
                "error_code": None,
                "summarizer_model": summarizer_model,
                "created_at": timestamp,
                "updated_at": timestamp,
                "finished_at": None,
            }
            records.append(record)
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                self._safe_task_event("queued", record),
            )
            self._store.write_json(
                self._journal_relative(cast(str, record["id"])),
                {
                    "compressionId": record["id"],
                    "conversationId": conversation_id,
                    "sourceSha256": source_sha,
                    "phase": "claimed",
                    "updatedAt": timestamp,
                },
            )
            return record

    async def _claim_manual(
        self, conversation_id: str, request: ContextCompressionCreateIn
    ) -> JsonObject:
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(conversation_id, conversations)
            self._ensure_defaults(conversation)
            records = self._store.read_items(COMPRESSIONS_INDEX)
            request_id = str(request.request_id)
            same_request = next(
                (
                    row
                    for row in records
                    if row.get("conversation_id") == conversation_id
                    and row.get("request_id") == request_id
                ),
                None,
            )
            if same_request is not None:
                return same_request
            current_revision = int(conversation["context_compression_revision"])
            if request.expected_settings_revision != current_revision:
                raise ApiError(
                    409,
                    "context_compaction_revision_conflict",
                    "上下文压缩设置已更新，请刷新后重试。",
                    {"currentRevision": current_revision},
                )
            active = next(
                (
                    row
                    for row in records
                    if row.get("conversation_id") == conversation_id
                    and row.get("status") in {"queued", "running"}
                ),
                None,
            )
            if active is not None:
                return active
            if self._busy(conversation_id):
                raise ApiError(
                    409,
                    "context_compaction_busy",
                    "当前会话仍有未完成事务，暂不能压缩上下文。",
                )
            source = self._source_messages(conversation_id)
            if sum(1 for item in source if item.get("role") == "user") < 2:
                raise ApiError(
                    400,
                    "context_compaction_insufficient_context",
                    "当前会话内容不足，至少需要两个完整轮次。",
                )
            source_sha = self._source_sha256(conversation_id)
            strategy = cast(str, conversation["context_compression_strategy"])
            strength = "standard"
            summarizer_model = conversation.get("context_compression_summarizer_model")
            idempotency = hashlib.sha256(
                (
                    conversation_id
                    + source_sha
                    + strategy
                    + strength
                    + "uikana-context-summary-v1"
                    + str(summarizer_model or "")
                ).encode()
            ).hexdigest()
            existing = next(
                (
                    row
                    for row in records
                    if row.get("conversation_id") == conversation_id
                    and row.get("idempotency_key") == idempotency
                    and row.get("status") == "succeeded"
                ),
                None,
            )
            if existing is not None:
                return existing
            timestamp = now_ms()
            record: JsonObject = {
                "id": f"ctxc_{uuid4().hex}",
                "conversation_id": conversation_id,
                "request_id": request_id,
                "idempotency_key": idempotency,
                "status": "queued",
                "strategy": strategy,
                "trigger": "manual",
                "strength": strength,
                "revision": 1,
                "source_from_message_id": source[0].get("id"),
                "source_through_message_id": source[-1]["id"],
                "source_message_count": len(source),
                "source_sha256": source_sha,
                "summary_sha256": None,
                "token_count_method": "estimated",
                "counter_version": DEFAULT_COUNTER_VERSION,
                "context_window_tokens": 32768,
                "tokens_before": 0,
                "tokens_after": None,
                "compression_ratio": None,
                "recent_raw_turns": 5,
                "key_message_ids": [],
                "memory_generation_id": None,
                "memory_status": "unavailable",
                "error_code": None,
                "summarizer_model": summarizer_model,
                "created_at": timestamp,
                "updated_at": timestamp,
                "finished_at": None,
            }
            records.append(record)
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                self._safe_task_event("queued", record),
            )
            self._store.write_json(
                self._journal_relative(cast(str, record["id"])),
                {
                    "compressionId": record["id"],
                    "conversationId": conversation_id,
                    "sourceSha256": source_sha,
                    "phase": "claimed",
                    "updatedAt": timestamp,
                },
            )
            return record

    def _messages_after_active_snapshot(
        self,
        conversation_id: str,
        source_messages: list[JsonObject],
    ) -> list[JsonObject]:
        conversation = self._require_conversation(
            conversation_id,
            self._store.read_items(CONVERSATIONS_INDEX),
        )
        active_id = conversation.get("active_context_snapshot_id")
        if not isinstance(active_id, str):
            return source_messages
        record = self._find(
            self._store.read_items(COMPRESSIONS_INDEX),
            active_id,
        )
        if record is None:
            return source_messages
        through_message_id = record.get("source_through_message_id")
        if not isinstance(through_message_id, str):
            return source_messages
        for index, message in enumerate(source_messages):
            if message.get("id") == through_message_id:
                return source_messages[index + 1 :]
        return source_messages

    @staticmethod
    def _conservative_message_tokens(messages: list[JsonObject]) -> int:
        return sum(
            max(
                1,
                (len(str(item.get("content", "")).encode("utf-8")) + 2) // 3,
            )
            for item in messages
        )

    def _timeline_for(self, compression_id: str) -> JsonObject | None:
        record = self._find(
            self._store.read_items(COMPRESSIONS_INDEX),
            compression_id,
        )
        if record is None:
            return None
        conversation_id = record.get("conversation_id")
        if not isinstance(conversation_id, str):
            return None
        for item in reversed(
            self._store.read_jsonl(
                context_events_relative(self._store, conversation_id)
            )
        ):
            if item.get("compressionId") == compression_id:
                return item
        return None

    async def _begin_running(
        self,
        conversation_id: str,
        compression_id: str,
    ) -> JsonObject:
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if record is None or record.get("conversation_id") != conversation_id:
                raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
            if record.get("status") != "queued":
                return record
            current_sha = self._source_sha256(
                conversation_id,
                through_message_id=cast(str, record["source_through_message_id"]),
            )
            if current_sha != record.get("source_sha256"):
                conversations = self._store.read_items(CONVERSATIONS_INDEX)
                conversation = self._require_conversation(
                    conversation_id,
                    conversations,
                )
                self._mark_stale_record(record, conversation)
                self._store.write_items(COMPRESSIONS_INDEX, records)
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                self._store.append_jsonl(
                    COMPRESSIONS_EVENTS,
                    self._safe_task_event("stale", record),
                )
                self._store.delete(self._journal_relative(compression_id))
                return record
            timestamp = now_ms()
            record["status"] = "running"
            record["updated_at"] = timestamp
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                self._safe_task_event("running", record),
            )
            self._store.write_json(
                self._journal_relative(compression_id),
                {
                    "compressionId": compression_id,
                    "conversationId": conversation_id,
                    "sourceSha256": record["source_sha256"],
                    "phase": "running",
                    "updatedAt": timestamp,
                },
            )
            return record

    async def _publish(
        self,
        conversation_id: str,
        compression_id: str,
        estimate: dict[str, Any],
        result: dict[str, Any],
        model: str,
    ) -> ContextCompressionOut:
        if "summary_degraded_sliding_window" in result.get("warnings", []):
            return await self._fail_task(
                conversation_id,
                compression_id,
                "context_compaction_service_unavailable",
            )
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if record is None:
                raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(conversation_id, conversations)
            current_sha = self._source_sha256(
                conversation_id,
                through_message_id=cast(str, record["source_through_message_id"]),
            )
            if current_sha != record.get("source_sha256"):
                self._mark_stale_record(record, conversation)
                self._store.write_items(COMPRESSIONS_INDEX, records)
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                self._store.delete(self._journal_relative(compression_id))
                return self._out(record)
            snapshot_base = cast(dict[str, Any], result["snapshot"])
            tokens_after = int(result["tokensAfter"])
            tokens_before = int(estimate["input_tokens"])
            ratio = (
                max(
                    0.0,
                    min(1.0, 1 - (tokens_after / tokens_before)),
                )
                if tokens_before
                else 0.0
            )
            snapshot = {
                **snapshot_base,
                "compressionId": compression_id,
                "conversationId": conversation_id,
                "coverage": {
                    "dividerMessageId": self._latest_divider_id(conversation_id),
                    "fromMessageId": record.get("source_from_message_id"),
                    "throughMessageId": record["source_through_message_id"],
                    "messageCount": record["source_message_count"],
                    "sourceSha256": record["source_sha256"],
                },
                "tokens": {
                    "contextWindow": estimate["context_window_tokens"],
                    "before": tokens_before,
                    "after": tokens_after,
                    "compressionRatio": ratio,
                    "countMethod": result["countMethod"],
                    "counterVersion": result["counterVersion"],
                },
            }
            snapshot_model = ContextCompressionSnapshotOut.model_validate(snapshot)
            encoded = snapshot_model.model_dump_json(by_alias=True).encode()
            if len(encoded) > SNAPSHOT_LIMIT:
                raise ApiError(
                    503,
                    "context_compaction_service_unavailable",
                    "压缩快照超过安全大小限制。",
                )
            timestamp = now_ms()
            record.update(
                {
                    "status": "succeeded",
                    "summary_sha256": snapshot_model.integrity.summary_sha256,
                    "token_count_method": result["countMethod"],
                    "counter_version": result["counterVersion"],
                    "context_window_tokens": estimate["context_window_tokens"],
                    "tokens_before": tokens_before,
                    "tokens_after": tokens_after,
                    "compression_ratio": ratio,
                    "key_message_ids": result["keyMessageIds"],
                    "memory_generation_id": result["memoryGenerationId"],
                    "memory_status": result["memoryStatus"],
                    "updated_at": timestamp,
                    "finished_at": timestamp,
                }
            )
            conversation["active_context_snapshot_id"] = compression_id
            conversation["last_context_compressed_at"] = timestamp
            conversation["pending_compression_reason"] = None
            conversation["context_compression_revision"] = (
                int(conversation.get("context_compression_revision", 1)) + 1
            )
            conversation["updated_at"] = timestamp
            timeline = {
                "id": f"ctxe_{uuid4().hex}",
                "type": "context_compacted",
                "compressionId": compression_id,
                "trigger": record["trigger"],
                "strategy": record["strategy"],
                "strength": record["strength"],
                "tokensBefore": tokens_before,
                "tokensAfter": tokens_after,
                "compressionRatio": ratio,
                "afterMessageId": record["source_through_message_id"],
                "createdAt": timestamp,
            }
            self._store.write_json(
                self._snapshot_relative(compression_id),
                snapshot_model.model_dump(mode="json", by_alias=True),
            )
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._store.append_jsonl(
                context_events_relative(self._store, conversation_id), timeline
            )
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                self._safe_task_event("succeeded", record),
            )
            self._store.delete(self._journal_relative(compression_id))
            _ = model
            return self._out(record)

    async def _fail_task(
        self, conversation_id: str, compression_id: str, code: str
    ) -> ContextCompressionOut:
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if record is None:
                raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
            timestamp = now_ms()
            record.update(
                {
                    "status": "failed",
                    "error_code": code,
                    "updated_at": timestamp,
                    "finished_at": timestamp,
                }
            )
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS, self._safe_task_event("failed", record)
            )
            self._store.delete(self._journal_relative(compression_id))
            _ = conversation_id
            return self._out(record)

    def _source_messages(
        self,
        conversation_id: str,
        *,
        through_message_id: str | None = None,
    ) -> list[JsonObject]:
        safe = self._store.opaque_component(conversation_id)
        current: dict[str, JsonObject] = {}
        for event in self._store.read_jsonl(f"conversations/{safe}/messages.jsonl"):
            message = event.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("id"), str):
                continue
            if event.get("op") == "delete":
                current.pop(cast(str, message["id"]), None)
            else:
                current[cast(str, message["id"])] = message
        messages = sorted(
            current.values(),
            key=lambda item: (int(item.get("sort_order", 0)), str(item["id"])),
        )
        divider_id = self._latest_divider_id(conversation_id)
        if divider_id is not None:
            for index, message in enumerate(messages):
                if message.get("id") == divider_id:
                    messages = messages[index + 1 :]
                    break
        if through_message_id is None:
            return messages
        for index, message in enumerate(messages):
            if message.get("id") == through_message_id:
                return messages[: index + 1]
        return messages

    def _source_sha256(
        self,
        conversation_id: str,
        *,
        through_message_id: str | None = None,
    ) -> str:
        canonical = [
            {
                "id": item.get("id"),
                "role": item.get("role"),
                "content": item.get("content", ""),
                "createdAt": item.get("created_at"),
                "attachments": [
                    {"name": value.get("name"), "size": value.get("size")}
                    for value in item.get("attachments", [])
                    if isinstance(value, dict)
                ],
            }
            for item in self._source_messages(
                conversation_id,
                through_message_id=through_message_id,
            )
        ]
        return hashlib.sha256(
            json.dumps(
                canonical,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    def _latest_divider_id(self, conversation_id: str) -> str | None:
        safe = self._store.opaque_component(conversation_id)
        payload = self._store.read_json(
            f"conversations/{safe}/context-dividers.json", {"items": []}
        )
        items = payload.get("items", []) if isinstance(payload, dict) else []
        valid = [item for item in items if isinstance(item, dict)]
        if not valid:
            return None
        return cast(str | None, valid[-1].get("message_id"))

    def _protected_context(self, conversation_id: str) -> dict[str, list[str]]:
        return {
            "planIds": self._ids_for("agent/plans/index.json", conversation_id),
            "goalIds": self._ids_for("agent/goals/index.json", conversation_id),
            "operationIds": self._ids_for(
                "agent/operations/index.json", conversation_id
            ),
            "approvalIds": self._ids_for("agent/approvals/index.json", conversation_id),
        }

    def _ids_for(self, relative: str, conversation_id: str) -> list[str]:
        return [
            cast(str, item["id"])
            for item in self._store.read_items(relative)
            if item.get("conversation_id") == conversation_id
            and isinstance(item.get("id"), str)
        ]

    def _active_snapshot(self, conversation_id: str) -> JsonObject | None:
        conversation = self._require_conversation(
            conversation_id, self._store.read_items(CONVERSATIONS_INDEX)
        )
        active = conversation.get("active_context_snapshot_id")
        return self._read_snapshot(active) if isinstance(active, str) else None

    def _busy(self, conversation_id: str) -> bool:
        sources = (
            ("agent/runs/index.json", {"running", "waiting_host", "waiting_approval"}),
            ("agent/approvals/index.json", {"pending"}),
            (
                "agent/operations/index.json",
                {"requested", "waiting_host", "waiting_approval", "running"},
            ),
            ("agent/command-jobs/index.json", {"running"}),
            ("agent/file-changes/index.json", {"pending", "accepted"}),
        )
        return any(
            item.get("conversation_id") == conversation_id
            and item.get("status") in statuses
            for relative, statuses in sources
            for item in self._store.read_items(relative)
        )

    @staticmethod
    def _ensure_defaults(record: JsonObject) -> bool:
        defaults: dict[str, object] = {
            "context_compression_strategy": DEFAULT_STRATEGY,
            "context_compression_auto_enabled": True,
            "context_compression_summarizer_model": None,
            "context_compression_revision": 1,
            "active_context_snapshot_id": None,
            "last_context_compressed_at": None,
            "pending_compression_reason": None,
        }
        changed = False
        for key, value in defaults.items():
            if key not in record:
                record[key] = value
                changed = True
        return changed

    def _settings_out(self, record: JsonObject) -> ContextCompressionSettingsOut:
        return ContextCompressionSettingsOut(
            conversationId=record["id"],
            strategy=record["context_compression_strategy"],
            autoEnabled=record["context_compression_auto_enabled"],
            summarizerModel=record["context_compression_summarizer_model"],
            revision=record["context_compression_revision"],
            activeSnapshotId=record["active_context_snapshot_id"],
            lastCompactedAt=record["last_context_compressed_at"],
            pendingReason=record["pending_compression_reason"],
            updatedAt=record["updated_at"],
        )

    def _out(self, record: JsonObject) -> ContextCompressionOut:
        return ContextCompressionOut.model_validate(
            {
                "id": record["id"],
                "conversationId": record["conversation_id"],
                "status": record["status"],
                "strategy": record["strategy"],
                "trigger": record["trigger"],
                "strength": record["strength"],
                "revision": record["revision"],
                "sourceFromMessageId": record.get("source_from_message_id"),
                "sourceThroughMessageId": record["source_through_message_id"],
                "sourceMessageCount": record["source_message_count"],
                "sourceSha256": record["source_sha256"],
                "summarySha256": record.get("summary_sha256"),
                "tokenCountMethod": record["token_count_method"],
                "counterVersion": record["counter_version"],
                "contextWindowTokens": record["context_window_tokens"],
                "tokensBefore": record["tokens_before"],
                "tokensAfter": record.get("tokens_after"),
                "compressionRatio": record.get("compression_ratio"),
                "recentRawTurns": record["recent_raw_turns"],
                "keyMessageIds": record.get("key_message_ids", []),
                "memoryGenerationId": record.get("memory_generation_id"),
                "memoryStatus": record["memory_status"],
                "errorCode": record.get("error_code"),
                "createdAt": record["created_at"],
                "updatedAt": record["updated_at"],
                "finishedAt": record.get("finished_at"),
            }
        )

    @staticmethod
    def _safe_task_event(kind: str, record: JsonObject) -> JsonObject:
        return {
            "kind": kind,
            "compressionId": record["id"],
            "conversationId": record["conversation_id"],
            "status": record["status"],
            "strategy": record["strategy"],
            "trigger": record["trigger"],
            "strength": record["strength"],
            "errorCode": record.get("error_code"),
            "createdAt": now_ms(),
        }

    @staticmethod
    def _degraded_event(compression_id: str) -> JsonObject:
        return {
            "kind": "context_compaction_degraded",
            "compressionId": compression_id,
            "code": "context_compaction_service_unavailable",
            "message": "上下文压缩暂不可用，本轮已使用安全滑动窗口继续。",
            "fallback": "sliding_window",
        }

    def _mark_stale_record(self, record: JsonObject, conversation: JsonObject) -> None:
        timestamp = now_ms()
        record["status"] = "stale"
        record["error_code"] = "context_compaction_stale"
        record["updated_at"] = timestamp
        record["finished_at"] = timestamp
        if conversation.get("active_context_snapshot_id") == record.get("id"):
            conversation["active_context_snapshot_id"] = None
            conversation["context_compression_revision"] = (
                int(conversation.get("context_compression_revision", 1)) + 1
            )

    def _replace_task(self, record: JsonObject) -> list[JsonObject]:
        records = self._store.read_items(COMPRESSIONS_INDEX)
        for index, item in enumerate(records):
            if item.get("id") == record.get("id"):
                records[index] = record
                break
        return records

    def _require_task(self, conversation_id: str, compression_id: str) -> JsonObject:
        record = next(
            (
                item
                for item in self._store.read_items(COMPRESSIONS_INDEX)
                if item.get("id") == compression_id
                and item.get("conversation_id") == conversation_id
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
        return record

    @staticmethod
    def _require_conversation(
        conversation_id: str, conversations: list[JsonObject]
    ) -> JsonObject:
        record = next(
            (
                item
                for item in conversations
                if item.get("id") == conversation_id and item.get("deleted_at") is None
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        return record

    @staticmethod
    def _find(records: list[JsonObject], record_id: str) -> JsonObject | None:
        return next((item for item in records if item.get("id") == record_id), None)

    def _read_snapshot(self, compression_id: object) -> JsonObject | None:
        if not isinstance(compression_id, str):
            return None
        value = self._store.read_json(self._snapshot_relative(compression_id))
        return value if isinstance(value, dict) else None

    @staticmethod
    def _snapshot_relative(compression_id: str) -> str:
        return f"context-compression/snapshots/{compression_id}.json"

    @staticmethod
    def _journal_relative(compression_id: str) -> str:
        return f"context-compression/journal/{compression_id}.json"

    @staticmethod
    def _encode_cursor(offset: int) -> str:
        return base64.urlsafe_b64encode(str(offset).encode()).decode().rstrip("=")

    @staticmethod
    def _decode_cursor(cursor: str | None) -> int:
        if cursor is None:
            return 0
        try:
            padded = cursor + "=" * (-len(cursor) % 4)
            value = int(base64.urlsafe_b64decode(padded).decode())
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "context_compaction_not_found", "分页游标无效。")
        if value < 0:
            raise ApiError(400, "context_compaction_not_found", "分页游标无效。")
        return value


def context_events_relative(store: LocalStore, conversation_id: str) -> str:
    safe = store.opaque_component(conversation_id)
    return f"conversations/{safe}/context-events.jsonl"


def invalidate_active_context_snapshot(store: LocalStore, conversation_id: str) -> None:
    conversations = store.read_items(CONVERSATIONS_INDEX)
    conversation = next(
        (item for item in conversations if item.get("id") == conversation_id), None
    )
    if conversation is None:
        return
    active_id = conversation.get("active_context_snapshot_id")
    if not isinstance(active_id, str):
        return
    records = store.read_items(COMPRESSIONS_INDEX)
    record = next((item for item in records if item.get("id") == active_id), None)
    if record is not None and record.get("status") == "succeeded":
        through_message_id = record.get("source_through_message_id")
        if isinstance(through_message_id, str):
            current_sha = ContextCompressionService(store)._source_sha256(
                conversation_id,
                through_message_id=through_message_id,
            )
            if current_sha == record.get("source_sha256"):
                return
    if record is not None and record.get("status") == "succeeded":
        timestamp = now_ms()
        record["status"] = "stale"
        record["error_code"] = "context_compaction_stale"
        record["updated_at"] = timestamp
        record["finished_at"] = timestamp
        store.write_items(COMPRESSIONS_INDEX, records)
    conversation["active_context_snapshot_id"] = None
    conversation["context_compression_revision"] = (
        int(conversation.get("context_compression_revision", 1)) + 1
    )
    conversation["updated_at"] = now_ms()
    store.write_items(CONVERSATIONS_INDEX, conversations)
