from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_data_dir() -> Path:
    return Path(__file__).resolve().parent.parent / ".data"


class AppConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="UIKANA_",
        extra="ignore",
    )

    ai_service_url: str = "http://127.0.0.1:8001"
    # Business API 自身监听端口；定时任务在后台发起回合时用作本地回环地址。
    business_port: int = 8000
    kernel_binary: Path | None = None
    vault_host_token: str = Field(default="", repr=False)
    proxy_resolver_url: str = ""
    proxy_resolver_token: str = Field(default="", repr=False)
    data_dir: Path = Field(default_factory=default_data_dir)
    keychain_service: str = "Uikana"
    keychain_account: str = "model-api-key"
    embedding_keychain_account: str = "embedding-api-key"
    embedding_api_key: str = ""
    api_key: str = ""
    base_url: str = "https://api.deepseek.com/v1"
    model: str = "deepseek-chat"
    temperature: float = 0.7
    available_models: str = ""
    cors_origins: str = "null"
    cors_origin_regex: str = r"^http://(localhost|127\.0\.0\.1):[0-9]+$"

    @property
    def allowed_origins(self) -> list[str]:
        return [
            origin.strip() for origin in self.cors_origins.split(",") if origin.strip()
        ]

    @property
    def allowed_origin_regex(self) -> str | None:
        return self.cors_origin_regex.strip() or None

    @property
    def configured_available_models(self) -> list[str]:
        return [
            model.strip() for model in self.available_models.split(",") if model.strip()
        ]


@lru_cache
def get_config() -> AppConfig:
    return AppConfig()
