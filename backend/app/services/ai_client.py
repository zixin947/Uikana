from collections.abc import AsyncIterator
from typing import Any, cast

import httpx


class AiServiceError(RuntimeError):
    """AI 编排服务调用失败。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ai_service_error",
        status_code: int = 502,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AiServiceClient:
    _TRUST_ENV = False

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
            async with httpx.AsyncClient(
                timeout=20, trust_env=self._TRUST_ENV
            ) as client:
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
            async with httpx.AsyncClient(
                timeout=None, trust_env=self._TRUST_ENV
            ) as client:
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
            status_code = (
                error.response.status_code
                if isinstance(error, httpx.HTTPStatusError)
                else 502
            )
            raise AiServiceError(
                f"AI 编排服务流式调用失败（{status_code}）。"
            ) from error

    async def get_runtime_health(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=10, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.get(
                    f"{self._base_url}/internal/v1/runtime/health"
                )
                if response.is_error:
                    raise AiServiceError(
                        get_ai_service_error_message(
                            response,
                            "AI 运行时健康检查失败。",
                        )
                    )
                data: Any = response.json()
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 运行时健康检查失败。") from error
        except ValueError as error:
            raise AiServiceError("AI 运行时返回了无效响应。") from error

        if not isinstance(data, dict):
            raise AiServiceError("AI 运行时返回了无效响应。")
        return cast(dict[str, Any], data)

    async def preflight_workspace(
        self,
        *,
        workspace_path: str,
        workspace_platform: str = "macos",
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=15, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/workspace/preflight",
                    json={
                        "workspacePath": workspace_path,
                        "workspacePlatform": workspace_platform,
                        "checks": ["read", "write", "bash"],
                    },
                )
                if response.is_error:
                    raise AiServiceError(
                        "AI 编排服务工作区预检失败。",
                        code="ai_service_preflight_failed",
                        status_code=502,
                    )
                data: Any = response.json()
        except httpx.ConnectError as error:
            raise AiServiceError(
                "AI 编排服务不可用，请确认本地服务已启动。",
                code="ai_service_unavailable",
                status_code=503,
            ) from error
        except httpx.TimeoutException as error:
            raise AiServiceError(
                "AI 编排服务工作区预检超时，请稍后重试。",
                code="ai_service_timeout",
                status_code=504,
            ) from error
        except httpx.HTTPError as error:
            raise AiServiceError(
                "AI 编排服务工作区预检失败。",
                code="ai_service_preflight_failed",
                status_code=502,
            ) from error
        except ValueError as error:
            raise AiServiceError(
                "AI 编排服务返回了无效的工作区预检结果。",
                code="ai_service_invalid_response",
                status_code=502,
            ) from error

        if not self._valid_preflight_payload(data):
            raise AiServiceError(
                "AI 编排服务返回了无效的工作区预检结果。",
                code="ai_service_invalid_response",
                status_code=502,
            )
        return cast(dict[str, Any], data)

    async def resolve_approval(
        self,
        *,
        run_id: str,
        approval_id: str,
        decision: str,
        decision_scope: str | None,
        reason: str | None,
    ) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=20, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/agent-runs/"
                    f"{run_id}/approvals/{approval_id}",
                    json={
                        "decision": decision,
                        "decisionScope": decision_scope,
                        "reason": reason,
                    },
                )
                if response.is_error:
                    raise AiServiceError(
                        get_ai_service_error_message(response, "AI 运行时审批失败。")
                    )
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 运行时审批失败。") from error

    async def resume_agent_run_stream(self, run_id: str) -> AsyncIterator[bytes]:
        try:
            async with httpx.AsyncClient(
                timeout=None, trust_env=self._TRUST_ENV
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/internal/v1/agent-runs/{run_id}/resume/stream",
                ) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        yield chunk
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 运行时恢复失败。") from error

    async def stream_command_job_events(
        self,
        *,
        since: str | None = None,
    ) -> AsyncIterator[bytes]:
        params = {"since": since} if since is not None else None
        try:
            async with httpx.AsyncClient(
                timeout=None, trust_env=self._TRUST_ENV
            ) as client:
                async with client.stream(
                    "GET",
                    f"{self._base_url}/internal/v1/command-jobs/events/stream",
                    params=params,
                ) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        yield chunk
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 运行时事件同步失败。") from error

    async def kill_command_job(self, job_id: str) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=20, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/command-jobs/{job_id}/kill"
                )
                if response.is_error:
                    raise AiServiceError(
                        get_ai_service_error_message(response, "终止命令任务失败。")
                    )
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("终止命令任务失败。") from error

    @staticmethod
    def _valid_preflight_payload(data: Any) -> bool:
        if not isinstance(data, dict):
            return False
        if data.get("accessStatus") not in {"ok", "missing", "denied", "partial"}:
            return False
        if not isinstance(data.get("runtimeOwner"), str):
            return False
        if not all(
            isinstance(data.get(key), bool) for key in ("readOk", "writeOk", "bashOk")
        ):
            return False
        return all(
            data.get(key) is None or isinstance(data.get(key), str)
            for key in ("errorCode", "message")
        )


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
