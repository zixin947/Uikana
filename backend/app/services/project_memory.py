"""项目记忆：内核原生记忆库按项目放置，业务 API 负责查看、修改和删除。

每个项目一个目录，另有一个所有项目通用的目录。目录内每条记忆是一份带
frontmatter 的 Markdown，`MEMORY.md` 是给人看的索引；模型看到的索引由内核
从记忆文件生成。这里的写入沿用内核的文件格式和同一把目录锁。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from app.errors import ApiError
from app.schemas.project_memory import MemoryFactOut, MemoryFactUpdateIn
from app.store import LocalStore

MemoryScope = Literal["project", "global"]

UNGROUPED = "ungrouped"
_INDEX = "MEMORY.md"
# 项目 ID 直接作为目录名：普通项目为 folder_<hex>，工作区项目为 folder_ws_<id>。
_PROJECT_KEY = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,127}$")
_INDEX_LINE = re.compile(
    r"^- \[(?P<title>.*)\]\((?P<name>[^)]+)\.md\) — \[(?P<tag>[^\]]*)\] "
)
_LOCK_WAIT = 5.0


def memory_root(store: LocalStore) -> Path:
    return store.data_dir / "memory"


def project_key(folder_id: str | None) -> str:
    key = folder_id or UNGROUPED
    if not _PROJECT_KEY.match(key):
        raise ApiError(404, "project_not_found", "项目不存在。")
    return key


def memory_dirs(store: LocalStore, folder_id: str | None) -> tuple[Path, Path]:
    """返回（本项目目录, 通用目录）；未分组会话共用一个记忆库。"""
    root = memory_root(store)
    return root / "projects" / project_key(folder_id), root / "global"


def _split(text: str) -> tuple[list[str], str] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    return text[4:end].split("\n"), text[end + 5 :].lstrip("\n")


def _scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        try:
            parsed = json.loads(value)
        except ValueError:
            return value[1:-1]
        return parsed if isinstance(parsed, str) else value
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _quoted(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _fields(lines: list[str]) -> dict[str, str]:
    """读取顶层字段和 metadata 下一层字段，足够展示记忆。"""
    fields: dict[str, str] = {}
    section = ""
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, sep, value = line.strip().partition(":")
        if not sep:
            continue
        if indent == 0:
            section = key if not value.strip() else ""
            if value.strip():
                fields[key] = _scalar(value)
        elif section == "metadata" and indent == 2:
            fields[f"metadata.{key}"] = _scalar(value)
    return fields


def _parse_time(value: str) -> int | None:
    try:
        return int(
            datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000
        )
    except ValueError:
        return None


def _display_title(title: str, name: str) -> str:
    return title.strip() or name.replace("-", " ").replace("_", " ")


def _read_fact(path: Path, scope: MemoryScope) -> MemoryFactOut | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        parsed = _split(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    if parsed is None:
        return None
    lines, body = parsed
    fields = _fields(lines)
    name = fields.get("name") or path.stem
    if name != path.stem:
        return None
    return MemoryFactOut(
        name=name,
        scope=scope,
        title=_display_title(fields.get("title", ""), name),
        description=fields.get("description", ""),
        type=fields.get("metadata.type") or fields.get("type") or "project",
        body=body.rstrip("\n"),
        updatedAt=_parse_time(fields.get("updated_at", "")),
    )


def list_facts(store: LocalStore, folder_id: str | None) -> list[MemoryFactOut]:
    project, shared = memory_dirs(store, folder_id)
    facts: list[MemoryFactOut] = []
    for directory, scope in ((project, "project"), (shared, "global")):
        if not directory.is_dir() or directory.is_symlink():
            continue
        for path in sorted(directory.glob("*.md")):
            if path.name == _INDEX:
                continue
            fact = _read_fact(path, scope)  # type: ignore[arg-type]
            if fact is not None:
                facts.append(fact)
    facts.sort(key=lambda fact: -(fact.updated_at or 0))
    return facts


@contextmanager
def _locked(store: LocalStore, directories: tuple[Path, ...]) -> Iterator[None]:
    """与内核相同：每个目录一个锁文件，按规范路径排序后加锁。"""
    lock_root = memory_root(store) / ".locks"
    lock_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    keys = sorted(
        {os.path.realpath(directory) for directory in directories if str(directory)}
    )
    handles: list[int] = []
    try:
        for key in keys:
            digest = hashlib.sha256(key.encode()).hexdigest()
            handle = os.open(
                lock_root / f"{digest}.lock", os.O_RDWR | os.O_CREAT, 0o600
            )
            handles.append(handle)
            deadline = time.monotonic() + _LOCK_WAIT
            while True:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise ApiError(
                            409, "memory_busy", "记忆正在被写入，请稍后再试。"
                        ) from None
                    time.sleep(0.05)
        yield
    finally:
        for handle in reversed(handles):
            fcntl.flock(handle, fcntl.LOCK_UN)
            os.close(handle)


def _fact_path(
    store: LocalStore, folder_id: str | None, scope: MemoryScope, name: str
) -> tuple[Path, Path, tuple[Path, ...]]:
    if not _NAME.match(name):
        raise ApiError(404, "memory_not_found", "记忆不存在。")
    project, shared = memory_dirs(store, folder_id)
    directory = project if scope == "project" else shared
    path = directory / f"{name}.md"
    if path.is_symlink() or not path.is_file():
        raise ApiError(404, "memory_not_found", "记忆不存在。")
    return directory, path, (project, shared)


def _write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _rewrite_index(directory: Path, name: str, line: str | None) -> None:
    """替换或删除 MEMORY.md 中这条记忆的索引行，其余内容原样保留。"""
    index = directory / _INDEX
    try:
        current = index.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    kept: list[str] = []
    for existing in current.split("\n"):
        matched = _INDEX_LINE.match(existing)
        if matched and matched.group("name") == name:
            if line is not None:
                kept.append(line)
            continue
        kept.append(existing)
    _write_atomic(index, "\n".join(kept))


def update_fact(
    store: LocalStore,
    folder_id: str | None,
    scope: MemoryScope,
    name: str,
    request: MemoryFactUpdateIn,
) -> MemoryFactOut:
    directory, path, locked = _fact_path(store, folder_id, scope, name)
    description = " ".join(request.description.split())
    with _locked(store, locked):
        parsed = _split(path.read_text(encoding="utf-8"))
        if parsed is None:
            raise ApiError(409, "memory_unreadable", "这条记忆的格式无法识别。")
        lines, _ = parsed
        fields = _fields(lines)
        stamp = (
            datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        )
        revision = int(fields.get("revision", "0") or 0) + 1
        updated: list[str] = []
        seen: set[str] = set()
        for line in lines:
            key = line.partition(":")[0]
            if line.startswith(" ") or key not in {
                "revision",
                "updated_at",
                "description",
            }:
                updated.append(line)
                continue
            seen.add(key)
            value = {
                "revision": str(revision),
                "updated_at": _quoted(stamp),
                "description": _quoted(description),
            }[key]
            updated.append(f"{key}: {value}")
        for key, value in (
            ("revision", str(revision)),
            ("updated_at", _quoted(stamp)),
            ("description", _quoted(description)),
        ):
            if key not in seen:
                updated.insert(0, f"{key}: {value}")
        body = request.body.strip("\n")
        _write_atomic(path, "---\n" + "\n".join(updated) + "\n---\n\n" + body + "\n")
        title = _display_title(fields.get("title", ""), name)
        index = directory / _INDEX
        tag = f"{scope}/{fields.get('metadata.type') or 'project'}"
        try:
            for existing in index.read_text(encoding="utf-8").split("\n"):
                matched = _INDEX_LINE.match(existing)
                if matched and matched.group("name") == name:
                    tag = matched.group("tag")
        except FileNotFoundError:
            pass
        _rewrite_index(
            directory, name, f"- [{title}]({name}.md) — [{tag}] {description}"
        )
    fact = _read_fact(path, scope)
    if fact is None:
        raise ApiError(409, "memory_unreadable", "这条记忆的格式无法识别。")
    return fact


def delete_fact(
    store: LocalStore, folder_id: str | None, scope: MemoryScope, name: str
) -> None:
    """与内核的 forget 相同：移入 .archive 保留原文，并从索引中去掉。"""
    directory, path, locked = _fact_path(store, folder_id, scope, name)
    with _locked(store, locked):
        archive = directory / ".archive"
        archive.mkdir(mode=0o755, exist_ok=True)
        now = datetime.now(UTC)
        stem = now.strftime("%Y%m%d-%H%M%S.") + f"{now.microsecond // 1000:03d}-{name}"
        target = archive / f"{stem}.md"
        suffix = 1
        while target.exists():
            target = archive / f"{stem}-{suffix}.md"
            suffix += 1
        os.replace(path, target)
        _rewrite_index(directory, name, None)
