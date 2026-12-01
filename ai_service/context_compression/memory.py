from __future__ import annotations

import asyncio
import hashlib
import json
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar, cast

from context_compression.models import (
    ContextMemoryRebuildInternalIn,
    ContextMemoryRebuildInternalOut,
)
from context_compression.safety import sanitize_text
from embedding_runtime import EmbeddingRuntimeInternalIn
from rag_embeddings import EmbeddingProviderFactory, create_embedding_provider
from rag_extractors import RagChunk
from rag_vector_store import (
    ChromaVectorStore,
    GenerationManifest,
    GenerationPublishGuard,
    VectorSearchHit,
)

REBUILD_TIMEOUT = 60.0
QUERY_TIMEOUT = 3.0
MAX_MESSAGES = 2000
MAX_BYTES = 8 * 1024 * 1024
_NativeResult = TypeVar("_NativeResult")
WaitForDisconnect = Callable[[], Awaitable[None]]


@dataclass
class _RebuildJob:
    task: asyncio.Task[str]
    guard: GenerationPublishGuard
    waiters: int = 0
    abandoned: bool = False


class ConversationMemoryError(RuntimeError):
    def __init__(
        self, code: str = "context_memory_degraded", status_code: int = 503
    ) -> None:
        super().__init__("当前会话记忆暂不可用，继续使用结构化摘要。")
        self.code = code
        self.status_code = status_code


class ConversationMemoryStore:
    def __init__(
        self,
        rag_root: Path,
        *,
        provider_factory: EmbeddingProviderFactory = create_embedding_provider,
    ) -> None:
        self._store = ChromaVectorStore(rag_root)
        self._provider_factory = provider_factory
        self._write_lock = asyncio.Lock()
        self._jobs: set[asyncio.Task[str]] = set()
        self._guards: set[GenerationPublishGuard] = set()
        self._stopped = False
        self._requests: dict[str, str] = {}
        self._inflight: dict[str, _RebuildJob] = {}

    @staticmethod
    def generation_id(conversation_id: str, content_key: str = "") -> str:
        conversation_hash = hashlib.sha256(conversation_id.encode()).hexdigest()[:32]
        content_hash = hashlib.sha256(content_key.encode()).hexdigest()[:24]
        return f"conv_{conversation_hash}_{content_hash}"

    @staticmethod
    def _safe_messages(
        messages: list[dict[str, Any]],
        known_secrets: tuple[str, ...],
    ) -> list[dict[str, str]]:
        if (
            len(messages) > MAX_MESSAGES
            or len(json.dumps(messages, ensure_ascii=False).encode()) > MAX_BYTES
        ):
            raise ConversationMemoryError("context_memory_limit_exceeded", 400)
        return [
            {
                "id": hashlib.sha256(str(item.get("id", "")).encode()).hexdigest(),
                "content": sanitize_text(
                    str(item.get("content", "")), known_secrets=known_secrets
                ),
            }
            for item in messages
        ]

    async def index(
        self,
        conversation_id: str,
        messages: list[dict[str, Any]],
        *,
        embedding: EmbeddingRuntimeInternalIn | None = None,
        known_secrets: tuple[str, ...] = (),
        request_id: str | None = None,
        source_key: str = "",
        wait_for_disconnect: WaitForDisconnect | None = None,
    ) -> str:
        if embedding is None or self._stopped:
            raise ConversationMemoryError()
        secrets = (
            *known_secrets,
            embedding.api_key.get_secret_value() if embedding.api_key else "",
        )
        safe = self._safe_messages(messages, secrets)
        content_key = json.dumps(
            {
                "messages": safe,
                "model": embedding.model,
                "dimensions": embedding.dimensions,
                "provider": embedding.provider,
                "source": source_key,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        fingerprint = hashlib.sha256(content_key.encode()).hexdigest()
        identity = hashlib.sha256(
            f"{conversation_id}:{request_id or fingerprint}".encode()
        ).hexdigest()
        generation_id = self.generation_id(conversation_id, identity)
        known = self._requests.get(identity)
        if known is not None and known != fingerprint:
            raise ConversationMemoryError("context_memory_rebuild_conflict", 409)
        self._requests[identity] = fingerprint
        existing = self._inflight.get(identity)
        if existing is not None:
            if existing.abandoned:
                raise ConversationMemoryError()
            return await self._wait_for_job(existing, wait_for_disconnect)
        if self._jobs:
            raise ConversationMemoryError()
        guard = GenerationPublishGuard()
        self._guards.add(guard)
        job = asyncio.create_task(
            self._run_owner(
                conversation_id, generation_id, fingerprint, safe, embedding, guard
            )
        )
        self._jobs.add(job)
        inflight = _RebuildJob(job, guard)
        self._inflight[identity] = inflight

        def finished(task: asyncio.Task[str]) -> None:
            self._jobs.discard(task)
            self._guards.discard(guard)
            self._inflight.pop(identity, None)
            if not task.cancelled():
                task.exception()

        job.add_done_callback(finished)
        return await self._wait_for_job(inflight, wait_for_disconnect)

    @staticmethod
    async def _wait_for_job(
        job: _RebuildJob, wait_for_disconnect: WaitForDisconnect | None
    ) -> str:
        job.waiters += 1
        attached = True

        def withdraw() -> None:
            nonlocal attached
            if not attached:
                return
            attached = False
            job.waiters -= 1
            if not job.waiters and not job.task.done():
                job.abandoned = True
                job.guard.cancel()

        async def watch_disconnect(wait: WaitForDisconnect) -> None:
            await wait()
            # 收到断连时立即撤销资格，不等待 HTTP 请求协程再次获调度。
            withdraw()

        watcher = (
            asyncio.create_task(watch_disconnect(wait_for_disconnect))
            if wait_for_disconnect is not None
            else None
        )
        try:
            async with asyncio.timeout(REBUILD_TIMEOUT):
                if watcher is None:
                    return await asyncio.shield(job.task)
                done, _ = await asyncio.wait(
                    {job.task, watcher}, return_when=asyncio.FIRST_COMPLETED
                )
                if watcher in done:
                    raise ConversationMemoryError()
                return job.task.result()
        except ConversationMemoryError:
            raise
        except Exception:
            raise ConversationMemoryError() from None
        finally:
            withdraw()
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    async def _run_owner(
        self,
        conversation_id: str,
        generation_id: str,
        fingerprint: str,
        messages: list[dict[str, str]],
        embedding: EmbeddingRuntimeInternalIn,
        guard: GenerationPublishGuard,
    ) -> str:
        # owner 有独立期限；等待者退出只能撤销发布资格，不能取消 owner。
        try:
            async with asyncio.timeout(REBUILD_TIMEOUT):
                return await self._index_locked(
                    conversation_id,
                    generation_id,
                    fingerprint,
                    messages,
                    embedding,
                    guard,
                )
        except TimeoutError:
            guard.cancel()
            raise ConversationMemoryError() from None

    async def _index_locked(
        self,
        conversation_id: str,
        generation_id: str,
        fingerprint: str,
        messages: list[dict[str, str]],
        embedding: EmbeddingRuntimeInternalIn,
        guard: GenerationPublishGuard,
    ) -> str:
        async with self._write_lock:
            guard.check()
            try:
                manifest = await self._await_native(
                    asyncio.create_task(
                        asyncio.to_thread(self._store.validate, generation_id)
                    ),
                    guard,
                )
            except Exception:
                manifest = None
            if manifest is not None:
                if manifest.generation_key != fingerprint:
                    raise ConversationMemoryError(
                        "context_memory_rebuild_conflict", 409
                    )
                self._validate_manifest(manifest, conversation_id, embedding)
                return generation_id
            chunks = [
                RagChunk(
                    chunk_id=f"{generation_id}_{item['id'][:24]}",
                    generation_id=generation_id,
                    source_id=f"conversation:{hashlib.sha256(conversation_id.encode()).hexdigest()}",
                    source_scope=cast(Any, "conversation"),
                    display_name="conversation-history",
                    relative_path=None,
                    content_sha256=hashlib.sha256(item["content"].encode()).hexdigest(),
                    text=item["content"],
                    page=None,
                    line_start=None,
                    line_end=None,
                    section=None,
                )
                for item in messages
                if item["content"].strip()
            ]
            provider = self._provider_factory(
                embedding.model_copy(
                    update={"batch_size": min(128, embedding.batch_size)}
                )
            )
            embeddings: list[list[float]] = []
            for start in range(0, len(chunks), 128):
                guard.check()
                vectors = await provider.embed(
                    [chunk.text for chunk in chunks[start : start + 128]]
                )
                if len(vectors) != len(chunks[start : start + 128]) or any(
                    len(vector) != embedding.dimensions
                    or any(not math.isfinite(value) for value in vector)
                    for vector in vectors
                ):
                    raise ConversationMemoryError()
                embeddings.extend(vectors)
            guard.check()
            manifest = GenerationManifest(
                generation_id=generation_id,
                generation_key=fingerprint,
                scope="conversation",
                workspace_id=None,
                conversation_id=conversation_id,
                embedding_adapter=embedding.provider,
                embedding_model=embedding.model,
                dimensions=embedding.dimensions,
                chunker_version="uikana-context-compression-v1",
                filter_policy_version="uikana-context-memory-filter-v1",
                file_count=len(chunks),
                chunk_count=len(chunks),
                content_digest=hashlib.sha256(
                    "".join(chunk.content_sha256 for chunk in chunks).encode()
                ).hexdigest(),
            )
            native = asyncio.create_task(
                asyncio.to_thread(
                    self._store.publish, manifest, chunks, embeddings, guard=guard
                )
            )
            await self._await_native(native, guard)
            guard.check()
            return generation_id

    @staticmethod
    async def _await_native(
        native: asyncio.Task[_NativeResult], guard: GenerationPublishGuard
    ) -> _NativeResult:
        cancelled = False
        while not native.done():
            try:
                await asyncio.shield(native)
            except asyncio.CancelledError:
                # shutdown/期限可重复取消 owner，但不能释放仍被 native 使用的锁。
                guard.cancel()
                cancelled = True
            except Exception:
                break
        if cancelled:
            # 取出原生异常后再结束 owner，占位清理只能发生在 native 真实结束后。
            if not native.cancelled():
                native.exception()
            raise asyncio.CancelledError()
        return native.result()

    @staticmethod
    def _validate_manifest(
        manifest: GenerationManifest,
        conversation_id: str,
        embedding: EmbeddingRuntimeInternalIn,
    ) -> None:
        if (
            manifest.scope != "conversation"
            or manifest.conversation_id != conversation_id
            or manifest.embedding_adapter != embedding.provider
            or manifest.embedding_model != embedding.model
            or manifest.dimensions != embedding.dimensions
        ):
            raise ConversationMemoryError()

    async def query(
        self,
        conversation_id: str,
        generation_id: str,
        query: str,
        limit: int,
        *,
        embedding: EmbeddingRuntimeInternalIn | None = None,
    ) -> list[VectorSearchHit]:
        if embedding is None or self._stopped:
            raise ConversationMemoryError()
        prefix = f"conv_{hashlib.sha256(conversation_id.encode()).hexdigest()[:32]}_"
        if not generation_id.startswith(prefix):
            raise ConversationMemoryError()
        try:
            async with asyncio.timeout(QUERY_TIMEOUT):
                manifest = await asyncio.to_thread(self._store.validate, generation_id)
                self._validate_manifest(manifest, conversation_id, embedding)
                safe = sanitize_text(
                    query,
                    known_secrets=(
                        (
                            embedding.api_key.get_secret_value()
                            if embedding.api_key
                            else ""
                        ),
                    ),
                )
                vectors = await self._provider_factory(embedding).embed([safe])
                if len(vectors) != 1 or len(vectors[0]) != manifest.dimensions:
                    raise ConversationMemoryError()
                return await asyncio.to_thread(
                    self._store.query, generation_id, vectors[0], min(limit, 12)
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            raise ConversationMemoryError() from None

    async def rebuild(
        self,
        request: ContextMemoryRebuildInternalIn,
        wait_for_disconnect: WaitForDisconnect | None = None,
    ) -> ContextMemoryRebuildInternalOut:
        generation_id = await self.index(
            request.conversation_id,
            [item.model_dump(mode="json", by_alias=True) for item in request.messages],
            embedding=request.embedding,
            request_id=request.request_id,
            source_key=f"{request.snapshot_id}:{request.source_sha256}",
            wait_for_disconnect=wait_for_disconnect,
        )
        return ContextMemoryRebuildInternalOut(
            requestId=request.request_id,
            conversationId=request.conversation_id,
            snapshotId=request.snapshot_id,
            sourceSha256=request.source_sha256,
            memoryGenerationId=generation_id,
        )

    async def close(self) -> None:
        self._stopped = True
        for guard in self._guards:
            guard.cancel()
        for job in self._jobs:
            if not job.cancelling():
                job.cancel()
        if self._jobs:
            await asyncio.wait(self._jobs, timeout=0)
