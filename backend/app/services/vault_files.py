import hashlib
import io
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote
from uuid import uuid4

from PIL import Image, UnidentifiedImageError

from app.errors import ApiError
from app.schemas.vault import VaultEntry, VaultLinkOut, VaultNote

NOTE_LIMIT = 2 * 1024 * 1024
IMAGE_LIMIT = 10 * 1024 * 1024
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
_IMAGE_TYPES = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
    "GIF": ("gif", "image/gif"),
    "WEBP": ("webp", "image/webp"),
}


def vault_parts(path: str, *, root: bool = False) -> tuple[str, ...]:
    if root and path == "":
        return ()
    parts = tuple(path.split("/"))
    if (
        len(path) > 4096
        or len(parts) > 64
        or "\\" in path
        or any(
            not part
            or part.startswith(".")
            or len(part.encode("utf-8", "surrogatepass")) > 255
            or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in part)
            for part in parts
        )
    ):
        raise ApiError(422, "vault_path_invalid", "路径须位于笔记库内，且为可见条目。")
    return parts


def _note_parts(path: str) -> tuple[str, ...]:
    parts = vault_parts(path)
    if not parts[-1].lower().endswith(".md"):
        raise ApiError(422, "vault_note_invalid", "请选择 Markdown 笔记。")
    return parts


@contextmanager
def open_directory(path: Path) -> Iterator[int]:
    """从文件系统根逐段打开，避免检查后通过链接进入其他目录。"""
    fd = os.open(path.anchor, _DIRECTORY_FLAGS)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


def _read(fd: int, name: str, limit: int) -> bytes:
    with os.fdopen(os.open(name, _FILE_FLAGS, dir_fd=fd), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ApiError(422, "vault_file_invalid", "笔记库仅接受普通文件。")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ApiError(413, "vault_file_too_large", "文件超过笔记库的读取大小限制。")
    return data


def _revision(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify_revision(fd: int, name: str, expected: str) -> int:
    if _revision(_read(fd, name, NOTE_LIMIT)) != expected:
        raise ApiError(
            409, "vault_note_conflict", "磁盘上的笔记已改动，请重新读取后合并。"
        )
    return stat.S_IMODE(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)


def _atomic_write(fd: int, name: str, data: bytes, revision: str | None = None) -> None:
    temporary = f".uikana-{uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        with os.fdopen(os.open(temporary, flags, 0o600, dir_fd=fd), "wb") as target:
            target.write(data)
            target.flush()
            if revision is not None:
                os.fchmod(target.fileno(), _verify_revision(fd, name, revision))
            os.fsync(target.fileno())
        if revision is None:
            os.link(
                temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False
            )
        else:
            _verify_revision(fd, name, revision)
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


def _image_type(data: bytes) -> tuple[str, str]:
    try:
        with Image.open(io.BytesIO(data), formats=list(_IMAGE_TYPES)) as image:
            if image.width * image.height > 25_000_000:
                raise ValueError("image size")
            result = _IMAGE_TYPES[image.format or ""]
            image.verify()
            return result
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        KeyError,
        Image.DecompressionBombError,
    ):
        raise ApiError(
            415, "vault_media_invalid", "仅支持有效的 PNG、JPEG、GIF 和 WebP 图片。"
        ) from None


class VaultFiles:
    def __init__(self, path: Path, identity: tuple[int, int], inbox: str) -> None:
        self.path = path
        self.identity = identity
        self.inbox = inbox

    @contextmanager
    def _directory(self, parts: tuple[str, ...], create: bool = False) -> Iterator[int]:
        try:
            with open_directory(self.path) as root:
                info = os.fstat(root)
                if (info.st_dev, info.st_ino) != self.identity:
                    raise ApiError(
                        409, "vault_root_changed", "笔记库目录已更换，请重新选择。"
                    )
                fd = os.dup(root)
                try:
                    for part in parts:
                        if create:
                            try:
                                os.mkdir(part, dir_fd=fd)
                            except FileExistsError:
                                pass
                        next_fd = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
                        os.close(fd)
                        fd = next_fd
                    yield fd
                finally:
                    os.close(fd)
        except FileNotFoundError:
            raise ApiError(404, "vault_entry_missing", "笔记库条目不存在。") from None
        except FileExistsError:
            raise ApiError(409, "vault_entry_exists", "同名条目已存在。") from None
        except OSError:
            raise ApiError(
                409,
                "vault_path_unavailable",
                "无法访问此笔记库条目，请检查目录权限和链接。",
            ) from None

    def check_root(self) -> None:
        with self._directory(()):
            pass

    def tree(self, path: str) -> list[VaultEntry]:
        parts = vault_parts(path, root=True)
        with self._directory(parts) as fd, os.scandir(fd) as entries:
            children: list[VaultEntry] = []
            for entry in entries:
                if entry.name.startswith(".") or "\\" in entry.name:
                    continue
                directory = entry.is_dir(follow_symlinks=False)
                if not directory and not (
                    entry.name.lower().endswith(".md")
                    and entry.is_file(follow_symlinks=False)
                ):
                    continue
                children.append(
                    VaultEntry(
                        path="/".join((*parts, entry.name)),
                        name=entry.name,
                        kind="directory" if directory else "note",
                    )
                )
                if len(children) > 5000:
                    raise ApiError(
                        413,
                        "vault_directory_too_large",
                        "此目录条目较多，请在 Obsidian 中分组。",
                    )
        return sorted(
            children, key=lambda item: (item.kind != "directory", item.name.casefold())
        )

    def read_note(self, path: str) -> VaultNote:
        parts = _note_parts(path)
        with self._directory(parts[:-1]) as fd:
            data = _read(fd, parts[-1], NOTE_LIMIT)
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(
                415, "vault_note_encoding", "此笔记使用的编码不是 UTF-8。"
            ) from None
        return VaultNote(path=path, content=content, revision=_revision(data))

    def save_note(self, path: str, content: str, revision: str) -> VaultNote:
        parts = _note_parts(path)
        data = content.encode("utf-8")
        if len(data) > NOTE_LIMIT:
            raise ApiError(413, "vault_file_too_large", "Markdown 笔记最多 2 MiB。")
        with self._directory(parts[:-1]) as fd:
            _atomic_write(fd, parts[-1], data, revision)
        return VaultNote(path=path, content=content, revision=_revision(data))

    def create_note(self, directory: str | None) -> VaultNote:
        parts = vault_parts(self.inbox if directory is None else directory, root=True)
        with self._directory(parts, create=directory is None) as fd:
            for index in range(1, 1001):
                name = "未命名.md" if index == 1 else f"未命名 {index}.md"
                try:
                    _atomic_write(fd, name, b"")
                except FileExistsError:
                    continue
                return VaultNote(
                    path="/".join((*parts, name)), content="", revision=_revision(b"")
                )
        raise ApiError(409, "vault_name_unavailable", "收件箱中有过多未命名笔记。")

    def create_directory(self, path: str) -> None:
        parts = vault_parts(path)
        with self._directory(parts[:-1]) as fd:
            os.mkdir(parts[-1], dir_fd=fd)

    def rename_note(self, path: str, name: str, revision: str) -> VaultNote:
        parts = _note_parts(path)
        name = name if name.lower().endswith(".md") else f"{name}.md"
        if len(_note_parts(name)) != 1:
            raise ApiError(422, "vault_name_invalid", "请输入单个笔记名称。")
        with self._directory(parts[:-1]) as fd:
            _verify_revision(fd, parts[-1], revision)
            if parts[-1] != name:
                os.link(
                    parts[-1], name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False
                )
                try:
                    os.unlink(parts[-1], dir_fd=fd)
                except OSError:
                    os.unlink(name, dir_fd=fd)
                    raise
        return self.read_note("/".join((*parts[:-1], name)))

    def trash(self, path: str, revision: str) -> None:
        parts = _note_parts(path)
        with (
            self._directory(parts[:-1]) as fd,
            self._directory((".trash",), create=True) as trash,
        ):
            _verify_revision(fd, parts[-1], revision)
            target = f"{uuid4().hex}-{parts[-1]}"
            if len(target.encode("utf-8")) > 255:
                target = f"{uuid4().hex}.md"
            os.rename(parts[-1], target, src_dir_fd=fd, dst_dir_fd=trash)

    def focus_exists(self, path: str, kind: str) -> bool:
        try:
            if kind == "directory":
                with self._directory(vault_parts(path, root=True)):
                    return True
            parts = _note_parts(path)
            with self._directory(parts[:-1]) as fd:
                info = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
                return stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        except ApiError:
            return False

    def resolve_link(self, start: str, link: str) -> VaultLinkOut:
        target, _, fragment = unquote(link.split("|", 1)[0]).partition("#")
        start_parts = _note_parts(start)
        if not target:
            return VaultLinkOut(
                paths=[start] if self.focus_exists(start, "note") else [],
                fragment=fragment,
            )
        if not target.lower().endswith(".md"):
            target += ".md"
        parts = _note_parts(target)
        for candidate in ("/".join((*start_parts[:-1], *parts)), target):
            if self.focus_exists(candidate, "note"):
                return VaultLinkOut(paths=[candidate], fragment=fragment)
        if len(parts) > 1:
            return VaultLinkOut(paths=[], fragment=fragment)
        matches = [
            entry.path
            for entry in self._walk_notes()
            if entry.name.casefold() == target.casefold()
        ]
        return VaultLinkOut(paths=matches[:30], fragment=fragment)

    def _walk_notes(self) -> Iterator[VaultEntry]:
        pending = [""]
        visited = 0
        while pending:
            try:
                entries = self.tree(pending.pop())
            except ApiError as error:
                if error.status_code != 404:
                    raise
                continue
            for entry in entries:
                visited += 1
                if visited > 25_000:
                    raise ApiError(
                        413, "vault_search_limit", "库较大，请使用带目录的双链。"
                    )
                if entry.kind == "directory":
                    pending.append(entry.path)
                else:
                    yield entry

    def save_media(self, note_path: str, data: bytes) -> str:
        parts = _note_parts(note_path)
        if not self.focus_exists(note_path, "note"):
            raise ApiError(404, "vault_entry_missing", "请先打开现有笔记。")
        extension, _ = _image_type(data)
        directory = (*parts[:-1], "attachments")
        name = f"image-{uuid4().hex[:16]}.{extension}"
        with self._directory(directory, create=True) as fd:
            _atomic_write(fd, name, data)
        return "/".join((*directory, name))

    def read_media(self, note_path: str, source: str) -> tuple[bytes, str]:
        note = _note_parts(note_path)
        parts = vault_parts(unquote(source))
        for candidate in ((*note[:-1], *parts), parts):
            try:
                with self._directory(candidate[:-1]) as fd:
                    data = _read(fd, candidate[-1], IMAGE_LIMIT)
                return data, _image_type(data)[1]
            except ApiError as error:
                if error.status_code != 404:
                    raise
        raise ApiError(404, "vault_media_missing", "图片不存在。")
