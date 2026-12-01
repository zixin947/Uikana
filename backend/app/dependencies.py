from functools import lru_cache

from fastapi import Depends

from app.config import get_config
from app.services.ai_client import AiServiceClient
from app.services.context_compression import ContextCompressionService
from app.services.extensions import ExtensionRegistryService
from app.services.keychain import MacOSKeychain, MacOSMcpSecretStore
from app.services.mcp import McpService
from app.services.rag import RagService
from app.services.settings import SettingsFile, SettingsService
from app.services.skills import SkillService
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


def get_rag_service(
    store: LocalStore = Depends(get_store),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
) -> RagService:
    config = get_config()
    return RagService(
        store,
        ai_client,
        MacOSKeychain(config.keychain_service, config.embedding_keychain_account),
        config.embedding_api_key,
    )


def get_context_compression_service(
    store: LocalStore = Depends(get_store),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    settings_service: SettingsService = Depends(get_settings_service),
    rag_service: RagService = Depends(get_rag_service),
) -> ContextCompressionService:
    return ContextCompressionService(store, ai_client, settings_service, rag_service)


def get_skill_service(store: LocalStore = Depends(get_store)) -> SkillService:
    return SkillService(store)


def get_extension_registry_service(
    store: LocalStore = Depends(get_store),
) -> ExtensionRegistryService:
    return ExtensionRegistryService(store)


def get_mcp_service(
    store: LocalStore = Depends(get_store),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
) -> McpService:
    config = get_config()
    return McpService(
        store,
        ai_client,
        MacOSMcpSecretStore(config.keychain_service),
    )
