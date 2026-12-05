import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Request, status

from dependencies import get_rag_service
from rag_embeddings import RagEmbeddingError
from rag_service import RagService, RagServiceError
from rag_spike import capabilities as rag_capabilities
from rag_spike import maybe_run_packaged_spike
from rag_vector_store import RagVectorStoreError
from schemas import (
    RagCapabilitiesInternalOut,
    RagIndexTaskInternalIn,
    RagIndexTaskInternalOut,
    RagSearchRequest,
    RagSearchResult,
    RagSourceContentInternalOut,
)

maybe_run_packaged_spike()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logging.getLogger("uvicorn.access").disabled = True
    try:
        yield
    finally:
        await get_rag_service().close()


app = FastAPI(title="Uikana 本地知识索引服务", lifespan=lifespan)


def _rag_http_error(error: RagServiceError) -> HTTPException:
    return HTTPException(
        error.status_code, detail={"code": error.code, "message": str(error)}
    )


@app.get("/internal/v1/rag/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "ai_service", "capability": "rag"}


@app.post("/internal/v1/rag/search", response_model=RagSearchResult)
async def search(
    request: RagSearchRequest,
    rag_service: RagService = Depends(get_rag_service),
) -> RagSearchResult:
    try:
        return await rag_service.search(request)
    except RagServiceError as error:
        raise _rag_http_error(error) from error
    except (RagEmbeddingError, RagVectorStoreError) as error:
        raise HTTPException(
            503, detail={"code": "rag_search_failed", "message": "本地知识检索失败。"}
        ) from error


@app.get(
    "/internal/v1/rag/capabilities",
    response_model=RagCapabilitiesInternalOut,
    response_model_by_alias=True,
)
async def rag_runtime_capabilities() -> RagCapabilitiesInternalOut:
    return rag_capabilities()


@app.put(
    "/internal/v1/rag/sources/{sourceId}/content",
    response_model=RagSourceContentInternalOut,
    response_model_by_alias=True,
)
async def stage_rag_source(
    source_id: Annotated[str, Path(alias="sourceId")],
    request: Request,
    content_sha256: str = Header(alias="X-Uikana-Content-Sha256"),
    media_type: str = Header(alias="X-Uikana-Media-Type"),
    display_name_b64: str = Header(alias="X-Uikana-Display-Name-B64"),
    rag_service: RagService = Depends(get_rag_service),
) -> RagSourceContentInternalOut:
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != (
        "application/octet-stream"
    ):
        raise HTTPException(
            status_code=415,
            detail={
                "code": "rag_unsupported_source",
                "message": "知识来源必须使用二进制流上传。",
            },
        )
    try:
        return await rag_service.stage_source(
            source_id=source_id,
            content_sha256=content_sha256,
            media_type=media_type,
            display_name_b64=display_name_b64,
            body=request.stream(),
        )
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/rag/index-tasks",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_rag_index_task(
    request: RagIndexTaskInternalIn,
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.create_index_task(request)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.get(
    "/internal/v1/rag/index-tasks/{taskId}",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
)
async def get_rag_index_task(
    task_id: Annotated[str, Path(alias="taskId")],
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.get_index_task(task_id)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/rag/index-tasks/{taskId}/resume",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
)
async def resume_rag_index_task(
    task_id: Annotated[str, Path(alias="taskId")],
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.resume_index_task(task_id)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/rag/index-tasks/{taskId}/cancel",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
)
async def cancel_rag_index_task(
    task_id: Annotated[str, Path(alias="taskId")],
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.cancel_index_task(task_id)
    except RagServiceError as error:
        raise _rag_http_error(error) from error
