import asyncio
import json
from pathlib import Path

import pytest

from app.errors import ApiError
from app.services.kernel_extensions import workspace_root
from app.services.kernel_migration import BACKUP_DIR, LEGACY_LOCAL_ID
from app.store import LocalStore


def _put(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


@pytest.mark.anyio
async def test_kernel_startup_backs_up_and_resumes_existing_store(
    tmp_path: Path,
) -> None:
    store = LocalStore(tmp_path)
    key = "4" * 64
    old_workspace = store.data_dir / (LEGACY_LOCAL_ID + "-workspaces") / key
    old_workspace.mkdir(parents=True)
    transcript = Path(key, "sessions", "original.jsonl")
    body = '{"type":"assistant","content":"原有会话"}\n'.encode()
    _put(store.data_dir / LEGACY_LOCAL_ID / transcript, body)
    _put(store.data_dir / LEGACY_LOCAL_ID / key / "config.toml", b"config = true\n")
    saved = {
        "cwd": str(old_workspace),
        "sessionId": "native-session",
        "transcript": "sessions/original.jsonl",
    }
    raw = json.dumps(saved).encode()
    old_record = store.root / LEGACY_LOCAL_ID / "conversations" / f"{key}.json"
    _put(old_record, raw)
    previous_run = {"failureReason": LEGACY_LOCAL_ID + "_turn_failed"}
    _put(
        store.root / LEGACY_LOCAL_ID / "runs" / "test.json",
        json.dumps(previous_run).encode(),
    )

    await asyncio.gather(store.initialize(), LocalStore(tmp_path).initialize())

    backup = store.data_dir / BACKUP_DIR / "kernel-v1"
    assert (backup / "native" / transcript).read_bytes() == body
    assert (backup / "records" / "conversations" / old_record.name).read_bytes() == raw
    assert old_record.read_bytes() == raw
    assert (store.data_dir / "kernel" / transcript).read_bytes() == body
    assert (
        store.data_dir / "kernel" / key / "config.toml"
    ).read_bytes() == b"config = true\n"
    assert store.read_json(f"kernel/conversations/{key}.json") == saved
    assert store.read_json("kernel/runs/test.json") == {
        "failureReason": "kernel_turn_failed"
    }
    assert workspace_root(None, store.data_dir, key) == old_workspace
    assert (
        workspace_root(None, store.data_dir, "b" * 64).parent.name
        == "kernel-workspaces"
    )

    async with store.transaction():
        store.delete(f"kernel/conversations/{key}.json")
    await store.initialize()
    assert store.read_json(f"kernel/conversations/{key}.json") is None


@pytest.mark.anyio
async def test_kernel_migration_never_follows_link_and_can_retry(
    tmp_path: Path,
) -> None:
    store = LocalStore(tmp_path)
    outside = tmp_path / "unrelated.txt"
    outside.write_text("独立内容")
    entry = store.data_dir / LEGACY_LOCAL_ID / "entry"
    entry.parent.mkdir()
    entry.symlink_to(outside)

    with pytest.raises(ValueError, match="非普通文件"):
        await store.initialize()
    assert store.read_json("kernel/migration.json") is None
    assert outside.read_text() == "独立内容"
    assert entry.is_symlink()

    entry.unlink()
    entry.write_bytes(b"local state")
    await store.initialize()
    assert (store.data_dir / "kernel" / entry.name).read_bytes() == b"local state"


def test_old_project_config_is_still_rejected(tmp_path: Path) -> None:
    data = tmp_path / "internal"
    project = tmp_path / "workspace"
    project.mkdir()
    _put(project / ("." + LEGACY_LOCAL_ID) / "settings.json", b"{}")
    with pytest.raises(ApiError) as denied:
        workspace_root(str(project), data, "test")
    assert denied.value.code == "kernel_workspace_config"
