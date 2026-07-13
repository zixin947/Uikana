from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.api.attachments import router as attachments_router
from app.api.chat import router as chat_router
from app.api.conversations import router as conversations_router
from app.api.health import router as health_router
from app.api.models import router as models_router
from app.api.settings import router as settings_router
from app.config import get_config
from app.db import dispose_engine, get_sessionmaker
from app.errors import register_error_handlers
from app.migrations import run_migrations_or_fail
from app.services.chat_history import import_legacy_chat_data_once


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await run_migrations_or_fail()
    config = get_config()
    async with get_sessionmaker()() as session:
        async with session.begin():
            await import_legacy_chat_data_once(
                session,
                config.data_dir / "chat-data.json",
            )
    try:
        yield
    finally:
        await dispose_engine()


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
app.include_router(conversations_router)
app.include_router(attachments_router)
app.include_router(chat_router)
