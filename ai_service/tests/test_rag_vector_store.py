import hashlib
from pathlib import Path

import pytest

import rag_vector_store
from rag_extractors import RagChunk
from rag_vector_store import (
    ChromaVectorStore,
    GenerationManifest,
    RagVectorStoreError,
)


def chunk(
    generation_id: str,
    chunk_id: str,
    text: str,
    relative_path: str,
) -> RagChunk:
    return RagChunk(
        chunk_id=chunk_id,
        generation_id=generation_id,
        source_id=f"src_{relative_path}",
        source_scope="workspace",
        display_name=Path(relative_path).name,
        relative_path=relative_path,
        content_sha256=hashlib.sha256(text.encode()).hexdigest(),
        text=text,
        page=None,
        line_start=1,
        line_end=1,
        section=None,
    )


def manifest(generation_id: str, chunk_count: int = 1) -> GenerationManifest:
    return GenerationManifest(
        generation_id=generation_id,
        generation_key="a" * 64,
        scope="workspace",
        workspace_id="ws_test",
        embedding_model="embedding-test",
        dimensions=3,
        chunker_version="uikana-rag-chunker-v1",
        filter_policy_version="uikana-rag-filter-v1",
        file_count=chunk_count,
        chunk_count=chunk_count,
        content_digest="b" * 64,
    )


def test_vector_store_generation_isolation_and_restart(tmp_path: Path) -> None:
    store = ChromaVectorStore(tmp_path / "rag" / "v1")
    store.publish(
        manifest("gen_one"),
        [chunk("gen_one", "chunk_one", "apple", "one.txt")],
        [[1.0, 0.0, 0.0]],
    )
    store.publish(
        manifest("gen_two"),
        [chunk("gen_two", "chunk_two", "banana", "two.txt")],
        [[0.0, 1.0, 0.0]],
    )

    restarted = ChromaVectorStore(tmp_path / "rag" / "v1")
    first = restarted.query("gen_one", [1.0, 0.0, 0.0], 5)
    second = restarted.query("gen_two", [0.0, 1.0, 0.0], 5)

    assert [(hit.chunk.chunk_id, hit.chunk.text) for hit in first] == [
        ("chunk_one", "apple")
    ]
    assert [(hit.chunk.chunk_id, hit.chunk.text) for hit in second] == [
        ("chunk_two", "banana")
    ]


def test_failed_shadow_publish_keeps_previous_ready_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ChromaVectorStore(tmp_path / "rag" / "v1")
    store.publish(
        manifest("gen_shadow"),
        [chunk("gen_shadow", "chunk_old", "old", "old.txt")],
        [[1.0, 0.0, 0.0]],
    )

    def fail_client(_: Path) -> object:
        raise OSError("private failure")

    with monkeypatch.context() as patcher:
        patcher.setattr(rag_vector_store, "_client", fail_client)
        with pytest.raises(OSError):
            store.publish(
                manifest("gen_shadow"),
                [chunk("gen_shadow", "chunk_new", "new", "new.txt")],
                [[0.0, 1.0, 0.0]],
            )

    hits = store.query("gen_shadow", [1.0, 0.0, 0.0], 5)
    assert [hit.chunk.chunk_id for hit in hits] == ["chunk_old"]


def test_corrupt_generation_is_quarantined_and_can_be_rebuilt(
    tmp_path: Path,
) -> None:
    store = ChromaVectorStore(tmp_path / "rag" / "v1")
    store.publish(
        manifest("gen_corrupt"),
        [chunk("gen_corrupt", "chunk_old", "old", "old.txt")],
        [[1.0, 0.0, 0.0]],
    )
    generation = tmp_path / "rag" / "v1" / "chroma" / "generations" / "gen_corrupt"
    (generation / "chroma.sqlite3").write_bytes(b"damaged")

    with pytest.raises(RagVectorStoreError) as caught:
        store.query("gen_corrupt", [1.0, 0.0, 0.0], 5)
    assert caught.value.code == "rag_index_unavailable"
    assert not generation.exists()
    quarantine = tmp_path / "rag" / "v1" / "chroma" / "quarantine"
    assert len(list(quarantine.glob("gen_corrupt-*"))) == 1

    store.publish(
        manifest("gen_corrupt"),
        [chunk("gen_corrupt", "chunk_new", "new", "new.txt")],
        [[0.0, 1.0, 0.0]],
    )
    hits = store.query("gen_corrupt", [0.0, 1.0, 0.0], 5)
    assert [hit.chunk.chunk_id for hit in hits] == ["chunk_new"]
