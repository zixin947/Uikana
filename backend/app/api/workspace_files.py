from fastapi import APIRouter, Depends, Query, Request, Response

from app.dependencies import get_store
from app.errors import ApiError
from app.schemas.conversations import DeleteOut
from app.schemas.workspace_files import (
    WorkspaceEntryOut,
    WorkspaceFileCreateIn,
    WorkspaceFilePreviewOut,
    WorkspaceFileUpdateIn,
    WorkspaceSearchKind,
    WorkspaceSearchOut,
    WorkspaceTreeOut,
)
from app.services.workspace_files import WorkspaceFileService
from app.store import LocalStore

router = APIRouter(
    prefix="/api/v1/conversations/{conversation_id}/workspace",
    tags=["workspace-files"],
)


def get_workspace_file_service(
    store: LocalStore = Depends(get_store),
) -> WorkspaceFileService:
    return WorkspaceFileService(store)


@router.get("/tree", response_model=WorkspaceTreeOut)
async def get_workspace_tree(
    conversation_id: str,
    path: str | None = None,
    depth: int = Query(default=2, ge=0, le=8),
    include_hidden: bool = Query(default=False, alias="includeHidden"),
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> WorkspaceTreeOut:
    return await service.tree(conversation_id, path, depth, include_hidden)


@router.get("/search", response_model=WorkspaceSearchOut)
async def search_workspace(
    conversation_id: str,
    q: str = Query(min_length=1),
    kind: WorkspaceSearchKind = "all",
    limit: int = Query(default=50, ge=1, le=200),
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> WorkspaceSearchOut:
    return await service.search(conversation_id, q, kind, limit)


@router.get("/files/preview", response_model=WorkspaceFilePreviewOut)
async def preview_workspace_file(
    conversation_id: str,
    path: str = Query(min_length=1),
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> WorkspaceFilePreviewOut:
    return await service.preview(conversation_id, path)


@router.get("/files/media", response_class=Response)
async def media_workspace_file(
    conversation_id: str,
    request: Request,
    path: str = Query(min_length=1),
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> Response:
    payload, mime_type = await service.media(conversation_id, path)
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    range_header = request.headers.get("range")
    if range_header is None:
        return Response(payload, media_type=mime_type, headers=headers)
    start, end = _parse_single_range(range_header, len(payload))
    headers["Content-Range"] = f"bytes {start}-{end}/{len(payload)}"
    return Response(
        payload[start : end + 1],
        status_code=206,
        media_type=mime_type,
        headers=headers,
    )


@router.get("/files/render", response_class=Response)
async def render_workspace_file(
    conversation_id: str,
    path: str = Query(min_length=1),
    slide: int | None = Query(default=None),
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> Response:
    rendered = await service.render(conversation_id, path, slide)
    headers = {
        "Content-Type": "text/html;charset=utf-8",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        ),
    }
    if rendered.slide_count is not None:
        headers["X-Uikana-Slide-Count"] = str(rendered.slide_count)
        headers["X-Uikana-Slide-Index"] = (
            str(rendered.slide_index) if rendered.slide_index is not None else "all"
        )
        headers["X-Uikana-Preview-Degraded"] = "true" if rendered.warnings else "false"
        headers["X-Uikana-Preview-Warnings"] = ",".join(rendered.warnings)
    return Response(
        rendered.content,
        headers=headers,
    )


def _parse_single_range(value: str, size: int) -> tuple[int, int]:
    if not value.startswith("bytes=") or "," in value:
        raise ApiError(416, "workspace_preview_invalid", "仅支持单段字节范围请求。")
    raw_start, separator, raw_end = value.removeprefix("bytes=").partition("-")
    if separator != "-":
        raise ApiError(416, "workspace_preview_invalid", "字节范围格式无效。")
    try:
        if not raw_start:
            suffix_length = int(raw_end)
            if suffix_length <= 0:
                raise ValueError
            start = max(0, size - suffix_length)
            end = size - 1
        else:
            start = int(raw_start)
            end = int(raw_end) if raw_end else size - 1
    except ValueError as error:
        raise ApiError(
            416, "workspace_preview_invalid", "字节范围格式无效。"
        ) from error
    if size <= 0 or start < 0 or start >= size or end < start:
        raise ApiError(416, "workspace_preview_invalid", "字节范围超出文件大小。")
    return start, min(end, size - 1)


@router.post("/files", response_model=WorkspaceEntryOut)
async def create_workspace_file(
    conversation_id: str,
    request: WorkspaceFileCreateIn,
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> WorkspaceEntryOut:
    return await service.create(conversation_id, request)


@router.patch("/files", response_model=WorkspaceEntryOut)
async def update_workspace_file(
    conversation_id: str,
    request: WorkspaceFileUpdateIn,
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> WorkspaceEntryOut:
    return await service.update(conversation_id, request)


@router.delete("/files", response_model=DeleteOut)
async def delete_workspace_file(
    conversation_id: str,
    path: str = Query(min_length=1),
    confirm: bool = False,
    service: WorkspaceFileService = Depends(get_workspace_file_service),
) -> DeleteOut:
    await service.delete(conversation_id, path, confirm)
    return DeleteOut()
