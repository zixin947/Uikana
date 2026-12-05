from __future__ import annotations

import asyncio
import base64
import hashlib
import heapq
import json
import re
from typing import Any, cast
from uuid import uuid4

from app.errors import ApiError
from app.schemas.chat import ChatMessageIn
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
    ContextMemoryRebuildInternalIn,
    ContextSegmentInternalIn,
    ContextTimelineEventOut,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.keychain import KeychainError
from app.services.rag import RagService
from app.services.settings import SettingsService
from app.store import JsonObject, LocalStore, now_ms

CONVERSATIONS_INDEX = "conversations/index.json"
COMPRESSIONS_INDEX = "context-compression/index.json"
COMPRESSIONS_EVENTS = "context-compression/events.jsonl"
SNAPSHOT_LIMIT = 256 * 1024
DEFAULT_STRATEGY = "hybrid"
DEFAULT_COUNTER_VERSION = "uikana-conservative-v1"
RETRY_DELAYS_MS = (5_000, 30_000, 120_000)
MEMORY_MAX_MESSAGES = 2_000
MEMORY_MAX_BYTES = 8 * 1024 * 1024
MEMORY_DEADLINE = 60
MEMORY_DEGRADED = "context_memory_degraded"
_PRIVATE_BLOCK = re.compile(
    r"(?is)<(?:think|thinking|reasoning)\b[^>]*>.*?"
    r"(?:</(?:think|thinking|reasoning)>|$)|"
    r"```.*?(?:```|$)|~~~.*?(?:~~~|$)|"
    r"--- BEGIN LOCAL FILE:.*?(?:--- END LOCAL FILE:[^\n]*|$)"
)
_PRIVATE_LINE = re.compile(
    r"""(?ix) (?:api[_-]?key|token|password|passwd|secret|authorization|cookie|"""
    r"""(?:raw[_-]?)?command|argv|private[_-]?payload|thinking|reasoning|attachments)"""
    r"""["']?\s*[:=]|\bbearer\s|\b(?:sk-|ghp_|xox[baprs]-)\w|"""
    r"""(?<!\w)(?:/[^\s/]|[a-z]:[\\/]|\\\\)|"""
    r"""^\s*(?:\$\s*|sudo\s+|(?:rm|curl|wget|bash|sh|zsh|python|node|npm|uv|git)\s)"""
)
_HISTORY_JSON_START = re.compile(r'["\[{]')
_HISTORY_JSON_DECODER = json.JSONDecoder()
_HISTORY_JSON_DEPTH = 16
_HISTORY_JSON_FRAGMENTS = 128
_HISTORY_JSON_NODES = 4096


def _redact_history_secrets(content: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            content = content.replace(secret, "[凭据已隐藏]")
    return content


def _safe_history_content(content: str, secrets: tuple[str, ...]) -> str:
    content = _redact_history_secrets(content, secrets)
    content = _PRIVATE_BLOCK.sub("[私有内容已隐藏]", content)
    if content.lstrip().startswith(("{", "[")) and _PRIVATE_LINE.search(content):
        return "[私有内容已隐藏]"
    return "\n".join(
        "[私有内容已隐藏]" if _PRIVATE_LINE.search(line) else line
        for line in content.splitlines()
    )


def _safe_memory_history_content(content: str, secrets: tuple[str, ...]) -> str:
    work_left = 4 * MEMORY_MAX_BYTES
    fragments_left = _HISTORY_JSON_FRAGMENTS
    nodes_left = _HISTORY_JSON_NODES

    def charge(size: int, depth: int) -> None:
        nonlocal work_left
        work_left -= size
        if depth > _HISTORY_JSON_DEPTH or work_left < 0:
            raise ValueError

    def normalize_value(value: Any, depth: int) -> Any:
        nonlocal nodes_left
        nodes_left -= 1
        if nodes_left < 0:
            raise ValueError
        charge(1, depth)
        if isinstance(value, dict):
            return {
                render(normalize_text(key, depth + 1)): normalize_value(item, depth + 1)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [normalize_value(item, depth + 1) for item in value]
        if isinstance(value, str):
            return normalize_text(value, depth + 1)
        literal = json.dumps(value)
        safe = _redact_history_secrets(literal, secrets)
        return value if safe == literal else safe

    def render(value: Any) -> str:
        return (
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        )

    def normalize_text(value: str, depth: int) -> Any:
        nonlocal fragments_left
        charge(len(value), depth)
        try:
            parsed = _HISTORY_JSON_DECODER.decode(value)
        except json.JSONDecodeError:
            pass
        else:
            # 将嵌套的 JSON 字符串规范化，避免把第二层转义留给下游。
            return normalize_value(parsed, depth + 1)

        value = _PRIVATE_BLOCK.sub("[私有内容已隐藏]", value)
        pieces: list[str] = []
        position = 0
        for match in _HISTORY_JSON_START.finditer(value):
            start = match.start()
            if start < position:
                continue
            fragments_left -= 1
            if fragments_left < 0:
                raise ValueError
            charge(len(value) - start, depth)
            try:
                parsed, end = _HISTORY_JSON_DECODER.raw_decode(value, start)
            except json.JSONDecodeError:
                continue
            plain = _redact_history_secrets(value[position:start], secrets)
            if "\\" in plain:
                raise ValueError
            pieces.append(plain)
            pieces.append(
                json.dumps(normalize_value(parsed, depth + 1), ensure_ascii=False)
            )
            position = end
        tail = _redact_history_secrets(value[position:], secrets)
        if "\\" in tail:
            raise ValueError
        pieces.append(tail)
        return _safe_history_content("".join(pieces), secrets)

    try:
        safe = _safe_history_content(render(normalize_text(content, 0)), secrets)
        safe.encode("utf-8")
        return safe
    except (ValueError, RecursionError):
        return "[私有内容已隐藏]"


def record_context_stage_change(
    store: LocalStore,
    conversation_id: str,
    *,
    source: str,
    previous: object,
    current: object,
    reason: str,
    qualifies: bool,
    terminal: bool = False,
) -> None:
    """仅在宿主事务内调用；旧状态来自业务事实，缓存淘汰不改变去重语义。"""
    conversations = store.read_items(CONVERSATIONS_INDEX)
    conversation = next(
        (row for row in conversations if row.get("id") == conversation_id), None
    )
    if conversation is None or conversation.get("deleted_at") is not None:
        return
    ContextCompressionService._ensure_defaults(conversation)
    sources = conversation["context_stage_sources"]
    fingerprint = hashlib.sha256(str(current).encode()).hexdigest()
    prior = sources.get(source)
    if (
        previous == current
        and prior is not None
        and prior.get("fingerprint") == fingerprint
    ):
        return
    changed = previous is not None and previous != current
    if (
        qualifies
        and changed
        and (prior is None or prior.get("fingerprint") != fingerprint)
    ):
        conversation["context_stage_sequence"] += 1
        conversation["pending_compression_reason"] = reason
        store.append_jsonl(
            COMPRESSIONS_EVENTS,
            {
                "kind": "stage_pending",
                "conversationId": conversation_id,
                "sequence": conversation["context_stage_sequence"],
                "reason": reason,
            },
        )
    sources[source] = {
        "fingerprint": fingerprint,
        "sequence": conversation["context_stage_sequence"],
        "terminal": terminal,
    }
    if len(sources) > 1024:
        consumed = conversation["context_stage_consumed_sequence"]
        victims = sorted(
            sources,
            key=lambda key: (
                not (sources[key]["terminal"] and sources[key]["sequence"] <= consumed),
                sources[key]["sequence"],
                key,
            ),
        )
        for key in victims[: len(sources) - 1024]:
            del sources[key]
    store.write_items(CONVERSATIONS_INDEX, conversations)


class ContextCompressionService:
    def __init__(
        self,
        store: LocalStore,
        ai_client: AiServiceClient | None = None,
        settings_service: SettingsService | None = None,
        rag_service: RagService | None = None,
    ) -> None:
        self._store = store
        self._ai = ai_client
        self._settings = settings_service
        self._rag = rag_service

    async def initialize(self) -> None:
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            records = self._store.read_items(COMPRESSIONS_INDEX)
            changed = False
            for record in records:
                if self._recover_memory_job(record):
                    changed = True
                if record.get("status") == "running":
                    attempts = max(1, int(record.get("attempt_count", 0)))
                    record["attempt_count"] = attempts
                    record["status"] = "failed" if attempts >= 3 else "queued"
                    record["next_attempt_at"] = (
                        now_ms() + RETRY_DELAYS_MS[min(attempts, 2)]
                    )
                    if attempts >= 3:
                        record["error_code"] = "context_compaction_service_unavailable"
                        record["finished_at"] = now_ms()
                        self._store.delete(self._journal_relative(str(record["id"])))
                    record["updated_at"] = now_ms()
                    self._store.append_jsonl(
                        COMPRESSIONS_EVENTS,
                        self._safe_task_event(
                            "recovery_failed" if attempts >= 3 else "recovery_queued",
                            record,
                        ),
                    )
                    changed = True
                elif (
                    record.get("status") == "queued"
                    and record.get("next_attempt_at") is None
                ):
                    record["next_attempt_at"] = now_ms() + RETRY_DELAYS_MS[0]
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
        budget_estimate: ContextEstimateInternalOut | None,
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
            estimate = budget_estimate
            if estimate is None:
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
        # 快照与指针在同一 store 事务内读取，不等待正在进行的网络摘要。
        async with self._store.transaction():
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(conversation_id, conversations)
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
            if not isinstance(through_message_id, str) or self._record_source_sha(
                conversation_id, record
            ) != record.get("source_sha256"):
                self._mark_stale_record(record, conversation)
                self._store.write_items(COMPRESSIONS_INDEX, records)
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
                return None
            try:
                parsed = ContextCompressionSnapshotOut.model_validate(snapshot)
                if (
                    parsed.compression_id != active_id
                    or parsed.conversation_id != conversation_id
                    or record.get("conversation_id") != conversation_id
                    or parsed.coverage.source_sha256 != record.get("source_sha256")
                ):
                    return None
                snapshot_payload = parsed.model_dump(mode="json", by_alias=True)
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
                **({"selectedRange": True} if record.get("selected_range") else {}),
            }

    async def chat_protected_messages(
        self, conversation_id: str
    ) -> dict[str, ChatMessageIn]:
        async with self._store.transaction():
            source = self._source_messages(conversation_id)
            ids = set(self._protected_context(conversation_id, source)["keyMessageIds"])
            return {
                str(item["id"]): ChatMessageIn.model_validate(
                    {
                        "id": item["id"],
                        "role": item["role"],
                        "content": item.get("content", ""),
                    }
                )
                for item in source
                if item["id"] in ids
            }

    async def consume_memory_degraded(
        self, conversation_id: str, event: JsonObject
    ) -> JsonObject | None:
        snapshot_id = event.get("snapshotId")
        if (
            event.get("conversationId") != conversation_id
            or event.get("code") != MEMORY_DEGRADED
            or not isinstance(snapshot_id, str)
            or "memoryGenerationId" not in event
        ):
            return None
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, snapshot_id)
            if (
                record is None
                or not self._memory_fence(record, conversation_id)
                or record.get("strategy") == "sliding_window"
                or record.get("memory_generation_id") != event["memoryGenerationId"]
            ):
                return None
            job = record.get("memory_rebuild")
            requeue = (
                isinstance(job, dict)
                and job.get("status") == "succeeded"
                and int(job.get("attempt_count", 0)) < 3
            )
            if not isinstance(job, dict) or requeue:
                previous = job if isinstance(job, dict) else {}
                attempts = int(previous.get("attempt_count", 0))
                record["memory_rebuild"] = {
                    "request_id": previous.get("request_id") or f"ctxmem_{uuid4().hex}",
                    "source_sha256": record["source_sha256"],
                    "status": "pending",
                    "attempt_count": attempts,
                    "next_attempt_at": now_ms() + RETRY_DELAYS_MS[attempts],
                    "error_code": None,
                }
                self._store.append_jsonl(
                    COMPRESSIONS_EVENTS,
                    self._memory_event("memory_rebuild_pending", record),
                )
            if (
                record.get("memory_status") != "degraded"
                or not isinstance(job, dict)
                or requeue
            ):
                record.update(memory_status="degraded", updated_at=now_ms())
                self._store.write_items(COMPRESSIONS_INDEX, records)
        return {
            "kind": "context_memory_status",
            "conversationId": conversation_id,
            "compressionId": snapshot_id,
            "memoryStatus": "degraded",
            "code": MEMORY_DEGRADED,
            "message": "会话记忆暂不可用，本轮继续使用上下文摘要。",
        }

    @staticmethod
    def _memory_event(kind: str, record: JsonObject) -> JsonObject:
        job = record["memory_rebuild"]
        return {
            "kind": kind,
            "conversationId": record["conversation_id"],
            "compressionId": record["id"],
            "requestId": job["request_id"],
            "status": job["status"],
            "attemptCount": job["attempt_count"],
            "errorCode": job.get("error_code"),
        }

    def _memory_fence(
        self,
        record: JsonObject,
        conversation_id: str,
        *,
        check_source: bool = True,
        revision: int | None = None,
    ) -> bool:
        through = record.get("source_through_message_id")
        if (
            record.get("conversation_id") != conversation_id
            or record.get("status") != "succeeded"
            or record.get("selected_range")
            or not isinstance(through, str)
        ):
            return False
        if not any(
            row.get("id") == conversation_id
            and row.get("deleted_at") is None
            and row.get("active_context_snapshot_id") == record["id"]
            and (
                revision is None
                or int(row.get("context_compression_revision", 1)) == revision
            )
            for row in self._store.read_items(CONVERSATIONS_INDEX)
        ):
            return False
        if not check_source:
            return True
        snapshot = self._read_snapshot(record["id"])
        coverage = snapshot.get("coverage") if snapshot else None
        return bool(
            snapshot
            and snapshot.get("compressionId") == record["id"]
            and snapshot.get("conversationId") == conversation_id
            and isinstance(coverage, dict)
            and coverage.get("sourceSha256")
            == record.get("source_sha256")
            == self._source_sha256(conversation_id, through_message_id=through)
        )

    def _memory_source(
        self, conversation_id: str, through: str, secrets: tuple[str, ...]
    ) -> list[JsonObject]:
        source = self._source_messages(conversation_id, through_message_id=through)
        if len(source) > MEMORY_MAX_MESSAGES:
            raise AiServiceError("会话记忆超过安全上限。", status_code=400)
        messages: list[JsonObject] = []
        byte_count = 2
        for row in source:
            if row["role"] == "system":
                continue
            raw = str(row.get("content", ""))
            if len(raw) > MEMORY_MAX_BYTES:
                raise AiServiceError("会话记忆超过安全上限。", status_code=400)
            message = {
                "id": row["id"],
                "role": row["role"],
                "createdAt": row["created_at"],
                "content": _safe_memory_history_content(raw, secrets),
            }
            byte_count += len(json.dumps(message, ensure_ascii=False).encode()) + (
                2 if messages else 0
            )
            if byte_count > MEMORY_MAX_BYTES:
                raise AiServiceError("会话记忆超过安全上限。", status_code=400)
            messages.append(message)
        return messages

    def _recover_memory_job(self, record: JsonObject) -> bool:
        job = record.get("memory_rebuild")
        if not isinstance(job, dict) or job.get("status") != "running":
            return False
        self._finish_memory_attempt(
            record, generation=None, code=MEMORY_DEGRADED, publish_status=False
        )
        return True

    def _finish_memory_attempt(
        self,
        record: JsonObject,
        *,
        generation: str | None,
        code: str | None,
        permanent: bool = False,
        publish_status: bool = True,
    ) -> None:
        job = record["memory_rebuild"]
        attempts = int(job["attempt_count"])
        retry = generation is None and not permanent and attempts < 3
        job.update(
            status=("pending" if retry else "succeeded" if generation else "failed"),
            next_attempt_at=(
                now_ms() + RETRY_DELAYS_MS[min(attempts, 2)] if retry else None
            ),
            error_code=code,
        )
        record["updated_at"] = now_ms()
        if publish_status:
            record["memory_status"] = "ready" if generation else "degraded"
            if generation:
                record["memory_generation_id"] = generation
        self._store.append_jsonl(
            COMPRESSIONS_EVENTS, self._memory_event("memory_rebuild_finished", record)
        )

    async def rebuild_memory(self, candidate: JsonObject) -> None:
        if self._ai is None:
            return
        snapshot_id = str(candidate["id"])
        conversation_id = str(candidate["conversation_id"])
        epoch = self._store.context_execution_epoch
        revision: int | None = None

        def eligible(record: JsonObject | None, *, check_source: bool = True) -> bool:
            return (
                not self._store.context_execution_stopping
                and epoch == self._store.context_execution_epoch
                and record is not None
                and self._memory_fence(
                    record,
                    conversation_id,
                    check_source=check_source,
                    revision=revision,
                )
            )

        async with self._store.context_execution_lock:
            embedding = (
                await self._rag.conversation_memory_embedding() if self._rag else None
            )
            try:
                model_key = (
                    await self._settings.get_api_key() if self._settings else None
                )
            except KeychainError:
                embedding, model_key = None, None
            async with self._store.transaction():
                records = self._store.read_items(COMPRESSIONS_INDEX)
                record = self._find(records, snapshot_id)
                if record is None:
                    return
                job = record.get("memory_rebuild")
                if not isinstance(job, dict) or job.get("status") != "pending":
                    return
                if not eligible(record):
                    if not self._store.context_execution_stopping:
                        self._finish_memory_attempt(
                            record,
                            generation=None,
                            code=MEMORY_DEGRADED,
                            permanent=True,
                            publish_status=False,
                        )
                        self._store.write_items(COMPRESSIONS_INDEX, records)
                    return
                conversation = self._require_conversation(
                    conversation_id, self._store.read_items(CONVERSATIONS_INDEX)
                )
                revision = int(conversation.get("context_compression_revision", 1))
                if embedding is None or self._busy(conversation_id):
                    job["next_attempt_at"] = now_ms() + 30_000
                    self._store.write_items(COMPRESSIONS_INDEX, records)
                    return
                request_id = str(job["request_id"])
                source_sha = str(job["source_sha256"])
                if source_sha != record.get("source_sha256"):
                    return
                try:
                    messages = self._memory_source(
                        conversation_id,
                        str(record["source_through_message_id"]),
                        (embedding.api_key.get_secret_value(), model_key or ""),
                    )
                except AiServiceError:
                    self._finish_memory_attempt(
                        record,
                        generation=None,
                        code="context_memory_limit_exceeded",
                        permanent=True,
                    )
                    self._store.write_items(COMPRESSIONS_INDEX, records)
                    return
                request = ContextMemoryRebuildInternalIn.model_validate(
                    {
                        "requestId": request_id,
                        "conversationId": conversation_id,
                        "snapshotId": snapshot_id,
                        "sourceSha256": source_sha,
                        "messages": messages,
                        "embedding": embedding,
                    }
                )
                job.update(
                    status="running", attempt_count=int(job["attempt_count"]) + 1
                )
                self._store.write_items(COMPRESSIONS_INDEX, records)

            generation: str | None = None
            code: str | None = MEMORY_DEGRADED
            permanent = False
            task = asyncio.create_task(self._ai.rebuild_context_memory(request))
            try:
                async with asyncio.timeout(MEMORY_DEADLINE):
                    while not task.done():
                        done, _ = await asyncio.wait({task}, timeout=0.25)
                        if not done:
                            async with self._store.transaction():
                                current = self._find(
                                    self._store.read_items(COMPRESSIONS_INDEX),
                                    snapshot_id,
                                )
                                if not eligible(current, check_source=False):
                                    permanent = True
                                    break
                    if task.done():
                        result = task.result()
                        if (
                            result.request_id == request_id
                            and result.snapshot_id == snapshot_id
                            and result.conversation_id == conversation_id
                            and result.source_sha256 == source_sha
                        ):
                            generation = result.memory_generation_id
                            code = None
            except AiServiceError as error:
                permanent = error.status_code in {400, 409}
                if permanent:
                    code = (
                        "context_memory_limit_exceeded"
                        if error.status_code == 400
                        else "context_memory_rebuild_conflict"
                    )
            except TimeoutError:
                pass
            finally:
                if not task.done():
                    task.cancel()
                    task.add_done_callback(
                        ContextCompressionRecoveryWorker._consume_result
                    )

            async with self._store.transaction():
                records = self._store.read_items(COMPRESSIONS_INDEX)
                record = self._find(records, snapshot_id)
                if (
                    self._store.context_execution_stopping
                    or epoch != self._store.context_execution_epoch
                    or record is None
                ):
                    return
                job = record.get("memory_rebuild")
                if (
                    not isinstance(job, dict)
                    or job.get("status") != "running"
                    or job.get("request_id") != request_id
                    or job.get("source_sha256") != source_sha
                ):
                    return
                current_source = (
                    eligible(record) and record.get("source_sha256") == source_sha
                )
                if not current_source:
                    generation, code, permanent = None, MEMORY_DEGRADED, True
                self._finish_memory_attempt(
                    record,
                    generation=generation,
                    code=code,
                    permanent=permanent,
                    publish_status=current_source,
                )
                self._store.write_items(COMPRESSIONS_INDEX, records)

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
        estimate: ContextEstimateInternalOut | None,
    ) -> ContextCompressionOut | None:
        lock = self._store.context_compression_lock(conversation_id)
        if lock.locked() or self._store.context_execution_lock.locked():
            return None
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
        recovery: bool = False,
    ) -> ContextCompressionOut:
        task = asyncio.current_task()
        if task is not None:
            self._store.context_execution_tasks.add(task)
        epoch = self._store.context_execution_epoch
        try:
            async with self._store.context_execution_lock:
                if (
                    self._store.context_execution_stopping
                    or epoch != self._store.context_execution_epoch
                ):
                    return self._out(record)
                result = await self._execute_locked(
                    conversation_id,
                    record,
                    request_id=str(record["request_id"]),
                    model=model,
                    base_url=base_url,
                    api_key=api_key,
                    estimate_override=estimate_override,
                    recovery=recovery,
                )
                return result
        except asyncio.CancelledError:
            await self._retry_task(conversation_id, str(record["id"]), shutdown=True)
            raise
        finally:
            if task is not None:
                self._store.context_execution_tasks.discard(task)

    async def _execute_locked(
        self,
        conversation_id: str,
        record: JsonObject,
        *,
        request_id: str,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        estimate_override: ContextEstimateInternalOut | None = None,
        recovery: bool = False,
    ) -> ContextCompressionOut:
        if record.get("status") != "queued":
            return self._out(record)
        compression_id = cast(str, record["id"])
        running = await self._begin_running(conversation_id, compression_id)
        if running.get("status") != "running":
            return self._out(running)
        try:
            file_settings = await self._settings.load_file() if self._settings else None
            if model is None or base_url is None or api_key is None:
                if self._settings is None or file_settings is None:
                    raise ApiError(
                        503,
                        "context_compaction_service_unavailable",
                        "上下文压缩服务暂不可用。",
                    )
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
            context_windows = (
                file_settings.context_windows_for(base_url) if file_settings else {}
            )
            source_messages = self._source_messages(
                conversation_id,
                through_message_id=cast(
                    str,
                    running["source_through_message_id"],
                ),
                from_message_id=(
                    running.get("source_from_message_id")
                    if running.get("selected_range")
                    else None
                ),
            )
            estimate_request = ContextEstimateInternalIn(
                conversationId=conversation_id,
                model=model,
                contextWindowTokens=context_windows.get(model),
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
            embedding = (
                await self._rag.conversation_memory_embedding()
                if self._rag and not running.get("selected_range")
                else None
            )
            protected_context = self._protected_context(
                conversation_id, source_messages
            )
            secrets = (
                api_key,
                embedding.api_key.get_secret_value() if embedding else "",
            )
            summarizer_model = running.get("summarizer_model") or model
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
                            "content": _safe_history_content(
                                str(item.get("content", "")), secrets
                            ),
                            "createdAt": item["created_at"],
                        }
                        for item in source_messages
                    ],
                    "protectedContext": protected_context,
                    "previousSnapshot": (
                        None
                        if running.get("selected_range")
                        else self._active_snapshot(conversation_id)
                    ),
                    "summarizer": {
                        "baseUrl": base_url,
                        "model": summarizer_model,
                        "apiKey": api_key,
                        "contextWindowTokens": context_windows.get(summarizer_model),
                    },
                    "embedding": embedding,
                    "tokenBudget": estimate.model_dump(mode="json", by_alias=True),
                    "selectedRange": bool(running.get("selected_range")),
                }
            )
            wire = compact_request.model_dump(mode="python", by_alias=True)
            if not running.get("selected_range"):
                wire.pop("selectedRange")
            result = await self._ai.compact_context(wire)
            protected_ids = set(protected_context["keyMessageIds"])
            if (
                set(result.key_message_ids) != protected_ids
                or set(result.snapshot.retention.key_message_ids) != protected_ids
            ):
                raise AiServiceError(
                    "压缩结果未保留关键上下文。",
                    code="context_compaction_service_unavailable",
                )
            return await self._publish(
                conversation_id,
                compression_id,
                estimate.model_dump(mode="python"),
                result.model_dump(mode="python", by_alias=True),
                model,
                recovery=recovery,
            )
        except (ApiError, AiServiceError, ValueError) as error:
            return await self._fail_task(
                conversation_id,
                compression_id,
                getattr(error, "code", "context_compaction_service_unavailable"),
                retry=recovery,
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
                    if self._record_source_sha(conversation_id, record) != record.get(
                        "source_sha256"
                    ):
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
            if self._busy(conversation_id) or self._store.context_execution_stopping:
                return None
            if not conversation["context_compression_auto_enabled"]:
                return None
            strategy = str(conversation["context_compression_strategy"])
            summarizer_model = conversation.get("context_compression_summarizer_model")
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
                    and row.get("status") in {"succeeded", "failed"}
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
                **self._task_fence(conversation),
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
                scope = (request.from_message_id, request.through_message_id)
                if scope != tuple(same_request.get("requested_range", [None, None])):
                    raise ApiError(
                        409,
                        "context_compaction_revision_conflict",
                        "请求编号已绑定其他摘要范围。",
                    )
                return same_request
            if self._busy(conversation_id) or self._store.context_execution_stopping:
                raise ApiError(
                    409,
                    "context_compaction_busy",
                    "当前会话仍有未完成事务，暂不能压缩上下文。",
                )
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
            selected = bool(request.from_message_id or request.through_message_id)
            source = self._source_messages(
                conversation_id,
                from_message_id=request.from_message_id,
                through_message_id=request.through_message_id,
                strict_range=selected,
            )
            if selected and (
                not source
                or not any(item.get("role") == "assistant" for item in source)
            ):
                raise ApiError(
                    400,
                    "context_compaction_insufficient_context",
                    "选择当前上下文中的完整对话范围。",
                )
            if (
                not selected
                and sum(1 for item in source if item.get("role") == "user") < 2
            ):
                raise ApiError(
                    400,
                    "context_compaction_insufficient_context",
                    "当前会话内容不足，至少需要两个完整轮次。",
                )
            source_sha = self._source_sha256(
                conversation_id,
                from_message_id=source[0]["id"] if selected else None,
                through_message_id=source[-1]["id"] if selected else None,
            )
            strategy = (
                "hierarchical"
                if selected
                else cast(str, conversation["context_compression_strategy"])
            )
            strength = "standard"
            summarizer_model = conversation.get("context_compression_summarizer_model")
            idempotency = hashlib.sha256(
                (
                    conversation_id
                    + source_sha
                    + strategy
                    + strength
                    + "uikana-context-summary-v1"
                    + ("selected" if selected else "")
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
                **(
                    {
                        "selected_range": True,
                        "requested_range": [
                            request.from_message_id,
                            request.through_message_id,
                        ],
                    }
                    if selected
                    else {}
                ),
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
                **self._task_fence(conversation),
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
            if self._store.context_execution_stopping:
                return record
            if int(record.get("next_attempt_at") or 0) > now_ms():
                return record
            if self._busy(conversation_id):
                self._defer_busy_record(record, records)
                return record
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._find(conversations, conversation_id)
            if conversation is None or conversation.get("deleted_at") is not None:
                record.update(
                    status="stale",
                    error_code="context_compaction_stale",
                    finished_at=now_ms(),
                )
                self._store.write_items(COMPRESSIONS_INDEX, records)
                self._store.delete(self._journal_relative(compression_id))
                return record
            for key, value in self._task_fence(conversation).items():
                record.setdefault(key, value)
            if not self._fence_matches(record, conversation):
                self._mark_stale_record(record, conversation)
                self._store.write_items(COMPRESSIONS_INDEX, records)
                self._store.delete(self._journal_relative(compression_id))
                return record
            if int(record.get("attempt_count", 0)) >= 3:
                record.update(
                    status="failed",
                    error_code="context_compaction_service_unavailable",
                    finished_at=now_ms(),
                )
                self._store.write_items(COMPRESSIONS_INDEX, records)
                self._store.delete(self._journal_relative(compression_id))
                return record
            current_sha = self._record_source_sha(conversation_id, record)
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
            record["attempt_count"] = int(record.get("attempt_count", 0)) + 1
            record["execution_epoch"] = self._store.context_execution_epoch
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
        *,
        recovery: bool = False,
    ) -> ContextCompressionOut:
        if "summary_degraded_sliding_window" in result.get("warnings", []):
            return await self._fail_task(
                conversation_id,
                compression_id,
                "context_compaction_service_unavailable",
                retry=recovery,
            )
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if record is None:
                raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
            if record.get("status") != "running":
                return self._out(record)
            if (
                self._store.context_execution_stopping
                or record.get("execution_epoch", 0)
                != self._store.context_execution_epoch
            ):
                record["status"] = "queued"
                self._store.write_items(COMPRESSIONS_INDEX, records)
                return self._out(record)
            conversations = self._store.read_items(CONVERSATIONS_INDEX)
            conversation = self._require_conversation(conversation_id, conversations)
            if self._busy(conversation_id):
                # 摘要成功但安全边界已改变，只退还本次预占额度。
                record["attempt_count"] = max(
                    0, int(record.get("attempt_count", 0)) - 1
                )
                self._defer_busy_record(record, records)
                return self._out(record)
            current_sha = self._record_source_sha(conversation_id, record)
            if current_sha != record.get("source_sha256") or not self._fence_matches(
                record, conversation
            ):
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
            captured = int(record.get("stage_sequence", 0))
            conversation["context_stage_consumed_sequence"] = max(
                captured, int(conversation.get("context_stage_consumed_sequence", 0))
            )
            if int(conversation.get("context_stage_sequence", 0)) <= captured:
                conversation["pending_compression_reason"] = None
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                {
                    "kind": "stage_consumed",
                    "conversationId": conversation_id,
                    "sequence": captured,
                },
            )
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
        self,
        conversation_id: str,
        compression_id: str,
        code: str,
        *,
        retry: bool = False,
    ) -> ContextCompressionOut:
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if record is None:
                raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
            if record.get("status") in {"succeeded", "stale"}:
                return self._out(record)
            if self._store.context_execution_stopping:
                record["status"] = "queued"
                record["finished_at"] = None
                self._store.write_items(COMPRESSIONS_INDEX, records)
                return self._out(record)
            timestamp = now_ms()
            attempts = int(record.get("attempt_count", 0))
            retry = retry and attempts < 3
            record.update(
                {
                    "status": "queued" if retry else "failed",
                    "error_code": code,
                    "updated_at": timestamp,
                    "finished_at": None if retry else timestamp,
                    "next_attempt_at": timestamp + RETRY_DELAYS_MS[min(attempts, 2)],
                }
            )
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                self._safe_task_event("recovery_queued" if retry else "failed", record),
            )
            if not retry:
                self._store.delete(self._journal_relative(compression_id))
            _ = conversation_id
            return self._out(record)

    def _defer_busy_record(self, record: JsonObject, records: list[JsonObject]) -> None:
        """调用方持有 store 事务；延期与额度一起原子提交。"""
        timestamp = now_ms()
        record.update(
            status="queued",
            next_attempt_at=timestamp + RETRY_DELAYS_MS[0],
            updated_at=timestamp,
            finished_at=None,
        )
        self._store.write_items(COMPRESSIONS_INDEX, records)
        self._store.write_json(
            self._journal_relative(str(record["id"])),
            {
                "compressionId": record["id"],
                "conversationId": record["conversation_id"],
                "sourceSha256": record["source_sha256"],
                "phase": "claimed",
                "updatedAt": timestamp,
            },
        )

    async def defer_locked_task(self, compression_id: str) -> None:
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if (
                record is not None
                and record.get("status") == "queued"
                and int(record.get("next_attempt_at") or 0) <= now_ms()
            ):
                self._defer_busy_record(record, records)

    async def _retry_task(
        self, conversation_id: str, compression_id: str, *, shutdown: bool = False
    ) -> ContextCompressionOut:
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            record = self._find(records, compression_id)
            if record is None:
                raise ApiError(404, "context_compaction_not_found", "压缩任务不存在。")
            if record.get("status") in {"succeeded", "stale"}:
                return self._out(record)
            if shutdown and record.get("status") == "queued":
                return self._out(record)
            attempts = int(record.get("attempt_count", 0))
            retry = shutdown or attempts < 3
            record.update(
                status="queued" if retry else "failed",
                next_attempt_at=now_ms()
                + RETRY_DELAYS_MS[max(0, min(attempts - 1, 2))],
                updated_at=now_ms(),
                finished_at=None if retry else now_ms(),
            )
            self._store.write_items(COMPRESSIONS_INDEX, records)
            self._store.append_jsonl(
                COMPRESSIONS_EVENTS,
                self._safe_task_event(
                    "recovery_queued" if retry else "recovery_failed", record
                ),
            )
            if retry:
                self._store.write_json(
                    self._journal_relative(compression_id),
                    {
                        "compressionId": compression_id,
                        "conversationId": conversation_id,
                        "sourceSha256": record["source_sha256"],
                        "phase": "claimed",
                    },
                )
            return self._out(record)

    @staticmethod
    def _task_fence(conversation: JsonObject) -> JsonObject:
        return {
            "stage_sequence": int(conversation.get("context_stage_sequence", 0)),
            "settings_revision": int(
                conversation.get("context_compression_revision", 1)
            ),
            "parent_snapshot_id": conversation.get("active_context_snapshot_id"),
            "attempt_count": 0,
            "next_attempt_at": None,
        }

    @staticmethod
    def _fence_matches(record: JsonObject, conversation: JsonObject) -> bool:
        return record.get(
            "settings_revision", conversation.get("context_compression_revision", 1)
        ) == conversation.get("context_compression_revision", 1) and record.get(
            "parent_snapshot_id", conversation.get("active_context_snapshot_id")
        ) == conversation.get(
            "active_context_snapshot_id"
        )

    def _source_messages(
        self,
        conversation_id: str,
        *,
        through_message_id: str | None = None,
        from_message_id: str | None = None,
        strict_range: bool = False,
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
        if from_message_id is not None:
            start = next(
                (i for i, row in enumerate(messages) if row["id"] == from_message_id),
                None,
            )
            if start is None:
                return []
            messages = messages[start:]
        if through_message_id is None:
            return messages
        for index, message in enumerate(messages):
            if message.get("id") == through_message_id:
                return messages[: index + 1]
        return [] if strict_range or from_message_id is not None else messages

    def _record_source_sha(self, conversation_id: str, record: JsonObject) -> str:
        return self._source_sha256(
            conversation_id,
            through_message_id=record["source_through_message_id"],
            from_message_id=(
                record.get("source_from_message_id")
                if record.get("selected_range")
                else None
            ),
        )

    def _source_sha256(
        self,
        conversation_id: str,
        *,
        through_message_id: str | None = None,
        from_message_id: str | None = None,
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
                from_message_id=from_message_id,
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

    def _protected_context(
        self, conversation_id: str, source: list[JsonObject]
    ) -> dict[str, list[str]]:
        references = {
            "planIds": self._ids_for("agent/plans/index.json", conversation_id),
            "goalIds": self._ids_for("agent/goals/index.json", conversation_id),
            "operationIds": self._ids_for(
                "agent/operations/index.json", conversation_id
            ),
            "approvalIds": self._ids_for("agent/approvals/index.json", conversation_id),
        }
        ids: set[object] = set()
        snapshot = self._active_snapshot(conversation_id)
        if snapshot is not None and snapshot.get("conversationId") == conversation_id:
            retention = snapshot.get("retention")
            if isinstance(retention, dict):
                keys = retention.get("keyMessageIds")
                if isinstance(keys, list):
                    ids.update(value for value in keys if isinstance(value, str))
        run_ids = {
            row.get("run_id", row.get("runId"))
            for relative, statuses in (
                (
                    "agent/operations/index.json",
                    {"requested", "running", "waiting_host", "waiting_approval"},
                ),
                ("agent/approvals/index.json", {"pending"}),
                ("agent/command-jobs/index.json", {"running"}),
                ("agent/file-changes/index.json", {"pending", "preview_ready"}),
            )
            for row in self._store.read_items(relative)
            if row.get("conversation_id", row.get("conversationId")) == conversation_id
            and row.get("status") in statuses
        }
        for relative, statuses, fields in (
            (
                "agent/plans/index.json",
                {"confirmed", "proposed"},
                ("source_message_id", "assistant_message_id"),
            ),
            (
                "agent/goals/index.json",
                {"running", "waiting_confirmation", "blocked"},
                ("source_message_id", "trigger_message_id"),
            ),
            (
                "agent/runs/index.json",
                {"running", "waiting_host", "waiting_approval"},
                ("trigger_message_id",),
            ),
        ):
            for row in self._store.read_items(relative):
                if row.get("conversation_id") == conversation_id and (
                    row.get("status") in statuses or row.get("id") in run_ids
                ):
                    ids.update(row.get(field) for field in fields)
        protected_ids: list[str] = []
        turn: list[str] = []
        for row in source:
            if row.get("role") in {"system", "user"}:
                if any(value in ids for value in turn):
                    protected_ids.extend(turn)
                turn = []
            if row.get("role") == "system":
                protected_ids.append(str(row["id"]))
            else:
                turn.append(str(row["id"]))
        if any(value in ids for value in turn):
            protected_ids.extend(turn)
        references["keyMessageIds"] = protected_ids
        return references

    def _ids_for(self, relative: str, conversation_id: str) -> list[str]:
        return [
            cast(str, item["id"])
            for item in self._store.read_items(relative)
            if item.get("conversation_id", item.get("conversationId"))
            == conversation_id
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
        )
        if any(
            item.get("conversation_id", item.get("conversationId")) == conversation_id
            and item.get("status") in statuses
            for relative, statuses in sources
            for item in self._store.read_items(relative)
        ):
            return True
        for item in self._store.read_items("agent/file-changes/index.json"):
            if item.get("conversation_id") != conversation_id:
                continue
            if item.get("ingest_state") != "complete" or item.get("status") not in {
                "accepted",
                "rejected",
                "reverted",
            }:
                return True
            if item.get("status") == "accepted" and (
                not item.get("after")
                or not item.get("decision_id")
                or item.get("error_code")
            ):
                return True
        for path in self._store.path("agent/file-changes/decisions").glob("*.json"):
            journal = self._store.read_json(
                path.relative_to(self._store.root).as_posix()
            )
            if (
                not isinstance(journal, dict)
                or journal.get("conversation_id") == conversation_id
            ):
                return True
            run_id = journal.get("run_id")
            if any(
                row.get("id") == run_id
                and row.get("conversation_id") == conversation_id
                for row in self._store.read_items("agent/runs/index.json")
            ):
                return True
        return False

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
            "context_stage_sequence": 0,
            "context_stage_consumed_sequence": 0,
            "context_stage_sources": {},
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


class ContextCompressionRecoveryWorker:
    """顺序恢复已持久任务；网络期间不持 LocalStore 事务。"""

    def __init__(
        self, service: ContextCompressionService, *, shutdown_timeout: float = 5
    ) -> None:
        self._service = service
        self._store = service._store
        self._task: asyncio.Task[None] | None = None
        self._stopped = asyncio.Event()
        self._next_health_at = 0
        self._healthy = False
        self._shutdown_timeout = min(5, shutdown_timeout)

    def start(self) -> None:
        if self._task is None:
            self._store.context_execution_stopping = False
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stopped.set()
        self._store.context_execution_stopping = True
        self._store.context_execution_epoch += 1
        tasks = set(self._store.context_execution_tasks)
        if self._task is not None:
            tasks.add(self._task)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=self._shutdown_timeout)
            for task in pending:
                task.cancel()
            if pending:
                # 取消不保证第三方协程立即返回；先关闭发布资格，不无限等待。
                done, late = await asyncio.wait(pending, timeout=0)
                for task in done:
                    if not task.cancelled():
                        task.exception()
                for task in late:
                    task.add_done_callback(self._consume_result)
        async with self._store.transaction():
            records = self._store.read_items(COMPRESSIONS_INDEX)
            changed = False
            for record in records:
                if self._service._recover_memory_job(record):
                    changed = True
                if record.get("status") == "running":
                    record.update(
                        status="queued",
                        finished_at=None,
                        next_attempt_at=now_ms() + RETRY_DELAYS_MS[0],
                    )
                    self._store.append_jsonl(
                        COMPRESSIONS_EVENTS,
                        self._service._safe_task_event("recovery_queued", record),
                    )
                    changed = True
            if changed:
                self._store.write_items(COMPRESSIONS_INDEX, records)
        self._task = None

    @staticmethod
    def _consume_result(task: asyncio.Task[Any]) -> None:
        if not task.cancelled():
            task.exception()

    async def _run(self) -> None:
        while not self._stopped.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # 存储故障停止本次调度，保留 journal 供下一启动恢复。
                return
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=1)
            except TimeoutError:
                pass

    async def candidates(self) -> list[JsonObject]:
        async with self._store.transaction():
            return heapq.nsmallest(
                20,
                (
                    row
                    for row in self._store.read_items(COMPRESSIONS_INDEX)
                    if (
                        row.get("status") == "queued"
                        and int(row.get("next_attempt_at") or 0) <= now_ms()
                    )
                    or (
                        isinstance(job := row.get("memory_rebuild"), dict)
                        and job.get("status") == "pending"
                        and int(job.get("next_attempt_at") or 0) <= now_ms()
                    )
                ),
                key=lambda row: (
                    int(row.get("next_attempt_at") or 0),
                    int(row.get("created_at", 0)),
                    str(row["id"]),
                ),
            )

    async def run_once(self) -> None:
        if (
            self._stopped.is_set()
            or self._store.context_execution_stopping
            or self._store.context_execution_lock.locked()
        ):
            return
        candidates = await self.candidates()
        if not candidates:
            return
        if now_ms() >= self._next_health_at:
            self._next_health_at = now_ms() + 30_000
            try:
                if self._service._ai is None:
                    return
                async with asyncio.timeout(3):
                    self._healthy = bool(await self._service._ai.get_runtime_health())
            except (AiServiceError, TimeoutError):
                self._healthy = False
        if not self._healthy:
            return
        for candidate in candidates:
            if self._stopped.is_set() or self._store.context_execution_lock.locked():
                break
            conversation_id = str(candidate["conversation_id"])
            lock = self._store.context_compression_lock(conversation_id)
            if candidate.get("status") != "queued":
                if not lock.locked():
                    await self._service.rebuild_memory(candidate)
                continue
            if lock.locked():
                await self._service.defer_locked_task(str(candidate["id"]))
                continue
            async with lock:
                await self._service._execute_claimed(
                    conversation_id,
                    candidate,
                    request_id=str(candidate["request_id"]),
                    recovery=True,
                )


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
            current_sha = ContextCompressionService(store)._record_source_sha(
                conversation_id, record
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
