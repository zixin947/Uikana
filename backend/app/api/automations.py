from fastapi import APIRouter, Depends

from app.dependencies import get_store
from app.schemas.automations import (
    AutomationIn,
    AutomationOut,
    AutomationRunOut,
    AutomationRunsOut,
    AutomationsOut,
    AutomationUpdateIn,
)
from app.schemas.conversations import DeleteOut
from app.services.automations import AutomationService, get_automation_service
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/automations", tags=["automations"])


def get_service(store: LocalStore = Depends(get_store)) -> AutomationService:
    return get_automation_service(store)


@router.get("", response_model=AutomationsOut)
async def list_automations(
    service: AutomationService = Depends(get_service),
) -> AutomationsOut:
    return await service.list_tasks()


@router.post("", response_model=AutomationOut)
async def create_automation(
    request: AutomationIn,
    service: AutomationService = Depends(get_service),
) -> AutomationOut:
    return await service.create_task(request)


@router.patch("/{task_id}", response_model=AutomationOut)
async def update_automation(
    task_id: str,
    request: AutomationUpdateIn,
    service: AutomationService = Depends(get_service),
) -> AutomationOut:
    return await service.update_task(task_id, request)


@router.delete("/{task_id}", response_model=DeleteOut)
async def delete_automation(
    task_id: str,
    service: AutomationService = Depends(get_service),
) -> DeleteOut:
    await service.delete_task(task_id)
    return DeleteOut()


@router.post("/{task_id}/run", response_model=AutomationRunOut)
async def run_automation(
    task_id: str,
    service: AutomationService = Depends(get_service),
) -> AutomationRunOut:
    return await service.run_now(task_id)


@router.get("/{task_id}/runs", response_model=AutomationRunsOut)
async def list_automation_runs(
    task_id: str,
    service: AutomationService = Depends(get_service),
) -> AutomationRunsOut:
    return await service.list_runs(task_id)
