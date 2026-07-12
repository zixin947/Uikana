from collections.abc import AsyncIterator
from typing import Any

import httpx


class AiServiceError(RuntimeError):
    """AI 编排服务调用失败。"""


class AiServiceClient:
    def __init__(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")

    def _unavailable_message(self) -> str:
        return f"AI 编排服务不可用，请确认已启动 {self._base_url}。"

    async def list_models(
        self,
        *,
        api_key: str,
        base_url: str,
    ) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/models/list",
                    json={"apiKey": api_key, "baseUrl": base_url},
                )
                if response.is_error:
                    raise AiServiceError(
                        get_ai_service_error_message(
                            response,
                            "AI 编排服务模型列表调用失败。",
                        )
                    )
                data: Any = response.json()
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 编排服务模型列表调用失败。") from error
        except ValueError as error:
            raise AiServiceError("AI 编排服务返回了无效响应。") from error

        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list) or not all(
            isinstance(item, str) for item in models
        ):
            raise AiServiceError("AI 编排服务返回了无效的模型列表。")
        return models

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[bytes]:
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/internal/v1/chat/stream",
                    json=payload,
                ) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        yield chunk
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 编排服务流式调用失败。") from error


def get_ai_service_error_message(response: httpx.Response, fallback: str) -> str:
    try:
        data: Any = response.json()
    except ValueError:
        return fallback

    if not isinstance(data, dict):
        return fallback

    detail = data.get("detail")
    if isinstance(detail, dict):
        message = detail.get("message")
        if isinstance(message, str) and message:
            return message

    message = data.get("message")
    if isinstance(message, str) and message:
        return message

    return fallback
