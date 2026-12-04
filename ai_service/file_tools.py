import errno
import hashlib
import os
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any
from uuid import uuid4

from errors import OrchestrationError

MAX_TEXT_FILE_BYTES = 1024 * 1024
_PROTECTED_COMPONENTS = frozenset({".ssh", ".gnupg", ".data"})
_RECOVERY_HINT = (
    "请重新选择工作区，或在 macOS 系统设置中为 Uikana、终端或 Python "
    "运行进程授予对应目录访问权限。"
)


class WorkspaceFileError(OrchestrationError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.detail = detail or {}


@dataclass(repr=False)
class FileMutationPlan:
    workspace: str
    relative_path: str
    target: Path
    before_exists: bool
    before_content: str | None
    before_sha256: str | None
    before_size: int
    after_content: str
    after_sha256: str
    after_size: int
    replacements: int | None


class WorkspaceFileTools:
    def __init__(
        self,
        *,
        max_file_bytes: int = MAX_TEXT_FILE_BYTES,
        protected_roots: tuple[str, ...] | None = None,
    ) -> None:
        self.max_file_bytes = max_file_bytes
        self.runtime_owner = f"{Path(sys.executable).name} (pid {os.getpid()})"
        roots = (
            self._default_protected_roots()
            if protected_roots is None
            else protected_roots
        )
        self._protected_roots = tuple(os.path.realpath(path) for path in roots)

    def read_file(self, workspace_path: str, relative_path: str) -> dict[str, Any]:
        workspace = self._canonical_workspace(workspace_path)
        target = self._resolve_target(workspace, relative_path, must_exist=True)
        content = self._read_text(target, workspace)
        return {
            "ok": True,
            "path": relative_path,
            "content": content,
            "size": len(content.encode("utf-8")),
        }

    def read_project_configuration(
        self,
        workspace_path: str,
        relative_path: str,
        *,
        limit: int,
        workspace_identity: str | None = None,
    ) -> str | None:
        workspace = self._canonical_workspace(workspace_path)
        parts = PurePath(relative_path).parts
        self._ensure_contained(
            os.path.abspath(os.path.join(workspace, *parts)), workspace
        )
        directories: list[int] = []
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            directories.append(os.open(workspace, flags))
            if workspace_identity is not None:
                info = os.fstat(directories[0])
                opened_identity = hashlib.sha256(
                    f"{workspace}\0{info.st_dev}\0{info.st_ino}".encode()
                ).hexdigest()
                if opened_identity != workspace_identity:
                    raise WorkspaceFileError(
                        "agent_team_scope_conflict", "目标项目身份已变化。"
                    )
            for component in parts[:-1]:
                directories.append(os.open(component, flags, dir_fd=directories[-1]))
            fd = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directories[-1],
            )
            with os.fdopen(fd, "rb") as file:
                before = os.fstat(fd)
                if workspace_identity is not None and before.st_nlink != 1:
                    raise WorkspaceFileError(
                        "path_escape_denied", "委派读取不接受硬链接文件。"
                    )
                if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
                    raise WorkspaceFileError(
                        "project_checks_invalid", "项目验收声明格式无效。"
                    )
                content = file.read(limit + 1)
                current = os.stat(
                    os.path.join(workspace, *parts), follow_symlinks=False
                )
                signatures = {
                    (
                        info.st_dev,
                        info.st_ino,
                        info.st_size,
                        info.st_mtime_ns,
                        info.st_ctime_ns,
                    )
                    for info in (before, os.fstat(fd), current)
                }
                if len(content) > limit or len(signatures) != 1:
                    raise WorkspaceFileError(
                        "project_checks_invalid", "项目验收声明在读取时发生变化。"
                    )
                return content.decode("utf-8")
        except FileNotFoundError:
            return None
        except UnicodeDecodeError:
            raise WorkspaceFileError(
                "project_checks_invalid", "项目验收声明必须为 UTF-8。"
            ) from None
        except OSError as error:
            raise self._map_os_error(error, workspace) from None
        finally:
            for directory in reversed(directories):
                os.close(directory)

    def capture_delegated_text(
        self,
        workspace_path: str,
        relative_path: str,
        *,
        limit: int | None = None,
        workspace_identity: str,
    ) -> tuple[Path, str | None]:
        workspace = self._canonical_workspace(workspace_path)
        target = self._resolve_target(workspace, relative_path, must_exist=False)
        content = self.read_project_configuration(
            workspace,
            relative_path,
            limit=min(limit or self.max_file_bytes, self.max_file_bytes),
            workspace_identity=workspace_identity,
        )
        if content is not None and "\x00" in content:
            raise WorkspaceFileError("not_text_file", "委派文件必须是 UTF-8 文本。")
        return target, content

    def write_file(
        self,
        workspace_path: str,
        relative_path: str,
        content: str,
    ) -> dict[str, Any]:
        return self.apply_mutation(
            self.prepare_write(workspace_path, relative_path, content)
        )

    def edit_file(
        self,
        workspace_path: str,
        relative_path: str,
        old_text: str,
        new_text: str,
    ) -> dict[str, Any]:
        return self.apply_mutation(
            self.prepare_edit(
                workspace_path,
                relative_path,
                old_text,
                new_text,
            )
        )

    def prepare_write(
        self,
        workspace_path: str,
        relative_path: str,
        content: str,
    ) -> FileMutationPlan:
        workspace = self._canonical_workspace(workspace_path)
        target = self._resolve_target(workspace, relative_path, must_exist=False)
        before_content = self._read_text(target, workspace) if target.exists() else None
        after = self._validate_text_content(content)
        return self._mutation_plan(
            workspace,
            relative_path,
            target,
            before_content,
            content,
            after,
            replacements=None,
        )

    def prepare_edit(
        self,
        workspace_path: str,
        relative_path: str,
        old_text: str,
        new_text: str,
    ) -> FileMutationPlan:
        if not old_text:
            raise WorkspaceFileError(
                "invalid_edit_request",
                "oldText 必须是非空字符串。",
            )
        workspace = self._canonical_workspace(workspace_path)
        target = self._resolve_target(workspace, relative_path, must_exist=True)
        before_content = self._read_text(target, workspace)
        matches = before_content.count(old_text)
        if matches != 1:
            raise WorkspaceFileError(
                "edit_match_not_unique",
                "oldText 必须在文件中恰好匹配一次。",
                detail={"matchCount": matches},
            )
        updated = before_content.replace(old_text, new_text, 1)
        encoded = self._validate_text_content(updated)
        return self._mutation_plan(
            workspace,
            relative_path,
            target,
            before_content,
            updated,
            encoded,
            replacements=1,
        )

    def apply_mutation(self, plan: FileMutationPlan) -> dict[str, Any]:
        workspace = self._canonical_workspace(plan.workspace)
        target = self._resolve_target(
            workspace,
            plan.relative_path,
            must_exist=plan.before_exists,
        )
        if target != plan.target:
            raise WorkspaceFileError(
                "file_change_conflict",
                "文件路径在写入前发生变化。",
            )
        if plan.before_exists:
            current = self._read_text(target, workspace)
            current_encoded = current.encode("utf-8")
            if (
                hashlib.sha256(current_encoded).hexdigest() != plan.before_sha256
                or len(current_encoded) != plan.before_size
            ):
                raise WorkspaceFileError(
                    "file_change_conflict",
                    "文件在写入前已被外部修改。",
                )
        elif target.exists():
            raise WorkspaceFileError(
                "file_change_conflict",
                "目标文件在写入前已由其他操作创建。",
            )

        encoded = plan.after_content.encode("utf-8")
        self._atomic_write(target, encoded, workspace)
        captured = self._read_text(target, workspace).encode("utf-8")
        if (
            hashlib.sha256(captured).hexdigest() != plan.after_sha256
            or len(captured) != plan.after_size
        ):
            raise WorkspaceFileError(
                "file_change_capture_failed",
                "写入后的文件快照校验失败。",
            )
        result: dict[str, Any] = {
            "ok": True,
            "path": plan.relative_path,
            "size": plan.after_size,
            "sha256": plan.after_sha256,
        }
        if plan.replacements is not None:
            result["replacements"] = plan.replacements
        return result

    @staticmethod
    def _mutation_plan(
        workspace: str,
        relative_path: str,
        target: Path,
        before_content: str | None,
        after_content: str,
        after_encoded: bytes,
        *,
        replacements: int | None,
    ) -> FileMutationPlan:
        before_encoded = (
            before_content.encode("utf-8") if before_content is not None else None
        )
        return FileMutationPlan(
            workspace=workspace,
            relative_path=relative_path,
            target=target,
            before_exists=before_content is not None,
            before_content=before_content,
            before_sha256=(
                hashlib.sha256(before_encoded).hexdigest()
                if before_encoded is not None
                else None
            ),
            before_size=len(before_encoded) if before_encoded is not None else 0,
            after_content=after_content,
            after_sha256=hashlib.sha256(after_encoded).hexdigest(),
            after_size=len(after_encoded),
            replacements=replacements,
        )

    def check_read_access(self, workspace_path: str) -> None:
        workspace = self._canonical_workspace(workspace_path)
        try:
            with os.scandir(workspace) as entries:
                next(entries, None)
        except OSError as error:
            raise self._map_os_error(error, workspace) from error

    def check_write_access(self, workspace_path: str) -> None:
        workspace = self._canonical_workspace(workspace_path)
        file_descriptor: int | None = None
        probe_path = os.path.join(workspace, f".uikana-preflight-{uuid4().hex}.tmp")
        try:
            file_descriptor = os.open(
                probe_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            os.write(file_descriptor, b"uikana-preflight")
            os.fsync(file_descriptor)
            os.close(file_descriptor)
            file_descriptor = None
            os.unlink(probe_path)
            self._fsync_directory(workspace)
        except OSError as error:
            if file_descriptor is not None:
                os.close(file_descriptor)
            try:
                os.unlink(probe_path)
            except OSError:
                pass
            raise self._map_os_error(error, workspace) from error

    def _canonical_workspace(self, workspace_path: str) -> str:
        candidate = os.path.expanduser(workspace_path)
        try:
            canonical = os.path.realpath(candidate)
            if not os.path.exists(canonical):
                raise WorkspaceFileError(
                    "workspace_missing",
                    "工作区不存在，请重新选择目录。",
                )
            if not os.path.isdir(canonical):
                raise WorkspaceFileError(
                    "workspace_missing",
                    "工作区路径不是目录，请重新选择。",
                )
            self._ensure_not_protected(canonical, canonical)
            return canonical
        except WorkspaceFileError:
            raise
        except OSError as error:
            raise self._map_os_error(error, candidate) from error

    def _resolve_target(
        self,
        workspace: str,
        relative_path: str,
        *,
        must_exist: bool,
    ) -> Path:
        if not relative_path or os.path.isabs(relative_path):
            raise WorkspaceFileError(
                "path_escape_denied",
                "文件路径必须是工作区内的相对路径。",
            )
        parts = PurePath(relative_path).parts
        if any(part in {"", ".", ".."} for part in parts):
            raise WorkspaceFileError(
                "path_escape_denied",
                "文件路径不能包含空段、当前目录或上级目录。",
            )
        lowered = tuple(part.casefold() for part in parts)
        if any(part in _PROTECTED_COMPONENTS for part in lowered) or self._is_git_hook(
            lowered
        ):
            raise WorkspaceFileError(
                "path_escape_denied",
                "该敏感路径不允许由文件工具访问。",
            )

        lexical_target = os.path.abspath(os.path.join(workspace, *parts))
        self._ensure_contained(lexical_target, workspace)
        parent = os.path.realpath(os.path.dirname(lexical_target))
        self._ensure_contained(parent, workspace)
        self._ensure_not_protected(parent, workspace)
        if not os.path.isdir(parent):
            raise WorkspaceFileError(
                "path_not_found",
                "目标文件的父目录不存在。",
            )

        target = Path(lexical_target)
        try:
            exists = target.exists()
            if exists:
                canonical_target = os.path.realpath(target)
                self._ensure_contained(canonical_target, workspace)
                self._ensure_not_protected(canonical_target, workspace)
                if target.is_symlink():
                    raise WorkspaceFileError(
                        "path_escape_denied",
                        "不允许通过符号链接访问文件。",
                    )
                if not target.is_file():
                    raise WorkspaceFileError(
                        "not_text_file",
                        "目标必须是普通文本文件。",
                    )
            elif must_exist:
                raise WorkspaceFileError("path_not_found", "目标文件不存在。")
        except WorkspaceFileError:
            raise
        except OSError as error:
            raise self._map_os_error(error, workspace) from error
        return target

    def _read_text(self, target: Path, workspace: str) -> str:
        try:
            size = target.stat().st_size
            if size > self.max_file_bytes:
                raise WorkspaceFileError(
                    "file_too_large",
                    "文本文件超过 1 MiB 限制。",
                    detail={"size": size, "limit": self.max_file_bytes},
                )
            data = target.read_bytes()
        except WorkspaceFileError:
            raise
        except OSError as error:
            raise self._map_os_error(error, workspace) from error
        if len(data) > self.max_file_bytes:
            raise WorkspaceFileError(
                "file_too_large",
                "文本文件超过 1 MiB 限制。",
                detail={"size": len(data), "limit": self.max_file_bytes},
            )
        if b"\x00" in data:
            raise WorkspaceFileError("binary_file_denied", "不允许读取二进制文件。")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise WorkspaceFileError(
                "binary_file_denied",
                "文件不是有效的 UTF-8 文本。",
            ) from error

    def _validate_text_content(self, content: str) -> bytes:
        if "\x00" in content:
            raise WorkspaceFileError("binary_file_denied", "不允许写入二进制内容。")
        encoded = content.encode("utf-8")
        if len(encoded) > self.max_file_bytes:
            raise WorkspaceFileError(
                "file_too_large",
                "文本内容超过 1 MiB 限制。",
                detail={"size": len(encoded), "limit": self.max_file_bytes},
            )
        return encoded

    def _atomic_write(self, target: Path, content: bytes, workspace: str) -> None:
        temporary_path: str | None = None
        try:
            file_descriptor, temporary_path = tempfile.mkstemp(
                prefix=f".{target.name}.",
                suffix=".tmp",
                dir=target.parent,
            )
            with os.fdopen(file_descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, target)
            temporary_path = None
            self._fsync_directory(str(target.parent))
        except OSError as error:
            raise self._map_os_error(error, workspace) from error
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass

    def _ensure_not_protected(self, target: str, workspace: str) -> None:
        for protected_root in self._protected_roots:
            if self._is_contained(target, protected_root):
                raise WorkspaceFileError(
                    "path_escape_denied",
                    "Uikana 业务数据目录不允许由 Agent 文件工具访问。",
                )
        self._ensure_contained(target, workspace)

    @staticmethod
    def _ensure_contained(target: str, root: str) -> None:
        if not WorkspaceFileTools._is_contained(target, root):
            raise WorkspaceFileError(
                "path_escape_denied",
                "文件路径越过了已绑定工作区边界。",
            )

    @staticmethod
    def _is_contained(target: str, root: str) -> bool:
        try:
            return os.path.commonpath((target, root)) == root
        except ValueError:
            return False

    @staticmethod
    def _is_git_hook(parts: tuple[str, ...]) -> bool:
        return any(
            parts[index : index + 2] == (".git", "hooks")
            for index in range(max(0, len(parts) - 1))
        )

    def _map_os_error(self, error: OSError, workspace: str) -> WorkspaceFileError:
        if isinstance(error, PermissionError) or error.errno in {
            errno.EPERM,
            errno.EACCES,
        }:
            return WorkspaceFileError(
                "workspace_tcc_permission_denied",
                "macOS 拒绝了工作区文件访问。",
                detail={
                    "workspacePath": workspace,
                    "runtimeOwner": self.runtime_owner,
                    "recoveryHint": _RECOVERY_HINT,
                },
            )
        return WorkspaceFileError("file_operation_failed", "工作区文件操作失败。")

    @staticmethod
    def _fsync_directory(path: str) -> None:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _default_protected_roots() -> tuple[str, ...]:
        return (
            str(Path.home() / "Library" / "Application Support" / "Uikana"),
            str(Path.home() / ".uikana"),
        )
