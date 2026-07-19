from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response, status

from app.dependencies import get_rag_service
from app.errors import ApiError
from app.schemas.rag import (
    RagLocalModelDownloadIn,
    RagReindexIn,
    RagSettingsIn,
    RagSettingsOut,
    RagSourceCreateIn,
    RagSourceOut,
    RagSourcePageOut,
    RagStatusOut,
    RagTaskOut,
    RagTaskPageOut,
)
from app.services.rag import RagService

router = APIRouter(prefix="/api/v1/rag", tags=["rag"])


@router.get("/settings", response_model=RagSettingsOut)
async def get_rag_settings(
    service: RagService = Depends(get_rag_service),
) -> RagSettingsOut:
    return await service.get_settings()


@router.put("/settings", response_model=RagSettingsOut)
async def update_rag_settings(
    request: RagSettingsIn,
    service: RagService = Depends(get_rag_service),
) -> RagSettingsOut:
    return await service.update_settings(request)


@router.get("/status", response_model=RagStatusOut)
async def get_rag_status(
    service: RagService = Depends(get_rag_service),
) -> RagStatusOut:
    return await service.status()


@router.get("/sources", response_model=RagSourcePageOut)
async def list_rag_sources(
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    source_status: Literal["pending", "indexed", "failed", "deleted"] | None = Query(
        default=None,
        alias="status",
    ),
    service: RagService = Depends(get_rag_service),
) -> RagSourcePageOut:
    return await service.list_sources(
        cursor=cursor,
        limit=limit,
        status=source_status,
    )


@router.post("/sources", response_model=RagSourceOut, status_code=201)
async def create_rag_source(
    request: RagSourceCreateIn,
    service: RagService = Depends(get_rag_service),
) -> RagSourceOut:
    return await service.create_source(request)


@router.delete("/sources/{sourceId}", status_code=204)
async def delete_rag_source(
    source_id: Annotated[str, Path(alias="sourceId")],
    service: RagService = Depends(get_rag_service),
) -> Response:
    await service.delete_source(source_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/reindex", response_model=RagTaskOut, status_code=202)
async def reindex_rag(
    request: RagReindexIn,
    service: RagService = Depends(get_rag_service),
) -> RagTaskOut:
    return await service.reindex(request)


@router.get("/tasks", response_model=RagTaskPageOut)
async def list_rag_tasks(
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    task_status: (
        Literal[
            "queued",
            "running",
            "succeeded",
            "failed",
            "cancelled",
            "interrupted",
        ]
        | None
    ) = Query(default=None, alias="status"),
    kind: Literal["index", "rebuild", "repair", "local_model_download"] | None = None,
    service: RagService = Depends(get_rag_service),
) -> RagTaskPageOut:
    return await service.list_tasks(
        cursor=cursor,
        limit=limit,
        status=task_status,
        kind=kind,
    )


@router.get("/tasks/{taskId}", response_model=RagTaskOut)
async def get_rag_task(
    task_id: Annotated[str, Path(alias="taskId")],
    service: RagService = Depends(get_rag_service),
) -> RagTaskOut:
    return await service.get_task(task_id)


@router.post("/tasks/{taskId}/cancel", response_model=RagTaskOut)
async def cancel_rag_task(
    task_id: Annotated[str, Path(alias="taskId")],
    service: RagService = Depends(get_rag_service),
) -> RagTaskOut:
    return await service.cancel_task(task_id)


@router.post(
    "/embedding/local-model/download",
    response_model=RagTaskOut,
    status_code=202,
)
async def download_local_embedding_model(
    _request: RagLocalModelDownloadIn,
) -> RagTaskOut:
    raise ApiError(
        409,
        "rag_local_model_unavailable",
        "当前版本没有已验证的本地 Embedding 模型。",
    )
