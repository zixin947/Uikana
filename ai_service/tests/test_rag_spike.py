import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest
from httpx import ASGITransport, AsyncClient, Response
from pydantic import ValidationError

import rag_spike
from main import app
from schemas import RagCapabilitiesInternalOut

AI_SERVICE_ROOT = Path(__file__).resolve().parents[1]


def run_spike_process(data_dir: Path, action: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment[rag_spike.SPIKE_DATA_DIR_ENV] = str(data_dir)
    environment[rag_spike.SPIKE_ACTION_ENV] = action
    return subprocess.run(
        [sys.executable, "-m", "rag_spike"],
        cwd=AI_SERVICE_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def assert_safe_result(
    result: subprocess.CompletedProcess[str],
    data_dir: Path,
) -> dict[str, object]:
    combined = result.stdout + result.stderr
    assert str(data_dir) not in combined
    assert "spike-private-body" not in combined
    assert "sk-spike-secret" not in combined
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict)
    return cast(dict[str, object], payload)


def test_rag_capabilities_internal_contract() -> None:
    async def request_capabilities() -> Response:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            return await client.get("/internal/v1/rag/capabilities")

    response = asyncio.run(request_capabilities())

    assert response.status_code == 200
    assert response.json() == {
        "available": True,
        "vectorStore": "chroma_embedded",
        "supportedSourceTypes": ["text", "markdown", "code", "pdf", "docx"],
        "supportedLocalModels": [],
        "maxFiles": 50_000,
        "maxChunks": 500_000,
        "checkpointVersion": "uikana-rag-spike-v1",
    }
    operation = app.openapi()["paths"]["/internal/v1/rag/capabilities"]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/RagCapabilitiesInternalOut"
    }


def test_rag_capabilities_schema_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        RagCapabilitiesInternalOut.model_validate(
            {
                "available": True,
                "vectorStore": "chroma_embedded",
                "supportedSourceTypes": [],
                "supportedLocalModels": [],
                "checkpointVersion": "v1",
                "unexpected": True,
            }
        )


def test_persistent_client_survives_process_restart(tmp_path: Path) -> None:
    store_sentinel = tmp_path / "store" / "v1" / "sentinel.json"
    store_sentinel.parent.mkdir(parents=True)
    store_sentinel.write_text('{"owner":"business"}\n', encoding="utf-8")

    written = run_spike_process(tmp_path, "write")
    queried_after_restart = run_spike_process(tmp_path, "query")

    assert written.returncode == 0
    assert queried_after_restart.returncode == 0
    assert assert_safe_result(written, tmp_path) == {
        "action": "write",
        "code": "rag_spike_ok",
        "ok": True,
    }
    assert assert_safe_result(queried_after_restart, tmp_path) == {
        "action": "query",
        "code": "rag_spike_ok",
        "ok": True,
    }
    assert store_sentinel.read_text(encoding="utf-8") == '{"owner":"business"}\n'


def test_corrupt_generation_is_quarantined_and_rebuilt(tmp_path: Path) -> None:
    assert run_spike_process(tmp_path, "write").returncode == 0
    assert run_spike_process(tmp_path, "corrupt").returncode == 0

    failed_query = run_spike_process(tmp_path, "query")
    assert failed_query.returncode == 2
    failed_payload = assert_safe_result(failed_query, tmp_path)
    assert failed_payload == {
        "code": "rag_generation_corrupted",
        "message": "RAG 索引代次已损坏，需要隔离并重建。",
        "ok": False,
    }

    recovered = run_spike_process(tmp_path, "recover")
    queried_after_rebuild = run_spike_process(tmp_path, "query")
    assert recovered.returncode == 0
    assert queried_after_rebuild.returncode == 0
    assert assert_safe_result(recovered, tmp_path)["code"] == "rag_spike_ok"
    assert assert_safe_result(queried_after_rebuild, tmp_path)["code"] == "rag_spike_ok"

    quarantine = tmp_path / "rag" / "v1" / "chroma" / "quarantine"
    quarantined = list(quarantine.iterdir())
    assert len(quarantined) == 1
    assert (quarantined[0] / "chroma.sqlite3").read_bytes() == b"damaged"


def test_permission_error_has_stable_chinese_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def deny_write(_: Path) -> None:
        raise PermissionError("private operating system detail")

    monkeypatch.setattr(rag_spike, "_write_generation", deny_write)

    with pytest.raises(rag_spike.RagSpikeError) as caught:
        rag_spike.run_action(tmp_path, "write")

    assert caught.value.code == "rag_index_unavailable"
    assert str(caught.value) == "RAG 索引目录不可用，请检查应用数据目录权限。"
    assert "private operating system detail" not in str(caught.value)


def test_unavailable_data_directory_has_safe_cli_error(tmp_path: Path) -> None:
    unavailable = tmp_path / "not-a-directory"
    unavailable.write_text("occupied", encoding="utf-8")

    result = run_spike_process(unavailable, "write")

    assert result.returncode == 2
    assert assert_safe_result(result, unavailable) == {
        "code": "rag_index_unavailable",
        "message": "RAG 索引目录不可用，请检查应用数据目录权限。",
        "ok": False,
    }


def test_spike_module_has_no_business_store_path_dependency() -> None:
    source = Path(rag_spike.__file__).read_text(encoding="utf-8")
    forbidden = "store" + "/v1"
    assert forbidden not in source
