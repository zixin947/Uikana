import asyncio
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

JsonObject = dict[str, Any]

INDEX_FILES = (
    "workspaces/index.json",
    "folders/index.json",
    "conversations/index.json",
    "attachments/index.json",
    "agent/runs/index.json",
    "agent/approvals/index.json",
    "agent/command-jobs/index.json",
    "agent/tool-permission-rules.json",
)


def now_ms() -> int:
    return int(datetime.now(UTC).timestamp() * 1000)


class LocalStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.expanduser()
        self.root = self.data_dir / "store" / "v1"
        self._lock = asyncio.Lock()
        self._lock_handle: Any = None
        self._pending_writes: dict[str, bytes] | None = None

    async def initialize(self) -> None:
        async with self.transaction():
            self._ensure_layout()
            manifest_path = self.path("manifest.json")
            if not manifest_path.exists():
                self.write_json(
                    "manifest.json",
                    {
                        "schemaVersion": 1,
                        "storage": "local-json-jsonl",
                        "createdAt": now_ms(),
                        "lastCompactedAt": None,
                    },
                )
            for relative in INDEX_FILES:
                if not self.path(relative).exists():
                    self.write_json(relative, {"items": []})
            if not self.path("desktop-state.json").exists():
                self.write_json(
                    "desktop-state.json",
                    {"activeConversationId": None, "recentWorkspaceId": None},
                )
            await self.repair_all_jsonl()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["LocalStore"]:
        async with self._lock:
            self._ensure_layout()
            lock_handle = await asyncio.to_thread(
                open,
                self.path("store.lock"),
                "a+b",
            )
            self._lock_handle = lock_handle
            await asyncio.to_thread(fcntl.flock, lock_handle.fileno(), fcntl.LOCK_EX)
            try:
                self._recover_transactions()
                self._pending_writes = {}
                yield self
                writes = self._pending_writes
                if writes:
                    self._commit_batch(writes)
            finally:
                self._pending_writes = None
                await asyncio.to_thread(
                    fcntl.flock,
                    lock_handle.fileno(),
                    fcntl.LOCK_UN,
                )
                await asyncio.to_thread(lock_handle.close)
                self._lock_handle = None

    def path(self, relative: str) -> Path:
        candidate = (self.root / relative).resolve()
        root = self.root.resolve()
        if os.path.commonpath((str(root), str(candidate))) != str(root):
            raise ValueError("存储路径越界。")
        return candidate

    def read_json(self, relative: str, default: Any = None) -> Any:
        payload = self._read_bytes(relative)
        if payload is None:
            return default
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return default

    def write_json(self, relative: str, value: Any) -> None:
        payload = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        self._atomic_write_bytes(relative, payload)

    def read_items(self, relative: str) -> list[JsonObject]:
        payload = self.read_json(relative, {"items": []})
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            return []
        return [item for item in payload["items"] if isinstance(item, dict)]

    def write_items(self, relative: str, items: list[JsonObject]) -> None:
        self.write_json(relative, {"items": items})

    def append_jsonl(self, relative: str, value: JsonObject) -> None:
        line = (
            json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
        )
        if self._pending_writes is not None:
            current = self._read_bytes(relative) or b""
            self._pending_writes[relative] = current + line
            return
        path = self.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def read_jsonl(self, relative: str) -> list[JsonObject]:
        raw = self._read_bytes(relative)
        if raw is None:
            return []
        path = self.path(relative)
        raw_lines = raw.splitlines(keepends=True)
        valid: list[JsonObject] = []
        bad: list[bytes] = []
        for line in raw_lines:
            if not line.endswith(b"\n"):
                bad.append(line)
                continue
            try:
                value = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                bad.append(line)
                continue
            if isinstance(value, dict):
                valid.append(value)
            else:
                bad.append(line)
        if bad:
            self._write_repair_file(path, bad)
            self._rewrite_jsonl(relative, valid)
        return valid

    async def repair_all_jsonl(self) -> None:
        if not self.root.exists():
            return
        for path in self.root.rglob("*.jsonl"):
            relative = str(path.relative_to(self.root))
            self.read_jsonl(relative)

    def attachment_content_path(self, attachment_id: str | UUID) -> Path:
        normalized = str(UUID(str(attachment_id)))
        relative = f"attachments/content/{normalized[:2]}/{normalized}.txt"
        return self.path(relative)

    @staticmethod
    def opaque_component(value: str) -> str:
        """将外部 ID 映射为稳定且不可越界、不可碰撞的文件名。"""
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def write_attachment_content(self, attachment_id: str | UUID, content: str) -> None:
        path = self.attachment_content_path(attachment_id)
        relative = str(path.relative_to(self.root.resolve()))
        self._atomic_write_bytes(relative, content.encode("utf-8"))

    def read_attachment_content(self, attachment_id: str | UUID) -> str:
        path = self.attachment_content_path(attachment_id)
        relative = str(path.relative_to(self.root.resolve()))
        payload = self._read_bytes(relative)
        if payload is None:
            return ""
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError:
            return ""

    def _ensure_layout(self) -> None:
        directories = (
            "workspaces",
            "folders",
            "conversations",
            "attachments/content",
            "agent/runs",
            "agent/approvals",
            "agent/command-jobs/output",
            ".transactions",
            "repair",
            "archive",
        )
        for relative in directories:
            self.path(relative).mkdir(parents=True, exist_ok=True)

    def _atomic_write_bytes(self, relative: str, payload: bytes) -> None:
        self.path(relative)
        if self._pending_writes is not None:
            self._pending_writes[relative] = payload
            return
        path = self.path(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            self._fsync_directory(path.parent)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _rewrite_jsonl(self, relative: str, values: list[JsonObject]) -> None:
        payload = b"".join(
            json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
            for value in values
        )
        self._atomic_write_bytes(relative, payload)

    def _write_repair_file(self, source: Path, lines: list[bytes]) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        name = source.relative_to(self.root).as_posix().replace("/", "_")
        repair = self.path(f"repair/{stamp}_{name}.bad.jsonl")
        relative = str(repair.relative_to(self.root.resolve()))
        self._atomic_write_bytes(relative, b"".join(lines))

    def _read_bytes(self, relative: str) -> bytes | None:
        self.path(relative)
        if self._pending_writes is not None and relative in self._pending_writes:
            return self._pending_writes[relative]
        try:
            return self.path(relative).read_bytes()
        except OSError:
            return None

    def _commit_batch(self, writes: dict[str, bytes]) -> None:
        transaction_id = uuid4().hex
        transaction_dir = self.path(f".transactions/{transaction_id}")
        transaction_dir.mkdir(parents=True, exist_ok=False)
        entries: list[JsonObject] = []
        for index, relative in enumerate(sorted(writes)):
            self.path(relative)
            staged_name = f"{index:06d}.stage"
            payload = writes[relative]
            self._write_file_fsync(transaction_dir / staged_name, payload)
            entries.append(
                {
                    "target": relative,
                    "staged": staged_name,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "size": len(payload),
                }
            )
        journal = {
            "transactionId": transaction_id,
            "createdAt": now_ms(),
            "entries": entries,
        }
        self._write_file_fsync(
            transaction_dir / "journal.json",
            json.dumps(
                journal,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8"),
        )
        self._fsync_directory(transaction_dir)
        self._mark_transaction_committed(transaction_dir)
        self._apply_committed_transaction(transaction_dir, journal)

    def _mark_transaction_committed(self, transaction_dir: Path) -> None:
        self._write_file_fsync(transaction_dir / "COMMITTED", b"commit\n")
        self._fsync_directory(transaction_dir)
        self._fsync_directory(transaction_dir.parent)

    def _apply_committed_transaction(
        self,
        transaction_dir: Path,
        journal: JsonObject,
    ) -> None:
        entries = journal.get("entries")
        if not isinstance(entries, list):
            raise RuntimeError("本地存储事务日志格式无效。")
        for raw_entry in entries:
            if not isinstance(raw_entry, dict):
                raise RuntimeError("本地存储事务日志格式无效。")
            relative = raw_entry.get("target")
            staged_name = raw_entry.get("staged")
            checksum = raw_entry.get("sha256")
            if (
                not isinstance(relative, str)
                or not isinstance(staged_name, str)
                or not isinstance(checksum, str)
            ):
                raise RuntimeError("本地存储事务日志格式无效。")
            target = self.path(relative)
            staged = (transaction_dir / staged_name).resolve()
            if staged.parent != transaction_dir.resolve():
                raise RuntimeError("本地存储事务日志路径越界。")
            if target.exists() and self._file_checksum(target) == checksum:
                if staged.exists():
                    staged.unlink()
                continue
            if not staged.is_file() or self._file_checksum(staged) != checksum:
                raise RuntimeError("本地存储事务恢复文件缺失或校验失败。")
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, target)
            self._fsync_directory(target.parent)
        shutil.rmtree(transaction_dir)
        self._fsync_directory(transaction_dir.parent)

    def _recover_transactions(self) -> None:
        transactions_dir = self.path(".transactions")
        transactions_dir.mkdir(parents=True, exist_ok=True)
        for transaction_dir in sorted(transactions_dir.iterdir()):
            if not transaction_dir.is_dir():
                transaction_dir.unlink(missing_ok=True)
                continue
            marker = transaction_dir / "COMMITTED"
            if not marker.is_file():
                shutil.rmtree(transaction_dir)
                continue
            journal_path = transaction_dir / "journal.json"
            try:
                journal = json.loads(journal_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise RuntimeError("已提交的本地存储事务日志损坏。") from error
            if not isinstance(journal, dict):
                raise RuntimeError("已提交的本地存储事务日志损坏。")
            self._apply_committed_transaction(transaction_dir, journal)
        self._fsync_directory(transactions_dir)

    @staticmethod
    def _write_file_fsync(path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _file_checksum(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        try:
            descriptor = os.open(path, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
