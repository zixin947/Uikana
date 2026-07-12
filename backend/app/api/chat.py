import asyncio
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.dependencies import get_ai_service_client, get_settings_service
from app.schemas.chat import ChatStreamIn
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.keychain import KeychainError
from app.services.settings import SettingsService
from app.sse import encode_sse

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@router.post("/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamIn,
    settings_service: SettingsService = Depends(get_settings_service),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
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

            payload = {
                "apiKey": api_key,
                "baseUrl": settings.base_url,
                "model": settings.model,
                "temperature": settings.temperature,
                "messages": [message.model_dump() for message in request.messages],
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

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
