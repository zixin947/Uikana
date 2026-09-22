from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, cast

from context_compression.safety import sanitize_text
from rag_extractors import RagChunk
from rag_vector_store import ChromaVectorStore, GenerationManifest, VectorSearchHit


def _embedding(value: str, dimensions: int = 32) -> list[float]:
    digest = hashlib.sha256(value.encode("utf-8")).digest()
    vector = [float(byte) / 255 for byte in digest[:dimensions]]
    norm = sum(item * item for item in vector) ** 0.5 or 1
    return [item / norm for item in vector]


class ConversationMemoryStore:
    def __init__(self, rag_root: Path) -> None:
        self._store = ChromaVectorStore(rag_root)

    @staticmethod
    def generation_id(conversation_id: str, content_key: str = "") -> str:
        conversation_hash = hashlib.sha256(conversation_id.encode()).hexdigest()[:32]
        content_hash = hashlib.sha256(content_key.encode()).hexdigest()[:24]
        return f"conv_{conversation_hash}_{content_hash}"

    def index(
        self,
        conversation_id: str,
        messages: list[dict[str, Any]],
        *,
        known_secrets: tuple[str, ...] = (),
    ) -> str:
        content_key = "|".join(
            f"{item.get('id')}:{item.get('content', '')}" for item in messages
        )
        generation_id = self.generation_id(conversation_id, content_key)
        chunks: list[RagChunk] = []
        embeddings: list[list[float]] = []
        for item in messages:
            message_id = item.get("id")
            content = item.get("content")
            if not isinstance(message_id, str) or not isinstance(content, str):
                continue
            safe_content = sanitize_text(content, known_secrets=known_secrets)
            if not safe_content.strip():
                continue
            content_sha = hashlib.sha256(safe_content.encode()).hexdigest()
            chunks.append(
                RagChunk(
                    chunk_id=f"{generation_id}_{message_id}",
                    generation_id=generation_id,
                    source_id=f"conversation:{conversation_id}",
                    source_scope=cast(Any, "conversation"),
                    display_name="conversation-history",
                    relative_path=None,
                    content_sha256=content_sha,
                    text=safe_content,
                    page=None,
                    line_start=None,
                    line_end=None,
                    section=None,
                )
            )
            embeddings.append(_embedding(safe_content))
        manifest = GenerationManifest(
            generation_id=generation_id,
            generation_key=hashlib.sha256(content_key.encode()).hexdigest(),
            scope="conversation",
            workspace_id=None,
            embedding_model="uikana-conversation-hash-v1",
            dimensions=32,
            chunker_version="uikana-context-compression-v1",
            filter_policy_version="uikana-context-memory-filter-v1",
            file_count=len(chunks),
            chunk_count=len(chunks),
            content_digest=hashlib.sha256(
                "".join(chunk.content_sha256 for chunk in chunks).encode()
            ).hexdigest(),
        )
        self._store.publish(manifest, chunks, embeddings)
        return generation_id

    def query(
        self,
        conversation_id: str,
        generation_id: str,
        query: str,
        limit: int,
    ) -> list[VectorSearchHit]:
        expected_prefix = (
            f"conv_{hashlib.sha256(conversation_id.encode()).hexdigest()[:32]}_"
        )
        if not generation_id.startswith(expected_prefix):
            raise ValueError("conversation generation 不匹配。")
        return self._store.query(
            generation_id,
            _embedding(sanitize_text(query)),
            min(limit, 12),
        )
