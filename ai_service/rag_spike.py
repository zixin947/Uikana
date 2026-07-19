"""012-1 embedded Chroma 可行性实验，不属于正式 RAG 运行链路。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Literal, Never, cast

import chromadb
from chromadb.api.rust import RustBindingsAPI
from chromadb.config import Settings
from chromadb.telemetry.product.posthog import Posthog

from schemas import RagCapabilitiesInternalOut

SPIKE_ACTION_ENV = "UIKANA_RAG_SPIKE_ACTION"
SPIKE_DATA_DIR_ENV = "UIKANA_RAG_SPIKE_DATA_DIR"
GENERATION_ID = "spike-generation-v1"
COLLECTION_NAME = "uikana_spike"
EXPECTED_ITEM_ID = "spike-item-primary"
CHECKPOINT_VERSION = "uikana-rag-spike-v1"
SQLITE_HEADER = b"SQLite format 3\x00"

# Chroma 通过配置字符串动态加载这两个实现；显式引用供 PyInstaller 收集。
PYINSTALLER_DYNAMIC_IMPORTS = (RustBindingsAPI, Posthog)

SpikeAction = Literal["write", "query", "corrupt", "recover"]


class RagSpikeError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def capabilities() -> RagCapabilitiesInternalOut:
    return RagCapabilitiesInternalOut(
        available=True,
        vectorStore="chroma_embedded",
        supportedSourceTypes=["text", "markdown", "code", "pdf", "docx"],
        supportedLocalModels=[],
        checkpointVersion=CHECKPOINT_VERSION,
    )


def run_action(data_dir: Path, action: SpikeAction) -> dict[str, str | bool]:
    """在测试 data_dir 执行单步实验；结果禁止包含路径或索引正文。"""
    try:
        if action == "write":
            _write_generation(data_dir)
        elif action == "query":
            _query_generation(data_dir)
        elif action == "corrupt":
            _corrupt_generation(data_dir)
        else:
            _recover_generation(data_dir)
    except RagSpikeError:
        raise
    except PermissionError as error:
        raise _unavailable_error() from error
    except OSError as error:
        raise _unavailable_error() from error
    except Exception as error:
        raise RagSpikeError(
            "rag_spike_internal_error",
            "RAG 实验运行失败。",
        ) from error
    return {"ok": True, "action": action, "code": "rag_spike_ok"}


def maybe_run_packaged_spike() -> None:
    """为 PyInstaller onedir 提供一次性、无服务监听的验收入口。"""
    raw_action = os.environ.get(SPIKE_ACTION_ENV)
    if raw_action is None:
        return
    data_dir = os.environ.get(SPIKE_DATA_DIR_ENV)
    if not data_dir:
        _exit_with_error(
            RagSpikeError(
                "rag_spike_data_dir_missing",
                "缺少 RAG 实验数据目录。",
            )
        )
    if raw_action not in {"write", "query", "corrupt", "recover"}:
        _exit_with_error(
            RagSpikeError("rag_spike_action_invalid", "RAG 实验动作无效。")
        )
    try:
        result = run_action(Path(data_dir), cast(SpikeAction, raw_action))
    except RagSpikeError as error:
        _exit_with_error(error)
    sys.stdout.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n")
    raise SystemExit(0)


def _write_generation(data_dir: Path) -> None:
    generation = _generation_dir(data_dir)
    try:
        generation.mkdir(parents=True, exist_ok=False)
    except FileExistsError as error:
        raise RagSpikeError(
            "rag_generation_exists",
            "RAG 索引代次已存在，拒绝覆盖。",
        ) from error

    try:
        client = _client(generation)
        collection = client.get_or_create_collection(
            COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        collection.add(
            ids=[EXPECTED_ITEM_ID, "spike-item-secondary"],
            embeddings=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
            metadatas=[{"revision": "v1"}, {"revision": "v1"}],
        )
        _write_manifest(generation)
    except Exception:
        shutil.rmtree(generation, ignore_errors=True)
        raise


def _query_generation(data_dir: Path) -> None:
    generation = _generation_dir(data_dir)
    _validate_generation_layout(generation)
    try:
        collection = _client(generation).get_collection(COLLECTION_NAME)
        result = collection.query(
            query_embeddings=[[1.0, 0.0, 0.0]],
            n_results=1,
            include=["distances", "metadatas"],
        )
    except PermissionError as error:
        raise _unavailable_error() from error
    except Exception as error:
        raise _corrupted_error() from error
    ids = result.get("ids")
    if not ids or not ids[0] or ids[0][0] != EXPECTED_ITEM_ID:
        raise _corrupted_error()


def _corrupt_generation(data_dir: Path) -> None:
    generation = _generation_dir(data_dir)
    _validate_generation_layout(generation)
    sqlite_path = generation / "chroma.sqlite3"
    try:
        with sqlite_path.open("wb") as stream:
            stream.write(b"damaged")
            stream.flush()
            os.fsync(stream.fileno())
    except PermissionError as error:
        raise _unavailable_error() from error


def _recover_generation(data_dir: Path) -> None:
    generation = _generation_dir(data_dir)
    try:
        _query_generation(data_dir)
        return
    except RagSpikeError as error:
        if error.code != "rag_generation_corrupted":
            raise
    quarantine_root = _chroma_root(data_dir) / "quarantine"
    try:
        quarantine_root.mkdir(parents=True, exist_ok=True)
        suffix = f"{GENERATION_ID}-{time.time_ns()}"
        os.replace(generation, quarantine_root / suffix)
        _write_generation(data_dir)
        _query_generation(data_dir)
    except PermissionError as error:
        raise _unavailable_error() from error


def _validate_generation_layout(generation: Path) -> None:
    manifest_path = generation / "spike-manifest.json"
    sqlite_path = generation / "chroma.sqlite3"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        with sqlite_path.open("rb") as stream:
            header = stream.read(len(SQLITE_HEADER))
    except PermissionError as error:
        raise _unavailable_error() from error
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise _corrupted_error() from error
    expected = {
        "schemaVersion": 1,
        "generationId": GENERATION_ID,
        "collection": COLLECTION_NAME,
        "expectedItemSha256": hashlib.sha256(
            EXPECTED_ITEM_ID.encode("utf-8")
        ).hexdigest(),
    }
    if manifest != expected or header != SQLITE_HEADER:
        raise _corrupted_error()


def _write_manifest(generation: Path) -> None:
    payload = {
        "schemaVersion": 1,
        "generationId": GENERATION_ID,
        "collection": COLLECTION_NAME,
        "expectedItemSha256": hashlib.sha256(
            EXPECTED_ITEM_ID.encode("utf-8")
        ).hexdigest(),
    }
    target = generation / "spike-manifest.json"
    temporary = generation / ".spike-manifest.tmp"
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, target)


def _client(path: Path) -> Any:
    return chromadb.PersistentClient(
        path=str(path),
        settings=Settings(anonymized_telemetry=False),
    )


def _chroma_root(data_dir: Path) -> Path:
    return data_dir / "rag" / "v1" / "chroma"


def _generation_dir(data_dir: Path) -> Path:
    return _chroma_root(data_dir) / "generations" / GENERATION_ID


def _corrupted_error() -> RagSpikeError:
    return RagSpikeError(
        "rag_generation_corrupted",
        "RAG 索引代次已损坏，需要隔离并重建。",
    )


def _unavailable_error() -> RagSpikeError:
    return RagSpikeError(
        "rag_index_unavailable",
        "RAG 索引目录不可用，请检查应用数据目录权限。",
    )


def _exit_with_error(error: RagSpikeError) -> Never:
    payload = {"ok": False, "code": error.code, "message": str(error)}
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
    raise SystemExit(2)


def _main() -> int:
    action = os.environ.get(SPIKE_ACTION_ENV)
    data_dir = os.environ.get(SPIKE_DATA_DIR_ENV)
    if action is None or data_dir is None:
        _exit_with_error(
            RagSpikeError(
                "rag_spike_environment_missing",
                "缺少 RAG 实验运行参数。",
            )
        )
    maybe_run_packaged_spike()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
