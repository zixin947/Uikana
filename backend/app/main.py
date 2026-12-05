import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.api.agent_runtime import router as agent_runtime_router
from app.api.attachments import router as attachments_router
from app.api.chat import recover_goal_rounds
from app.api.chat import router as chat_router
from app.api.context_compression import router as context_compression_router
from app.api.conversations import router as conversations_router
from app.api.harness import router as harness_router
from app.api.images import router as images_router
from app.api.health import router as health_router
from app.api.mcp import router as mcp_router
from app.api.models import router as models_router
from app.api.rag import router as rag_router
from app.api.kernel import router as kernel_router
from app.api.settings import router as settings_router
from app.api.skills import router as skills_router
from app.api.workspace_files import router as workspace_files_router
from app.api.workspace_git import router as workspace_git_router
from app.api.workbench import router as workbench_router
from app.config import get_config
from app.dependencies import get_settings_service, get_store
from app.errors import register_error_handlers
from app.services.agent_operations import AgentOperationService
from app.services.agent_runtime import AgentRuntimeService, CommandJobEventSyncer
from app.services.ai_client import AiServiceClient
from app.services.context_compression import (
    ContextCompressionRecoveryWorker,
    ContextCompressionService,
)
from app.services.extensions import ExtensionRegistryService
from app.services.file_changes import FileChangeService
from app.services.keychain import MacOSKeychain, MacOSMcpSecretStore
from app.services.mcp import McpOrphanCleanupWorker, McpService
from app.services.rag import RagService
from app.services.skills import SkillService


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    config = get_config()
    store = get_store()
    await store.initialize()
    ai_client = AiServiceClient(config.ai_service_url)
    rag_service = RagService(
        store,
        ai_client,
        MacOSKeychain(config.keychain_service, config.embedding_keychain_account),
        config.embedding_api_key,
    )
    context_service = ContextCompressionService(
        store, ai_client, get_settings_service(), rag_service
    )
    await context_service.initialize()
    mcp_secrets = MacOSMcpSecretStore(config.keychain_service)
    await ExtensionRegistryService(store, mcp_secrets).initialize()
    await SkillService(store).initialize()
    mcp_service = McpService(
        store,
        ai_client,
        mcp_secrets,
    )
    await mcp_service.initialize()
    mcp_cleanup_worker = McpOrphanCleanupWorker(mcp_service)
    await rag_service.initialize()
    await FileChangeService(store).recover()
    await AgentOperationService(store).recover()
    await AgentRuntimeService(store, ai_client).reconcile_runtime()
    from app.services.run_inputs import recover_inputs

    await recover_inputs(store, ai_client)
    context_worker = ContextCompressionRecoveryWorker(context_service)
    command_job_syncer = CommandJobEventSyncer(
        store,
        ai_client,
    )
    command_job_syncer.start()
    mcp_cleanup_worker.start()
    context_worker.start()
    goal_recovery = asyncio.create_task(
        recover_goal_rounds(
            store, ai_client, get_settings_service(), rag_service, mcp_service
        )
    )
    try:
        yield
    finally:
        goal_recovery.cancel()
        await asyncio.gather(goal_recovery, return_exceptions=True)
        pending_local = [*store.turn_restore_tasks, *store.agent_cancellations.values()]
        if pending_local:
            await asyncio.gather(*pending_local, return_exceptions=True)
        await context_worker.stop()
        await mcp_cleanup_worker.stop()
        await command_job_syncer.stop()


app = FastAPI(title="Uikana Business API", lifespan=lifespan)
config = get_config()
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.allowed_origins,
    allow_origin_regex=config.allowed_origin_regex,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "ETag",
        "X-Uikana-Slide-Index",
        "X-Uikana-Slide-Count",
        "X-Uikana-Preview-Degraded",
        "X-Uikana-Preview-Warnings",
    ],
    allow_private_network=True,
)


@app.middleware("http")
async def add_private_network_access_header(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    response: Response = await call_next(request)
    if request.headers.get("access-control-request-private-network") == "true":
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


register_error_handlers(app)
app.include_router(health_router, prefix="/api/v1/system")
app.include_router(settings_router)
app.include_router(models_router)
app.include_router(rag_router)
app.include_router(conversations_router)
app.include_router(context_compression_router)
app.include_router(agent_runtime_router)
app.include_router(harness_router)
app.include_router(skills_router)
app.include_router(mcp_router)
app.include_router(workspace_files_router)
app.include_router(workspace_git_router)
app.include_router(workbench_router)
app.include_router(attachments_router)
app.include_router(images_router)
app.include_router(chat_router)
app.include_router(kernel_router)
