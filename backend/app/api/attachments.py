from uuid import UUID

from fastapi import APIRouter, Depends

from app.dependencies import get_store
from app.schemas.attachments import (
    AttachmentCreateIn,
    AttachmentDetailOut,
    AttachmentOut,
    DeleteOut,
    TextAttachmentCreateIn,
)
from app.services.attachments import AttachmentsService
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/attachments", tags=["attachments"])


@router.post("", response_model=AttachmentOut)
async def create_attachment(
    request: AttachmentCreateIn | TextAttachmentCreateIn,
    store: LocalStore = Depends(get_store),
) -> AttachmentOut:
    return await AttachmentsService(store).create_attachment(request)


@router.get("/{attachment_id}", response_model=AttachmentDetailOut)
async def get_attachment(
    attachment_id: UUID,
    store: LocalStore = Depends(get_store),
) -> AttachmentDetailOut:
    return await AttachmentsService(store).get_attachment(attachment_id)


@router.delete("/{attachment_id}", response_model=DeleteOut)
async def delete_attachment(
    attachment_id: UUID,
    store: LocalStore = Depends(get_store),
) -> DeleteOut:
    await AttachmentsService(store).delete_attachment(attachment_id)
    return DeleteOut()
