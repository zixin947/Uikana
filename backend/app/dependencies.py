from functools import lru_cache

from app.config import get_config
from app.services.ai_client import AiServiceClient
from app.services.keychain import MacOSKeychain
from app.services.settings import SettingsFile, SettingsService
from app.store import LocalStore


@lru_cache
def get_store() -> LocalStore:
    return LocalStore(get_config().data_dir)


@lru_cache
def get_settings_service() -> SettingsService:
    config = get_config()
    keychain = MacOSKeychain(config.keychain_service, config.keychain_account)
    default_settings = SettingsFile(
        baseUrl=config.base_url,
        model=config.model,
        temperature=config.temperature,
        availableModels=config.configured_available_models,
    )
    return SettingsService(
        config.data_dir / "settings.json",
        keychain,
        default_settings,
        config.api_key,
    )


@lru_cache
def get_ai_service_client() -> AiServiceClient:
    return AiServiceClient(get_config().ai_service_url)
