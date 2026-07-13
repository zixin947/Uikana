from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
from app.schemas.attachments import (
    AttachmentCreateIn,
    AttachmentDetailOut,
    AttachmentOut,
    DeleteOut,
)
from app.services.attachments import AttachmentsService

router = APIRouter(prefix="/api/v1/attachments", tags=["attachments"])


@router.post("", response_model=AttachmentOut)
async def create_attachment(
    request: AttachmentCreateIn,
    session: AsyncSession = Depends(get_db_session),
) -> AttachmentOut:
    return await AttachmentsService(session).create_attachment(request)


@router.get("/{attachment_id}", response_model=AttachmentDetailOut)
async def get_attachment(
    attachment_id: UUID,
    session: AsyncSession = Depends(get_db_session),
) -> AttachmentDetailOut:
    return await AttachmentsService(session).get_attachment(attachment_id)


@router.delete("/{attachment_id}", response_model=DeleteOut)
async def delete_attachment(
    attachment_id: UUID,
    session: AsyncSession = Depends(get_db_session),
) -> DeleteOut:
    await AttachmentsService(session).delete_attachment(attachment_id)
    return DeleteOut()
