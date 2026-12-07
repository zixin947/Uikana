"""升级应用自管的本地内核数据。"""

import asyncio
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.store import LocalStore


# 旧版本的固定磁盘标识，仅用于查找已有数据与识别历史枚举值。
LEGACY_LOCAL_ID = bytes.fromhex("726561736f6e6978").decode("ascii")
BACKUP_DIR = "migration-backups"
_MIGRATION = "kernel-v1"
_MARKER = "kernel/migration.json"


def current_owner(value: Any) -> Any:
    return "kernel" if value == LEGACY_LOCAL_ID else value


def current_error_code(value: Any) -> Any:
    prefix = LEGACY_LOCAL_ID + "_"
    return (
        "kernel_" + value[len(prefix) :]
        if isinstance(value, str) and value.startswith(prefix)
        else value
    )


def _directory_exists(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(mode):
        raise ValueError("内核数据目录无效，已停止迁移。")
    return True


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _copy_file(source: Path, target: Path) -> None:
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError("内核数据包含非普通文件，已停止迁移。")
    shutil.copy2(source, target, follow_symlinks=False)
    with target.open("rb") as file:
        os.fsync(file.fileno())


def _copy_tree(source: Path, target: Path) -> None:
    target.mkdir(mode=0o700)
    for entry in source.iterdir():
        output = target / entry.name
        if entry.is_dir() and not entry.is_symlink():
            _copy_tree(entry, output)
        else:
            _copy_file(entry, output)
    _sync_directory(target)


def _prepare_backup(data: Path, legacy_home: Path, legacy_store: Path) -> Path:
    parent = data / BACKUP_DIR
    parent.mkdir(mode=0o700, exist_ok=True)
    _directory_exists(parent)
    backup = parent / _MIGRATION
    if _directory_exists(backup):
        return backup

    with tempfile.TemporaryDirectory(prefix=".backup-", dir=parent) as temporary:
        snapshot = Path(temporary) / "snapshot"
        snapshot.mkdir(mode=0o700)
        for name, source in (("native", legacy_home), ("records", legacy_store)):
            if _directory_exists(source):
                _copy_tree(source, snapshot / name)
        _sync_directory(snapshot)
        snapshot.rename(backup)
        _sync_directory(parent)
    return backup


def _restore_missing_native(data: Path, backup: Path) -> None:
    source = backup / "native"
    if not _directory_exists(source):
        return
    home = data / "kernel"
    home.mkdir(mode=0o700, exist_ok=True)
    _directory_exists(home)
    for entry in source.iterdir():
        target = home / entry.name
        # 重试或跨版本升级时保留已经写入的较新会话。
        if target.exists() or target.is_symlink():
            continue
        with tempfile.TemporaryDirectory(prefix=".kernel-copy-", dir=data) as temporary:
            staged = Path(temporary) / "entry"
            if entry.is_dir():
                _copy_tree(entry, staged)
            else:
                _copy_file(entry, staged)
            staged.rename(target)
            _sync_directory(home)


async def migrate_kernel_state(store: "LocalStore") -> None:
    """在启动事务的存储锁下备份并迁移，原始记录保留用于回退。"""
    if store.read_json(_MARKER) is not None:
        return
    data = store.data_dir
    legacy_home = data / LEGACY_LOCAL_ID
    legacy_store = store.root / LEGACY_LOCAL_ID
    if not (_directory_exists(legacy_home) or _directory_exists(legacy_store)):
        return

    backup = await asyncio.to_thread(_prepare_backup, data, legacy_home, legacy_store)
    await asyncio.to_thread(_restore_missing_native, data, backup)
    for group in ("conversations", "runs"):
        for path in (backup / "records" / group).glob("*.json"):
            destination = f"kernel/{group}/{path.name}"
            if store.path(destination).exists():
                continue
            record = json.loads(path.read_bytes())
            if not isinstance(record, dict):
                raise ValueError("内核历史记录格式无效，备份已保留。")
            if group == "runs" and "failureReason" in record:
                record["failureReason"] = current_error_code(record["failureReason"])
            store.write_json(destination, record)
    store.write_json(_MARKER, {"version": 1, "backup": f"{BACKUP_DIR}/{_MIGRATION}"})
