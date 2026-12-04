from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query

from app.dependencies import (
    get_ai_service_client,
    get_extension_registry_service,
    get_store,
)
from app.schemas.conversations import (
    ContextDividerCreateIn,
    ContextDividerOut,
    ConversationBranchCreateIn,
    ConversationBranchOut,
    ConversationCreateIn,
    ConversationOut,
    ConversationsOut,
    ConversationUpdateIn,
    DeleteOut,
    DesktopStateIn,
    DesktopStateOut,
    FolderCreateIn,
    FolderOut,
    FolderUpdateIn,
    MessageCreateIn,
    MessageOut,
    MessagesOut,
    MessagesTruncateIn,
    MessageUpdateIn,
    ActivePlanOut,
    ActiveGoalOut,
    PlanDecisionIn,
    PlanOut,
)
from app.schemas.extensions import (
    ConversationExtensionOverridesIn,
    ConversationExtensionOverridesOut,
)
from app.schemas.rag import (
    ConversationRagSettingsIn,
    ConversationRagSettingsOut,
)
from app.services.ai_client import AiServiceClient
from app.services.chat_history import ChatHistoryService
from app.services.run_options import RunOptions
from app.services.extensions import ExtensionRegistryService
from app.store import LocalStore

router = APIRouter(tags=["conversations"])


def get_chat_history_service(
    store: LocalStore = Depends(get_store),
) -> ChatHistoryService:
    return ChatHistoryService(store)


@router.get("/api/v1/conversations", response_model=ConversationsOut)
async def list_conversations(
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ConversationsOut:
    return await service.list_conversations()


@router.post("/api/v1/conversation-folders", response_model=FolderOut)
async def create_folder(
    request: FolderCreateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> FolderOut:
    return await service.create_folder(request)


@router.patch("/api/v1/conversation-folders/{folder_id}", response_model=FolderOut)
async def update_folder(
    folder_id: str,
    request: FolderUpdateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> FolderOut:
    return await service.update_folder(folder_id, request)


@router.delete("/api/v1/conversation-folders/{folder_id}", response_model=DeleteOut)
async def delete_folder(
    folder_id: str,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> DeleteOut:
    await service.delete_folder(folder_id)
    return DeleteOut()


@router.post("/api/v1/conversations", response_model=ConversationOut)
async def create_conversation(
    request: ConversationCreateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ConversationOut:
    return await service.create_conversation(request)


@router.post(
    "/api/v1/conversations/{conversation_id}/branches",
    response_model=ConversationBranchOut,
)
async def branch_conversation(
    conversation_id: str,
    request: ConversationBranchCreateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ConversationBranchOut:
    return await service.branch_conversation(conversation_id, request)


@router.patch("/api/v1/conversations/{conversation_id}", response_model=ConversationOut)
async def update_conversation(
    conversation_id: str,
    request: ConversationUpdateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
    store: LocalStore = Depends(get_store),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> ConversationOut:
    if request.goal_status == "completed" and await RunOptions(
        store, conversation_id
    ).confirm_goal(if_match):
        return await service.get_conversation(conversation_id)
    return await service.update_conversation(conversation_id, request)


@router.put(
    "/api/v1/conversations/{conversationId}/rag-settings",
    response_model=ConversationRagSettingsOut,
)
async def update_conversation_rag_settings(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: ConversationRagSettingsIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ConversationRagSettingsOut:
    return await service.update_conversation_rag_settings(
        conversation_id,
        request.enabled,
    )


@router.get(
    "/api/v1/conversations/{conversationId}/extension-overrides",
    response_model=ConversationExtensionOverridesOut,
)
async def get_conversation_extension_overrides(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    service: ExtensionRegistryService = Depends(get_extension_registry_service),
) -> ConversationExtensionOverridesOut:
    return await service.get_overrides(conversation_id)


@router.put(
    "/api/v1/conversations/{conversationId}/extension-overrides",
    response_model=ConversationExtensionOverridesOut,
)
async def put_conversation_extension_overrides(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    request: ConversationExtensionOverridesIn,
    service: ExtensionRegistryService = Depends(get_extension_registry_service),
) -> ConversationExtensionOverridesOut:
    return await service.put_overrides(conversation_id, request)


@router.get(
    "/api/v1/conversations/{conversationId}/plans/active",
    response_model=ActivePlanOut,
)
async def get_active_plan(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ActivePlanOut:
    return ActivePlanOut(plan=await service.get_active_plan(conversation_id))


@router.get(
    "/api/v1/conversations/{conversationId}/goal",
    response_model=ActiveGoalOut,
)
async def get_active_goal(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ActiveGoalOut:
    return ActiveGoalOut(goal=await service.get_active_goal(conversation_id))


@router.post(
    "/api/v1/conversations/{conversationId}/plans/{planId}/decision",
    response_model=PlanOut,
)
async def decide_plan(
    conversation_id: Annotated[str, Path(alias="conversationId")],
    plan_id: Annotated[str, Path(alias="planId")],
    request: PlanDecisionIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> PlanOut:
    return await service.decide_plan(conversation_id, plan_id, request)


@router.delete("/api/v1/conversations/{conversation_id}", response_model=DeleteOut)
async def delete_conversation(
    conversation_id: str,
    confirm_terminate_jobs: bool = Query(False, alias="confirmTerminateJobs"),
    ai_client: AiServiceClient = Depends(get_ai_service_client),
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> DeleteOut:
    await service.delete_conversation(
        conversation_id,
        confirm_terminate_jobs=confirm_terminate_jobs,
        ai_client=ai_client,
    )
    return DeleteOut()


@router.get(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=MessagesOut,
)
async def list_messages(
    conversation_id: str,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> MessagesOut:
    return await service.list_messages(conversation_id)


@router.post(
    "/api/v1/conversations/{conversation_id}/messages",
    response_model=MessageOut,
)
async def create_message(
    conversation_id: str,
    request: MessageCreateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> MessageOut:
    return await service.create_message(conversation_id, request)


@router.patch(
    "/api/v1/conversations/{conversation_id}/messages/{message_id}",
    response_model=MessageOut,
)
async def update_message(
    conversation_id: str,
    message_id: str,
    request: MessageUpdateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> MessageOut:
    return await service.update_message(conversation_id, message_id, request)


@router.delete(
    "/api/v1/conversations/{conversation_id}/messages/{message_id}",
    response_model=DeleteOut,
)
async def delete_message(
    conversation_id: str,
    message_id: str,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> DeleteOut:
    await service.delete_message(conversation_id, message_id)
    return DeleteOut()


@router.post(
    "/api/v1/conversations/{conversation_id}/messages/truncate",
    response_model=MessagesOut,
)
async def truncate_messages(
    conversation_id: str,
    request: MessagesTruncateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> MessagesOut:
    return await service.truncate_messages(
        conversation_id,
        request.from_message_id,
        request.include_from,
    )


@router.post(
    "/api/v1/conversations/{conversation_id}/context-dividers",
    response_model=ContextDividerOut,
)
async def create_context_divider(
    conversation_id: str,
    request: ContextDividerCreateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> ContextDividerOut:
    return await service.create_context_divider(conversation_id, request)


@router.delete(
    "/api/v1/conversations/{conversation_id}/context-dividers/{message_id}",
    response_model=DeleteOut,
)
async def delete_context_divider(
    conversation_id: str,
    message_id: str,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> DeleteOut:
    await service.delete_context_divider(conversation_id, message_id)
    return DeleteOut()


@router.put("/api/v1/desktop-state", response_model=DesktopStateOut)
async def save_desktop_state(
    request: DesktopStateIn,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> DesktopStateOut:
    return await service.save_desktop_state(request.active_conversation_id)
