import hashlib
import os
import re
from pathlib import Path
from typing import cast

import pytest
from httpx import ASGITransport, AsyncClient

from dependencies import get_agent_runtime
from llm.openai_compatible import OpenAICompatibleGateway
from main import app
from runtime import AgentRuntime
from snapshot_spool import SnapshotSpool, SnapshotSpoolError

pytestmark = pytest.mark.anyio


async def test_snapshot_spool_permissions_get_ack_and_tombstone(
    tmp_path: Path,
) -> None:
    root = tmp_path / "spool"
    spool = SnapshotSpool(root=root)
    content = "自造快照正文"
    encoded = content.encode()
    sha256 = hashlib.sha256(encoded).hexdigest()
    entry = await spool.create(
        run_id="run-1",
        change_id="change-1",
        phase="before",
        content=content,
        sha256=sha256,
        size=len(encoded),
    )

    assert len(entry.handle) >= 43
    assert re.fullmatch(r"[A-Za-z0-9_-]+", entry.handle)
    assert entry.path is not None
    assert entry.path.stat().st_mode & 0o777 == 0o600
    assert root.stat().st_mode & 0o777 == 0o700
    assert await spool.get(entry.handle) == await spool.get(entry.handle)

    with pytest.raises(SnapshotSpoolError) as mismatch:
        await spool.acknowledge(
            entry.handle,
            run_id="run-other",
            change_id="change-1",
            phase="before",
            persisted_sha256=sha256,
        )
    assert mismatch.value.code == "snapshot_handle_mismatch"
    assert entry.path.is_file()

    acknowledged = await spool.acknowledge(
        entry.handle,
        run_id="run-1",
        change_id="change-1",
        phase="before",
        persisted_sha256=sha256,
    )
    repeated = await spool.acknowledge(
        entry.handle,
        run_id="run-1",
        change_id="change-1",
        phase="before",
        persisted_sha256=sha256,
    )

    assert acknowledged == {"ok": True, "status": "acknowledged"}
    assert repeated == acknowledged
    assert not entry.path.exists()
    with pytest.raises(SnapshotSpoolError) as expired:
        await spool.get(entry.handle)
    assert expired.value.code == "snapshot_handle_expired"
    await spool.close()
    assert not root.exists()


async def test_missing_snapshot_has_handle_without_body(tmp_path: Path) -> None:
    spool = SnapshotSpool(root=tmp_path / "spool")
    entry = await spool.create(
        run_id="run-new",
        change_id="change-new",
        phase="before",
        content=None,
        sha256=None,
        size=0,
    )

    snapshot = await spool.get(entry.handle)

    assert entry.path is None
    assert snapshot["content"] is None
    assert snapshot["sha256"] is None
    await spool.acknowledge(
        entry.handle,
        run_id="run-new",
        change_id="change-new",
        phase="before",
        persisted_sha256=None,
    )
    await spool.wait_for_ack(entry.handle)
    await spool.close()


async def test_snapshot_expiry_returns_410_then_bounded_404(tmp_path: Path) -> None:
    now = [100.0]
    spool = SnapshotSpool(
        root=tmp_path / "spool",
        ttl_seconds=10,
        clock=lambda: now[0],
    )
    content = "ttl fixture"
    encoded = content.encode()
    sha256 = hashlib.sha256(encoded).hexdigest()
    entry = await spool.create(
        run_id="run-ttl",
        change_id="change-ttl",
        phase="after",
        content=content,
        sha256=sha256,
        size=len(encoded),
    )
    now[0] = 111.0

    with pytest.raises(SnapshotSpoolError) as expired:
        await spool.get(entry.handle)
    assert expired.value.status_code == 410
    assert expired.value.code == "snapshot_handle_expired"

    now[0] = 122.0
    with pytest.raises(SnapshotSpoolError) as missing:
        await spool.get(entry.handle)
    assert missing.value.status_code == 404
    assert missing.value.code == "snapshot_handle_not_found"
    await spool.close()


async def test_wait_for_ack_and_timeout(tmp_path: Path) -> None:
    spool = SnapshotSpool(root=tmp_path / "spool", ttl_seconds=5)
    content = "ack fixture"
    encoded = content.encode()
    sha256 = hashlib.sha256(encoded).hexdigest()
    entry = await spool.create(
        run_id="run-wait",
        change_id="change-wait",
        phase="after",
        content=content,
        sha256=sha256,
        size=len(encoded),
    )
    await spool.acknowledge(
        entry.handle,
        run_id="run-wait",
        change_id="change-wait",
        phase="after",
        persisted_sha256=sha256,
    )
    await spool.wait_for_ack(entry.handle, timeout=0.01)

    timeout_entry = await spool.create(
        run_id="run-timeout",
        change_id="change-timeout",
        phase="before",
        content=content,
        sha256=sha256,
        size=len(encoded),
    )
    with pytest.raises(SnapshotSpoolError) as timeout:
        await spool.wait_for_ack(timeout_entry.handle, timeout=0.001)
    assert timeout.value.code == "snapshot_ack_timeout"
    assert timeout_entry.path is not None
    assert not timeout_entry.path.exists()
    await spool.close()


async def test_spool_rejects_binary_and_oversized_content(tmp_path: Path) -> None:
    spool = SnapshotSpool(root=tmp_path / "spool-limits")
    with pytest.raises(SnapshotSpoolError) as binary:
        await spool.create(
            run_id="run-binary",
            change_id="change-binary",
            phase="before",
            content="text\x00binary",
            sha256=hashlib.sha256(b"text\x00binary").hexdigest(),
            size=len(b"text\x00binary"),
        )
    with pytest.raises(SnapshotSpoolError) as oversized:
        await spool.create(
            run_id="run-large",
            change_id="change-large",
            phase="after",
            content="x" * (1024 * 1024 + 1),
            sha256=hashlib.sha256(b"x" * (1024 * 1024 + 1)).hexdigest(),
            size=1024 * 1024 + 1,
        )

    assert binary.value.code == "snapshot_binary_denied"
    assert oversized.value.code == "snapshot_too_large"
    assert list(spool.root.glob("*.snapshot")) == []
    await spool.close()


async def test_snapshot_internal_api_get_ack_and_errors(tmp_path: Path) -> None:
    spool = SnapshotSpool(root=tmp_path / "spool")
    runtime = AgentRuntime(
        cast(OpenAICompatibleGateway, object()),
        snapshot_spool=spool,
    )
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    content = "api fixture"
    encoded = content.encode()
    sha256 = hashlib.sha256(encoded).hexdigest()
    entry = await spool.create(
        run_id="run-api",
        change_id="change-api",
        phase="before",
        content=content,
        sha256=sha256,
        size=len(encoded),
    )

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        fetched = await client.get(f"/internal/v1/file-change-snapshots/{entry.handle}")
        mismatch = await client.post(
            f"/internal/v1/file-change-snapshots/{entry.handle}/ack",
            json={
                "runId": "wrong-run",
                "changeId": "change-api",
                "phase": "before",
                "persistedSha256": sha256,
            },
        )
        acked = await client.post(
            f"/internal/v1/file-change-snapshots/{entry.handle}/ack",
            json={
                "runId": "run-api",
                "changeId": "change-api",
                "phase": "before",
                "persistedSha256": sha256,
            },
        )
        repeated = await client.post(
            f"/internal/v1/file-change-snapshots/{entry.handle}/ack",
            json={
                "runId": "run-api",
                "changeId": "change-api",
                "phase": "before",
                "persistedSha256": sha256,
            },
        )
        after_ack = await client.get(
            f"/internal/v1/file-change-snapshots/{entry.handle}"
        )
        unknown = await client.get(
            "/internal/v1/file-change-snapshots/not-a-real-handle"
        )

    assert fetched.status_code == 200
    assert fetched.json()["content"] == content
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "snapshot_handle_mismatch"
    assert acked.json() == {"ok": True, "status": "acknowledged"}
    assert repeated.json() == acked.json()
    assert after_ack.status_code == 410
    assert after_ack.json()["detail"]["code"] == "snapshot_handle_expired"
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "snapshot_handle_not_found"
    paths = app.openapi()["paths"]
    assert "/internal/v1/file-change-snapshots/{handle}" in paths
    assert "/internal/v1/file-change-snapshots/{handle}/ack" in paths

    app.dependency_overrides.clear()
    await runtime.close()


def test_spool_source_does_not_reference_business_store() -> None:
    source = Path(__file__).parents[1] / "snapshot_spool.py"
    text = source.read_text(encoding="utf-8")
    assert "LocalStore" not in text
    assert "store/v1" not in text
    assert "backend" not in text
    assert os.path.isabs(str(source))
