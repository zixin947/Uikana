import hashlib
import json
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, cast

import httpx
from pydantic import SecretStr, ValidationError

from app.schemas.agent_loop import (
    RunReadinessCommitInternalIn,
    RunReadinessResolveInternalIn,
    RunReadinessResolveInternalOut,
)
from app.schemas.context_compression import (
    ContextBudgetInternalOut,
    ContextCompressionInternalOut,
    ContextEstimateInternalOut,
    ContextMemoryRebuildInternalIn,
    ContextMemoryRebuildInternalOut,
)
from app.schemas.file_changes import (
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotAckInternalOut,
    FileChangeSnapshotInternalOut,
)
from app.schemas.mcp import McpCapabilityPageOut, McpCapabilityType, McpProbeOut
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
        self._harness_peer: tuple[str, int, frozenset[str]] | None = None

    def _unavailable_message(self) -> str:
        return "AI 编排服务暂不可用，请稍后重试。"

    async def estimate_context_compression(
        self, payload: dict[str, Any]
    ) -> ContextEstimateInternalOut:
        try:
            data = await self._context_compression_json_request(
                "/internal/v1/context-compression/estimate",
                payload,
                read_timeout=15,
            )
            return ContextEstimateInternalOut.model_validate(data)
        except ValidationError as error:
            raise self._invalid_context_compression_response() from error

    async def compact_context(
        self, payload: dict[str, Any]
    ) -> ContextCompressionInternalOut:
        wire_payload = dict(payload)
        summarizer = dict(payload.get("summarizer", {}))
        secret = summarizer.get("apiKey")
        if isinstance(secret, SecretStr):
            summarizer["apiKey"] = secret.get_secret_value()
        wire_payload["summarizer"] = summarizer
        embedding = payload.get("embedding")
        if isinstance(embedding, dict) and isinstance(
            key := embedding.get("apiKey"), SecretStr
        ):
            wire_payload["embedding"] = {**embedding, "apiKey": key.get_secret_value()}
        try:
            data = await self._context_compression_json_request(
                "/internal/v1/context-compression/compact",
                wire_payload,
                read_timeout=110,
            )
            return ContextCompressionInternalOut.model_validate(data)
        except ValidationError as error:
            raise self._invalid_context_compression_response() from error

    async def check_context_budget(
        self, chat: dict[str, Any]
    ) -> ContextBudgetInternalOut:
        try:
            return ContextBudgetInternalOut.model_validate(
                await self._context_compression_json_request(
                    "/internal/v1/context-compression/budget",
                    {"chat": chat},
                    read_timeout=15,
                )
            )
        except ValidationError:
            raise self._invalid_context_compression_response() from None

    async def rebuild_context_memory(
        self, request: ContextMemoryRebuildInternalIn
    ) -> ContextMemoryRebuildInternalOut:
        payload = request.model_dump(mode="json", by_alias=True)
        payload["embedding"] = request.embedding.wire()
        try:
            return ContextMemoryRebuildInternalOut.model_validate(
                await self._context_compression_json_request(
                    "/internal/v1/context-compression/memory/rebuild",
                    payload,
                    read_timeout=60,
                    memory_rebuild=True,
                )
            )
        except ValidationError:
            raise self._invalid_context_compression_response() from None

    async def _context_compression_json_request(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        read_timeout: float,
        memory_rebuild: bool = False,
    ) -> Any:
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15, connect=5, read=read_timeout),
                trust_env=self._TRUST_ENV,
            ) as client:
                response = await client.post(
                    f"{self._base_url}{path}",
                    json=payload,
                )
                if response.is_error:
                    if memory_rebuild and response.status_code in {400, 409, 503}:
                        raise AiServiceError(
                            "会话记忆暂不可用。",
                            code={
                                400: "context_memory_limit_exceeded",
                                409: "context_memory_rebuild_conflict",
                                503: "context_memory_degraded",
                            }[response.status_code],
                            status_code=response.status_code,
                        )
                    raise AiServiceError(
                        "上下文压缩服务暂不可用。",
                        code="context_compaction_service_unavailable",
                        status_code=503,
                    )
                return response.json()
        except AiServiceError:
            raise
        except httpx.ConnectError as error:
            raise AiServiceError(
                "上下文压缩服务暂不可用。",
                code="context_compaction_service_unavailable",
                status_code=503,
                request_not_sent=True,
            ) from error
        except httpx.TimeoutException as error:
            raise AiServiceError(
                "上下文压缩服务响应超时。",
                code="context_compaction_service_unavailable",
                status_code=503,
            ) from error
        except (httpx.HTTPError, ValueError):
            raise self._invalid_context_compression_response() from None

    @staticmethod
    def _invalid_context_compression_response() -> AiServiceError:
        return AiServiceError(
            "上下文压缩服务返回了无效响应。",
            code="context_compaction_service_unavailable",
            status_code=503,
        )

    async def probe_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut:
        try:
            return McpProbeOut.model_validate(
                await self._mcp_json_request(
                    "POST",
                    f"/internal/v1/mcp/servers/{server_id}/probe",
                    json=payload,
                )
            )
        except ValidationError as error:
            raise self._invalid_mcp_response() from error

    async def restart_mcp_server(
        self, server_id: str, payload: dict[str, Any]
    ) -> McpProbeOut:
        try:
            return McpProbeOut.model_validate(
                await self._mcp_json_request(
                    "POST",
                    f"/internal/v1/mcp/servers/{server_id}/restart",
                    json=payload,
                )
            )
        except ValidationError as error:
            raise self._invalid_mcp_response() from error

    async def delete_mcp_connection(self, server_id: str) -> None:
        await self._mcp_json_request(
            "DELETE", f"/internal/v1/mcp/servers/{server_id}/connection"
        )

    async def list_mcp_capabilities(
        self,
        server_id: str,
        payload: dict[str, Any],
        *,
        cursor: str | None,
        limit: int,
        capability_type: McpCapabilityType,
    ) -> McpCapabilityPageOut:
        params: dict[str, str | int] = {
            "limit": limit,
            "type": capability_type,
        }
        if cursor is not None:
            params["cursor"] = cursor
        try:
            return McpCapabilityPageOut.model_validate(
                await self._mcp_json_request(
                    "POST",
                    f"/internal/v1/mcp/servers/{server_id}/capabilities/query",
                    json=payload,
                    params=params,
                )
            )
        except ValidationError as error:
            raise self._invalid_mcp_response() from error

    @staticmethod
    def _invalid_mcp_response() -> AiServiceError:
        return AiServiceError(
            "MCP 运行时返回了无效响应。",
            code="mcp_runtime_unavailable",
            status_code=503,
        )

    async def _mcp_json_request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            async with httpx.AsyncClient(
                timeout=30, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.request(
                    method, f"{self._base_url}{path}", **kwargs
                )
                if response.is_error:
                    code, message = self._structured_error(
                        response,
                        "mcp_runtime_unavailable",
                        "MCP 运行时暂不可用。",
                    )
                    raise AiServiceError(
                        message,
                        code=code,
                        status_code=response.status_code,
                        structured_response=True,
                    )
                if response.status_code == 204:
                    return {}
                return response.json()
        except AiServiceError:
            raise
        except httpx.ConnectError as error:
            raise AiServiceError(
                "MCP 运行时暂不可用。",
                code="mcp_runtime_unavailable",
                status_code=503,
                request_not_sent=True,
            ) from error
        except httpx.TimeoutException as error:
            raise AiServiceError(
                "MCP 运行时响应超时。",
                code="mcp_timeout",
                status_code=504,
            ) from error
        except (httpx.HTTPError, ValueError, ValidationError) as error:
            raise AiServiceError(
                "MCP 运行时返回了无效响应。",
                code="mcp_runtime_unavailable",
                status_code=503,
            ) from error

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

    async def stream_chat(
        self, payload: dict[str, Any], *, harness_inputs: bool = False
    ) -> AsyncGenerator[bytes, None]:
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(
                    timeout=None, trust_env=self._TRUST_ENV
                ) as client:
                    async with client.stream(
                        "POST",
                        f"{self._base_url}/internal/v1/chat/stream",
                        json=payload,
                        headers=(
                            {"Uikana-Harness": "inputs-v1"} if harness_inputs else {}
                        ),
                    ) as response:
                        try:
                            response.raise_for_status()
                        except httpx.HTTPStatusError as error:
                            status_code = response.status_code
                            fallback_code = {
                                503: "ai_service_unavailable",
                                504: "ai_service_timeout",
                            }.get(status_code, "ai_service_error")
                            fallback_message = {
                                422: "AI 编排服务请求参数无效。",
                                503: "AI 编排服务暂不可用，请稍后重试。",
                                504: "AI 编排服务响应超时，请稍后重试。",
                            }.get(
                                status_code,
                                f"AI 编排服务流式调用失败（{status_code}）。",
                            )
                            try:
                                await response.aread()
                            except httpx.HTTPError:
                                raise AiServiceError(
                                    fallback_message,
                                    code=fallback_code,
                                    status_code=status_code,
                                ) from error
                            code, message = self._structured_error(
                                response,
                                fallback_code,
                                fallback_message,
                            )
                            raise AiServiceError(
                                message,
                                code=code,
                                status_code=status_code,
                            ) from error
                        async for chunk in response.aiter_bytes():
                            yield chunk
                return
            except httpx.ConnectError as error:
                if attempt == 0:
                    import asyncio as _asyncio

                    await _asyncio.sleep(1.0)
                    continue
                raise AiServiceError(
                    "AI 编排服务暂不可用，请稍后重试。",
                    code="ai_service_unavailable",
                    status_code=503,
                    request_not_sent=True,
                ) from error
            except httpx.HTTPError as error:
                raise AiServiceError(
                    "AI 编排服务流式调用失败，请稍后重试。",
                    code="ai_service_error",
                    status_code=502,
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
                features = frozenset(
                    item.strip()
                    for item in response.headers.get("Uikana-Harness", "").split(",")
                    if item.strip()
                    in {
                        "source-v1",
                        "inputs-v1",
                        "project-checks-v1",
                        "goal-turn-v1",
                        "readonly-subtask-v1",
                        "agent-team-v1",
                        "agent-team-tree-v1",
                        "goal-planner-v1",
                    }
                )
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 运行时健康检查失败。") from error
        except ValueError as error:
            raise AiServiceError("AI 运行时返回了无效响应。") from error

        if not isinstance(data, dict):
            raise AiServiceError("AI 运行时返回了无效响应。")
        instance, epoch = data.get("runtimeInstanceId"), data.get("runtimeEpoch")
        if isinstance(instance, str) and type(epoch) is int:
            self._harness_peer = (instance, epoch, features)
        else:
            self._harness_peer = None
        return cast(dict[str, Any], data)

    async def negotiate_harness(self) -> tuple[str, int, frozenset[str]] | None:
        """旧 AI、无法协商或运行实例已变化时沿用旧请求。"""
        if not getattr(self, "_base_url", None):
            return None
        try:
            health = await self.get_runtime_health()
        except AiServiceError:
            return None
        peer = getattr(self, "_harness_peer", None)
        if peer and peer[:2] == (
            health.get("runtimeInstanceId"),
            health.get("runtimeEpoch"),
        ):
            return self._harness_peer
        return None

    async def register_run_input(
        self, run_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=2, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/agent-runs/{run_id}/inputs",
                    json=payload,
                )
                if response.is_error:
                    raise AiServiceError(
                        "运行补充暂未确认。",
                        code="agent_input_delivery_pending",
                        status_code=response.status_code,
                    )
                data = response.json()
                if (
                    not isinstance(data, dict)
                    or data.get("inputId") != payload["inputId"]
                    or data.get("sequence") != payload["sequence"]
                    or data.get("state") not in {"buffered", "consumed", "late"}
                ):
                    raise ValueError("输入回执无效")
                return data
        except (httpx.HTTPError, ValueError) as error:
            raise AiServiceError(
                "运行补充暂未确认。",
                code="agent_input_delivery_pending",
                status_code=503,
            ) from error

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

    async def get_file_change_snapshot(
        self,
        handle: str,
    ) -> FileChangeSnapshotInternalOut:
        try:
            async with httpx.AsyncClient(
                timeout=15, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.get(
                    f"{self._base_url}/internal/v1/file-change-snapshots/{handle}"
                )
                if response.is_error:
                    raise self._snapshot_error(response)
                return FileChangeSnapshotInternalOut.model_validate(response.json())
        except AiServiceError:
            raise
        except httpx.ConnectError as error:
            raise AiServiceError(
                "AI 文件快照服务不可用。",
                code="ai_service_unavailable",
                status_code=503,
            ) from error
        except httpx.TimeoutException as error:
            raise AiServiceError(
                "AI 文件快照读取超时。",
                code="ai_service_timeout",
                status_code=504,
            ) from error
        except (httpx.HTTPError, ValueError, ValidationError) as error:
            raise AiServiceError(
                "AI 文件快照响应无效。",
                code="ai_service_invalid_response",
                status_code=502,
            ) from error

    async def acknowledge_file_change_snapshot(
        self,
        handle: str,
        request: FileChangeSnapshotAckInternalIn,
    ) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=15, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/file-change-snapshots/{handle}/ack",
                    json=request.model_dump(mode="json", by_alias=True),
                )
                if response.is_error:
                    raise self._snapshot_error(response)
                FileChangeSnapshotAckInternalOut.model_validate(response.json())
        except AiServiceError:
            raise
        except httpx.ConnectError as error:
            raise AiServiceError(
                "AI 文件快照确认服务不可用。",
                code="ai_service_unavailable",
                status_code=503,
            ) from error
        except httpx.TimeoutException as error:
            raise AiServiceError(
                "AI 文件快照确认超时。",
                code="ai_service_timeout",
                status_code=504,
            ) from error
        except (httpx.HTTPError, ValueError, ValidationError) as error:
            raise AiServiceError(
                "AI 文件快照确认响应无效。",
                code="ai_service_invalid_response",
                status_code=502,
            ) from error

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

    async def cancel_agent_run(self, run_id: str, payload: dict[str, Any]) -> bool:
        try:
            async with httpx.AsyncClient(
                timeout=10, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/agent-runs/{run_id}/cancel",
                    json=payload,
                )
                if response.status_code == 404:
                    return False
                response.raise_for_status()
                body: object = response.json()
                return body == {"status": "cancelled"}
        except (httpx.HTTPError, ValueError) as error:
            raise AiServiceError("取消运行暂未确认。") from error

    async def resolve_host_operation(
        self,
        *,
        run_id: str,
        operation_id: str,
        tool_call_id: str,
        status: str,
        result: dict[str, Any],
        error_code: str | None,
        extensions: dict[str, Any] | None,
    ) -> None:
        resolution_payload = {
            "status": status,
            "result": result,
            "errorCode": error_code,
            "extensions": extensions,
        }
        encoded = json.dumps(
            resolution_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        try:
            async with httpx.AsyncClient(
                timeout=30,
                trust_env=self._TRUST_ENV,
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/agent-runs/{run_id}/"
                    f"operations/{operation_id}/resolve",
                    json={
                        "toolCallId": tool_call_id,
                        "status": status,
                        "result": result,
                        "errorCode": error_code,
                        "resultSha256": hashlib.sha256(encoded).hexdigest(),
                        "extensions": extensions,
                    },
                )
                if response.is_error:
                    raise AiServiceError(
                        get_ai_service_error_message(
                            response,
                            "AI 宿主事务结果回灌失败。",
                        )
                    )
        except AiServiceError:
            raise
        except httpx.ConnectError as error:
            raise AiServiceError(self._unavailable_message()) from error
        except httpx.HTTPError as error:
            raise AiServiceError("AI 宿主事务结果回灌失败。") from error

    @staticmethod
    def _snapshot_error(response: httpx.Response) -> AiServiceError:
        code = "ai_snapshot_request_failed"
        message = "AI 文件快照请求失败。"
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            detail = payload.get("detail")
            if isinstance(detail, dict):
                raw_code = detail.get("code")
                raw_message = detail.get("message")
                if isinstance(raw_code, str) and raw_code:
                    code = raw_code
                if isinstance(raw_message, str) and raw_message:
                    message = raw_message
        return AiServiceError(message, code=code, status_code=response.status_code)

    async def resolve_agent_checkpoint(
        self,
        run_id: str,
        checkpoint_id: str,
        request: RunReadinessResolveInternalIn | RunReadinessCommitInternalIn,
    ) -> None:
        try:
            async with httpx.AsyncClient(
                timeout=10, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/agent-runs/{run_id}"
                    f"/checkpoints/{checkpoint_id}/resolve",
                    json=request.model_dump(mode="json", by_alias=True),
                )
                response.raise_for_status()
                result = RunReadinessResolveInternalOut.model_validate(response.json())
                if (result.run_id, result.checkpoint_id, result.sequence) != (
                    run_id,
                    checkpoint_id,
                    request.sequence,
                ):
                    raise ValueError("检查点回执不匹配。")
        except httpx.HTTPStatusError as error:
            raise AiServiceError(
                "AI 检查点复核未确认。", status_code=error.response.status_code
            ) from None
        except (httpx.HTTPError, ValueError):
            raise AiServiceError("AI 检查点复核暂不可用。") from None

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
        except httpx.HTTPStatusError as error:
            raise AiServiceError(
                "AI 运行时恢复失败。", status_code=error.response.status_code
            ) from None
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

    async def rerun_command_job(
        self,
        *,
        request_id: str,
        source_job_id: str,
        run_id: str,
        conversation_id: str,
        workspace_path: str,
        cwd: str,
        command: str,
        tool_approval_mode: str,
        permission_rules: list[dict[str, Any]],
        confirmed: bool,
    ) -> dict[str, Any]:
        payload = {
            "requestId": request_id,
            "sourceJobId": source_job_id,
            "runId": run_id,
            "conversationId": conversation_id,
            "workspacePath": workspace_path,
            "cwd": cwd,
            "command": command,
            "toolApprovalMode": tool_approval_mode,
            "permissionRules": permission_rules,
            "confirmed": confirmed,
        }
        try:
            async with httpx.AsyncClient(
                timeout=20, trust_env=self._TRUST_ENV
            ) as client:
                response = await client.post(
                    f"{self._base_url}/internal/v1/command-jobs/rerun",
                    json=payload,
                )
                if response.is_error:
                    code, message = self._structured_error(
                        response,
                        "ai_service_unavailable",
                        "AI 运行时暂不可用，无法重新运行命令任务。",
                    )
                    raise AiServiceError(
                        message,
                        code=code,
                        status_code=response.status_code,
                    )
                data: Any = response.json()
        except httpx.ConnectError as error:
            raise AiServiceError(
                "AI 运行时暂不可用，无法重新运行命令任务。",
                code="ai_service_unavailable",
                status_code=503,
                request_not_sent=True,
            ) from error
        except httpx.HTTPError as error:
            raise AiServiceError(
                "AI 运行时暂不可用，无法重新运行命令任务。",
                code="ai_service_unavailable",
                status_code=503,
            ) from error
        except ValueError as error:
            raise AiServiceError(
                "AI 运行时返回了无效的重新运行响应。",
                code="ai_service_unavailable",
                status_code=503,
            ) from error

        detail = data.get("detail") if isinstance(data, dict) else None
        if (
            not isinstance(data, dict)
            or data.get("ok") is not True
            or data.get("status") != "running"
            or not isinstance(detail, dict)
            or not isinstance(detail.get("jobId"), str)
            or detail.get("status") != "running"
            or detail.get("requestId") != request_id
            or detail.get("rerunFromJobId") != source_job_id
        ):
            raise AiServiceError(
                "AI 运行时返回了无效的重新运行响应。",
                code="ai_service_unavailable",
                status_code=503,
            )
        return {
            "jobId": detail["jobId"],
            "status": "running",
            "requestId": request_id,
            "rerunFromJobId": source_job_id,
        }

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
