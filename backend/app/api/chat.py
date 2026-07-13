import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
from app.dependencies import get_ai_service_client, get_settings_service
from app.errors import ApiError
from app.schemas.chat import ChatStreamIn
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.attachments import AttachmentsService
from app.services.keychain import KeychainError
from app.services.settings import SettingsService
from app.sse import encode_sse

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@router.post("/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamIn,
    settings_service: SettingsService = Depends(get_settings_service),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    session: AsyncSession = Depends(get_db_session),
) -> StreamingResponse:
    async def stream_events() -> AsyncIterator[bytes]:
        try:
            settings, api_key = await asyncio.gather(
                settings_service.load_file(),
                settings_service.get_api_key(),
            )
            if not api_key:
                yield encode_sse("message", {"role": "assistant"})
                yield encode_sse(
                    "error",
                    {"code": "api_key_required", "message": "请先保存 API Key。"},
                )
                return

            messages = [message.model_dump() for message in request.messages]
            if request.attachment_ids:
                attachment_context = await build_attachment_context(
                    AttachmentsService(session),
                    request.attachment_ids,
                )
                messages = append_context_to_last_user_message(
                    messages, attachment_context
                )

            payload = {
                "apiKey": api_key,
                "baseUrl": settings.base_url,
                "model": settings.model,
                "temperature": settings.temperature,
                "messages": messages,
            }
            async for chunk in ai_client.stream_chat(payload):
                yield chunk
        except asyncio.CancelledError:
            raise
        except KeychainError as error:
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {"code": "settings_storage_error", "message": str(error)},
            )
        except AiServiceError as error:
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {"code": "ai_service_error", "message": str(error)},
            )
        except ApiError as error:
            yield encode_sse("message", {"role": "assistant"})
            yield encode_sse(
                "error",
                {"code": error.code, "message": error.message, "detail": error.detail},
            )

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def build_attachment_context(
    service: AttachmentsService,
    attachment_ids: list[UUID],
) -> str:
    attachment_details = await service.get_attachment_contents(attachment_ids)
    file_contexts = [
        "\n".join(
            [
                f"--- BEGIN LOCAL FILE: {attachment.name} ---",
                attachment.content,
                f"--- END LOCAL FILE: {attachment.name} ---",
            ]
        )
        for attachment in attachment_details
    ]
    return "\n".join(
        [
            "以下内容来自用户主动添加的本地文件快照，请基于它回答问题：",
            *file_contexts,
        ]
    )


def append_context_to_last_user_message(
    messages: list[dict[str, str]],
    attachment_context: str,
) -> list[dict[str, str]]:
    updated_messages = [dict(message) for message in messages]
    for index in range(len(updated_messages) - 1, -1, -1):
        if updated_messages[index].get("role") == "user":
            updated_messages[index]["content"] = "\n".join(
                [updated_messages[index]["content"], "", attachment_context]
            )
            return updated_messages

    updated_messages[-1]["content"] = "\n".join(
        [updated_messages[-1]["content"], "", attachment_context]
    )
    return updated_messages
