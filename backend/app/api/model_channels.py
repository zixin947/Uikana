from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.dependencies import get_settings_service, get_store
from app.errors import ApiError
from app.services.keychain import KeychainError
from app.services.model_channels import (
    ModelChannelIn,
    ModelChannelOut,
    ModelChannels,
    ModelChannelsOut,
    ModelRoutes,
)
from app.services.model_signin import ChatGPTSignIn, CopilotSignIn
from app.services.model_usage import summarize_usage
from app.services.settings import SettingsService
from app.store import JsonObject, LocalStore

router = APIRouter(prefix="/api/v1/models", tags=["models"])


@router.get("/channels", response_model=ModelChannelsOut)
async def list_channels(
    store: LocalStore = Depends(get_store),
    settings: SettingsService = Depends(get_settings_service),
) -> ModelChannelsOut:
    return await ModelChannels(store).summary(settings)


@router.post("/channels", response_model=ModelChannelOut)
async def create_channel(
    request: ModelChannelIn,
    store: LocalStore = Depends(get_store),
    settings: SettingsService = Depends(get_settings_service),
) -> ModelChannelOut:
    return await save_channel(None, request, store, settings)


@router.put("/channels/{id}", response_model=ModelChannelOut)
async def update_channel(
    id: UUID,
    request: ModelChannelIn,
    store: LocalStore = Depends(get_store),
    settings: SettingsService = Depends(get_settings_service),
) -> ModelChannelOut:
    return await save_channel(id, request, store, settings)


async def save_channel(
    id: UUID | None,
    request: ModelChannelIn,
    store: LocalStore,
    settings: SettingsService,
) -> ModelChannelOut:
    try:
        return await ModelChannels(store).save(id, request, settings)
    except KeychainError as error:
        raise ApiError(
            500, "channel_secret_store", "模型渠道凭据未能保存到系统钥匙串。"
        ) from error


@router.delete("/channels/{id}", status_code=204)
async def delete_channel(id: UUID, store: LocalStore = Depends(get_store)) -> Response:
    await ModelChannels(store).remove(id)
    return Response(status_code=204)


@router.put("/routes", response_model=ModelRoutes)
async def save_routes(
    routes: ModelRoutes, store: LocalStore = Depends(get_store)
) -> ModelRoutes:
    return await ModelChannels(store).assign(routes)


@router.get("/usage")
async def model_usage(
    days: int = Query(default=7, ge=1, le=31),
    conversation_id: str | None = Query(
        default=None, alias="conversationId", max_length=100
    ),
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await summarize_usage(store, days, conversation_id)


@router.get("/accounts")
async def accounts(store: LocalStore = Depends(get_store)) -> JsonObject:
    return {
        "chatgpt": await ChatGPTSignIn(store).status(),
        "copilot": await CopilotSignIn(store).status(),
    }


@router.post("/accounts/chatgpt")
async def start_chatgpt(store: LocalStore = Depends(get_store)) -> JsonObject:
    return {"url": await ChatGPTSignIn(store).start()}


@router.delete("/accounts/chatgpt", status_code=204)
async def forget_chatgpt(
    action: Literal["cancel", "logout"] = "cancel",
    store: LocalStore = Depends(get_store),
) -> Response:
    await ChatGPTSignIn(store).forget(logout=action == "logout")
    return Response(status_code=204)


@router.post("/accounts/copilot")
async def start_copilot(store: LocalStore = Depends(get_store)) -> JsonObject:
    return await CopilotSignIn(store).start()


@router.delete("/accounts/copilot", status_code=204)
async def forget_copilot(
    action: Literal["cancel", "logout"] = "cancel",
    store: LocalStore = Depends(get_store),
) -> Response:
    await CopilotSignIn(store).forget(logout=action == "logout")
    return Response(status_code=204)
