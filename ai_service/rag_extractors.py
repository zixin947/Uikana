"""RAG 来源发现、文档抽取与稳定切块。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from docx import Document
from pathspec import GitIgnoreSpec
from pypdf import PdfReader

from schemas import ChunkerInternalIn, RagLimitsInternalIn

SourceScope = Literal["workspace", "global"]
SourceKind = Literal["text", "markdown", "code", "pdf", "docx"]

TEXT_EXTENSIONS = {".txt", ".text"}
MARKDOWN_EXTENSIONS = {".md", ".markdown", ".mdx"}
CODE_EXTENSIONS = {
    ".bash",
    ".c",
    ".cc",
    ".cpp",
    ".cs",
    ".css",
    ".go",
    ".h",
    ".hpp",
    ".html",
    ".java",
    ".js",
    ".json",
    ".jsx",
    ".kt",
    ".less",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".scss",
    ".sh",
    ".sql",
    ".swift",
    ".toml",
    ".ts",
    ".tsx",
    ".vue",
    ".xml",
    ".yaml",
    ".yml",
    ".zsh",
}
FORCED_DIRECTORIES = {
    ".cache",
    ".git",
    ".hg",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".svn",
    ".venv",
    "__pycache__",
    "build",
    "coverage",
    "dist",
    "node_modules",
    "out",
    "target",
    "venv",
}
SECRET_SUFFIXES = {".key", ".p12", ".pem", ".pfx"}
SECRET_NAMES = {
    ".npmrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "service-account.json",
    "service_account.json",
}


class RagContentError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RagSourceDocument:
    source_id: str
    scope: SourceScope
    display_name: str
    relative_path: str | None
    media_type: str
    kind: SourceKind
    path: Path = field(repr=False)
    canonical_root: Path = field(repr=False)
    secure_relative_path: str
    root_device: int = field(repr=False)
    root_inode: int = field(repr=False)


@dataclass(frozen=True)
class ExtractedSection:
    text: str
    page: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    section: str | None = None


@dataclass(frozen=True)
class ExtractedDocument:
    source: RagSourceDocument
    content_sha256: str
    size: int
    sections: tuple[ExtractedSection, ...]


@dataclass(frozen=True)
class RagChunk:
    chunk_id: str
    generation_id: str
    source_id: str
    source_scope: SourceScope
    display_name: str
    relative_path: str | None
    content_sha256: str
    text: str
    page: int | None
    line_start: int | None
    line_end: int | None
    section: str | None


@dataclass(frozen=True)
class _IgnoreRuleSet:
    base: PurePosixPath
    spec: GitIgnoreSpec


def discover_workspace_sources(
    workspace_id: str,
    workspace_path: str,
    limits: RagLimitsInternalIn,
) -> list[RagSourceDocument]:
    root = Path(workspace_path)
    canonical = Path(os.path.realpath(root))
    if canonical != root.absolute() or not canonical.is_dir():
        raise RagContentError(
            "rag_workspace_out_of_bounds",
            "工作区路径无效或已发生符号链接跳转。",
        )

    sources: list[RagSourceDocument] = []
    rules_by_directory: dict[Path, tuple[_IgnoreRuleSet, ...]] = {canonical: ()}
    try:
        root_status = canonical.stat(follow_symlinks=False)
        if not stat.S_ISDIR(root_status.st_mode):
            raise OSError("workspace root is not a directory")
        for current_raw, directory_names, file_names in os.walk(
            canonical,
            topdown=True,
            followlinks=False,
        ):
            current = Path(current_raw)
            inherited = rules_by_directory.get(current, ())
            current_rules = inherited + _load_ignore_rules(canonical, current)
            rules_by_directory[current] = current_rules

            accepted_directories: list[str] = []
            for name in sorted(directory_names):
                candidate = current / name
                relative = candidate.relative_to(canonical).as_posix()
                if _forced_directory(relative) or candidate.is_symlink():
                    continue
                if not _is_contained(canonical, candidate):
                    continue
                if _is_gitignored(relative, True, current_rules):
                    continue
                accepted_directories.append(name)
                rules_by_directory[candidate] = current_rules
            directory_names[:] = accepted_directories

            for name in sorted(file_names):
                candidate = current / name
                relative = candidate.relative_to(canonical).as_posix()
                kind = source_kind(candidate)
                if kind is None or _forced_file(name):
                    continue
                if candidate.is_symlink() or not _is_contained(canonical, candidate):
                    continue
                if _is_gitignored(relative, False, current_rules):
                    continue
                mode = candidate.stat(follow_symlinks=False).st_mode
                if not stat.S_ISREG(mode):
                    continue
                sources.append(
                    RagSourceDocument(
                        source_id=_workspace_source_id(workspace_id, relative),
                        scope="workspace",
                        display_name=name,
                        relative_path=relative,
                        media_type=media_type_for_kind(kind),
                        kind=kind,
                        path=candidate,
                        canonical_root=canonical,
                        secure_relative_path=relative,
                        root_device=root_status.st_dev,
                        root_inode=root_status.st_ino,
                    )
                )
                if len(sources) > limits.max_files:
                    raise RagContentError(
                        "rag_scale_limit_exceeded",
                        "工作区可索引文件数量超过上限。",
                    )
    except PermissionError as error:
        raise RagContentError(
            "workspace_tcc_permission_denied",
            "无法读取工作区，请在系统设置中授予访问权限。",
        ) from error
    except OSError as error:
        raise RagContentError(
            "workspace_unavailable",
            "工作区当前不可用。",
        ) from error
    return sources


def source_kind(path: Path) -> SourceKind | None:
    suffix = path.suffix.lower()
    if suffix in TEXT_EXTENSIONS:
        return "text"
    if suffix in MARKDOWN_EXTENSIONS:
        return "markdown"
    if suffix in CODE_EXTENSIONS:
        return "code"
    if suffix == ".pdf":
        return "pdf"
    if suffix == ".docx":
        return "docx"
    return None


def media_type_for_kind(kind: SourceKind) -> str:
    return {
        "text": "text/plain",
        "markdown": "text/markdown",
        "code": "text/plain",
        "pdf": "application/pdf",
        "docx": (
            "application/vnd.openxmlformats-officedocument." "wordprocessingml.document"
        ),
    }[kind]


def extract_document(
    source: RagSourceDocument,
    limits: RagLimitsInternalIn,
) -> ExtractedDocument:
    content, size = _read_source_content(source, limits)

    digest = hashlib.sha256(content).hexdigest()
    if source.kind in {"text", "markdown", "code"}:
        sections = _extract_text(content)
    elif source.kind == "pdf":
        sections = _extract_pdf(content)
    else:
        sections = _extract_docx(content)
    return ExtractedDocument(source, digest, size, tuple(sections))


def hash_document_source(
    source: RagSourceDocument,
    limits: RagLimitsInternalIn,
) -> tuple[str, int]:
    """恢复时只复核内容，不重复执行文档解析。"""
    content, size = _read_source_content(source, limits)
    return hashlib.sha256(content).hexdigest(), size


def _read_source_content(
    source: RagSourceDocument,
    limits: RagLimitsInternalIn,
) -> tuple[bytes, int]:
    maximum = (
        limits.max_document_bytes
        if source.kind in {"pdf", "docx"}
        else limits.max_text_bytes
    )
    try:
        content, size = _read_anchored_file(source, maximum)
    except RagContentError:
        raise
    except PermissionError as error:
        raise RagContentError(
            "workspace_tcc_permission_denied",
            "无法读取知识来源，请检查系统访问权限。",
        ) from error
    except OSError as error:
        raise RagContentError(
            "workspace_unavailable",
            "知识来源当前不可用。",
        ) from error
    return content, size


def _read_anchored_file(
    source: RagSourceDocument,
    maximum: int,
) -> tuple[bytes, int]:
    relative = PurePosixPath(source.secure_relative_path)
    if (
        not source.secure_relative_path
        or relative.is_absolute()
        or any(part in {"", ".", ".."} for part in relative.parts)
    ):
        raise RagContentError(
            "workspace_unavailable",
            "知识来源当前不可用。",
        )

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    file_flags = os.O_RDONLY | os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        directory_flags |= os.O_CLOEXEC
        file_flags |= os.O_CLOEXEC

    directory_fd = os.open(source.canonical_root, directory_flags)
    file_fd: int | None = None
    try:
        root_status = os.fstat(directory_fd)
        if (
            root_status.st_dev != source.root_device
            or root_status.st_ino != source.root_inode
            or not stat.S_ISDIR(root_status.st_mode)
        ):
            raise RagContentError(
                "workspace_unavailable",
                "知识来源当前不可用。",
            )
        for component in relative.parts[:-1]:
            next_fd = os.open(
                component,
                directory_flags,
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(
            relative.parts[-1],
            file_flags,
            dir_fd=directory_fd,
        )
        initial = os.fstat(file_fd)
        if not stat.S_ISREG(initial.st_mode):
            raise RagContentError(
                "workspace_unavailable",
                "知识来源当前不可用。",
            )
        if initial.st_size > maximum:
            raise RagContentError(
                "rag_source_too_large",
                "知识来源超过允许的文件大小上限。",
            )
        content = _read_file_descriptor(file_fd, maximum)
        final = os.fstat(file_fd)
        if (
            len(content) != initial.st_size
            or final.st_size != initial.st_size
            or final.st_mtime_ns != initial.st_mtime_ns
            or final.st_ctime_ns != initial.st_ctime_ns
        ):
            raise RagContentError(
                "workspace_unavailable",
                "知识来源读取期间发生变化。",
            )
        return content, initial.st_size
    finally:
        if file_fd is not None:
            os.close(file_fd)
        os.close(directory_fd)


def _read_file_descriptor(descriptor: int, maximum: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(descriptor, min(1024 * 1024, maximum + 1 - total))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
        if total > maximum:
            raise RagContentError(
                "rag_source_too_large",
                "知识来源超过允许的文件大小上限。",
            )


def chunk_document(
    document: ExtractedDocument,
    generation_id: str,
    chunker: ChunkerInternalIn,
) -> list[RagChunk]:
    chunks: list[RagChunk] = []
    for section_index, section in enumerate(document.sections):
        for window_index, text in enumerate(
            _chunk_text(section.text, chunker.target_chars, chunker.overlap_chars)
        ):
            identity = json.dumps(
                [
                    document.source.source_id,
                    document.content_sha256,
                    section.page,
                    section.line_start,
                    section.line_end,
                    section.section,
                    section_index,
                    window_index,
                    hashlib.sha256(text.encode("utf-8")).hexdigest(),
                ],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            chunk_id = "chunk_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
            chunks.append(
                RagChunk(
                    chunk_id=chunk_id,
                    generation_id=generation_id,
                    source_id=document.source.source_id,
                    source_scope=document.source.scope,
                    display_name=document.source.display_name,
                    relative_path=document.source.relative_path,
                    content_sha256=document.content_sha256,
                    text=text,
                    page=section.page,
                    line_start=section.line_start,
                    line_end=section.line_end,
                    section=section.section,
                )
            )
    return chunks


def _extract_text(content: bytes) -> list[ExtractedSection]:
    if b"\x00" in content:
        raise RagContentError("rag_unsupported_source", "知识来源不是 UTF-8 文本。")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise RagContentError(
            "rag_unsupported_source",
            "知识来源不是完整 UTF-8 文本。",
        ) from error

    lines = text.splitlines()
    sections: list[ExtractedSection] = []
    start: int | None = None
    buffer: list[str] = []
    for number, line in enumerate(lines, start=1):
        if line.strip():
            if start is None:
                start = number
            buffer.append(line)
            continue
        if buffer and start is not None:
            sections.append(
                ExtractedSection(
                    "\n".join(buffer), line_start=start, line_end=number - 1
                )
            )
            start = None
            buffer = []
    if buffer and start is not None:
        sections.append(
            ExtractedSection("\n".join(buffer), line_start=start, line_end=len(lines))
        )
    return sections


def _extract_pdf(content: bytes) -> list[ExtractedSection]:
    try:
        reader = PdfReader(io.BytesIO(content), strict=False)
        sections = []
        for page_number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                sections.append(ExtractedSection(text=text, page=page_number))
        return sections
    except Exception as error:
        raise RagContentError(
            "rag_unsupported_source",
            "PDF 无法安全解析或没有可索引文本。",
        ) from error


def _extract_docx(content: bytes) -> list[ExtractedSection]:
    try:
        document = Document(io.BytesIO(content))
        sections: list[ExtractedSection] = []
        for index, paragraph in enumerate(document.paragraphs, start=1):
            text = paragraph.text.strip()
            if text:
                sections.append(ExtractedSection(text=text, section=f"段落 {index}"))
        for table_index, table in enumerate(document.tables, start=1):
            for row_index, row in enumerate(table.rows, start=1):
                text = "\t".join(cell.text.strip() for cell in row.cells).strip()
                if text:
                    sections.append(
                        ExtractedSection(
                            text=text,
                            section=f"表格 {table_index} 行 {row_index}",
                        )
                    )
        return sections
    except Exception as error:
        raise RagContentError(
            "rag_unsupported_source",
            "DOCX 无法安全解析。",
        ) from error


def _chunk_text(text: str, target: int, overlap: int) -> list[str]:
    normalized = text.strip()
    if not normalized:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(start + target, len(normalized))
        if end < len(normalized):
            minimum = start + target // 2
            candidates = [
                normalized.rfind("\n\n", minimum, end),
                normalized.rfind("\n", minimum, end),
                normalized.rfind("。", minimum, end),
                normalized.rfind(". ", minimum, end),
            ]
            boundary = max(candidates)
            if boundary >= minimum:
                end = boundary + 1
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(normalized):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _load_ignore_rules(root: Path, directory: Path) -> tuple[_IgnoreRuleSet, ...]:
    ignore_file = directory / ".gitignore"
    try:
        if not ignore_file.is_file() or ignore_file.is_symlink():
            return ()
        lines = ignore_file.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return ()
    return (
        _IgnoreRuleSet(
            base=PurePosixPath(directory.relative_to(root).as_posix()),
            spec=GitIgnoreSpec.from_lines(lines),
        ),
    )


def _is_gitignored(
    relative: str,
    is_directory: bool,
    rules: tuple[_IgnoreRuleSet, ...],
) -> bool:
    candidate = PurePosixPath(relative)
    ignored = False
    for rule_set in rules:
        try:
            local = candidate.relative_to(rule_set.base).as_posix()
        except ValueError:
            continue
        if is_directory:
            local += "/"
        result = rule_set.spec.check_file(local)
        if result.include is not None:
            ignored = result.include
    return ignored


def _forced_directory(relative: str) -> bool:
    return any(
        part.lower() in FORCED_DIRECTORIES for part in PurePosixPath(relative).parts
    )


def _forced_file(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered == ".env"
        or lowered.startswith(".env.")
        or lowered in SECRET_NAMES
        or lowered.startswith("id_rsa")
        or lowered.startswith("id_ed25519")
        or Path(lowered).suffix in SECRET_SUFFIXES
        or "credential" in lowered
        or "private_key" in lowered
    )


def _is_contained(root: Path, candidate: Path) -> bool:
    try:
        return os.path.commonpath((str(root), os.path.realpath(candidate))) == str(root)
    except ValueError:
        return False


def _workspace_source_id(workspace_id: str, relative: str) -> str:
    value = f"{workspace_id}\0{relative}".encode()
    return "src_ws_" + hashlib.sha256(value).hexdigest()[:32]
