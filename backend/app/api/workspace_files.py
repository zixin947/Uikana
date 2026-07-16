from fastapi import APIRouter, Depends, Query

from app.dependencies import get_store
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
