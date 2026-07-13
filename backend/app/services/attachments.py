import asyncio
import hashlib
import mimetypes
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import RowMapping, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ApiError
from app.models import attachments
from app.schemas.attachments import (
    AttachmentCreateIn,
    AttachmentDetailOut,
    AttachmentOut,
)

max_attachment_bytes = 100 * 1024
supported_extensions = {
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
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_attachment(self, request: AttachmentCreateIn) -> AttachmentOut:
        path = Path(request.path).expanduser()
        name = request.name.replace("\r", " ").replace("\n", " ").strip()
        if not name:
            raise ApiError(400, "invalid_attachment_name", "附件名称不能为空。")

        content_bytes = await asyncio.to_thread(
            self._read_and_validate_file,
            path,
            request.size,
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
        created_at = datetime.now(UTC)
        await self._session.execute(
            insert(attachments).values(
                id=attachment_id,
                conversation_id=request.conversation_id,
                original_path=str(path),
                name=name,
                size=len(content_bytes),
                mime_type=request.mime_type or _guess_mime_type(path),
                content_text=content,
                content_sha256=hashlib.sha256(content_bytes).hexdigest(),
                created_at=created_at,
                deleted_at=None,
            )
        )
        return AttachmentOut(
            id=attachment_id,
            name=name,
            size=len(content_bytes),
            createdAt=_to_epoch_ms(created_at),
        )

    async def get_attachment(self, attachment_id: UUID) -> AttachmentDetailOut:
        row = await self._get_attachment_row(attachment_id)
        return _detail_from_row(row)

    async def delete_attachment(self, attachment_id: UUID) -> None:
        await self._get_attachment_row(attachment_id)
        await self._session.execute(
            update(attachments)
            .where(attachments.c.id == attachment_id)
            .values(deleted_at=datetime.now(UTC))
        )

    async def get_attachment_contents(
        self,
        attachment_ids: list[UUID],
    ) -> list[AttachmentDetailOut]:
        if not attachment_ids:
            return []

        rows = (
            await self._session.execute(
                select(attachments)
                .where(attachments.c.id.in_(attachment_ids))
                .where(attachments.c.deleted_at.is_(None))
            )
        ).all()
        by_id = {row._mapping["id"]: row._mapping for row in rows}
        missing = [
            str(attachment_id)
            for attachment_id in attachment_ids
            if attachment_id not in by_id
        ]
        if missing:
            raise ApiError(
                404,
                "attachment_not_found",
                "附件不存在。",
                {"attachmentIds": missing},
            )
        return [
            _detail_from_row(by_id[attachment_id]) for attachment_id in attachment_ids
        ]

    async def _get_attachment_row(self, attachment_id: UUID) -> RowMapping:
        row = (
            await self._session.execute(
                select(attachments)
                .where(attachments.c.id == attachment_id)
                .where(attachments.c.deleted_at.is_(None))
            )
        ).one_or_none()
        if row is None:
            raise ApiError(404, "attachment_not_found", "附件不存在。")
        return row._mapping

    @staticmethod
    def _read_and_validate_file(path: Path, expected_size: int) -> bytes:
        if not str(path):
            raise ApiError(400, "invalid_attachment_path", "附件路径不能为空。")
        if path.suffix.lower() not in supported_extensions:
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
        if file_stat.st_size > max_attachment_bytes:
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


def _detail_from_row(row: RowMapping) -> AttachmentDetailOut:
    return AttachmentDetailOut(
        id=row["id"],
        name=row["name"],
        size=row["size"],
        mimeType=row["mime_type"],
        content=row["content_text"] or "",
        createdAt=_to_epoch_ms(row["created_at"]),
    )


def _to_epoch_ms(value: datetime) -> int:
    return int(value.timestamp() * 1000)
