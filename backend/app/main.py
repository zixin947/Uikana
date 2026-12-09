import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.api.agent_runtime import router as agent_runtime_router
from app.api.attachments import router as attachments_router
from app.api.automations import router as automations_router
from app.api.calendar import router as calendar_router
from app.api.chat import router as chat_router
from app.api.conversations import router as conversations_router
from app.api.desktop_notices import internal as desktop_notices_router
from app.api.health import router as health_router
from app.api.images import router as images_router
from app.api.kernel import router as kernel_router
from app.api.mcp import router as mcp_router
from app.api.model_channels import router as model_channels_router
from app.api.models import router as models_router
from app.api.network_proxy import router as network_proxy_router
from app.api.organizer import internal as organizer_internal_router
from app.api.organizer import router as todo_router
from app.api.project_memory import router as project_memory_router
from app.api.project_teams import router as project_teams_router
from app.api.rag import router as rag_router
from app.api.settings import router as settings_router
from app.api.skills import router as skills_router
from app.api.vault import internal as vault_internal_router
from app.api.vault import router as vault_router
from app.api.workbench import router as workbench_router
from app.api.workspace_files import router as workspace_files_router
from app.api.workspace_git import router as workspace_git_router
from app.config import get_config
from app.dependencies import get_store
from app.errors import register_error_handlers
from app.services.ai_client import AiServiceClient
from app.services.automations import get_automation_service, run_scheduler
from app.services.extensions import ExtensionRegistryService
from app.services.kernel_extensions import KNOWLEDGE_MCP_PATH
from app.services.kernel_knowledge import knowledge, knowledge_app
from app.services.keychain import MacOSKeychain, MacOSMcpSecretStore
from app.services.mcp import McpService
from app.services.model_signin import ChatGPTSignIn, CopilotSignIn
from app.services.organizer_tools import ORGANIZER_MCP_PATH, organizer, organizer_app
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
    mcp_secrets = MacOSMcpSecretStore(config.keychain_service)
    await ExtensionRegistryService(store, mcp_secrets).initialize()
    await SkillService(store).initialize()
    await McpService(store, mcp_secrets).initialize()
    await rag_service.initialize()
    automations = get_automation_service(store)
    await automations.recover()
    async with knowledge.session_manager.run(), organizer.session_manager.run():
        scheduler = asyncio.create_task(run_scheduler(store))
        try:
            yield
        finally:
            scheduler.cancel()
            await asyncio.gather(scheduler, return_exceptions=True)
            await automations.close()
            await ChatGPTSignIn(store).forget(logout=False)
            await CopilotSignIn(store).forget(logout=False)
            if store.kernel_runtime is not None:
                await store.kernel_runtime.control.close()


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
app.include_router(model_channels_router)
app.include_router(network_proxy_router)
app.include_router(project_teams_router)
app.include_router(project_memory_router)
app.include_router(rag_router)
app.include_router(conversations_router)
app.include_router(agent_runtime_router)
app.include_router(calendar_router)
app.include_router(todo_router)
app.include_router(organizer_internal_router)
app.include_router(desktop_notices_router)
app.include_router(automations_router)
app.include_router(skills_router)
app.include_router(mcp_router)
app.include_router(workspace_files_router)
app.include_router(workspace_git_router)
app.include_router(workbench_router)
app.include_router(attachments_router)
app.include_router(images_router)
app.include_router(chat_router)
app.include_router(kernel_router)
app.include_router(vault_router)
app.include_router(vault_internal_router)

app.mount(KNOWLEDGE_MCP_PATH, knowledge_app)
app.mount(ORGANIZER_MCP_PATH, organizer_app)
