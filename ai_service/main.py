import asyncio
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse

from dependencies import get_chat_graph, get_gateway
from errors import OrchestrationError
from graphs.chat import ChatGraph
from llm.openai_compatible import OpenAICompatibleGateway
from schemas import (
    ChatStreamInternalIn,
    ModelsListInternalIn,
    ModelsListInternalOut,
)
from sse import encode_sse

app = FastAPI(title="Uikana AI Service", docs_url=None, redoc_url=None)


@app.post("/internal/v1/models/list", response_model=ModelsListInternalOut)
async def list_models(
    request: ModelsListInternalIn,
    gateway: OpenAICompatibleGateway = Depends(get_gateway),
) -> ModelsListInternalOut:
    try:
        models = await gateway.list_models(
            api_key=request.api_key.get_secret_value(),
            base_url=request.base_url,
        )
    except OrchestrationError as error:
        raise HTTPException(
            status_code=502,
            detail={"code": error.code, "message": str(error)},
        ) from error
    return ModelsListInternalOut(models=models)


@app.post("/internal/v1/chat/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamInternalIn,
    graph: ChatGraph = Depends(get_chat_graph),
) -> StreamingResponse:
    async def stream_events() -> AsyncIterator[bytes]:
        yield encode_sse("message", {"role": "assistant"})
        try:
            async for delta in graph.stream(request):
                yield encode_sse("delta", {"delta": delta})
        except asyncio.CancelledError:
            yield encode_sse("abort", {})
            return
        except OrchestrationError as error:
            yield encode_sse(
                "error",
                {"code": error.code, "message": str(error)},
            )
            return
        yield encode_sse("done", {})

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
