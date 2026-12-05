from typing import Any

import httpx
from pydantic import ValidationError

from app.schemas.rag import (
    RagCapabilitiesInternalOut,
    RagIndexTaskInternalOut,
    RagSourceContentInternalOut,
)


class AiServiceError(RuntimeError):
    """AI 编排服务调用失败。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ai_service_error",
        status_code: int = 502,
        request_not_sent: bool = False,
        structured_response: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.request_not_sent = request_not_sent
        self.structured_response = structured_response


class AiServiceClient:
    _TRUST_ENV = False

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url.rstrip("/")

    async def search_rag(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = await self._rag_json_request(
            "POST", "/internal/v1/rag/search", json=payload
        )
        if not isinstance(result, dict):
            raise AiServiceError(
                "RAG 服务返回了无效响应。", code="rag_service_unavailable"
            )
        return result

    async def get_rag_capabilities(self) -> RagCapabilitiesInternalOut:
        return RagCapabilitiesInternalOut.model_validate(
            await self._rag_json_request("GET", "/internal/v1/rag/capabilities")
        )

    async def stage_rag_source(
        self,
        *,
        source_id: str,
        content: bytes,
        content_sha256: str,
        media_type: str,
        display_name_b64: str,
    ) -> RagSourceContentInternalOut:
        data = await self._rag_json_request(
            "PUT",
            f"/internal/v1/rag/sources/{source_id}/content",
            content=content,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Uikana-Content-Sha256": content_sha256,
                "X-Uikana-Media-Type": media_type,
                "X-Uikana-Display-Name-B64": display_name_b64,
            },
        )
        return RagSourceContentInternalOut.model_validate(data)

    async def create_rag_index_task(
        self,
        payload: dict[str, Any],
    ) -> RagIndexTaskInternalOut:
        try:
            return RagIndexTaskInternalOut.model_validate(
                await self._rag_json_request(
                    "POST",
                    "/internal/v1/rag/index-tasks",
                    json=payload,
                )
            )
        except ValidationError as error:
            raise AiServiceError(
                "RAG 服务返回了无效响应。",
                code="rag_service_unavailable",
                status_code=503,
            ) from error

    async def get_rag_index_task(self, task_id: str) -> RagIndexTaskInternalOut:
        try:
            return RagIndexTaskInternalOut.model_validate(
                await self._rag_json_request(
                    "GET",
                    f"/internal/v1/rag/index-tasks/{task_id}",
                )
            )
        except ValidationError as error:
            raise AiServiceError(
                "RAG 服务返回了无效响应。",
                code="rag_service_unavailable",
                status_code=503,
            ) from error

    async def cancel_rag_index_task(self, task_id: str) -> RagIndexTaskInternalOut:
        try:
            return RagIndexTaskInternalOut.model_validate(
                await self._rag_json_request(
                    "POST",
                    f"/internal/v1/rag/index-tasks/{task_id}/cancel",
                )
            )
        except ValidationError as error:
            raise AiServiceError(
                "RAG 服务返回了无效响应。",
                code="rag_service_unavailable",
                status_code=503,
            ) from error

    async def _rag_json_request(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> Any:
        try:
            async with httpx.AsyncClient(
                timeout=30,
                trust_env=self._TRUST_ENV,
            ) as client:
                response = await client.request(
                    method,
                    f"{self._base_url}{path}",
                    **kwargs,
                )
                if response.is_error:
                    code, message = self._structured_error(
                        response,
                        "rag_service_unavailable",
                        "RAG 服务暂不可用。",
                    )
                    raise AiServiceError(
                        message,
                        code=code,
                        status_code=response.status_code,
                        structured_response=True,
                    )
                return response.json()
        except AiServiceError:
            raise
        except httpx.ConnectError as error:
            raise AiServiceError(
                "RAG 服务暂不可用。",
                code="rag_service_unavailable",
                status_code=503,
                request_not_sent=True,
            ) from error
        except httpx.TimeoutException as error:
            raise AiServiceError(
                "RAG 服务响应超时，请稍后手动重试。",
                code="rag_service_unavailable",
                status_code=503,
            ) from error
        except (httpx.HTTPError, ValueError, ValidationError) as error:
            raise AiServiceError(
                "RAG 服务返回了无效响应。",
                code="rag_service_unavailable",
                status_code=503,
            ) from error

    @staticmethod
    def _structured_error(
        response: httpx.Response,
        fallback_code: str,
        fallback_message: str,
    ) -> tuple[str, str]:
        try:
            payload: Any = response.json()
        except ValueError:
            return fallback_code, fallback_message
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, list):
            messages: list[str] = []
            for item in detail[:3]:
                if not isinstance(item, dict):
                    continue
                message = item.get("msg")
                location = item.get("loc")
                if not isinstance(message, str) or not message:
                    continue
                if isinstance(location, list) and location:
                    location_text = ".".join(str(part) for part in location)
                    messages.append(f"{location_text}: {message}")
                else:
                    messages.append(message)
            if messages:
                return "ai_service_invalid_request", (
                    "AI 编排服务请求参数无效：" + "；".join(messages)
                )
        if not isinstance(detail, dict):
            return fallback_code, fallback_message
        code = detail.get("code")
        message = detail.get("message")
        return (
            code if isinstance(code, str) and code else fallback_code,
            message if isinstance(message, str) and message else fallback_message,
        )
