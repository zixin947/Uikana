from __future__ import annotations

import asyncio
import codecs
import errno
import hashlib
import os
import stat as stat_module
import tempfile
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn, TypeVar

from app.errors import ApiError
from app.schemas.workspace_files import (
    WorkspaceEntryKind,
    WorkspaceEntryOut,
    WorkspaceFileCreateIn,
    WorkspaceFilePreviewOut,
    WorkspaceFileUpdateIn,
    WorkspaceSearchKind,
    WorkspaceSearchOut,
    WorkspaceTreeOut,
)
from app.services.workspace_preview import (
    OfficeRenderResult,
    PreviewMetadata,
    inspect_supported_file,
    preview_payload_limit,
    read_media,
    render_office,
)
from app.store import LocalStore

CONVERSATIONS_INDEX = "conversations/index.json"
PREVIEW_LIMIT = 1024 * 1024
WRITE_LIMIT = 1024 * 1024
TREE_ENTRY_LIMIT = 2000
SEARCH_SCAN_LIMIT = 20_000
PROTECTED_COMPONENTS = {".ssh", ".gnupg"}
T = TypeVar("T")


class WorkspaceFileService:
    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def tree(
        self,
        conversation_id: str,
        path: str | None,
        depth: int,
        include_hidden: bool,
    ) -> WorkspaceTreeOut:
        return await self._run_io(
            lambda: self._tree_for_workspace(
                self._workspace_path(conversation_id), path, depth, include_hidden
            )
        )

    async def search(
        self,
        conversation_id: str,
        query: str,
        kind: WorkspaceSearchKind,
        limit: int,
    ) -> WorkspaceSearchOut:
        normalized_query = query.strip().casefold()
        if not normalized_query:
            raise ApiError(400, "invalid_search_query", "搜索关键词不能为空。")
        return await self._run_io(
            lambda: self._search_sync(
                self._canonical_workspace_root(self._workspace_path(conversation_id)),
                normalized_query,
                kind,
                limit,
            )
        )

    async def preview(self, conversation_id: str, path: str) -> WorkspaceFilePreviewOut:
        return await self._run_io(
            lambda: self._preview_for_workspace(
                self._workspace_path(conversation_id), path
            )
        )

    async def media(self, conversation_id: str, path: str) -> tuple[bytes, str]:
        return await self._run_io(
            lambda: self._media_for_workspace(
                self._workspace_path(conversation_id), path
            )
        )

    async def render(
        self, conversation_id: str, path: str, slide: int | None = None
    ) -> OfficeRenderResult:
        return await self._run_io(
            lambda: self._render_for_workspace(
                self._workspace_path(conversation_id), path, slide
            )
        )

    async def create(
        self, conversation_id: str, request: WorkspaceFileCreateIn
    ) -> WorkspaceEntryOut:
        return await self._run_io(
            lambda: self._create_for_workspace(
                self._workspace_path(conversation_id), request
            )
        )

    async def update(
        self, conversation_id: str, request: WorkspaceFileUpdateIn
    ) -> WorkspaceEntryOut:
        return await self._run_io(
            lambda: self._update_for_workspace(
                self._workspace_path(conversation_id), request
            )
        )

    async def delete(self, conversation_id: str, path: str, confirm: bool) -> None:
        if not confirm:
            raise ApiError(
                400,
                "workspace_delete_confirmation_required",
                "删除工作区文件前必须明确确认。",
            )
        await self._run_io(
            lambda: self._delete_for_workspace(
                self._workspace_path(conversation_id), path
            )
        )

    def _workspace_path(self, conversation_id: str) -> str:
        conversation = next(
            (
                item
                for item in self._store.read_items(CONVERSATIONS_INDEX)
                if item.get("id") == conversation_id
            ),
            None,
        )
        if conversation is None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        workspace_path = conversation.get("workspace_path")
        if not isinstance(workspace_path, str) or not workspace_path:
            raise ApiError(409, "workspace_not_bound", "当前会话尚未绑定工作区。")
        return workspace_path

    def _canonical_workspace_root(self, workspace_path: str) -> Path:
        try:
            root = Path(workspace_path).resolve(strict=True)
            if not root.is_dir():
                raise ApiError(404, "workspace_missing", "工作区目录不存在。")
            self._assert_not_data_dir(root)
            return root
        except ApiError:
            raise
        except FileNotFoundError as error:
            raise ApiError(404, "workspace_missing", "工作区目录不存在。") from error
        except OSError as error:
            self._raise_os_error(error)

    def _tree_for_workspace(
        self,
        workspace_path: str,
        path: str | None,
        depth: int,
        include_hidden: bool,
    ) -> WorkspaceTreeOut:
        root = self._canonical_workspace_root(workspace_path)
        relative, target = self._resolve_path(root, path, allow_root=True)
        return self._tree_sync(root, relative, target, depth, include_hidden)

    def _preview_for_workspace(
        self, workspace_path: str, path: str
    ) -> WorkspaceFilePreviewOut:
        root = self._canonical_workspace_root(workspace_path)
        relative, target = self._resolve_path(root, path)
        return self._preview_sync(root, relative, target)

    def _media_for_workspace(self, workspace_path: str, path: str) -> tuple[bytes, str]:
        root = self._canonical_workspace_root(workspace_path)
        relative, target = self._resolve_path(root, path)
        stat, payload = self._read_file_snapshot(
            root,
            relative,
            self._payload_read_limit(target.name),
        )
        return read_media(target.name, payload, stat.st_size)

    def _render_for_workspace(
        self, workspace_path: str, path: str, slide: int | None
    ) -> OfficeRenderResult:
        root = self._canonical_workspace_root(workspace_path)
        relative, target = self._resolve_path(root, path)
        stat, payload = self._read_file_snapshot(
            root,
            relative,
            self._payload_read_limit(target.name),
        )
        return render_office(target.name, payload, stat.st_size, slide)

    def _create_for_workspace(
        self, workspace_path: str, request: WorkspaceFileCreateIn
    ) -> WorkspaceEntryOut:
        root = self._canonical_workspace_root(workspace_path)
        relative, target = self._resolve_path(root, request.path, for_create=True)
        return self._create_sync(root, relative, target, request)

    def _update_for_workspace(
        self, workspace_path: str, request: WorkspaceFileUpdateIn
    ) -> WorkspaceEntryOut:
        root = self._canonical_workspace_root(workspace_path)
        relative, target = self._resolve_path(root, request.path)
        destination = (
            self._resolve_path(root, request.new_path, for_create=True)
            if request.new_path is not None
            else None
        )
        return self._update_sync(root, relative, target, destination, request)

    def _delete_for_workspace(self, workspace_path: str, path: str) -> None:
        root = self._canonical_workspace_root(workspace_path)
        _relative, target = self._resolve_path(root, path)
        self._delete_sync(target)

    def _resolve_path(
        self,
        root: Path,
        value: str | None,
        *,
        allow_root: bool = False,
        for_create: bool = False,
    ) -> tuple[str, Path]:
        raw = "" if value is None else value.strip()
        if not raw:
            if allow_root:
                return "", root
            raise ApiError(400, "invalid_workspace_path", "工作区相对路径不能为空。")
        if "\x00" in raw or Path(raw).is_absolute():
            raise ApiError(403, "path_escape_denied", "只允许访问工作区相对路径。")
        parts = raw.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ApiError(
                403,
                "path_escape_denied",
                "工作区路径不允许包含空段或上级目录。",
            )
        self._assert_not_protected(parts)
        target = root.joinpath(*parts)
        try:
            current = root
            for part in parts[:-1]:
                current = current / part
                if current.is_symlink():
                    raise ApiError(
                        403,
                        "path_symlink_denied",
                        "不允许通过符号链接访问工作区文件。",
                    )
                if not current.exists() or not current.is_dir():
                    raise ApiError(
                        404,
                        "workspace_parent_not_found",
                        "目标文件的父目录不存在。",
                    )
            if target.is_symlink():
                raise ApiError(
                    403,
                    "path_symlink_denied",
                    "不允许通过符号链接访问工作区文件。",
                )
            resolved = target.resolve(strict=not for_create)
            self._assert_contained(root, resolved)
            self._assert_not_data_dir(resolved)
            return "/".join(parts), target
        except ApiError:
            raise
        except FileNotFoundError as error:
            raise ApiError(
                404, "workspace_file_not_found", "工作区文件不存在。"
            ) from error
        except OSError as error:
            self._raise_os_error(error)

    def _tree_sync(
        self,
        root: Path,
        relative: str,
        target: Path,
        depth: int,
        include_hidden: bool,
    ) -> WorkspaceTreeOut:
        if not target.is_dir():
            raise ApiError(400, "workspace_not_directory", "树根路径必须是目录。")
        entries: list[WorkspaceEntryOut] = []
        truncated = False
        queue: deque[tuple[Path, int]] = deque([(target, 0)])
        while queue:
            directory, level = queue.popleft()
            if level >= depth:
                continue
            children = sorted(
                os.scandir(directory),
                key=lambda item: (
                    not item.is_dir(follow_symlinks=False),
                    item.name.casefold(),
                ),
            )
            for child in children:
                if not include_hidden and child.name.startswith("."):
                    continue
                if child.is_symlink():
                    continue
                child_path = Path(child.path)
                resolved = child_path.resolve(strict=True)
                self._assert_contained(root, resolved)
                self._assert_not_data_dir(resolved)
                stat = child.stat(follow_symlinks=False)
                is_directory = child.is_dir(follow_symlinks=False)
                entries.append(
                    self._entry_out(
                        root,
                        child_path,
                        "directory" if is_directory else "file",
                        stat,
                    )
                )
                if len(entries) >= TREE_ENTRY_LIMIT:
                    truncated = True
                    queue.clear()
                    break
                if is_directory:
                    queue.append((child_path, level + 1))
        return WorkspaceTreeOut(root=relative, entries=entries, truncated=truncated)

    def _search_sync(
        self,
        root: Path,
        query: str,
        kind: WorkspaceSearchKind,
        limit: int,
    ) -> WorkspaceSearchOut:
        matches: list[WorkspaceEntryOut] = []
        queue: deque[Path] = deque([root])
        scanned = 0
        while queue and scanned < SEARCH_SCAN_LIMIT and len(matches) < limit:
            directory = queue.popleft()
            children = sorted(
                os.scandir(directory), key=lambda item: item.name.casefold()
            )
            for child in children:
                if child.name.startswith(".") or child.is_symlink():
                    continue
                child_path = Path(child.path)
                resolved = child_path.resolve(strict=True)
                self._assert_contained(root, resolved)
                self._assert_not_data_dir(resolved)
                is_directory = child.is_dir(follow_symlinks=False)
                if is_directory:
                    queue.append(child_path)
                scanned += 1
                relative = child_path.relative_to(root).as_posix()
                entry_kind: WorkspaceEntryKind = "directory" if is_directory else "file"
                if query in relative.casefold() and (
                    kind == "all" or kind == entry_kind
                ):
                    matches.append(
                        self._entry_out(
                            root,
                            child_path,
                            entry_kind,
                            child.stat(follow_symlinks=False),
                        )
                    )
                    if len(matches) >= limit:
                        break
                if scanned >= SEARCH_SCAN_LIMIT:
                    break
        return WorkspaceSearchOut(items=matches)

    def _preview_sync(
        self, root: Path, relative: str, target: Path
    ) -> WorkspaceFilePreviewOut:
        supported_limit = preview_payload_limit(target.name)
        read_limit = (
            PREVIEW_LIMIT + 1
            if supported_limit is None
            else max(16, supported_limit + 1)
        )
        stat, payload = self._read_file_snapshot(root, relative, read_limit)
        metadata = inspect_supported_file(target.name, payload, stat.st_size)
        if metadata is not None:
            return self._binary_preview(relative, target, stat, metadata)
        truncated = len(payload) > PREVIEW_LIMIT or stat.st_size > PREVIEW_LIMIT
        preview = payload[:PREVIEW_LIMIT]
        binary = b"\x00" in preview
        content: str | None = None
        encoding: str | None = None
        if not binary:
            try:
                decoder = codecs.getincrementaldecoder("utf-8")("strict")
                content = decoder.decode(preview, final=not truncated)
                encoding = "utf-8"
            except UnicodeDecodeError:
                binary = True
        return WorkspaceFilePreviewOut(
            path=relative,
            name=target.name,
            size=stat.st_size,
            updatedAt=stat.st_mtime_ns // 1_000_000,
            encoding=encoding,
            content=content,
            binary=binary,
            truncated=truncated,
            previewKind="binary" if binary else "text",
            mimeType="text/plain;charset=utf-8" if not binary else None,
            mediaAvailable=False,
            renderAvailable=False,
            editable=not binary and not truncated,
            itemCount=None,
            itemCountKind=None,
        )

    @staticmethod
    def _binary_preview(
        relative: str,
        target: Path,
        stat: os.stat_result,
        metadata: PreviewMetadata,
    ) -> WorkspaceFilePreviewOut:
        return WorkspaceFilePreviewOut(
            path=relative,
            name=target.name,
            size=stat.st_size,
            updatedAt=stat.st_mtime_ns // 1_000_000,
            encoding=None,
            content=None,
            binary=True,
            truncated=False,
            previewKind=metadata.kind,
            mimeType=metadata.mime_type,
            mediaAvailable=metadata.media_available,
            renderAvailable=metadata.render_available,
            editable=False,
            itemCount=metadata.item_count,
            itemCountKind=metadata.item_count_kind,
        )

    def _create_sync(
        self,
        root: Path,
        relative: str,
        target: Path,
        request: WorkspaceFileCreateIn,
    ) -> WorkspaceEntryOut:
        if target.exists() and not request.overwrite:
            raise ApiError(409, "workspace_file_exists", "目标路径已存在。")
        if request.kind == "directory":
            if target.exists() and not target.is_dir():
                raise ApiError(409, "workspace_file_exists", "目标路径已存在。")
            target.mkdir(exist_ok=request.overwrite)
        else:
            if target.exists() and target.is_dir():
                raise ApiError(409, "workspace_file_exists", "目标路径已存在目录。")
            payload = (request.content or "").encode("utf-8")
            self._assert_write_size(payload)
            self._atomic_write(target, payload, overwrite=request.overwrite)
        return self._entry_from_path(root, relative, target)

    def _update_sync(
        self,
        root: Path,
        relative: str,
        target: Path,
        destination: tuple[str, Path] | None,
        request: WorkspaceFileUpdateIn,
    ) -> WorkspaceEntryOut:
        if destination is not None:
            _destination_relative, destination_path = destination
            if destination_path != target and destination_path.exists():
                raise ApiError(409, "workspace_file_exists", "新路径已存在。")
        if request.expected_sha256 is not None:
            if not target.is_file():
                raise ApiError(400, "workspace_not_file", "目录不支持内容版本校验。")
            actual_sha256 = self._sha256(target)
            if actual_sha256 != request.expected_sha256.lower():
                raise ApiError(
                    409,
                    "workspace_file_conflict",
                    "文件已发生变化，请刷新后重试。",
                )
        if request.content is not None:
            if not target.is_file():
                raise ApiError(400, "workspace_not_file", "只能更新普通文件内容。")
            payload = request.content.encode("utf-8")
            self._assert_write_size(payload)
            self._atomic_write(target, payload, overwrite=True)
        result_relative, result_path = relative, target
        if destination is not None:
            result_relative, result_path = destination
            if result_path == target:
                return self._entry_from_path(root, result_relative, result_path)
            os.rename(target, result_path)
            self._fsync_directory(target.parent)
            if result_path.parent != target.parent:
                self._fsync_directory(result_path.parent)
        return self._entry_from_path(root, result_relative, result_path)

    def _delete_sync(self, target: Path) -> None:
        try:
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()
            self._fsync_directory(target.parent)
        except OSError as error:
            if error.errno in {errno.ENOTEMPTY, errno.EEXIST}:
                raise ApiError(
                    409,
                    "workspace_directory_not_empty",
                    "目录非空，不能直接删除。",
                ) from error
            self._raise_os_error(error)

    def _entry_from_path(
        self, root: Path, relative: str, target: Path
    ) -> WorkspaceEntryOut:
        stat = target.stat()
        return WorkspaceEntryOut(
            path=relative,
            name=target.name,
            kind="directory" if target.is_dir() else "file",
            size=0 if target.is_dir() else stat.st_size,
            updatedAt=stat.st_mtime_ns // 1_000_000,
        )

    @staticmethod
    def _entry_out(
        root: Path,
        target: Path,
        kind: WorkspaceEntryKind,
        stat: os.stat_result,
    ) -> WorkspaceEntryOut:
        return WorkspaceEntryOut(
            path=target.relative_to(root).as_posix(),
            name=target.name,
            kind=kind,
            size=0 if kind == "directory" else stat.st_size,
            updatedAt=stat.st_mtime_ns // 1_000_000,
        )

    def _assert_not_data_dir(self, target: Path) -> None:
        data_dir = self._store.data_dir.resolve()
        try:
            if os.path.commonpath((str(data_dir), str(target))) == str(data_dir):
                raise ApiError(
                    403,
                    "protected_path_denied",
                    "不允许访问 Uikana 业务数据目录。",
                )
        except ValueError as error:
            raise ApiError(403, "path_escape_denied", "工作区路径越界。") from error

    @staticmethod
    def _assert_not_protected(parts: list[str]) -> None:
        lowered = [part.casefold() for part in parts]
        if any(part in PROTECTED_COMPONENTS for part in lowered) or any(
            lowered[index : index + 2] == [".git", "hooks"]
            for index in range(max(0, len(lowered) - 1))
        ):
            raise ApiError(
                403,
                "protected_path_denied",
                "该路径受保护，不能通过工作区文件 API 访问。",
            )

    @staticmethod
    def _assert_contained(root: Path, target: Path) -> None:
        try:
            if os.path.commonpath((str(root), str(target))) != str(root):
                raise ApiError(403, "path_escape_denied", "工作区路径越界。")
        except ValueError as error:
            raise ApiError(403, "path_escape_denied", "工作区路径越界。") from error

    @staticmethod
    def _assert_write_size(payload: bytes) -> None:
        if len(payload) > WRITE_LIMIT:
            raise ApiError(
                413,
                "workspace_file_too_large",
                "文件内容超过 1 MiB 限制。",
            )

    @staticmethod
    def _assert_regular_file(target: Path) -> None:
        if not target.is_file():
            raise ApiError(400, "workspace_not_file", "只能预览普通文件。")

    @staticmethod
    def _payload_read_limit(name: str) -> int:
        limit = preview_payload_limit(name)
        return 16 if limit is None or limit == 0 else limit + 1

    def _read_file_snapshot(
        self,
        root: Path,
        relative: str,
        read_limit: int,
    ) -> tuple[os.stat_result, bytes]:
        parts = relative.split("/")
        descriptor_flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0)
        directory_flags = (
            descriptor_flags
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        file_flags = descriptor_flags | getattr(os, "O_NOFOLLOW", 0)
        opened: list[int] = []
        try:
            current = os.open(root, directory_flags)
            opened.append(current)
            for part in parts[:-1]:
                current = os.open(part, directory_flags, dir_fd=current)
                opened.append(current)
            file_descriptor = os.open(parts[-1], file_flags, dir_fd=current)
            opened.append(file_descriptor)
            file_stat = os.fstat(file_descriptor)
            if not stat_module.S_ISREG(file_stat.st_mode):
                raise ApiError(400, "workspace_not_file", "只能预览普通文件。")
            payload = bytearray()
            while len(payload) < read_limit:
                chunk = os.read(
                    file_descriptor, min(64 * 1024, read_limit - len(payload))
                )
                if not chunk:
                    break
                payload.extend(chunk)
            return file_stat, bytes(payload)
        except ApiError:
            raise
        except OSError as error:
            if error.errno in {errno.ELOOP, errno.EMLINK}:
                raise ApiError(
                    403,
                    "path_symlink_denied",
                    "不允许通过符号链接访问工作区文件。",
                ) from error
            self._raise_os_error(error)
        finally:
            for descriptor in reversed(opened):
                os.close(descriptor)

    @staticmethod
    def _sha256(target: Path) -> str:
        digest = hashlib.sha256()
        with target.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _atomic_write(target: Path, payload: bytes, *, overwrite: bool) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if overwrite:
                os.replace(temporary, target)
            else:
                try:
                    os.link(temporary, target)
                except FileExistsError as error:
                    raise ApiError(
                        409, "workspace_file_exists", "目标路径已存在。"
                    ) from error
                temporary.unlink()
            WorkspaceFileService._fsync_directory(target.parent)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        descriptor = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    async def _run_io(self, operation: Callable[[], T]) -> T:
        try:
            return await asyncio.to_thread(operation)
        except ApiError:
            raise
        except OSError as error:
            self._raise_os_error(error)

    @staticmethod
    def _raise_os_error(error: OSError) -> NoReturn:
        if isinstance(error, PermissionError) or error.errno in {
            errno.EACCES,
            errno.EPERM,
        }:
            raise ApiError(
                403,
                "workspace_tcc_permission_denied",
                "macOS 未授权访问该工作区，请在系统设置中允许访问后重试。",
            ) from error
        if error.errno == errno.ENOENT:
            raise ApiError(
                404, "workspace_file_not_found", "工作区文件不存在。"
            ) from error
        raise ApiError(
            500,
            "workspace_file_operation_failed",
            "工作区文件操作失败。",
        ) from error
