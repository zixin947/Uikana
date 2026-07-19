from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.api.agent_runtime import router as agent_runtime_router
from app.api.attachments import router as attachments_router
from app.api.chat import router as chat_router
from app.api.conversations import router as conversations_router
from app.api.health import router as health_router
from app.api.models import router as models_router
from app.api.rag import router as rag_router
from app.api.settings import router as settings_router
from app.api.workspace_files import router as workspace_files_router
from app.config import get_config
from app.dependencies import get_store
from app.errors import register_error_handlers
from app.services.agent_runtime import AgentRuntimeService, CommandJobEventSyncer
from app.services.ai_client import AiServiceClient
from app.services.file_changes import FileChangeService
from app.services.keychain import MacOSKeychain
from app.services.rag import RagService


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    config = get_config()
    store = get_store()
    await store.initialize()
    await RagService(
        store,
        ai_client := AiServiceClient(config.ai_service_url),
        MacOSKeychain(config.keychain_service, config.embedding_keychain_account),
        config.embedding_api_key,
    ).initialize()
    await FileChangeService(store).recover()
    await AgentRuntimeService(store, ai_client).reconcile_runtime()
    command_job_syncer = CommandJobEventSyncer(
        store,
        ai_client,
    )
    command_job_syncer.start()
    try:
        yield
    finally:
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
app.include_router(agent_runtime_router)
app.include_router(workspace_files_router)
app.include_router(attachments_router)
app.include_router(chat_router)
