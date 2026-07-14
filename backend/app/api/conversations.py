from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db_session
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
)
from app.services.chat_history import ChatHistoryService

router = APIRouter(tags=["conversations"])


def get_chat_history_service(
    session: AsyncSession = Depends(get_db_session),
) -> ChatHistoryService:
    return ChatHistoryService(session)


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
) -> ConversationOut:
    return await service.update_conversation(conversation_id, request)


@router.delete("/api/v1/conversations/{conversation_id}", response_model=DeleteOut)
async def delete_conversation(
    conversation_id: str,
    service: ChatHistoryService = Depends(get_chat_history_service),
) -> DeleteOut:
    await service.delete_conversation(conversation_id)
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
