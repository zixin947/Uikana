from __future__ import annotations

import asyncio
import os
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.config import get_config
from app.errors import ApiError
from app.services.automation_schedule import TASKS_INDEX
from app.services.keychain import KeychainError, MacOSMcpSecretStore
from app.services.model_catalog import provider_base_url
from app.services.settings import SettingsFile, SettingsService
from app.store import LocalStore

ChannelScope = Literal["agent", "chat"]
ChannelCredential = Literal["current", "keychain", "environment", "chatgpt"]
ChannelWire = Literal["completions", "responses"]
_CHANNELS = "models/channels.json"


class ModelChannelIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = Field(min_length=1, max_length=80)
    base_url: str = Field(alias="baseUrl", min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=160)
    wire: ChannelWire = "completions"
    credential: ChannelCredential = "keychain"
    env_name: str | None = Field(
        default=None, alias="envName", pattern=r"^UIKANA_CHANNEL_[A-Z0-9_]{1,64}$"
    )
    api_key: SecretStr | None = Field(default=None, alias="apiKey", max_length=16384)


class ModelChannelOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    title: str
    base_url: str = Field(alias="baseUrl")
    model: str
    wire: ChannelWire
    credential: ChannelCredential
    env_name: str | None = Field(default=None, alias="envName")
    has_credential: bool = Field(default=False, alias="hasCredential")


class ModelRoutes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: UUID | None = None
    chat: UUID | None = None


class ModelChannelsOut(BaseModel):
    channels: list[ModelChannelOut]
    routes: ModelRoutes


def current_endpoint(value: str) -> str:
    return (
        provider_base_url(value)
        .removesuffix("/chat/completions")
        .removesuffix("/responses")
    )


class ModelChannels:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        self.secrets = MacOSMcpSecretStore(get_config().keychain_service)

    def _read(self) -> ModelChannelsOut:
        raw = self.store.read_json(_CHANNELS)
        return (
            ModelChannelsOut.model_validate(raw)
            if raw
            else ModelChannelsOut(channels=[], routes=ModelRoutes())
        )

    def _save(self, value: ModelChannelsOut) -> None:
        self.store.write_json(_CHANNELS, value.model_dump(mode="json", by_alias=True))

    def _find(self, data: ModelChannelsOut, channel_id: UUID) -> ModelChannelOut:
        selected = next(
            (entry for entry in data.channels if entry.id == channel_id), None
        )
        if selected is None:
            raise ApiError(404, "channel_not_found", "模型渠道不存在。")
        return selected

    async def secret(
        self, channel: ModelChannelOut, settings: SettingsService, primary: SettingsFile
    ) -> str:
        if channel.credential == "current":
            if current_endpoint(primary.base_url) != current_endpoint(channel.base_url):
                return ""
            return await settings.get_api_key() or ""
        if channel.credential == "environment":
            return os.environ.get(channel.env_name or "", "").strip()
        if channel.credential == "chatgpt":
            from app.services.model_signin import ChatGPTSignIn

            return await ChatGPTSignIn(self.store).token()
        return await self.secrets.get(f"model-channel-{channel.id}") or ""

    async def summary(self, settings: SettingsService) -> ModelChannelsOut:
        data = self._read()
        primary = await settings.load_file()

        async def decorate(channel: ModelChannelOut) -> ModelChannelOut:
            try:
                if channel.credential == "chatgpt":
                    from app.services.model_signin import ChatGPTSignIn

                    has_credential = await ChatGPTSignIn(self.store).configured()
                else:
                    has_credential = bool(await self.secret(channel, settings, primary))
            except KeychainError:
                has_credential = False
            return channel.model_copy(update={"has_credential": has_credential})

        data.channels = await asyncio.gather(
            *(decorate(channel) for channel in data.channels)
        )
        return data

    async def save(
        self,
        channel_id: UUID | None,
        request: ModelChannelIn,
        settings: SettingsService,
    ) -> ModelChannelOut:
        endpoint = current_endpoint(request.base_url)
        parsed = urlsplit(endpoint)
        if parsed.scheme != "https" and parsed.hostname not in {
            "127.0.0.1",
            "::1",
            "localhost",
        }:
            raise ApiError(
                400, "channel_https_required", "模型渠道请使用 HTTPS 或本机回环地址。"
            )
        if request.credential == "current":
            if endpoint != current_endpoint((await settings.load_file()).base_url):
                raise ApiError(
                    400, "channel_current_host", "默认凭据只能用于同一个模型服务地址。"
                )
        if request.credential == "chatgpt" and (
            endpoint != "https://api.openai.com/v1" or request.wire != "responses"
        ):
            raise ApiError(
                400, "channel_chatgpt_target", "ChatGPT 登录仅用于官方 Responses API。"
            )
        if (request.credential == "environment") != (request.env_name is not None):
            raise ApiError(400, "channel_environment", "请输入专用的渠道环境变量名称。")
        supplied = request.api_key.get_secret_value().strip() if request.api_key else ""
        if supplied and request.credential != "keychain":
            raise ApiError(
                400, "channel_key_mode", "请使用钥匙串模式保存渠道 API Key。"
            )
        title, model = request.title.strip(), request.model.strip()
        if not title or not model:
            raise ApiError(400, "channel_required", "请填写渠道名称与模型。")
        if any(c in model for c in "\n\r\x00"):
            raise ApiError(400, "channel_model_invalid", "模型名称无效。")
        async with self.store.transaction():
            data = self._read()
            previous = self._find(data, channel_id) if channel_id else None
            if not previous and len(data.channels) >= 16:
                raise ApiError(409, "channel_limit", "最多可配置 16 个模型渠道。")
            if previous and (
                previous.base_url != endpoint
                or previous.credential != request.credential
                or previous.env_name != request.env_name
            ):
                raise ApiError(
                    409, "channel_new_target", "更改地址或凭据来源时请新建渠道。"
                )
            channel = ModelChannelOut(
                id=channel_id or uuid4(),
                title=title,
                baseUrl=endpoint,
                model=model,
                wire=request.wire,
                credential=request.credential,
                envName=request.env_name,
            )
            # 钥匙串失败时原配置继续有效。配置提交失败时，如有新密码则恢复原密码。
            account = f"model-channel-{channel.id}"
            original = (
                await self.secrets.get(account) if supplied and previous else None
            )
            credential_changed = False
            try:
                if supplied:
                    await self.secrets.set(account, supplied)
                    credential_changed = True
                data.channels = [
                    item for item in data.channels if item.id != channel.id
                ]
                data.channels.append(channel)
                self._save(data)
            except BaseException:
                if credential_changed:
                    if original:
                        await self.secrets.set(account, original)
                    else:
                        await self.secrets.delete(account)
                raise
        return channel

    async def assign(self, routes: ModelRoutes) -> ModelRoutes:
        async with self.store.transaction():
            current = self._read()
            for channel_id in (routes.agent, routes.chat):
                if channel_id is not None:
                    self._find(current, channel_id)
            self._save(current.model_copy(update={"routes": routes}))
        return routes

    async def remove(self, channel_id: UUID) -> None:
        async with self.store.transaction():
            current = self._read()
            channel = self._find(current, channel_id)
            if channel_id in (current.routes.agent, current.routes.chat):
                raise ApiError(409, "channel_in_use", "请先修改使用此渠道的分流规则。")
            if any(
                task.get("channelId") == str(channel_id)
                for task in self.store.read_items(TASKS_INDEX)
            ):
                raise ApiError(409, "channel_in_use", "请先修改使用此渠道的定时任务。")
            self._save(
                current.model_copy(
                    update={
                        "channels": [
                            item for item in current.channels if item.id != channel_id
                        ]
                    }
                )
            )
        if channel.credential == "keychain":
            await self.secrets.delete(f"model-channel-{channel_id}")

    def require(self, channel_id: str) -> None:
        if channel_id != "default":
            self._find(self._read(), UUID(channel_id))

    async def select(
        self,
        scope: ChannelScope,
        settings: SettingsService,
        override: str | None = None,
    ) -> tuple[SettingsFile, str, ModelChannelOut | None]:
        """按分流规则选择模型。override 来自定时任务，指定默认模型或某个渠道。"""
        primary = await settings.load_file()
        data = self._read()
        channel_id = data.routes.chat if scope == "chat" else data.routes.agent
        if override is not None:
            channel_id = None if override == "default" else UUID(override)
        if not channel_id:
            return primary, await settings.get_api_key() or "", None
        channel = self._find(data, channel_id)
        key = await self.secret(channel, settings, primary)
        if not key:
            raise ApiError(
                400, "channel_credentials_missing", "当前路由的模型渠道还没有有效凭据。"
            )
        selected = primary.model_copy(
            update={"base_url": channel.base_url, "model": channel.model}
        )
        return selected, key, channel
