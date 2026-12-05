import asyncio
import fcntl
import gzip
import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4
from weakref import WeakValueDictionary

if TYPE_CHECKING:
    from app.services.kernel_runtime import KernelRuntime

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
    "agent/plans/index.json",
    "agent/goals/index.json",
    "agent/operations/index.json",
    "context-compression/index.json",
)
FILE_CHANGES_INDEX = "agent/file-changes/index.json"


class StoreTransactionCommitError(RuntimeError):
    """当前 LocalStore 批量提交失败，并携带该事务的持久化阶段证据。"""

    def __init__(
        self,
        *,
        transaction_id: str,
        committed: bool,
        write_set: tuple[str, ...],
    ) -> None:
        super().__init__("本地存储事务提交失败。")
        self.transaction_id = transaction_id
        self.committed = committed
        self.write_set = write_set


def now_ms() -> int:
    return int(datetime.now(UTC).timestamp() * 1000)


class LocalStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.expanduser().resolve()
        self.root = self.data_dir / "store" / "v1"
        self._lock = asyncio.Lock()
        self.context_execution_lock = asyncio.Lock()
        self.context_execution_stopping = False
        self.context_execution_epoch = 0
        self.context_execution_tasks: set[asyncio.Task[Any]] = set()
        self._file_change_locks: dict[str, asyncio.Lock] = {}
        self._rag_task_locks: dict[str, asyncio.Lock] = {}
        self._skill_lock = asyncio.Lock()
        self._mcp_lock = asyncio.Lock()
        self._extensions_lock = asyncio.Lock()
        self._context_compression_locks: dict[str, asyncio.Lock] = {}
        self._lock_handle: Any = None
        self._pending_writes: dict[str, bytes | None] | None = None
        self.active_agent_streams: set[str] = set()
        self.agent_stream_owners: dict[str, asyncio.Task[Any]] = {}
        self.kernel_runtime: KernelRuntime | None = None
        self.agent_cancellations: dict[str, asyncio.Task[None]] = {}
        self.turn_restore_tasks: set[asyncio.Task[JsonObject]] = set()
        self._run_input_locks: WeakValueDictionary[str, asyncio.Lock] = (
            WeakValueDictionary()
        )

    def run_input_lock(self, run_id: str) -> asyncio.Lock:
        return self._run_input_locks.setdefault(run_id, asyncio.Lock())

    def file_change_lock(self, workspace_id: str) -> asyncio.Lock:
        """同一 workspace 的 ingest/decision/recovery 共用串行化边界。"""
        return self._file_change_locks.setdefault(workspace_id, asyncio.Lock())

    def rag_task_lock(self, task_id: str) -> asyncio.Lock:
        """同一 RAG 子任务的投递、刷新与取消共用串行化边界。"""
        return self._rag_task_locks.setdefault(task_id, asyncio.Lock())

    def context_compression_lock(self, conversation_id: str) -> asyncio.Lock:
        """同一会话的压缩 claim、发布、回滚与失效共用串行化边界。"""
        return self._context_compression_locks.setdefault(
            conversation_id, asyncio.Lock()
        )

    @property
    def skill_lock(self) -> asyncio.Lock:
        """Skill 内容目录、事件与投影共用串行化边界。"""
        return self._skill_lock

    @property
    def mcp_lock(self) -> asyncio.Lock:
        """MCP 配置、Keychain 补偿与运行态投影共用串行化边界。"""
        return self._mcp_lock

    @property
    def extensions_lock(self) -> asyncio.Lock:
        """全局扩展 reset、manifest 与会话例外共用串行化边界。"""
        return self._extensions_lock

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
            if not self.path(FILE_CHANGES_INDEX).exists():
                self.write_json(
                    FILE_CHANGES_INDEX,
                    {"schema_version": 1, "updated_at": now_ms(), "items": []},
                )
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
        if self._pending_writes is not None and relative in {
            "agent/approvals/index.json",
            "agent/command-jobs/index.json",
            "agent/operations/index.json",
            FILE_CHANGES_INDEX,
        }:
            before = self._agent_fact_rows(self.read_json(relative))
            after = self._agent_fact_rows(value)
            for run_id in before.keys() | after.keys():
                if before.get(run_id) != after.get(run_id):
                    try:
                        path = self.agent_fact_version_path(run_id)
                    except ValueError:
                        continue
                    self.write_json(path, int(self.read_json(path, 0)) + 1)
        if (
            self._pending_writes is not None
            and relative.startswith("agent/file-changes/decisions/")
            and isinstance(value, dict)
            and isinstance(value.get("run_id"), str)
            and self.read_json(relative) != value
        ):
            path = self.agent_fact_version_path(value["run_id"])
            self.write_json(path, int(self.read_json(path, 0)) + 1)
        payload = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        self._atomic_write_bytes(relative, payload)

    @staticmethod
    def agent_fact_version_path(run_id: str) -> str:
        return f"agent/runs/{UUID(run_id)}/facts-version.json"

    @staticmethod
    def _agent_fact_rows(value: Any) -> dict[str, dict[str, tuple[Any, ...]]]:
        facts: dict[str, dict[str, tuple[Any, ...]]] = {}
        for row in value.get("items", []) if isinstance(value, dict) else []:
            if not isinstance(row, dict):
                continue
            run_id = row.get("run_id", row.get("runId"))
            run_ids = {run_id} if isinstance(run_id, str) else set()
            run_ids.update(
                reference.partition(":")[0]
                for reference in row.get("verification_calls", [])
                if isinstance(reference, str)
            )
            for owner in run_ids:
                facts.setdefault(owner, {})[str(row.get("id"))] = tuple(
                    row.get(key)
                    for key in (
                        "conversation_id",
                        "conversationId",
                        "status",
                        "exit_code",
                        "runtime_instance_id",
                        "runtime_epoch",
                        "decision_scope",
                        "ingest_state",
                        "revision",
                        "decision_id",
                        "subjectId",
                        "tool_call_id",
                        "tool_call_hash",
                        "verification_calls",
                        "requiresUserAction",
                    )
                )
        return facts

    def write_text(self, relative: str, value: str) -> None:
        self._atomic_write_bytes(relative, value.encode("utf-8"))

    def read_text(self, relative: str) -> str | None:
        payload = self._read_bytes(relative)
        if payload is None:
            return None
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def read_bytes(self, relative: str) -> bytes | None:
        """读取 store 内二进制内容，包含当前事务尚未提交的写集。"""
        return self._read_bytes(relative)

    def write_bytes(self, relative: str, value: bytes) -> None:
        """写入 store 内二进制内容，并复用现有事务 journal。"""
        self._atomic_write_bytes(relative, value)

    def read_gzip_jsonl(self, relative: str) -> list[JsonObject]:
        payload = self._read_bytes(relative)
        if payload is None:
            return []
        try:
            raw = gzip.decompress(payload)
        except (OSError, EOFError) as error:
            raise RuntimeError("工具审计归档损坏。") from error
        values: list[JsonObject] = []
        for line in raw.splitlines():
            if not line:
                continue
            try:
                value = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise RuntimeError("工具审计归档损坏。") from error
            if not isinstance(value, dict):
                raise RuntimeError("工具审计归档格式无效。")
            values.append(value)
        return values

    def delete(self, relative: str) -> None:
        path = self.path(relative)
        if self._pending_writes is not None:
            self._pending_writes[relative] = None
            return
        path.unlink(missing_ok=True)
        self._fsync_directory(path.parent)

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
            parts = relative.split("/")
            if (
                len(parts) == 4
                and parts[:2] == ["agent", "runs"]
                and parts[-1] == "inputs.jsonl"
            ):
                valid.append({"v": 1, "event": "damaged", "at": now_ms()})
            self._rewrite_jsonl(relative, valid)
            if (
                len(parts) == 4
                and parts[:2] == ["agent", "runs"]
                and parts[3] == "evidence.jsonl"
            ):
                runs = self.read_items("agent/runs/index.json")
                for run in runs:
                    if run.get("id") == parts[2] and run.get("status") in {
                        "running",
                        "waiting_approval",
                        "waiting_host",
                    }:
                        timestamp = now_ms()
                        run.update(
                            status="interrupted",
                            finished_at=timestamp,
                            updated_at=timestamp,
                            interrupted_reason="完成证据需要恢复。",
                        )
                        if isinstance(run.get("loop"), dict):
                            run["loop"].update(
                                phase="terminal",
                                outcome="interrupted",
                                checkpointId=None,
                                revision=run["loop"]["revision"] + 1,
                            )
                        self.write_items("agent/runs/index.json", runs)
                        break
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

    def file_change_events_relative(self, run_id: str | UUID) -> str:
        component = self._uuid_or_opaque_component(run_id)
        return f"agent/file-changes/{component}.jsonl"

    def file_change_snapshot_relative(
        self,
        change_id: str | UUID,
        phase: str,
    ) -> str:
        if phase not in {"before", "after"}:
            raise ValueError("文件变更快照阶段无效。")
        component = self._uuid_or_opaque_component(change_id)
        return f"agent/file-changes/snapshots/{component}/{phase}.txt"

    def file_change_decision_relative(self, decision_id: str | UUID) -> str:
        component = self._uuid_or_opaque_component(decision_id)
        return f"agent/file-changes/decisions/{component}.json"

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
            "agent/file-changes/snapshots",
            "agent/file-changes/decisions",
            "agent/tool-audit-archive",
            "agent/operations",
            "context-compression/snapshots",
            "context-compression/journal",
            "extensions/journal/pending",
            "extensions/journal/archive",
            "extensions/skills/content",
            "extensions/skills/staging",
            "extensions/skills/journal",
            "extensions/skills/archive",
            "extensions/mcp/servers",
            "extensions/mcp/runtime",
            "extensions/mcp/repair",
            "rag/sources/content",
            "rag/tasks",
            "rag/generations",
            "rag/journal/pending",
            "rag/journal/archive",
            "rag/journal/staging",
            "rag/pending-citations",
            ".transactions",
            "repair",
            "archive",
        )
        for relative in directories:
            self.path(relative).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _uuid_or_opaque_component(value: str | UUID) -> str:
        try:
            return str(UUID(str(value)))
        except ValueError:
            return LocalStore.opaque_component(str(value))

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

    def write_durable_json(self, relative: str, value: Any) -> None:
        """绕过事务写集立即落盘，供跨目录恢复 journal 使用。"""
        payload = json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        pending = self._pending_writes
        self._pending_writes = None
        try:
            self._atomic_write_bytes(relative, payload)
        finally:
            self._pending_writes = pending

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

    def _commit_batch(self, writes: dict[str, bytes | None]) -> None:
        transaction_id = uuid4().hex
        transaction_dir = self.path(f".transactions/{transaction_id}")
        committed = False
        write_set = tuple(sorted(writes))
        try:
            transaction_dir.mkdir(parents=True, exist_ok=False)
            entries: list[JsonObject] = []
            for index, relative in enumerate(write_set):
                self.path(relative)
                payload = writes[relative]
                if payload is None:
                    entries.append({"target": relative, "operation": "delete"})
                    continue
                staged_name = f"{index:06d}.stage"
                self._write_file_fsync(transaction_dir / staged_name, payload)
                entries.append(
                    {
                        "target": relative,
                        "operation": "write",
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
            committed = True
            self._apply_committed_transaction(transaction_dir, journal)
        except StoreTransactionCommitError:
            raise
        except Exception as error:
            raise StoreTransactionCommitError(
                transaction_id=transaction_id,
                committed=committed,
                write_set=write_set,
            ) from error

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
            operation = raw_entry.get("operation", "write")
            if not isinstance(relative, str) or operation not in {"write", "delete"}:
                raise RuntimeError("本地存储事务日志格式无效。")
            target = self.path(relative)
            if operation == "delete":
                target.unlink(missing_ok=True)
                self._fsync_directory(target.parent)
                continue
            staged_name = raw_entry.get("staged")
            checksum = raw_entry.get("sha256")
            if not isinstance(staged_name, str) or not isinstance(checksum, str):
                raise RuntimeError("本地存储事务日志格式无效。")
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
