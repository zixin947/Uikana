from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.vault import has_vault_access
from app.config import get_config
from app.dependencies import (
    get_mcp_service,
    get_rag_service,
    get_settings_service,
    get_store,
)
from app.schemas.chat import ChatStreamIn
from app.services.extension_snapshot import ExtensionSnapshotService
from app.services.mcp import McpService
from app.services.rag import RagService
from app.services.kernel_runtime import get_kernel_runtime
from app.services.settings import SettingsService
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


@router.post("/stream", response_class=StreamingResponse)
async def stream_chat(
    request: ChatStreamIn,
    connection: Request,
    settings: SettingsService = Depends(get_settings_service),
    rag: RagService = Depends(get_rag_service),
    mcp: McpService = Depends(get_mcp_service),
    store: LocalStore = Depends(get_store),
) -> StreamingResponse:
    return await get_kernel_runtime(store).response(
        request,
        settings,
        get_config().kernel_binary,
        connection.scope.get("server"),
        ExtensionSnapshotService(store, mcp),
        rag,
        allow_vault=has_vault_access(connection),
    )
