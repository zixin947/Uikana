import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from fastapi import (
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.types import Receive, Scope, Send

from agent_loop import (
    RunReadinessCommitInternalIn,
    RunReadinessResolveInternalIn,
    RunReadinessResolveInternalOut,
)
from context_compression.budget import (
    ContextBudgetInternalIn,
    ContextBudgetInternalOut,
    preflight_budget,
)
from context_compression.memory import ConversationMemoryError
from context_compression.models import (
    ContextCompressionInternalIn,
    ContextCompressionInternalOut,
    ContextEstimateInternalIn,
    ContextEstimateInternalOut,
    ContextMemoryRebuildInternalIn,
    ContextMemoryRebuildInternalOut,
)
from context_compression.service import (
    ContextCompressionEngine,
    ContextCompressionError,
)
from dependencies import (
    get_agent_runtime,
    get_chat_graph,
    get_context_compression_engine,
    get_gateway,
    get_mcp_host,
    get_rag_service,
)
from errors import OrchestrationError
from graphs.chat import ChatGraph
from harness.intent import classify_source_intent
from harness.protocol import (
    CancelRunInternalIn,
    RunInputInternalIn,
    RunInputInternalOut,
)
from llm.openai_compatible import OpenAICompatibleGateway
from mcp_runtime import McpHost, McpRuntimeError
from rag_service import RagService, RagServiceError
from rag_spike import capabilities as rag_capabilities
from rag_spike import maybe_run_packaged_spike
from runtime import AgentRuntime, RuntimeStateError
from schemas import (
    ApprovalDecisionInternalIn,
    ChatStreamInternalIn,
    CommandJobRerunInternalIn,
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotAckInternalOut,
    FileChangeSnapshotInternalOut,
    HostOperationResolutionInternalIn,
    McpCapabilityPageInternalOut,
    McpProbeInternalOut,
    McpServerManagementInternalIn,
    ModelsListInternalIn,
    ModelsListInternalOut,
    RagCapabilitiesInternalOut,
    RagIndexTaskInternalIn,
    RagIndexTaskInternalOut,
    RagSourceContentInternalOut,
    RuntimeActionInternalOut,
    RuntimeHealthInternalOut,
    WorkspacePreflightInternalIn,
    WorkspacePreflightInternalOut,
)
from snapshot_spool import SnapshotSpoolError
from sse import encode_sse

maybe_run_packaged_spike()


def disable_uvicorn_access_logging() -> None:
    """AI internal URL 含一次性句柄，禁止 Uvicorn 记录 request line。"""
    logging.getLogger("uvicorn.access").disabled = True


disable_uvicorn_access_logging()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    disable_uvicorn_access_logging()
    yield
    await asyncio.gather(
        get_agent_runtime().close(),
        get_rag_service().close(),
        get_context_compression_engine().close(),
    )


app = FastAPI(
    title="Uikana AI Service",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)


class _ResumeStreamingResponse(StreamingResponse):
    def __init__(
        self,
        content: AsyncIterator[bytes],
        runtime: AgentRuntime,
        run_id: str,
        token: str,
    ) -> None:
        super().__init__(
            content,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self._runtime = runtime
        self._run_id = run_id
        self._token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            # 即使响应头发送失败、正文迭代器从未启动，也必须释放预留票据。
            await self._runtime.release_resume_claim(self._run_id, self._token)


@app.exception_handler(RequestValidationError)
async def safe_internal_mcp_validation_error(
    request: Request,
    error: RequestValidationError,
) -> JSONResponse:
    if request.url.path == "/internal/v1/chat/stream" and isinstance(error.body, dict):
        messages = error.body.get("messages")
        if isinstance(messages, list) and any(
            isinstance(message, dict) and "images" in message for message in messages
        ):
            return JSONResponse(
                status_code=422,
                content={
                    "detail": {
                        "code": "chat_image_input_invalid",
                        "message": "图文消息参数无效。",
                    },
                },
            )
    if request.url.path.startswith(
        "/internal/v1/agent-runs/"
    ) and request.url.path.endswith("/inputs"):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "agent_input_invalid",
                    "message": "运行补充参数无效。",
                }
            },
        )
    if (
        request.url.path == "/internal/v1/chat/stream"
        and isinstance(error.body, dict)
        and ("sourceInput" in error.body or "source_input" in error.body)
    ):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "agent_protocol_invalid",
                    "message": "用户来源参数无效。",
                }
            },
        )
    if "/checkpoints/" in request.url.path and request.url.path.startswith(
        "/internal/v1/agent-runs/"
    ):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "agent_protocol_invalid",
                    "message": "Agent 完成检查请求参数无效。",
                }
            },
        )
    if request.url.path.startswith("/internal/v1/mcp/servers/"):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "mcp_protocol_error",
                    "message": "MCP 管理请求参数无效。",
                }
            },
        )
    if request.url.path.startswith("/internal/v1/context-compression/"):
        rebuild = request.url.path.endswith("/memory/rebuild")
        return JSONResponse(
            status_code=400 if rebuild else 422,
            content={
                "detail": {
                    "code": (
                        "context_memory_limit_exceeded"
                        if rebuild
                        else "context_compaction_invalid_request"
                    ),
                    "message": "上下文压缩请求参数无效。",
                }
            },
        )
    return await request_validation_exception_handler(request, error)


def _rag_http_error(error: RagServiceError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error)},
    )


@app.post(
    "/internal/v1/context-compression/budget",
    response_model=ContextBudgetInternalOut,
)
async def context_budget(request: ContextBudgetInternalIn) -> ContextBudgetInternalOut:
    return preflight_budget(request.chat)


@app.post(
    "/internal/v1/context-compression/memory/rebuild",
    response_model=ContextMemoryRebuildInternalOut,
)
async def rebuild_context_memory(
    request: ContextMemoryRebuildInternalIn,
    http_request: Request,
    engine: ContextCompressionEngine = Depends(get_context_compression_engine),
) -> ContextMemoryRebuildInternalOut:
    async def wait_for_disconnect() -> None:
        while (await http_request.receive())["type"] != "http.disconnect":
            pass

    try:
        return await engine.rebuild_memory(request, wait_for_disconnect)
    except ConversationMemoryError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": str(error)},
        ) from None


@app.post(
    "/internal/v1/context-compression/estimate",
    response_model=ContextEstimateInternalOut,
)
async def estimate_context_compression(
    request: ContextEstimateInternalIn,
    engine: ContextCompressionEngine = Depends(get_context_compression_engine),
) -> ContextEstimateInternalOut:
    return engine.estimate(request)


@app.post(
    "/internal/v1/context-compression/compact",
    response_model=ContextCompressionInternalOut,
)
async def compact_context_compression(
    request: ContextCompressionInternalIn,
    engine: ContextCompressionEngine = Depends(get_context_compression_engine),
) -> ContextCompressionInternalOut:
    try:
        return await engine.compact(request)
    except ContextCompressionError as error:
        raise HTTPException(
            status_code=503,
            detail={"code": error.code, "message": str(error)},
        ) from error


@app.post("/internal/v1/models/list", response_model=ModelsListInternalOut)
async def list_models(
    request: ModelsListInternalIn,
    gateway: OpenAICompatibleGateway = Depends(get_gateway),
) -> ModelsListInternalOut:
    try:
        models = await gateway.list_models(
            api_key=request.api_key.get_secret_value(),
            base_url=request.base_url,
        )
    except OrchestrationError as error:
        raise HTTPException(
            status_code=502,
            detail={"code": error.code, "message": str(error)},
        ) from error
    return ModelsListInternalOut(models=models)


@app.post("/internal/v1/chat/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamInternalIn,
    graph: ChatGraph = Depends(get_chat_graph),
    runtime: AgentRuntime = Depends(get_agent_runtime),
    rag_service: RagService = Depends(get_rag_service),
    context_compression_engine: ContextCompressionEngine = Depends(
        get_context_compression_engine
    ),
    harness: Annotated[str | None, Header(alias="Uikana-Harness")] = None,
) -> StreamingResponse:
    async def stream_events() -> AsyncIterator[bytes]:
        try:
            if (
                request.run_id is None
                and request.workspace_path is None
                and request.collaboration_mode != "plan"
            ):
                original = request.source_input
                text = (
                    (original.user.text if original and original.user else "")
                    if original is not None
                    else next(
                        (
                            m.content
                            for m in reversed(request.messages)
                            if m.role == "user"
                        ),
                        "",
                    )
                )
                if (original and original.confirmed_plan) or classify_source_intent(
                    text, "user"
                ) == "execution":
                    yield encode_sse(
                        "error",
                        {
                            "code": "workspace_required",
                            "message": "请先选择工作区，再发送需要实际执行的任务。",
                        },
                    )
                    return
            compressed_request = await context_compression_engine.prepare_chat(request)
            for memory_event in compressed_request._memory_events:
                yield encode_sse("message", memory_event)
            prepared = await rag_service.prepare_chat(compressed_request)
            for event, payload in prepared.events:
                yield encode_sse(event, payload)
            chat_request = prepared.request
            if chat_request.run_id is not None:
                try:
                    stream = (
                        runtime.stream(chat_request, accept_inputs=True)
                        if harness == "inputs-v1"
                        and (
                            chat_request.source_input is not None
                            or chat_request.team_tree
                        )
                        else runtime.stream(chat_request)
                    )
                    async for event, payload in stream:
                        yield encode_sse(event, payload)
                except asyncio.CancelledError:
                    raise
                except OrchestrationError as error:
                    runtime.mark_failed(chat_request.run_id)
                    yield encode_sse(
                        "error",
                        {
                            "code": error.code,
                            "message": str(error),
                            "runId": chat_request.run_id,
                        },
                    )
                return

            yield encode_sse("message", {"role": "assistant"})
            try:
                stream_events = getattr(graph, "stream_events", None)
                if callable(stream_events):
                    async for event, payload in stream_events(chat_request):
                        yield encode_sse(event, payload)
                else:
                    async for delta in graph.stream(chat_request):
                        yield encode_sse("delta", {"delta": delta})
            except asyncio.CancelledError:
                yield encode_sse("abort", {})
                return
            except OrchestrationError as error:
                yield encode_sse(
                    "error",
                    {"code": error.code, "message": str(error)},
                )
                return
            except Exception:
                import traceback

                traceback.print_exc()
                yield encode_sse(
                    "error",
                    {"code": "internal_error", "message": "内部错误，请查看服务日志。"},
                )
                return
            yield encode_sse(
                "done",
                {
                    **(
                        {"status": "plan_ready"}
                        if chat_request.collaboration_mode == "plan"
                        else {}
                    )
                },
            )
        except Exception:
            import traceback

            traceback.print_exc()
            yield encode_sse(
                "error",
                {"code": "fatal_error", "message": "服务内部致命错误，请查看日志。"},
            )

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get(
    "/internal/v1/runtime/health",
    response_model=RuntimeHealthInternalOut,
    response_model_by_alias=True,
)
async def runtime_health(
    response: Response,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    response.headers["Uikana-Harness"] = (
        "source-v1, inputs-v1, project-checks-v1, goal-turn-v1, "
        "readonly-subtask-v1, agent-team-v1, agent-team-tree-v1, goal-planner-v1"
    )
    return runtime.health()


@app.post("/internal/v1/agent-runs/{run_id}/inputs", response_model=RunInputInternalOut)
async def register_agent_input(
    run_id: str,
    item: RunInputInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> RunInputInternalOut:
    try:
        return runtime.offer_input(run_id, item)
    except RuntimeStateError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": str(error)},
        ) from error


@app.post(
    "/internal/v1/mcp/servers/{serverId}/probe",
    response_model=McpProbeInternalOut,
    response_model_by_alias=True,
)
async def probe_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    request: McpServerManagementInternalIn,
    host: McpHost = Depends(get_mcp_host),
) -> dict[str, Any]:
    if request.server.id != server_id:
        raise HTTPException(
            status_code=400,
            detail={"code": "mcp_protocol_error", "message": "MCP Server 标识不一致。"},
        )
    try:
        return await host.probe(
            request.server,
            request.workspace_path,
            request.workspace_id,
        )
    except McpRuntimeError as error:
        raise _mcp_http_error(error) from error


@app.post(
    "/internal/v1/mcp/servers/{serverId}/restart",
    response_model=McpProbeInternalOut,
    response_model_by_alias=True,
)
async def restart_mcp_server(
    server_id: Annotated[str, Path(alias="serverId")],
    request: McpServerManagementInternalIn,
    host: McpHost = Depends(get_mcp_host),
) -> dict[str, Any]:
    if request.server.id != server_id:
        raise HTTPException(
            status_code=400,
            detail={"code": "mcp_protocol_error", "message": "MCP Server 标识不一致。"},
        )
    try:
        return await host.restart(
            request.server,
            request.workspace_path,
            request.workspace_id,
        )
    except McpRuntimeError as error:
        raise _mcp_http_error(error) from error


@app.delete(
    "/internal/v1/mcp/servers/{serverId}/connection",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_mcp_connection(
    server_id: Annotated[str, Path(alias="serverId")],
    host: McpHost = Depends(get_mcp_host),
) -> None:
    await host.delete(server_id)


@app.post(
    "/internal/v1/mcp/servers/{serverId}/capabilities/query",
    response_model=McpCapabilityPageInternalOut,
    response_model_by_alias=True,
)
async def list_mcp_capabilities(
    server_id: Annotated[str, Path(alias="serverId")],
    request: McpServerManagementInternalIn,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=100),
    capability_type: Annotated[
        Literal["tool", "resource", "prompt"],
        Query(alias="type"),
    ] = "tool",
    host: McpHost = Depends(get_mcp_host),
) -> dict[str, Any]:
    if request.server.id != server_id:
        raise HTTPException(
            status_code=400,
            detail={"code": "mcp_protocol_error", "message": "MCP Server 标识不一致。"},
        )
    try:
        return await host.management_capabilities(
            request.server,
            request.workspace_path,
            request.workspace_id,
            capability_type,
            cursor=cursor,
            limit=limit,
        )
    except McpRuntimeError as error:
        raise _mcp_http_error(error) from error


@app.get(
    "/internal/v1/rag/capabilities",
    response_model=RagCapabilitiesInternalOut,
    response_model_by_alias=True,
)
async def rag_runtime_capabilities() -> RagCapabilitiesInternalOut:
    return rag_capabilities()


@app.put(
    "/internal/v1/rag/sources/{sourceId}/content",
    response_model=RagSourceContentInternalOut,
    response_model_by_alias=True,
)
async def stage_rag_source(
    source_id: Annotated[str, Path(alias="sourceId")],
    request: Request,
    content_sha256: str = Header(alias="X-Uikana-Content-Sha256"),
    media_type: str = Header(alias="X-Uikana-Media-Type"),
    display_name_b64: str = Header(alias="X-Uikana-Display-Name-B64"),
    rag_service: RagService = Depends(get_rag_service),
) -> RagSourceContentInternalOut:
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != (
        "application/octet-stream"
    ):
        raise HTTPException(
            status_code=415,
            detail={
                "code": "rag_unsupported_source",
                "message": "知识来源必须使用二进制流上传。",
            },
        )
    try:
        return await rag_service.stage_source(
            source_id=source_id,
            content_sha256=content_sha256,
            media_type=media_type,
            display_name_b64=display_name_b64,
            body=request.stream(),
        )
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/rag/index-tasks",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_rag_index_task(
    request: RagIndexTaskInternalIn,
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.create_index_task(request)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.get(
    "/internal/v1/rag/index-tasks/{taskId}",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
)
async def get_rag_index_task(
    task_id: Annotated[str, Path(alias="taskId")],
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.get_index_task(task_id)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/rag/index-tasks/{taskId}/resume",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
)
async def resume_rag_index_task(
    task_id: Annotated[str, Path(alias="taskId")],
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.resume_index_task(task_id)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/rag/index-tasks/{taskId}/cancel",
    response_model=RagIndexTaskInternalOut,
    response_model_by_alias=True,
)
async def cancel_rag_index_task(
    task_id: Annotated[str, Path(alias="taskId")],
    rag_service: RagService = Depends(get_rag_service),
) -> RagIndexTaskInternalOut:
    try:
        return await rag_service.cancel_index_task(task_id)
    except RagServiceError as error:
        raise _rag_http_error(error) from error


@app.post(
    "/internal/v1/workspace/preflight",
    response_model=WorkspacePreflightInternalOut,
    response_model_by_alias=True,
)
async def workspace_preflight(
    request: WorkspacePreflightInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    return await runtime.preflight_workspace(request)


@app.get(
    "/internal/v1/file-change-snapshots/{handle}",
    response_model=FileChangeSnapshotInternalOut,
    response_model_by_alias=True,
)
async def get_file_change_snapshot(
    handle: str,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        return await runtime.snapshot_spool.get(handle)
    except SnapshotSpoolError as error:
        raise _snapshot_http_error(error) from error


@app.post(
    "/internal/v1/file-change-snapshots/{handle}/ack",
    response_model=FileChangeSnapshotAckInternalOut,
    response_model_by_alias=True,
)
async def acknowledge_file_change_snapshot(
    handle: str,
    request: FileChangeSnapshotAckInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        return await runtime.snapshot_spool.acknowledge(
            handle,
            run_id=request.run_id,
            change_id=request.change_id,
            phase=request.phase,
            persisted_sha256=request.persisted_sha256,
        )
    except SnapshotSpoolError as error:
        raise _snapshot_http_error(error) from error


@app.post(
    "/internal/v1/agent-runs/{run_id}/approvals/{approval_id}",
    response_model=RuntimeActionInternalOut,
    response_model_by_alias=True,
)
async def resolve_approval(
    run_id: str,
    approval_id: str,
    request: ApprovalDecisionInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        return runtime.resolve_approval(run_id, approval_id, request)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from error


@app.post("/internal/v1/agent-runs/{run_id}/cancel")
async def cancel_agent_run(
    run_id: str,
    request: CancelRunInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, str]:
    try:
        return await runtime.cancel_run(run_id, request)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from error


@app.post(
    "/internal/v1/agent-runs/{run_id}/operations/{operation_id}/resolve",
    response_model=RuntimeActionInternalOut,
    response_model_by_alias=True,
)
async def resolve_host_operation(
    run_id: str,
    operation_id: str,
    request: HostOperationResolutionInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        return runtime.resolve_host_operation(run_id, operation_id, request)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from error


@app.post(
    "/internal/v1/agent-runs/{run_id}/resume/stream",
    response_class=StreamingResponse,
)
async def resume_agent_run(
    run_id: str,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> StreamingResponse:
    try:
        claim_token = runtime.reserve_resume(run_id)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from error

    async def stream_events() -> AsyncIterator[bytes]:
        try:
            async for event, payload in runtime.resume(run_id, claim_token=claim_token):
                yield encode_sse(event, payload)
        except asyncio.CancelledError:
            raise
        except OrchestrationError as error:
            runtime.mark_failed(run_id)
            yield encode_sse(
                "error",
                {"code": error.code, "message": str(error), "runId": run_id},
            )
        finally:
            await runtime.release_resume_claim(run_id, claim_token)

    return _ResumeStreamingResponse(stream_events(), runtime, run_id, claim_token)


@app.post(
    "/internal/v1/agent-runs/{runId}/checkpoints/{checkpointId}/resolve",
    response_model=RunReadinessResolveInternalOut,
    response_model_by_alias=True,
)
async def resolve_run_readiness(
    run_id: Annotated[str, Path(alias="runId")],
    checkpoint_id: Annotated[str, Path(alias="checkpointId")],
    request: Annotated[
        RunReadinessResolveInternalIn | RunReadinessCommitInternalIn,
        Body(discriminator="decision"),
    ],
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        return runtime.resolve_checkpoint(run_id, checkpoint_id, request)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from None


@app.get(
    "/internal/v1/command-jobs/events/stream",
    response_class=StreamingResponse,
)
async def stream_command_job_events(
    since: int = Query(default=0, ge=0),
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> StreamingResponse:
    async def stream_events() -> AsyncIterator[bytes]:
        async for payload in runtime.stream_job_events(since):
            yield encode_sse("message", payload)

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post(
    "/internal/v1/command-jobs/rerun",
    response_model=RuntimeActionInternalOut,
    response_model_by_alias=True,
)
async def rerun_command_job(
    request: CommandJobRerunInternalIn,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        result = await runtime.rerun_job(request)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from error
    return {"ok": True, "status": result["status"], "detail": result}


@app.post(
    "/internal/v1/command-jobs/{job_id}/kill",
    response_model=RuntimeActionInternalOut,
    response_model_by_alias=True,
)
async def kill_command_job(
    job_id: str,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    try:
        result = await runtime.kill_job(job_id)
    except OrchestrationError as error:
        if isinstance(error, RuntimeStateError):
            raise _runtime_http_error(error) from error
        raise HTTPException(
            status_code=404,
            detail={"code": error.code, "message": str(error)},
        ) from error
    return {"ok": True, "status": result["status"], "detail": result}


def _runtime_http_error(error: RuntimeStateError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error)},
    )


def _snapshot_http_error(error: SnapshotSpoolError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error)},
    )


def _mcp_http_error(error: McpRuntimeError) -> HTTPException:
    return HTTPException(
        status_code=error.status_code,
        detail={"code": error.code, "message": str(error)},
    )
