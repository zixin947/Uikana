from uuid import UUID

from fastapi import APIRouter, Depends

from app.dependencies import get_store
from app.services.project_teams import (
    ProjectCheckIn,
    ProjectMergeIn,
    ProjectTeamIn,
    ProjectTeams,
    ProjectUpdateIn,
)
from app.store import JsonObject, LocalStore

router = APIRouter(prefix="/api/v1/project-teams", tags=["project-teams"])


@router.get("")
async def list_teams(store: LocalStore = Depends(get_store)) -> list[JsonObject]:
    return await ProjectTeams(store).list_teams()


@router.get("/projects")
async def list_projects(store: LocalStore = Depends(get_store)) -> list[JsonObject]:
    return await ProjectTeams(store).accessible_projects()


@router.post("")
async def create_team(
    request: ProjectTeamIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await ProjectTeams(store).create(request)


@router.get("/by-conversation/{conversation_id}")
async def current_worktree(
    conversation_id: str, store: LocalStore = Depends(get_store)
) -> JsonObject | None:
    return ProjectTeams(store).current(conversation_id)


@router.get("/worktrees/{task_id}")
async def inspect_worktree(
    task_id: UUID, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await ProjectTeams(store).inspect(str(task_id))


@router.post("/worktrees/{task_id}/check")
async def verify_worktree(
    task_id: UUID, request: ProjectCheckIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await ProjectTeams(store).verify(str(task_id), request)


@router.post("/worktrees/{task_id}/merge")
async def merge_worktree(
    task_id: UUID, request: ProjectMergeIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await ProjectTeams(store).merge(str(task_id), request)


@router.post("/worktrees/{task_id}/update")
async def update_worktree(
    task_id: UUID, request: ProjectUpdateIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await ProjectTeams(store).update(str(task_id), request)


@router.delete("/worktrees/{task_id}")
async def remove_worktree(
    task_id: UUID, discard: bool = False, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await ProjectTeams(store).remove(str(task_id), discard=discard)
