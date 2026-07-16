from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, NoReturn

from errors import OrchestrationError

SnapshotPhase = Literal["before", "after"]
SNAPSHOT_TTL_SECONDS = 120.0
MAX_SNAPSHOT_BYTES = 1024 * 1024


class SnapshotSpoolError(OrchestrationError):
    def __init__(self, code: str, message: str, status_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(repr=False)
class SnapshotEntry:
    handle: str
    run_id: str
    change_id: str
    phase: SnapshotPhase
    exists: bool
    sha256: str | None
    size: int
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    path: Path | None
    expires_at: float
    acknowledged: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(frozen=True, repr=False)
class SnapshotTombstone:
    run_id: str
    change_id: str
    phase: SnapshotPhase
    sha256: str | None
    persisted_sha256: str | None
    status: Literal["acknowledged", "expired"]
    purge_at: float


class SnapshotSpool:
    def __init__(
        self,
        *,
        ttl_seconds: float = SNAPSHOT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        root: Path | None = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self.root = root or Path(tempfile.mkdtemp(prefix="uikana-snapshots-"))
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self._entries: dict[str, SnapshotEntry] = {}
        self._tombstones: dict[str, SnapshotTombstone] = {}
        self._lock = asyncio.Lock()
        self._closed = False

    async def create(
        self,
        *,
        run_id: str,
        change_id: str,
        phase: SnapshotPhase,
        content: str | None,
        sha256: str | None,
        size: int,
    ) -> SnapshotEntry:
        if size < 0 or size > MAX_SNAPSHOT_BYTES:
            raise SnapshotSpoolError(
                "snapshot_too_large",
                "文件快照超过 1 MiB 限制。",
                413,
            )
        if content is not None and "\x00" in content:
            raise SnapshotSpoolError(
                "snapshot_binary_denied",
                "文件快照必须是完整 UTF-8 文本。",
                415,
            )
        encoded = content.encode("utf-8") if content is not None else None
        if content is None:
            if sha256 is not None or size != 0:
                raise SnapshotSpoolError(
                    "snapshot_metadata_mismatch",
                    "不存在的快照元数据无效。",
                    409,
                )
        else:
            assert encoded is not None
            if sha256 == hashlib.sha256(encoded).hexdigest() and size == len(encoded):
                pass
            else:
                raise SnapshotSpoolError(
                    "snapshot_metadata_mismatch",
                    "快照正文与元数据不一致。",
                    409,
                )

        async with self._lock:
            self._require_open()
            await self._purge_locked()
            handle = self._new_handle()
            path = self.root / f"{handle}.snapshot" if encoded is not None else None
            entry = SnapshotEntry(
                handle=handle,
                run_id=run_id,
                change_id=change_id,
                phase=phase,
                exists=content is not None,
                sha256=sha256,
                size=size,
                encoding="utf-8" if content is not None else None,
                binary=False,
                truncated=False,
                path=path,
                expires_at=self._clock() + self.ttl_seconds,
            )
            self._entries[handle] = entry
            try:
                if path is not None and encoded is not None:
                    await asyncio.to_thread(self._write_snapshot, path, encoded)
            except Exception:
                self._entries.pop(handle, None)
                raise
            return entry

    async def get(self, handle: str) -> dict[str, Any]:
        async with self._lock:
            await self._purge_locked()
            entry = self._active_entry(handle)
            content = (
                await asyncio.to_thread(entry.path.read_text, encoding="utf-8")
                if entry.path is not None
                else None
            )
            return {
                "runId": entry.run_id,
                "changeId": entry.change_id,
                "phase": entry.phase,
                "sha256": entry.sha256,
                "size": entry.size,
                "encoding": entry.encoding,
                "binary": False,
                "truncated": False,
                "content": content,
            }

    async def acknowledge(
        self,
        handle: str,
        *,
        run_id: str,
        change_id: str,
        phase: SnapshotPhase,
        persisted_sha256: str | None,
    ) -> dict[str, Any]:
        async with self._lock:
            await self._purge_locked()
            tombstone = self._tombstones.get(handle)
            if tombstone is not None:
                if tombstone.status == "expired":
                    self._raise_expired()
                self._validate_tombstone(
                    tombstone,
                    run_id,
                    change_id,
                    phase,
                    persisted_sha256,
                )
                return {"ok": True, "status": "acknowledged"}

            entry = self._entries.get(handle)
            if entry is None:
                self._raise_not_found()
            self._validate_binding(
                entry,
                run_id,
                change_id,
                phase,
                persisted_sha256,
            )
            if entry.path is not None:
                await asyncio.to_thread(entry.path.unlink, missing_ok=True)
            entry.acknowledged.set()
            self._entries.pop(handle, None)
            self._tombstones[handle] = SnapshotTombstone(
                run_id=entry.run_id,
                change_id=entry.change_id,
                phase=entry.phase,
                sha256=entry.sha256,
                persisted_sha256=persisted_sha256,
                status="acknowledged",
                purge_at=entry.expires_at,
            )
            return {"ok": True, "status": "acknowledged"}

    async def wait_for_ack(self, handle: str, timeout: float | None = None) -> None:
        async with self._lock:
            await self._purge_locked()
            tombstone = self._tombstones.get(handle)
            if tombstone is not None:
                if tombstone.status == "acknowledged":
                    return
                self._raise_expired()
            entry = self._active_entry(handle)
            acknowledged = entry.acknowledged
            remaining = max(0.0, entry.expires_at - self._clock())
        wait_timeout = remaining if timeout is None else min(remaining, timeout)
        try:
            await asyncio.wait_for(acknowledged.wait(), timeout=wait_timeout)
        except TimeoutError as error:
            await self.expire(handle)
            raise SnapshotSpoolError(
                "snapshot_ack_timeout",
                "文件快照持久化确认超时。",
                504,
            ) from error
        async with self._lock:
            tombstone = self._tombstones.get(handle)
            if tombstone is None:
                self._raise_not_found()
            if tombstone.status != "acknowledged":
                self._raise_expired()

    async def expire(self, handle: str) -> None:
        async with self._lock:
            entry = self._entries.pop(handle, None)
            if entry is None:
                return
            if entry.path is not None:
                await asyncio.to_thread(entry.path.unlink, missing_ok=True)
            entry.acknowledged.set()
            self._tombstones[handle] = SnapshotTombstone(
                run_id=entry.run_id,
                change_id=entry.change_id,
                phase=entry.phase,
                sha256=entry.sha256,
                persisted_sha256=None,
                status="expired",
                purge_at=self._clock() + self.ttl_seconds,
            )

    async def close(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            for entry in self._entries.values():
                entry.acknowledged.set()
            self._entries.clear()
            self._tombstones.clear()
            await asyncio.to_thread(shutil.rmtree, self.root, True)

    async def _purge_locked(self) -> None:
        now = self._clock()
        expired_handles = [
            handle for handle, entry in self._entries.items() if entry.expires_at <= now
        ]
        for handle in expired_handles:
            entry = self._entries.pop(handle)
            if entry.path is not None:
                await asyncio.to_thread(entry.path.unlink, missing_ok=True)
            entry.acknowledged.set()
            self._tombstones[handle] = SnapshotTombstone(
                run_id=entry.run_id,
                change_id=entry.change_id,
                phase=entry.phase,
                sha256=entry.sha256,
                persisted_sha256=None,
                status="expired",
                purge_at=now + self.ttl_seconds,
            )
        for handle, tombstone in list(self._tombstones.items()):
            if tombstone.purge_at <= now:
                self._tombstones.pop(handle, None)

    def _active_entry(self, handle: str) -> SnapshotEntry:
        tombstone = self._tombstones.get(handle)
        if tombstone is not None:
            self._raise_expired()
        entry = self._entries.get(handle)
        if entry is None:
            self._raise_not_found()
        return entry

    def _new_handle(self) -> str:
        while True:
            handle = secrets.token_urlsafe(32)
            if handle not in self._entries and handle not in self._tombstones:
                return handle

    @staticmethod
    def _validate_binding(
        entry: SnapshotEntry,
        run_id: str,
        change_id: str,
        phase: SnapshotPhase,
        persisted_sha256: str | None,
    ) -> None:
        if (
            entry.run_id != run_id
            or entry.change_id != change_id
            or entry.phase != phase
            or entry.sha256 != persisted_sha256
        ):
            SnapshotSpool._raise_mismatch()

    @staticmethod
    def _validate_tombstone(
        tombstone: SnapshotTombstone,
        run_id: str,
        change_id: str,
        phase: SnapshotPhase,
        persisted_sha256: str | None,
    ) -> None:
        if (
            tombstone.run_id != run_id
            or tombstone.change_id != change_id
            or tombstone.phase != phase
            or tombstone.sha256 != persisted_sha256
        ):
            SnapshotSpool._raise_mismatch()

    def _require_open(self) -> None:
        if self._closed:
            raise SnapshotSpoolError(
                "snapshot_spool_closed",
                "文件快照临时存储已关闭。",
                503,
            )

    @staticmethod
    def _write_snapshot(path: Path, content: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb", closefd=False) as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            os.close(descriptor)

    @staticmethod
    def _raise_not_found() -> NoReturn:
        raise SnapshotSpoolError(
            "snapshot_handle_not_found",
            "文件快照句柄不存在。",
            404,
        )

    @staticmethod
    def _raise_expired() -> NoReturn:
        raise SnapshotSpoolError(
            "snapshot_handle_expired",
            "文件快照句柄已过期。",
            410,
        )

    @staticmethod
    def _raise_mismatch() -> NoReturn:
        raise SnapshotSpoolError(
            "snapshot_handle_mismatch",
            "文件快照句柄绑定信息不匹配。",
            409,
        )
