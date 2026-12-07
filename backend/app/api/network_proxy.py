from time import monotonic

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.dependencies import get_settings_service, get_store
from app.errors import ApiError
from app.services.model_catalog import provider_base_url
from app.services.network_proxy import NetworkProxy, ProxySettings
from app.services.settings import SettingsService
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/network/proxy", tags=["network"])


class ProxyCheckOut(BaseModel):
    reachable: bool
    proxied: bool
    status: int | None
    elapsedMs: int


@router.get("", response_model=ProxySettings)
async def get_proxy(store: LocalStore = Depends(get_store)) -> ProxySettings:
    return NetworkProxy(store).load()


@router.put("", response_model=ProxySettings)
async def update_proxy(
    request: ProxySettings, store: LocalStore = Depends(get_store)
) -> ProxySettings:
    return await NetworkProxy(store).save(request)


@router.post("/check", response_model=ProxyCheckOut)
async def check_proxy(
    request: ProxySettings,
    store: LocalStore = Depends(get_store),
    settings: SettingsService = Depends(get_settings_service),
) -> ProxyCheckOut:
    candidate = request.normalized()
    active = await settings.load_file()
    target = (
        provider_base_url(active.base_url).removesuffix("/chat/completions") + "/models"
    )
    started = monotonic()
    proxy = await NetworkProxy(store).route(target, candidate)
    try:
        async with httpx.AsyncClient(
            proxy=proxy, trust_env=False, timeout=8, follow_redirects=False
        ) as client:
            async with client.stream("GET", target) as response:
                status = response.status_code
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError(502, "proxy_check_failed", "无法连接当前模型服务。") from error
    return ProxyCheckOut(
        reachable=status != 407,
        proxied=proxy is not None,
        status=status,
        elapsedMs=round((monotonic() - started) * 1000),
    )
