from fastapi import APIRouter, Depends, Query

from app.dependencies import get_store
from app.schemas.workspace_git import GitDiffOut, GitMutationIn, GitStatusOut
from app.services.workspace_git import WorkspaceGit
from app.store import LocalStore

router = APIRouter(
    prefix="/api/v1/conversations/{conversation_id}/workspace/git",
    tags=["workspace-git"],
)


@router.get("", response_model=GitStatusOut)
async def status(
    conversation_id: str, store: LocalStore = Depends(get_store)
) -> GitStatusOut:
    return await WorkspaceGit(store, conversation_id).status()


@router.get("/diff", response_model=GitDiffOut)
async def diff(
    conversation_id: str,
    path: str = Query(min_length=1, max_length=4096),
    staged: bool = False,
    store: LocalStore = Depends(get_store),
) -> GitDiffOut:
    return await WorkspaceGit(store, conversation_id).diff(path, staged)


@router.post("", response_model=GitStatusOut)
async def mutate(
    conversation_id: str, request: GitMutationIn, store: LocalStore = Depends(get_store)
) -> GitStatusOut:
    return await WorkspaceGit(store, conversation_id).mutate(request)
