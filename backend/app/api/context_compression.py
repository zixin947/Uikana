from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status

from app.dependencies import get_context_compression_service
from app.schemas.context_compression import (
    ContextCompressionActiveIn,
    ContextCompressionCreateIn,
    ContextCompressionDetailOut,
    ContextCompressionOut,
    ContextCompressionPageOut,
    ContextCompressionSettingsIn,
    ContextCompressionSettingsOut,
)
from app.services.context_compression import ContextCompressionService

router = APIRouter(tags=["context-compression"])


@router.get(
    "/api/v1/conversations/{conversationId}/context-compression-settings",
    response_model=ContextCompressionSettingsOut,
)
async def get_context_compression_settings(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    service: ContextCompressionService = Depends(get_context_compression_service),
) -> ContextCompressionSettingsOut:
    return await service.get_settings(conversation_id)


@router.put(
    "/api/v1/conversations/{conversationId}/context-compression-settings",
    response_model=ContextCompressionSettingsOut,
)
async def update_context_compression_settings(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: ContextCompressionSettingsIn,
    service: ContextCompressionService = Depends(get_context_compression_service),
) -> ContextCompressionSettingsOut:
    return await service.update_settings(conversation_id, request)


@router.post(
    "/api/v1/conversations/{conversationId}/context-compressions",
    response_model=ContextCompressionOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_context_compression(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: ContextCompressionCreateIn,
    service: ContextCompressionService = Depends(get_context_compression_service),
) -> ContextCompressionOut:
    return await service.create_manual(conversation_id, request)


@router.get(
    "/api/v1/conversations/{conversationId}/context-compressions",
    response_model=ContextCompressionPageOut,
)
async def list_context_compressions(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    cursor: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    service: ContextCompressionService = Depends(get_context_compression_service),
) -> ContextCompressionPageOut:
    return await service.list_compressions(
        conversation_id,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/api/v1/conversations/{conversationId}/context-compressions/{compressionId}",
    response_model=ContextCompressionDetailOut,
)
async def get_context_compression(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    compression_id: Annotated[str, Path(alias="compressionId")],
    service: ContextCompressionService = Depends(get_context_compression_service),
) -> ContextCompressionDetailOut:
    return await service.get_compression(conversation_id, compression_id)


@router.put(
    "/api/v1/conversations/{conversationId}/context-compressions/active",
    response_model=ContextCompressionSettingsOut,
)
async def set_active_context_compression(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: ContextCompressionActiveIn,
    service: ContextCompressionService = Depends(get_context_compression_service),
) -> ContextCompressionSettingsOut:
    return await service.set_active(conversation_id, request)
