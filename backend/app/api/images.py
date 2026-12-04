import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from app.dependencies import get_store
from app.errors import ApiError
from app.services.chat_history import ChatHistoryService
from app.services.images import (
    IMAGE_LIMIT,
    MIME_FORMATS,
    ImageAttachments,
    ImageOut,
    validate_image,
)
from app.store import LocalStore

router = APIRouter(
    prefix="/api/v1/conversations/{conversation_id}/images", tags=["images"]
)


@router.post("", response_model=ImageOut, status_code=201)
async def upload_image(
    conversation_id: str,
    request: Request,
    name: str = Query(min_length=1, max_length=200),
    store: LocalStore = Depends(get_store),
) -> ImageOut:
    mime = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime not in MIME_FORMATS:
        raise ApiError(415, "image_type_unsupported", "请选择 PNG、JPEG 或 WebP 图片。")
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > IMAGE_LIMIT:
            raise ApiError(413, "image_size_invalid", "单张图片不得超过 8 MiB。")
        buffer.extend(chunk)
    body = bytes(buffer)
    dimensions = await asyncio.to_thread(validate_image, body, mime)
    async with store.transaction():
        ChatHistoryService(store)._require_conversation_record(conversation_id)
        return ImageAttachments(store).save(
            conversation_id, name, mime, body, dimensions
        )


@router.get("/{image_id}", response_class=Response)
async def read_image(
    conversation_id: str, image_id: UUID, store: LocalStore = Depends(get_store)
) -> Response:
    async with store.transaction():
        service = ImageAttachments(store)
        history = ChatHistoryService(store)
        history._require_conversation_record(conversation_id)
        (row,) = service.authorize(
            [str(image_id)],
            service.records(),
            conversation_id,
            {
                image
                for ids in history.image_references(conversation_id).values()
                for image in ids
            },
        )
        body = service.body(row)
    return Response(
        body,
        media_type=row["mediaType"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'",
        },
    )
