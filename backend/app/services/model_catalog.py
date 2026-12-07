"""Provider model discovery stays separate from the Kernel turn lifecycle."""

from urllib.parse import urlsplit

import httpx

from app.errors import ApiError
from app.services.network_proxy import NetworkProxy


def provider_base_url(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        _ = parsed.port
    except ValueError as error:
        raise ApiError(400, "provider_url_invalid", "请检查模型 Base URL。") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ApiError(400, "provider_url_invalid", "请检查模型 Base URL。")
    return parsed.geturl().rstrip("/")


async def list_provider_models(
    base_url: str, api_key: str, network: NetworkProxy
) -> list[str]:
    base = provider_base_url(base_url).removesuffix("/chat/completions")
    candidates = [base + "/models"]
    if not urlsplit(base).path:
        candidates.append(base + "/v1/models")
    try:
        for endpoint in candidates:
            proxy = await network.route(endpoint)
            async with httpx.AsyncClient(
                timeout=20, follow_redirects=False, trust_env=False, proxy=proxy
            ) as client:
                response = await client.get(
                    endpoint, headers={"Authorization": f"Bearer {api_key}"}
                )
                if response.status_code in {404, 405} and endpoint != candidates[-1]:
                    continue
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict):
                    models = payload.get("data", payload.get("models"))
                    if isinstance(models, list):
                        ids = [
                            item.get("id") if isinstance(item, dict) else item
                            for item in models
                        ]
                        return list(
                            dict.fromkeys(
                                item
                                for item in ids
                                if isinstance(item, str) and item.strip()
                            )
                        )
    except (httpx.HTTPError, ValueError) as error:
        raise ApiError(
            502,
            "model_catalog_unavailable",
            "模型列表读取失败，请检查服务地址与 API Key。",
        ) from error
    raise ApiError(502, "model_catalog_unavailable", "模型服务返回了无效的模型列表。")
