import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse

from dependencies import get_agent_runtime, get_chat_graph, get_gateway
from errors import OrchestrationError
from graphs.chat import ChatGraph
from llm.openai_compatible import OpenAICompatibleGateway
from runtime import AgentRuntime, RuntimeStateError
from schemas import (
    ApprovalDecisionInternalIn,
    ChatStreamInternalIn,
    CommandJobRerunInternalIn,
    FileChangeSnapshotAckInternalIn,
    FileChangeSnapshotAckInternalOut,
    FileChangeSnapshotInternalOut,
    ModelsListInternalIn,
    ModelsListInternalOut,
    RuntimeActionInternalOut,
    RuntimeHealthInternalOut,
    WorkspacePreflightInternalIn,
    WorkspacePreflightInternalOut,
)
from snapshot_spool import SnapshotSpoolError
from sse import encode_sse


def disable_uvicorn_access_logging() -> None:
    """AI internal URL 含一次性句柄，禁止 Uvicorn 记录 request line。"""
    logging.getLogger("uvicorn.access").disabled = True


disable_uvicorn_access_logging()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    disable_uvicorn_access_logging()
    yield
    await get_agent_runtime().close()


app = FastAPI(
    title="Uikana AI Service",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)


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
) -> StreamingResponse:
    async def stream_events() -> AsyncIterator[bytes]:
        try:
            if request.run_id is not None:
                try:
                    async for event, payload in runtime.stream(request):
                        yield encode_sse(event, payload)
                except asyncio.CancelledError:
                    raise
                except OrchestrationError as error:
                    runtime.mark_failed(request.run_id)
                    yield encode_sse(
                        "error",
                        {
                            "code": error.code,
                            "message": str(error),
                            "runId": request.run_id,
                        },
                    )
                return

            yield encode_sse("message", {"role": "assistant"})
            try:
                async for delta in graph.stream(request):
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
            yield encode_sse("done", {})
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
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> dict[str, Any]:
    return runtime.health()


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


@app.post(
    "/internal/v1/agent-runs/{run_id}/resume/stream",
    response_class=StreamingResponse,
)
async def resume_agent_run(
    run_id: str,
    runtime: AgentRuntime = Depends(get_agent_runtime),
) -> StreamingResponse:
    try:
        runtime.validate_resume(run_id)
    except RuntimeStateError as error:
        raise _runtime_http_error(error) from error

    async def stream_events() -> AsyncIterator[bytes]:
        try:
            async for event, payload in runtime.resume(run_id):
                yield encode_sse(event, payload)
        except asyncio.CancelledError:
            raise
        except OrchestrationError as error:
            runtime.mark_failed(run_id)
            yield encode_sse(
                "error",
                {"code": error.code, "message": str(error), "runId": run_id},
            )

    return StreamingResponse(
        stream_events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
