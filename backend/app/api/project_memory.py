import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, Response

from app.dependencies import get_store
from app.schemas.project_memory import (
    MemoryFactOut,
    MemoryFactsOut,
    MemoryFactUpdateIn,
)
from app.services.chat_history import ChatHistoryService
from app.services.project_memory import (
    UNGROUPED,
    delete_fact,
    list_facts,
    update_fact,
)
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/project-memory", tags=["project-memory"])


async def _folder(store: LocalStore, project_id: str) -> str | None:
    """项目编号为 ungrouped 时对应未分组会话。"""
    if project_id == UNGROUPED:
        return None
    await ChatHistoryService(store).require_folder(project_id)
    return project_id


@router.get("/{project_id}", response_model=MemoryFactsOut)
async def project_memory(
    project_id: str, store: LocalStore = Depends(get_store)
) -> MemoryFactsOut:
    folder = await _folder(store, project_id)
    return MemoryFactsOut(facts=await asyncio.to_thread(list_facts, store, folder))


@router.put("/{project_id}/{scope}/{name}", response_model=MemoryFactOut)
async def update_memory(
    project_id: str,
    scope: Literal["project", "global"],
    name: str,
    request: MemoryFactUpdateIn,
    store: LocalStore = Depends(get_store),
) -> MemoryFactOut:
    folder = await _folder(store, project_id)
    return await asyncio.to_thread(update_fact, store, folder, scope, name, request)


@router.delete("/{project_id}/{scope}/{name}", status_code=204)
async def delete_memory(
    project_id: str,
    scope: Literal["project", "global"],
    name: str,
    store: LocalStore = Depends(get_store),
) -> Response:
    folder = await _folder(store, project_id)
    await asyncio.to_thread(delete_fact, store, folder, scope, name)
    return Response(status_code=204)
