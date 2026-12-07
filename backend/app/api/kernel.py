"""Short-lived loopback model relay for the Kernel subprocess."""

import json
import logging
from collections.abc import AsyncIterator

import httpx
from anyio import CancelScope
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.dependencies import get_store
from app.errors import ApiError
from app.services.kernel_runtime import (
    _PROVIDER_PATH,
    _RESPONSES_PATH,
    get_kernel_runtime,
)
from app.services.kernel_vault import add_vault_workflow
from app.services.model_usage import ProviderUsageReader, write_usage
from app.services.network_proxy import NetworkProxy
from app.store import LocalStore

router = APIRouter(include_in_schema=False)
_REQUEST_LIMIT = 32 * 1024 * 1024
logger = logging.getLogger(__name__)


@router.post(_PROVIDER_PATH)
@router.post(_RESPONSES_PATH)
async def forward_model(
    request: Request, store: LocalStore = Depends(get_store)
) -> StreamingResponse:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    runtime = get_kernel_runtime(store)
    lease = runtime.leases.get(token) if scheme.lower() == "bearer" else None
    wire = "responses" if request.url.path == _RESPONSES_PATH else "completions"
    if (
        lease is None
        or lease.wire != wire
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or "origin" in request.headers
    ):
        raise ApiError(404, "not_found", "接口不存在。")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _REQUEST_LIMIT:
            raise ApiError(413, "kernel_provider_request_too_large", "模型请求过大。")
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ApiError(
            400, "kernel_provider_request_invalid", "模型请求无效。"
        ) from error
    if not isinstance(payload, dict) or payload.get("model") != lease.model:
        raise ApiError(400, "kernel_provider_model_invalid", "模型与本轮设定不符。")
    if lease.chat_only and (payload.get("tools") or payload.get("functions")):
        raise ApiError(400, "chat_mode_tools", "纯对话不允许注册工具。")
    runtime.reserve_model_call(lease.run_id)
    if wire == "responses":
        payload.pop("temperature", None)
        payload["store"] = False
        payload["stream"] = True
    else:
        payload["temperature"] = lease.temperature
    if lease.vault is not None:
        add_vault_workflow(payload, lease.vault)
    proxy = await NetworkProxy(store).route(lease.endpoint)
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(120, connect=15),
        follow_redirects=False,
        trust_env=False,
        proxy=proxy,
    )
    usage = ProviderUsageReader(streaming=bool(payload.get("stream")))

    async def record(*, interrupted: bool) -> None:
        if lease.conversation_id and lease.run_id is not None:
            try:
                await write_usage(
                    store,
                    lease.conversation_id,
                    lease.run_id,
                    lease.model,
                    lease.channel_id,
                    usage.finish(),
                    interrupted=interrupted,
                )
            except (ValueError, OSError, RuntimeError):
                logger.warning("本次模型调用的用量未能保存。")

    try:
        upstream = await client.send(
            client.build_request(
                "POST",
                lease.endpoint,
                headers={"Authorization": f"Bearer {lease.api_key}"},
                json=payload,
            ),
            stream=True,
        )
        if not upstream.is_success:
            await upstream.aclose()
            raise ApiError(
                502,
                "kernel_provider_error",
                f"模型服务返回 HTTP {upstream.status_code}。",
            )
    except BaseException as error:
        with CancelScope(shield=True):
            await client.aclose()
            await record(interrupted=True)
        if isinstance(error, (httpx.HTTPError, ValueError)):
            raise ApiError(
                502, "kernel_provider_unavailable", "无法连接模型服务。"
            ) from error
        raise

    async def stream() -> AsyncIterator[bytes]:
        interrupted = True
        try:
            async for chunk in upstream.aiter_bytes():
                usage.add(chunk)
                yield chunk
            interrupted = False
        finally:
            with CancelScope(shield=True):
                await upstream.aclose()
                await client.aclose()
                await record(interrupted=interrupted)

    media_type = "text/event-stream" if payload.get("stream") else "application/json"
    return StreamingResponse(stream(), media_type=media_type)
