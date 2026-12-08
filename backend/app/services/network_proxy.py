"""桌面应用的出站 HTTP 路由和子进程代理环境。"""

from ipaddress import IPv6Address, ip_address
from typing import Literal
from urllib.parse import urlsplit
from urllib.request import (  # type: ignore[attr-defined]  # 存根缺少末项
    getproxies,
    proxy_bypass,
    proxy_bypass_environment,
)

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_config
from app.errors import ApiError
from app.store import LocalStore

_PATH = "network/proxy.json"
_LOOPBACK = "localhost,127.0.0.1,::1"
_PROXY_NAMES = {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}


class ProxySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["system", "direct", "manual"] = "system"
    address: str = Field(default="", max_length=2048)
    bypass: str = Field(default="", max_length=2048)

    def normalized(self) -> "ProxySettings":
        if self.mode != "manual":
            return ProxySettings(mode=self.mode)
        bypass = ",".join(
            part.strip() for part in self.bypass.split(",") if part.strip()
        )
        if any(char.isspace() or ord(char) < 32 for char in bypass):
            raise ApiError(
                400, "proxy_bypass_invalid", "请用逗号分隔要直连的主机或域名。"
            )
        return ProxySettings(
            mode="manual", address=_normalize_address(self.address), bypass=bypass
        )


def _normalize_address(address: str, *, system: bool = False) -> str:
    address = address.strip()
    if system and "://" not in address:
        address = "http://" + address
    try:
        parsed = urlsplit(address)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or (parsed.port is None and not system)
            or parsed.port == 0
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or (
                not system
                and (parsed.username is not None or parsed.password is not None)
            )
            or any(char.isspace() or ord(char) < 32 for char in address)
        ):
            raise ValueError
    except ValueError as error:
        raise ApiError(
            400, "proxy_address_invalid", "请填写带端口的 HTTP 或 HTTPS 代理地址。"
        ) from error
    return parsed.geturl().rstrip("/")


def _is_loopback(host: str) -> bool:
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    mapped = address.ipv4_mapped if isinstance(address, IPv6Address) else None
    return address.is_loopback or (mapped is not None and mapped.is_loopback)


class NetworkProxy:
    def __init__(self, store: LocalStore) -> None:
        self.store = store

    def load(self) -> ProxySettings:
        return ProxySettings.model_validate(
            self.store.read_json(_PATH, {})
        ).normalized()

    async def save(self, request: ProxySettings) -> ProxySettings:
        settings = request.normalized()
        async with self.store.transaction():
            self.store.write_json(_PATH, settings.model_dump())
        return settings

    async def route(
        self, url: str, settings: ProxySettings | None = None
    ) -> str | None:
        target = urlsplit(url)
        if not target.hostname or _is_loopback(target.hostname):
            return None
        settings = settings or self.load()
        if settings.mode == "direct":
            return None
        if settings.mode == "manual":
            if proxy_bypass_environment(target.netloc, {"no": settings.bypass}):
                return None
            return settings.address
        config = get_config()
        if config.proxy_resolver_url and config.proxy_resolver_token:
            return await self._resolve_system(url)
        if proxy_bypass(target.netloc):
            return None
        proxies = getproxies()
        proxy = proxies.get(target.scheme) or proxies.get("all")
        return _normalize_address(proxy, system=True) if proxy else None

    @staticmethod
    async def _resolve_system(url: str) -> str | None:
        config = get_config()
        endpoint = urlsplit(config.proxy_resolver_url)
        if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1":
            raise ApiError(502, "system_proxy_unavailable", "系统代理解析服务不可用。")
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=3) as client:
                response = await client.post(
                    config.proxy_resolver_url,
                    json={"url": url},
                    headers={"Authorization": f"Bearer {config.proxy_resolver_token}"},
                )
                response.raise_for_status()
                proxy = response.json()["proxy"]
                if proxy is None:
                    return None
                if not isinstance(proxy, str):
                    raise ValueError
                return _normalize_address(proxy, system=True)
        except (httpx.HTTPError, ValueError, TypeError, KeyError, ApiError) as error:
            raise ApiError(
                502, "system_proxy_unavailable", "无法解析系统代理。"
            ) from error

    def process_environment(
        self, settings: ProxySettings | None = None
    ) -> dict[str, str]:
        settings = settings or self.load()
        proxies: dict[str, str] = {}
        bypass = _LOOPBACK
        if settings.mode == "manual":
            proxies = {"HTTP_PROXY": settings.address, "HTTPS_PROXY": settings.address}
            if settings.bypass:
                bypass += "," + settings.bypass
        elif settings.mode == "system":
            system = getproxies()
            proxies = {
                protocol.upper() + "_PROXY": system[protocol]
                for protocol in ("http", "https", "all")
                if system.get(protocol)
            }
            if system.get("no"):
                bypass += "," + system["no"]
        values = {**proxies, "NO_PROXY": bypass}
        return {**values, **{key.lower(): value for key, value in values.items()}}

    def extension_environment(
        self, env: dict[str, str], settings: ProxySettings | None = None
    ) -> dict[str, str]:
        allowed = {
            key: value for key, value in env.items() if key.lower() not in _PROXY_NAMES
        }
        # 显式清空不用的键，防止扩展的 SDK 补回宿主进程继承的代理。
        keys = _PROXY_NAMES | {key.upper() for key in _PROXY_NAMES}
        return {
            **allowed,
            **dict.fromkeys(keys, ""),
            **self.process_environment(settings),
        }

    def kernel_environment(self, settings: ProxySettings) -> dict[str, str]:
        values = self.process_environment(settings)
        config = get_config()
        if (
            settings.mode == "system"
            and config.proxy_resolver_url
            and config.proxy_resolver_token
        ):
            values["UIKANA_PROXY_RESOLVER_URL"] = config.proxy_resolver_url
            values["UIKANA_PROXY_RESOLVER_TOKEN"] = config.proxy_resolver_token
        return values
