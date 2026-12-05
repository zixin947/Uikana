import asyncio
import hashlib
import mimetypes
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from app.errors import ApiError
from app.schemas.attachments import (
    AttachmentCreateIn,
    AttachmentDetailOut,
    AttachmentOut,
    TextAttachmentCreateIn,
)
from app.store import JsonObject, LocalStore, now_ms

ATTACHMENTS_INDEX = "attachments/index.json"
MAX_ATTACHMENT_BYTES = 100 * 1024
SUPPORTED_EXTENSIONS = {
    ".c",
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
    ".kts",
    ".less",
    ".md",
    ".markdown",
    ".php",
    ".py",
    ".rb",
    ".rs",
    ".sass",
    ".scss",
    ".sh",
    ".sql",
    ".swift",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".vue",
    ".xml",
    ".yaml",
    ".yml",
    ".zsh",
}


class AttachmentsService:
    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def create_attachment(
        self, request: AttachmentCreateIn | TextAttachmentCreateIn
    ) -> AttachmentOut:
        name = request.name.replace("\r", " ").replace("\n", " ").strip()
        if not name:
            raise ApiError(400, "invalid_attachment_name", "附件名称不能为空。")

        if isinstance(request, TextAttachmentCreateIn):
            source = Path(name)
            try:
                content_bytes = request.content.encode("utf-8")
            except UnicodeEncodeError:
                raise ApiError(
                    400, "invalid_attachment_encoding", "文件不是有效的 UTF-8 文本。"
                ) from None
            if not content_bytes:
                raise ApiError(400, "empty_attachment", "不能上传空文件。")
            if len(content_bytes) > MAX_ATTACHMENT_BYTES:
                raise ApiError(400, "attachment_too_large", "文件不能超过 100 KB。")
        else:
            source = Path(request.path).expanduser()
            content_bytes = await asyncio.to_thread(
                self._read_and_validate_file, source, request.size
            )
        try:
            content = content_bytes.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ApiError(
                400, "invalid_attachment_encoding", "文件不是有效的 UTF-8 文本。"
            ) from error
        if "\x00" in content:
            raise ApiError(
                400, "invalid_attachment_encoding", "文件不是有效的文本文件。"
            )

        attachment_id = uuid4()
        created_at = now_ms()
        record: JsonObject = {
            "id": str(attachment_id),
            "conversation_id": request.conversation_id,
            "name": name,
            "size": len(content_bytes),
            "mime_type": request.mime_type or _guess_mime_type(source),
            "content_sha256": hashlib.sha256(content_bytes).hexdigest(),
            "content_relative_path": str(
                self._store.attachment_content_path(attachment_id).relative_to(
                    self._store.root.resolve()
                )
            ),
            "created_at": created_at,
            "deleted_at": None,
        }
        async with self._store.transaction():
            records = self._store.read_items(ATTACHMENTS_INDEX)
            self._store.write_attachment_content(attachment_id, content)
            records.append(record)
            self._store.write_items(ATTACHMENTS_INDEX, records)
        return AttachmentOut(
            id=attachment_id, name=name, size=len(content_bytes), createdAt=created_at
        )

    async def get_attachment(self, attachment_id: UUID) -> AttachmentDetailOut:
        async with self._store.transaction():
            record = self._require_record(attachment_id)
            return self._detail(record)

    async def delete_attachment(self, attachment_id: UUID) -> None:
        async with self._store.transaction():
            records = self._store.read_items(ATTACHMENTS_INDEX)
            record = self._require_record(attachment_id, records)
            record["deleted_at"] = now_ms()
            self._store.write_items(ATTACHMENTS_INDEX, records)

    async def get_attachment_contents(
        self, attachment_ids: list[UUID], *, conversation_id: str | None
    ) -> list[AttachmentDetailOut]:
        async with self._store.transaction():
            records = self._store.read_items(ATTACHMENTS_INDEX)
            active = {
                item.get("id"): item
                for item in records
                if item.get("deleted_at") is None
                and item.get("conversation_id") == conversation_id
            }
            missing = [str(item) for item in attachment_ids if str(item) not in active]
            if missing:
                raise ApiError(
                    404,
                    "attachment_not_found",
                    "附件不存在。",
                    {"attachmentIds": missing},
                )
            return [self._detail(active[str(item)]) for item in attachment_ids]

    def _require_record(
        self, attachment_id: UUID, records: list[JsonObject] | None = None
    ) -> JsonObject:
        record = next(
            (
                item
                for item in (records or self._store.read_items(ATTACHMENTS_INDEX))
                if item.get("id") == str(attachment_id)
                and item.get("deleted_at") is None
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "attachment_not_found", "附件不存在。")
        return record

    def _detail(self, record: JsonObject) -> AttachmentDetailOut:
        attachment_id = UUID(cast(str, record["id"]))
        return AttachmentDetailOut(
            id=attachment_id,
            name=cast(str, record["name"]),
            size=cast(int, record["size"]),
            mimeType=cast(str, record["mime_type"]),
            content=self._store.read_attachment_content(attachment_id),
            createdAt=cast(int, record["created_at"]),
        )

    @staticmethod
    def _read_and_validate_file(path: Path, expected_size: int) -> bytes:
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise ApiError(400, "unsupported_attachment_type", "暂不支持该文件类型。")
        try:
            file_stat = path.stat()
        except OSError as error:
            raise ApiError(
                400, "attachment_read_failed", "无法读取附件文件。"
            ) from error
        if not path.is_file():
            raise ApiError(400, "invalid_attachment_path", "请选择一个文件。")
        if file_stat.st_size == 0:
            raise ApiError(400, "empty_attachment", "不能上传空文件。")
        if file_stat.st_size > MAX_ATTACHMENT_BYTES:
            raise ApiError(400, "attachment_too_large", "文件不能超过 100 KB。")
        if file_stat.st_size != expected_size:
            raise ApiError(400, "attachment_size_mismatch", "文件大小与选择时不一致。")
        try:
            content = path.read_bytes()
        except OSError as error:
            raise ApiError(
                400, "attachment_read_failed", "无法读取附件文件。"
            ) from error
        if len(content) != expected_size:
            raise ApiError(400, "attachment_size_mismatch", "文件大小与选择时不一致。")
        return content


def _guess_mime_type(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "text/plain"
