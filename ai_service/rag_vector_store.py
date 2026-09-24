"""按 generation 隔离的 embedded Chroma 派生索引。"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import chromadb
from chromadb.config import Settings

from rag_extractors import RagChunk

COLLECTION_NAME = "uikana_rag_chunks"
SQLITE_HEADER = b"SQLite format 3\x00"
IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class RagVectorStoreError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class GenerationManifest:
    generation_id: str
    generation_key: str
    scope: str
    workspace_id: str | None
    embedding_model: str
    dimensions: int
    chunker_version: str
    filter_policy_version: str
    file_count: int
    chunk_count: int
    content_digest: str
    conversation_id: str | None = None
    embedding_adapter: str | None = None

    def as_json(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "schemaVersion": 1,
            "generationId": self.generation_id,
            "generationKey": self.generation_key,
            "status": "ready",
            "scope": self.scope,
            "workspaceId": self.workspace_id,
            "embeddingModel": self.embedding_model,
            "dimensions": self.dimensions,
            "chunkerVersion": self.chunker_version,
            "filterPolicyVersion": self.filter_policy_version,
            "fileCount": self.file_count,
            "chunkCount": self.chunk_count,
            "contentDigest": self.content_digest,
        }
        if self.scope == "conversation":
            value["conversationId"] = self.conversation_id
            value["embeddingAdapter"] = self.embedding_adapter
        return value


class GenerationPublishGuard:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True

    def check(self) -> None:
        with self._lock:
            if self._cancelled:
                raise RagVectorStoreError(
                    "context_memory_degraded", "会话记忆任务已取消。"
                )

    def publish(self, action: Callable[[], None]) -> None:
        with self._lock:
            if self._cancelled:
                raise RagVectorStoreError(
                    "context_memory_degraded", "会话记忆任务已取消。"
                )
            action()


@dataclass(frozen=True)
class VectorSearchHit:
    chunk: RagChunk
    score: float


class ChromaVectorStore:
    def __init__(self, rag_root: Path) -> None:
        self._rag_root = rag_root
        self._chroma_root = rag_root / "chroma"
        self._generation_root = self._chroma_root / "generations"
        self._quarantine_root = self._chroma_root / "quarantine"
        self._retired_root = self._chroma_root / "retired"
        self._partial_root = rag_root / "staging" / "index-tasks"

    def initialize(self) -> None:
        for directory in (
            self._generation_root,
            self._quarantine_root,
            self._retired_root,
            self._partial_root,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def prepare_partial(self, task_id: str, *, reset: bool) -> None:
        self.initialize()
        _validate_identifier(task_id)
        task_root = self._partial_task_path(task_id)
        if reset:
            shutil.rmtree(task_root, ignore_errors=True)
        build = task_root / "chroma"
        build.mkdir(parents=True, exist_ok=True, mode=0o700)
        client = _client(build)
        client.get_or_create_collection(
            COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    def partial_source_count(self, task_id: str, source_id: str) -> int:
        build = self._partial_task_path(task_id) / "chroma"
        if not build.is_dir():
            return -1
        try:
            collection = _client(build).get_collection(COLLECTION_NAME)
            result = collection.get(
                where={"sourceId": source_id},
                include=["metadatas"],
            )
            ids = result.get("ids", [])
            return len(ids) if isinstance(ids, list) else -1
        except Exception:
            return -1

    def upsert_partial_source(
        self,
        task_id: str,
        source_id: str,
        chunks: list[RagChunk],
        embeddings: list[list[float]],
    ) -> None:
        if len(chunks) != len(embeddings):
            raise RagVectorStoreError(
                "rag_embedding_failed",
                "索引内容与 Embedding 数量不一致。",
            )
        build = self._partial_task_path(task_id) / "chroma"
        collection = _client(build).get_collection(COLLECTION_NAME)
        collection.delete(where={"sourceId": source_id})
        for start in range(0, len(chunks), 256):
            batch_chunks = chunks[start : start + 256]
            batch_embeddings = embeddings[start : start + 256]
            collection.add(
                ids=[chunk.chunk_id for chunk in batch_chunks],
                embeddings=batch_embeddings,
                documents=[chunk.text for chunk in batch_chunks],
                metadatas=[_chunk_metadata(chunk) for chunk in batch_chunks],
            )

    def remove_partial_source(self, task_id: str, source_id: str) -> None:
        build = self._partial_task_path(task_id) / "chroma"
        if not build.is_dir():
            return
        collection = _client(build).get_collection(COLLECTION_NAME)
        collection.delete(where={"sourceId": source_id})

    def publish_partial(
        self,
        task_id: str,
        manifest: GenerationManifest,
    ) -> None:
        _validate_identifier(task_id)
        _validate_identifier(manifest.generation_id)
        task_root = self._partial_task_path(task_id)
        build = task_root / "chroma"
        try:
            collection = _client(build).get_collection(COLLECTION_NAME)
            if collection.count() != manifest.chunk_count:
                raise RagVectorStoreError(
                    "rag_checkpoint_incompatible",
                    "RAG partial index 与 checkpoint 不一致。",
                )
            del collection
            _atomic_json(build / "manifest.json", manifest.as_json())
            _fsync_directory(build)
            self._replace_generation(
                self._generation_path(manifest.generation_id),
                build,
            )
            shutil.rmtree(task_root, ignore_errors=True)
        except RagVectorStoreError:
            raise
        except Exception as error:
            raise RagVectorStoreError(
                "rag_index_unavailable",
                "RAG partial index 无法发布。",
            ) from error

    def discard_partial(self, task_id: str) -> None:
        _validate_identifier(task_id)
        shutil.rmtree(self._partial_task_path(task_id), ignore_errors=True)

    def publish(
        self,
        manifest: GenerationManifest,
        chunks: list[RagChunk],
        embeddings: list[list[float]],
        *,
        guard: GenerationPublishGuard | None = None,
    ) -> None:
        self.initialize()
        _validate_identifier(manifest.generation_id)
        if len(chunks) != len(embeddings):
            raise RagVectorStoreError(
                "rag_embedding_failed",
                "索引内容与 Embedding 数量不一致。",
            )
        target = self._generation_path(manifest.generation_id)
        shadow = self._generation_root / (
            f".{manifest.generation_id}.{uuid4().hex}.building"
        )
        shadow.mkdir(mode=0o700)
        try:
            client = _client(shadow)
            collection = client.get_or_create_collection(
                COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"},
            )
            batch_size = 128 if guard is not None else 256
            for start in range(0, len(chunks), batch_size):
                if guard is not None:
                    guard.check()
                batch_chunks = chunks[start : start + batch_size]
                batch_embeddings = embeddings[start : start + batch_size]
                collection.add(
                    ids=[chunk.chunk_id for chunk in batch_chunks],
                    embeddings=batch_embeddings,
                    documents=[chunk.text for chunk in batch_chunks],
                    metadatas=[_chunk_metadata(chunk) for chunk in batch_chunks],
                )
            del collection
            del client
            _atomic_json(shadow / "manifest.json", manifest.as_json())
            _fsync_directory(shadow)
            if guard is None:
                self._replace_generation(target, shadow)
            else:
                guard.publish(lambda: self._replace_generation(target, shadow))
        except Exception:
            shutil.rmtree(shadow, ignore_errors=True)
            raise

    def query(
        self,
        generation_id: str,
        query_embedding: list[float],
        limit: int,
    ) -> list[VectorSearchHit]:
        _validate_identifier(generation_id)
        generation = self._generation_path(generation_id)
        self.validate(generation_id)
        try:
            collection = _client(generation).get_collection(COLLECTION_NAME)
            count = collection.count()
            if count == 0:
                return []
            result = collection.query(
                query_embeddings=[query_embedding],
                n_results=min(limit, count),
                include=["documents", "metadatas", "distances"],
            )
            return _decode_hits(generation_id, result)
        except RagVectorStoreError:
            raise
        except Exception as error:
            self.quarantine(generation_id)
            raise RagVectorStoreError(
                "rag_index_unavailable",
                "知识索引代次已损坏，需要重建。",
            ) from error

    def validate(self, generation_id: str) -> GenerationManifest:
        _validate_identifier(generation_id)
        generation = self._generation_path(generation_id)
        try:
            payload = json.loads(
                (generation / "manifest.json").read_text(encoding="utf-8")
            )
            if (
                not isinstance(payload, dict)
                or payload.get("schemaVersion") != 1
                or payload.get("generationId") != generation_id
                or payload.get("status") != "ready"
            ):
                raise ValueError("invalid manifest")
            with (generation / "chroma.sqlite3").open("rb") as stream:
                if stream.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
                    raise ValueError("invalid sqlite header")
            return GenerationManifest(
                generation_id=generation_id,
                generation_key=str(payload["generationKey"]),
                scope=str(payload["scope"]),
                workspace_id=(
                    str(payload["workspaceId"])
                    if payload.get("workspaceId") is not None
                    else None
                ),
                embedding_model=str(payload["embeddingModel"]),
                dimensions=int(payload["dimensions"]),
                chunker_version=str(payload["chunkerVersion"]),
                filter_policy_version=str(payload["filterPolicyVersion"]),
                file_count=int(payload["fileCount"]),
                chunk_count=int(payload["chunkCount"]),
                content_digest=str(payload["contentDigest"]),
                conversation_id=payload.get("conversationId"),
                embedding_adapter=payload.get("embeddingAdapter"),
            )
        except RagVectorStoreError:
            raise
        except Exception as error:
            if generation.exists():
                self.quarantine(generation_id)
            raise RagVectorStoreError(
                "rag_index_unavailable",
                "知识索引代次已损坏，需要重建。",
            ) from error

    def quarantine(self, generation_id: str) -> None:
        generation = self._generation_path(generation_id)
        if not generation.exists():
            return
        self._quarantine_root.mkdir(parents=True, exist_ok=True)
        target = self._quarantine_root / f"{generation_id}-{time.time_ns()}"
        os.replace(generation, target)
        _fsync_directory(self._quarantine_root)
        _fsync_directory(self._generation_root)

    def _replace_generation(self, target: Path, shadow: Path) -> None:
        retired: Path | None = None
        if target.exists():
            self._retired_root.mkdir(parents=True, exist_ok=True)
            retired = self._retired_root / f"{target.name}-{time.time_ns()}"
            os.replace(target, retired)
        try:
            os.replace(shadow, target)
            _fsync_directory(self._generation_root)
        except Exception:
            if retired is not None and retired.exists() and not target.exists():
                os.replace(retired, target)
            raise
        self._trim_retired(target.name)

    def _trim_retired(self, generation_id: str) -> None:
        previous = sorted(
            self._retired_root.glob(f"{generation_id}-*"),
            key=lambda path: path.name,
            reverse=True,
        )
        for path in previous[1:]:
            shutil.rmtree(path, ignore_errors=True)

    def _generation_path(self, generation_id: str) -> Path:
        return self._generation_root / generation_id

    def _partial_task_path(self, task_id: str) -> Path:
        return self._partial_root / task_id


def _chunk_metadata(chunk: RagChunk) -> dict[str, str | int]:
    return {
        "generationId": chunk.generation_id,
        "sourceId": chunk.source_id,
        "sourceScope": chunk.source_scope,
        "displayName": chunk.display_name,
        "relativePath": chunk.relative_path or "",
        "contentSha256": chunk.content_sha256,
        "page": chunk.page or 0,
        "lineStart": chunk.line_start or 0,
        "lineEnd": chunk.line_end or 0,
        "section": chunk.section or "",
    }


def _decode_hits(generation_id: str, result: Any) -> list[VectorSearchHit]:
    ids = result.get("ids", [[]])
    documents = result.get("documents", [[]])
    metadatas = result.get("metadatas", [[]])
    distances = result.get("distances", [[]])
    if not ids or not documents or not metadatas or not distances:
        return []
    hits: list[VectorSearchHit] = []
    for chunk_id, text, metadata, distance in zip(
        ids[0],
        documents[0],
        metadatas[0],
        distances[0],
        strict=True,
    ):
        if not isinstance(metadata, dict) or not isinstance(text, str):
            continue
        chunk = RagChunk(
            chunk_id=str(chunk_id),
            generation_id=generation_id,
            source_id=str(metadata["sourceId"]),
            source_scope=str(metadata["sourceScope"]),  # type: ignore[arg-type]
            display_name=str(metadata["displayName"]),
            relative_path=str(metadata["relativePath"]) or None,
            content_sha256=str(metadata["contentSha256"]),
            text=text,
            page=_positive_int(metadata.get("page")),
            line_start=_positive_int(metadata.get("lineStart")),
            line_end=_positive_int(metadata.get("lineEnd")),
            section=str(metadata.get("section")) or None,
        )
        hits.append(VectorSearchHit(chunk, max(0.0, min(1.0, 1.0 - float(distance)))))
    return hits


def _positive_int(value: Any) -> int | None:
    parsed = int(value or 0)
    return parsed if parsed > 0 else None


def _client(path: Path) -> Any:
    return chromadb.PersistentClient(
        path=str(path),
        settings=Settings(anonymized_telemetry=False),
    )


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    _fsync_directory(path.parent)


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _validate_identifier(value: str) -> None:
    if not IDENTIFIER.fullmatch(value):
        raise RagVectorStoreError(
            "rag_invalid_identifier",
            "RAG 内部标识不合法。",
        )
