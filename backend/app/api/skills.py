from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response

from app.dependencies import get_skill_service
from app.schemas.skills import (
    SkillCreateIn,
    SkillDetailOut,
    SkillImportLocalIn,
    SkillImportUrlIn,
    SkillOut,
    SkillPageOut,
    SkillResourceContentOut,
    SkillResourcePageOut,
    SkillUpdateIn,
    SkillValidationOut,
)
from app.services.skills import SkillService

router = APIRouter(tags=["skills"])


@router.get(
    "/api/v1/skills",
    response_model=SkillPageOut,
)
async def list_skills(
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    enabled: bool | None = Query(default=None),
    service: SkillService = Depends(get_skill_service),
) -> SkillPageOut:
    return await service.list_skills(
        cursor=cursor,
        limit=limit,
        enabled=enabled,
    )


@router.post(
    "/api/v1/skills",
    response_model=SkillOut,
    status_code=201,
)
async def create_skill(
    request: SkillCreateIn,
    service: SkillService = Depends(get_skill_service),
) -> SkillOut:
    return await service.create_skill(request)


@router.post(
    "/api/v1/skills/import-local",
    response_model=SkillOut,
    status_code=201,
)
async def import_local_skill(
    request: SkillImportLocalIn,
    service: SkillService = Depends(get_skill_service),
) -> SkillOut:
    return await service.import_local_skill(request)


@router.post(
    "/api/v1/skills/import-url",
    response_model=SkillOut,
    status_code=201,
)
async def import_url_skill(
    request: SkillImportUrlIn,
    service: SkillService = Depends(get_skill_service),
) -> SkillOut:
    return await service.import_url_skill(request)


@router.get("/api/v1/skills/{skillId}", response_model=SkillDetailOut)
async def get_skill(
    skill_id: Annotated[str, Path(alias="skillId")],
    service: SkillService = Depends(get_skill_service),
) -> SkillDetailOut:
    return await service.get_skill(skill_id)


@router.patch("/api/v1/skills/{skillId}", response_model=SkillDetailOut)
async def update_skill(
    skill_id: Annotated[str, Path(alias="skillId")],
    request: SkillUpdateIn,
    service: SkillService = Depends(get_skill_service),
) -> SkillDetailOut:
    return await service.update_skill(skill_id, request)


@router.delete("/api/v1/skills/{skillId}", status_code=204)
async def delete_skill(
    skill_id: Annotated[str, Path(alias="skillId")],
    service: SkillService = Depends(get_skill_service),
) -> Response:
    await service.delete_skill(skill_id)
    return Response(status_code=204)


@router.post(
    "/api/v1/skills/{skillId}/validate",
    response_model=SkillValidationOut,
)
async def validate_skill(
    skill_id: Annotated[str, Path(alias="skillId")],
    service: SkillService = Depends(get_skill_service),
) -> SkillValidationOut:
    return await service.validate_skill(skill_id)


@router.get(
    "/api/v1/skills/{skillId}/resources",
    response_model=SkillResourcePageOut,
)
async def list_skill_resources(
    skill_id: Annotated[str, Path(alias="skillId")],
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    service: SkillService = Depends(get_skill_service),
) -> SkillResourcePageOut:
    return await service.list_resources(skill_id, cursor=cursor, limit=limit)


@router.get(
    "/api/v1/skills/{skillId}/resources/{relativePath:path}",
    response_model=SkillResourceContentOut,
)
async def read_skill_resource(
    skill_id: Annotated[str, Path(alias="skillId")],
    relative_path: Annotated[str, Path(alias="relativePath")],
    service: SkillService = Depends(get_skill_service),
) -> SkillResourceContentOut:
    return await service.read_resource(skill_id, relative_path)
