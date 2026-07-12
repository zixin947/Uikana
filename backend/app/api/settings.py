from fastapi import APIRouter, Depends

from app.dependencies import get_settings_service
from app.errors import ApiError
from app.schemas.settings import SettingsIn, SettingsOut
from app.services.keychain import KeychainError
from app.services.settings import SettingsService

router = APIRouter(prefix="/api/v1/settings", tags=["settings"])


@router.get("", response_model=SettingsOut)
async def get_settings(
    service: SettingsService = Depends(get_settings_service),
) -> SettingsOut:
    try:
        return await service.get_settings()
    except KeychainError as error:
        raise ApiError(500, "settings_storage_error", str(error)) from error


@router.put("", response_model=SettingsOut)
async def put_settings(
    request: SettingsIn,
    service: SettingsService = Depends(get_settings_service),
) -> SettingsOut:
    try:
        return await service.update_settings(request)
    except ValueError as error:
        raise ApiError(400, "invalid_settings", str(error)) from error
    except KeychainError as error:
        raise ApiError(500, "settings_storage_error", str(error)) from error
