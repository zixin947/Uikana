import asyncio
import json
import logging
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.schemas.settings import ContextWindowTokens, SettingsIn, SettingsOut
from app.services.keychain import ApiKeyStore

logger = logging.getLogger(__name__)


class SettingsFile(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    base_url: str = Field(default="https://api.deepseek.com/v1", alias="baseUrl")
    model: str = "deepseek-chat"
    temperature: float = Field(default=0.7, ge=0, le=2)
    available_models: list[str] = Field(default_factory=list, alias="availableModels")
    model_context_windows_by_base_url: dict[str, dict[str, ContextWindowTokens]] = (
        Field(
            default_factory=dict,
            alias="modelContextWindowsByBaseUrl",
            exclude_if=lambda value: not value,
        )
    )

    def context_windows_for(self, base_url: str) -> dict[str, int]:
        return self.model_context_windows_by_base_url.get(
            base_url.strip().rstrip("/"), {}
        )


class SettingsService:
    def __init__(
        self,
        settings_path: Path,
        keychain: ApiKeyStore,
        default_settings: SettingsFile | None = None,
        env_api_key: str | None = None,
    ) -> None:
        self._settings_path = settings_path
        self._keychain = keychain
        self._default_settings = default_settings or SettingsFile()
        self._env_api_key = (env_api_key or "").strip()
        self._lock = asyncio.Lock()

    def _read_file(self) -> SettingsFile:
        try:
            content = self._settings_path.read_text(encoding="utf-8")
            parsed = json.loads(content)
            defaults = self._default_settings.model_dump(mode="json", by_alias=True)
            if isinstance(parsed, dict):
                return SettingsFile.model_validate({**defaults, **parsed})
            logger.warning("设置文件结构无效，将使用本地默认设置。")
            return self._default_settings
        except FileNotFoundError:
            return self._default_settings
        except (OSError, ValidationError, ValueError):
            logger.warning("设置文件无效，将使用本地默认设置。", exc_info=True)
            return self._default_settings

    def _write_file(self, settings: SettingsFile) -> None:
        self._settings_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = self._settings_path.with_suffix(".json.tmp")
        payload = settings.model_dump(mode="json", by_alias=True)
        temporary_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temporary_path.replace(self._settings_path)

    async def load_file(self) -> SettingsFile:
        return await asyncio.to_thread(self._read_file)

    async def get_api_key(self) -> str | None:
        saved_api_key = await self._keychain.get()
        return saved_api_key or self._env_api_key or None

    async def get_settings(self) -> SettingsOut:
        async with self._lock:
            settings, api_key = await asyncio.gather(
                self.load_file(),
                self.get_api_key(),
            )
        return self._to_output(settings, api_key)

    async def update_settings(self, request: SettingsIn) -> SettingsOut:
        async with self._lock:
            current_settings = await self.load_file()
            base_url = (
                request.base_url.strip()
                if request.base_url is not None
                else current_settings.base_url
            )
            context_windows = current_settings.model_context_windows_by_base_url.copy()
            if request.model_context_windows:
                scoped_windows = current_settings.context_windows_for(base_url).copy()
                for model, tokens in request.model_context_windows.items():
                    if tokens is None:
                        scoped_windows.pop(model, None)
                    else:
                        scoped_windows[model] = tokens
                endpoint = base_url.strip().rstrip("/")
                if scoped_windows:
                    context_windows[endpoint] = scoped_windows
                else:
                    context_windows.pop(endpoint, None)
            settings = SettingsFile(
                baseUrl=base_url,
                model=(
                    request.model.strip()
                    if request.model is not None
                    else current_settings.model
                ),
                temperature=(
                    request.temperature
                    if request.temperature is not None
                    else current_settings.temperature
                ),
                availableModels=(
                    self._normalize_models(request.available_models)
                    if request.available_models is not None
                    else current_settings.available_models
                ),
                modelContextWindowsByBaseUrl=context_windows,
            )
            if not settings.base_url:
                raise ValueError("Base URL 不能为空。")
            if not settings.model:
                raise ValueError("模型名称不能为空。")

            await asyncio.to_thread(self._write_file, settings)
            if request.clear_api_key:
                await self._keychain.delete()
            elif request.api_key is not None:
                normalized_key = request.api_key.strip()
                if normalized_key:
                    await self._keychain.set(normalized_key)

            api_key = await self.get_api_key()
        return self._to_output(settings, api_key)

    @staticmethod
    def _normalize_models(models: list[str]) -> list[str]:
        return list(dict.fromkeys(model.strip() for model in models if model.strip()))

    @staticmethod
    def _to_output(settings: SettingsFile, api_key: str | None) -> SettingsOut:
        return SettingsOut(
            hasApiKey=bool(api_key),
            baseUrl=settings.base_url,
            model=settings.model,
            temperature=settings.temperature,
            availableModels=settings.available_models,
            modelContextWindows=settings.context_windows_for(settings.base_url),
        )
