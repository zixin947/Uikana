from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Response

from app.dependencies import get_ai_service_client, get_store
from app.errors import ApiError
from app.services.ai_client import AiServiceClient
from app.services.run_options import RunOptions, RunOptionsIn
from app.services.turn_restore import RestoreRequest, RestoreTarget, TurnRestore
from app.store import JsonObject, LocalStore

router = APIRouter(tags=["agent-harness"])
OPTIONS_ROUTE = "/api/v1/conversations/{conversationId}/run-options"
RESTORES_ROUTE = "/api/v1/conversations/{conversationId}/turn-restores"


@router.put(OPTIONS_ROUTE)
async def set_run_options(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: RunOptionsIn,
    store: LocalStore = Depends(get_store),
    client: AiServiceClient = Depends(get_ai_service_client),
) -> JsonObject:
    peer = await client.negotiate_harness()
    required = {"source-v1", "inputs-v1"}
    if request.auto_continue:
        required.add("goal-turn-v1")
    if request.project_checks:
        required.add("project-checks-v1")
    if request.read_only_subtasks:
        required.add("readonly-subtask-v1")
    if request.team_mode:
        required.add("agent-team-v1")
    if peer is None or not required <= peer[2]:
        raise ApiError(
            409, "agent_run_options_unsupported", "当前 AI 服务版本不支持所选运行方式。"
        )
    return await RunOptions(store, conversation_id).arm(request)


@router.get(OPTIONS_ROUTE)
async def get_run_options(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    response: Response,
    store: LocalStore = Depends(get_store),
) -> JsonObject | None:
    result, tag = await RunOptions(store, conversation_id).snapshot()
    if tag:
        response.headers["ETag"] = tag
    return result


@router.delete(OPTIONS_ROUTE)
async def pause_run_options(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    trigger: Annotated[
        str, Query(alias="triggerMessageId", min_length=1, max_length=160)
    ],
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await RunOptions(store, conversation_id).pause(trigger)


@router.post(RESTORES_ROUTE + "/preview")
async def preview_turn_restore(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: RestoreTarget,
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await TurnRestore(store, conversation_id).preview(request)


@router.put(RESTORES_ROUTE + "/{request_id}")
async def apply_turn_restore(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request_id: UUID,
    request: RestoreRequest,
    response: Response,
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    receipt = await TurnRestore(store, conversation_id).apply(request_id, request)
    if receipt["state"] == "recovery_required":
        response.status_code = 409
    elif receipt["state"] == "applying":
        response.status_code = 202
    return receipt


@router.get(RESTORES_ROUTE + "/{request_id}")
async def get_turn_restore(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request_id: UUID,
    store: LocalStore = Depends(get_store),
) -> JsonObject:
    return await TurnRestore(store, conversation_id).receipt(request_id)
