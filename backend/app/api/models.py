from fastapi import APIRouter, Depends

from app.dependencies import get_ai_service_client, get_settings_service
from app.errors import ApiError
from app.schemas.models import ModelsListIn, ModelsListOut
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.keychain import KeychainError
from app.services.settings import SettingsService

router = APIRouter(prefix="/api/v1/models", tags=["models"])


@router.post("/list", response_model=ModelsListOut)
async def list_models(
    request: ModelsListIn,
    settings_service: SettingsService = Depends(get_settings_service),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
) -> ModelsListOut:
    try:
        settings, saved_api_key = (
            await settings_service.load_file(),
            await settings_service.get_api_key(),
        )
    except KeychainError as error:
        raise ApiError(500, "settings_storage_error", str(error)) from error

    api_key = (request.api_key or saved_api_key or "").strip()
    base_url = (request.base_url or settings.base_url).strip()
    if not api_key:
        raise ApiError(400, "api_key_required", "请先保存或传入 API Key。")
    if not base_url:
        raise ApiError(400, "base_url_required", "请先保存或传入 Base URL。")

    try:
        models = await ai_client.list_models(api_key=api_key, base_url=base_url)
    except AiServiceError as error:
        raise ApiError(502, "ai_service_error", str(error)) from error
    return ModelsListOut(models=models)
