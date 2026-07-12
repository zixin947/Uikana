from fastapi import APIRouter

from app.schemas.health import HealthOut

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthOut)
async def get_health() -> HealthOut:
    return HealthOut(status="ok", service="business_api")
