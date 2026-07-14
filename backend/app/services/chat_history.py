from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ApiError
from app.models import (
    conversation_context_dividers,
    conversations,
    desktop_state,
    message_attachments,
    messages,
)
from app.models.chat_history import conversation_folders
from app.schemas.conversations import (
    AttachmentIn,
    AttachmentOut,
    ContextDividerCreateIn,
    ContextDividerOut,
    ContextLength,
    ConversationBranchCreateIn,
    ConversationBranchOut,
    ConversationCreateIn,
    ConversationOut,
    ConversationsOut,
    ConversationUpdateIn,
    DesktopStateOut,
    FolderCreateIn,
    FolderOut,
    FolderUpdateIn,
    MessageCreateIn,
    MessageOut,
    MessagesOut,
    MessageUpdateIn,
    context_length_from_db,
    context_length_to_db,
)

logger = logging.getLogger(__name__)

MessageRole = Literal["system", "user", "assistant"]


def now_utc() -> datetime:
    return datetime.now(UTC)


def datetime_from_millis(value: int | None) -> datetime:
    if value is None:
        return now_utc()
    return datetime.fromtimestamp(value / 1000, UTC)


def millis_from_datetime(value: Any) -> int:
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    elif isinstance(value, datetime):
        parsed = value
    else:
        return int(now_utc().timestamp() * 1000)

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp() * 1000)


def normalize_id(value: str | None, prefix: str) -> str:
    if value and value.strip():
        return value.strip()
    return f"{prefix}_{uuid4().hex}"


def normalize_title(value: str | None) -> str:
    title = (value or "").strip()
    return title or "新的会话"


def normalize_folder_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise ApiError(400, "invalid_folder_name", "文件夹名称不能为空。")
    return name


def is_record(value: Any) -> bool:
    return isinstance(value, dict)


def source_conversation_for_branch_query(conversation_id: str) -> Any:
    return (
        select(conversations)
        .where(conversations.c.id == conversation_id)
        .with_for_update()
    )


class ChatHistoryService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_conversations(self) -> ConversationsOut:
        await self._ensure_desktop_state()
        result = await self._session.execute(
            select(conversations).order_by(conversations.c.updated_at.desc())
        )
        rows = result.mappings().all()
        conversation_ids = {cast(str, row["id"]) for row in rows}
        active_conversation_id = await self._get_active_conversation_id()

        if active_conversation_id not in conversation_ids:
            active_conversation_id = None

        return ConversationsOut(
            conversations=[self._conversation_out(row) for row in rows],
            folders=await self._folders_sorted_by_activity(),
            activeConversationId=active_conversation_id,
        )

    async def create_folder(self, request: FolderCreateIn) -> FolderOut:
        folder_id = normalize_id(None, "folder")
        now = now_utc()
        try:
            await self._session.execute(
                insert(conversation_folders).values(
                    id=folder_id,
                    name=normalize_folder_name(request.name),
                    created_at=now,
                    updated_at=now,
                )
            )
        except SQLAlchemyError as error:
            raise ApiError(
                500,
                "folder_write_failed",
                "保存文件夹失败。",
            ) from error
        return await self._require_folder(folder_id)

    async def update_folder(
        self,
        folder_id: str,
        request: FolderUpdateIn,
    ) -> FolderOut:
        await self._require_folder(folder_id)
        try:
            await self._session.execute(
                update(conversation_folders)
                .where(conversation_folders.c.id == folder_id)
                .values(name=normalize_folder_name(request.name), updated_at=now_utc())
            )
        except SQLAlchemyError as error:
            raise ApiError(
                500,
                "folder_write_failed",
                "保存文件夹失败。",
            ) from error
        return await self._require_folder(folder_id)

    async def delete_folder(self, folder_id: str) -> None:
        await self._require_folder(folder_id)
        try:
            await self._session.execute(
                update(conversations)
                .where(conversations.c.folder_id == folder_id)
                .values(folder_id=None)
            )
            await self._session.execute(
                delete(conversation_folders).where(
                    conversation_folders.c.id == folder_id
                )
            )
        except SQLAlchemyError as error:
            raise ApiError(
                500,
                "folder_write_failed",
                "删除文件夹失败。",
            ) from error

    async def create_conversation(
        self, request: ConversationCreateIn
    ) -> ConversationOut:
        if request.folder_id is not None:
            await self._require_folder(request.folder_id)

        conversation_id = normalize_id(request.id, "conv")
        created_at = datetime_from_millis(request.created_at)
        updated_at = (
            datetime_from_millis(request.updated_at)
            if request.updated_at
            else created_at
        )

        try:
            await self._session.execute(
                insert(conversations).values(
                    id=conversation_id,
                    title=normalize_title(request.title),
                    folder_id=request.folder_id,
                    context_length=context_length_to_db(request.context_length),
                    created_at=created_at,
                    updated_at=updated_at,
                )
            )
        except IntegrityError as error:
            raise ApiError(409, "conversation_exists", "会话已存在。") from error
        except SQLAlchemyError as error:
            raise ApiError(
                500,
                "conversation_write_failed",
                "保存会话失败。",
            ) from error

        if request.folder_id is not None:
            await self._touch_folder(request.folder_id)

        return await self._require_conversation(conversation_id)

    async def branch_conversation(
        self,
        conversation_id: str,
        request: ConversationBranchCreateIn,
    ) -> ConversationBranchOut:
        source_result = await self._session.execute(
            source_conversation_for_branch_query(conversation_id)
        )
        source = source_result.mappings().first()
        if source is None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")

        target_result = await self._session.execute(
            select(messages)
            .where(messages.c.id == request.message_id)
            .where(messages.c.conversation_id == conversation_id)
        )
        target = target_result.mappings().first()
        if target is None:
            raise ApiError(404, "message_not_found", "消息不存在。")

        target_sort_order = cast(int, target["sort_order"])
        source_messages_result = await self._session.execute(
            select(messages)
            .where(messages.c.conversation_id == conversation_id)
            .where(messages.c.sort_order <= target_sort_order)
            .order_by(messages.c.sort_order.asc())
        )
        source_message_rows = source_messages_result.mappings().all()
        source_message_ids = [cast(str, row["id"]) for row in source_message_rows]
        attachment_rows = await self._attachment_rows_for_messages(source_message_ids)
        divider_rows = await self._context_divider_rows_for_messages(
            conversation_id,
            source_message_ids,
        )

        created_at = now_utc()
        branch_conversation_id = normalize_id(None, "conv")
        branch_title = (
            normalize_title(request.title)
            if request.title is not None
            else f"{cast(str, source['title'])} 的分支"
        )
        message_id_map = {
            cast(str, row["id"]): normalize_id(None, "msg")
            for row in source_message_rows
        }
        source_folder_id = cast(str | None, source["folder_id"])
        branch_folder_id = source_folder_id or normalize_id(None, "folder")

        try:
            if source_folder_id is None:
                await self._session.execute(
                    insert(conversation_folders).values(
                        id=branch_folder_id,
                        name=cast(str, source["title"]),
                        created_at=created_at,
                        updated_at=created_at,
                    )
                )
                await self._session.execute(
                    update(conversations)
                    .where(conversations.c.id == conversation_id)
                    .values(folder_id=branch_folder_id)
                )
            else:
                await self._session.execute(
                    update(conversation_folders)
                    .where(conversation_folders.c.id == branch_folder_id)
                    .values(updated_at=created_at)
                )

            await self._session.execute(
                insert(conversations).values(
                    id=branch_conversation_id,
                    title=branch_title,
                    folder_id=branch_folder_id,
                    context_length=cast(str, source["context_length"]),
                    created_at=created_at,
                    updated_at=created_at,
                    branched_from_conversation_id=conversation_id,
                    branched_from_message_id=request.message_id,
                )
            )
            await self._session.execute(
                insert(messages),
                [
                    {
                        "id": message_id_map[cast(str, row["id"])],
                        "conversation_id": branch_conversation_id,
                        "role": row["role"],
                        "content": row["content"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "sort_order": index,
                    }
                    for index, row in enumerate(source_message_rows)
                ],
            )
            if attachment_rows:
                await self._session.execute(
                    insert(message_attachments),
                    [
                        {
                            "id": uuid4(),
                            "message_id": message_id_map[cast(str, row["message_id"])],
                            "name": row["name"],
                            "size": row["size"],
                            "content": row["content"],
                            "sort_order": row["sort_order"],
                            "created_at": row["created_at"],
                        }
                        for row in attachment_rows
                    ],
                )
            if divider_rows:
                await self._session.execute(
                    insert(conversation_context_dividers),
                    [
                        {
                            "id": uuid4(),
                            "conversation_id": branch_conversation_id,
                            "message_id": message_id_map[cast(str, row["message_id"])],
                            "created_at": row["created_at"],
                        }
                        for row in divider_rows
                    ],
                )

            await self._ensure_desktop_state()
            await self._session.execute(
                update(desktop_state)
                .where(desktop_state.c.id == 1)
                .values(
                    active_conversation_id=branch_conversation_id,
                    updated_at=created_at,
                )
            )
        except SQLAlchemyError as error:
            raise ApiError(
                500,
                "conversation_branch_failed",
                "创建分支会话失败。",
            ) from error

        return ConversationBranchOut(
            conversation=await self._require_conversation(branch_conversation_id),
            messages=await self._messages_for_conversation(branch_conversation_id),
            contextDividers=await self._context_dividers_for_conversation(
                branch_conversation_id
            ),
            folder=await self._require_folder(branch_folder_id),
            sourceConversation=await self._require_conversation(conversation_id),
            sourceConversationId=conversation_id,
            sourceMessageId=request.message_id,
        )

    async def update_conversation(
        self, conversation_id: str, request: ConversationUpdateIn
    ) -> ConversationOut:
        current = await self._require_conversation(conversation_id)
        values: dict[str, Any] = {}
        should_touch_conversation = False

        if request.title is not None:
            values["title"] = normalize_title(request.title)
            should_touch_conversation = True
        if request.context_length is not None:
            values["context_length"] = context_length_to_db(request.context_length)
            should_touch_conversation = True
        if request.updated_at is not None:
            should_touch_conversation = True

        if should_touch_conversation:
            values["updated_at"] = datetime_from_millis(request.updated_at)

        folder_id_was_set = "folder_id" in request.model_fields_set
        if folder_id_was_set:
            if request.folder_id is not None:
                await self._require_folder(request.folder_id)
            values["folder_id"] = request.folder_id

        if not values:
            return current

        try:
            await self._session.execute(
                update(conversations)
                .where(conversations.c.id == conversation_id)
                .values(**values)
            )
        except SQLAlchemyError as error:
            raise ApiError(
                500,
                "conversation_write_failed",
                "保存会话失败。",
            ) from error

        if folder_id_was_set and current.folder_id != request.folder_id:
            await self._touch_folder_if_present(current.folder_id)
            await self._touch_folder_if_present(request.folder_id)

        return await self._require_conversation(conversation_id)

    async def delete_conversation(self, conversation_id: str) -> None:
        await self._require_conversation(conversation_id)
        message_ids = await self._message_ids_for_conversation(conversation_id)

        if message_ids:
            await self._session.execute(
                delete(conversation_context_dividers).where(
                    conversation_context_dividers.c.message_id.in_(message_ids)
                )
            )
            await self._session.execute(
                delete(message_attachments).where(
                    message_attachments.c.message_id.in_(message_ids)
                )
            )
            await self._session.execute(
                delete(messages).where(messages.c.conversation_id == conversation_id)
            )

        await self._session.execute(
            update(desktop_state)
            .where(desktop_state.c.id == 1)
            .where(desktop_state.c.active_conversation_id == conversation_id)
            .values(active_conversation_id=None, updated_at=now_utc())
        )
        await self._session.execute(
            delete(conversations).where(conversations.c.id == conversation_id)
        )

    async def list_messages(self, conversation_id: str) -> MessagesOut:
        await self._require_conversation(conversation_id)
        return MessagesOut(
            messages=await self._messages_for_conversation(conversation_id),
            contextDividers=await self._context_dividers_for_conversation(
                conversation_id
            ),
        )

    async def create_message(
        self, conversation_id: str, request: MessageCreateIn
    ) -> MessageOut:
        await self._require_conversation(conversation_id)
        message_id = normalize_id(request.id, "msg")
        created_at = datetime_from_millis(request.created_at)
        sort_order = await self._next_message_sort_order(conversation_id)

        try:
            await self._session.execute(
                insert(messages).values(
                    id=message_id,
                    conversation_id=conversation_id,
                    role=request.role,
                    content=request.content,
                    created_at=created_at,
                    updated_at=created_at,
                    sort_order=sort_order,
                )
            )
        except IntegrityError as error:
            raise ApiError(409, "message_exists", "消息已存在。") from error

        await self._replace_attachments(message_id, request.attachments)
        await self._touch_conversation(conversation_id)
        return await self._require_message(conversation_id, message_id)

    async def update_message(
        self, conversation_id: str, message_id: str, request: MessageUpdateIn
    ) -> MessageOut:
        await self._require_message(conversation_id, message_id)
        values: dict[str, Any] = {"updated_at": now_utc()}

        if request.content is not None:
            values["content"] = request.content

        await self._session.execute(
            update(messages)
            .where(messages.c.id == message_id)
            .where(messages.c.conversation_id == conversation_id)
            .values(**values)
        )

        if request.attachments is not None:
            await self._replace_attachments(message_id, request.attachments)

        await self._touch_conversation(conversation_id)
        return await self._require_message(conversation_id, message_id)

    async def delete_message(self, conversation_id: str, message_id: str) -> None:
        await self._require_message(conversation_id, message_id)
        await self._session.execute(
            delete(conversation_context_dividers).where(
                conversation_context_dividers.c.message_id == message_id
            )
        )
        await self._session.execute(
            delete(message_attachments).where(
                message_attachments.c.message_id == message_id
            )
        )
        await self._session.execute(
            delete(messages)
            .where(messages.c.id == message_id)
            .where(messages.c.conversation_id == conversation_id)
        )
        await self._touch_conversation(conversation_id)

    async def truncate_messages(
        self,
        conversation_id: str,
        from_message_id: str,
        include_from: bool,
    ) -> MessagesOut:
        message = await self._require_message(conversation_id, from_message_id)
        result = await self._session.execute(
            select(messages.c.sort_order)
            .where(messages.c.id == message.id)
            .where(messages.c.conversation_id == conversation_id)
        )
        from_sort_order = cast(int, result.scalar_one())
        operator = messages.c.sort_order >= from_sort_order
        if not include_from:
            operator = messages.c.sort_order > from_sort_order

        result = await self._session.execute(
            select(messages.c.id)
            .where(messages.c.conversation_id == conversation_id)
            .where(operator)
        )
        message_ids = [cast(str, row[0]) for row in result.all()]

        if message_ids:
            await self._session.execute(
                delete(conversation_context_dividers).where(
                    conversation_context_dividers.c.message_id.in_(message_ids)
                )
            )
            await self._session.execute(
                delete(message_attachments).where(
                    message_attachments.c.message_id.in_(message_ids)
                )
            )
            await self._session.execute(
                delete(messages).where(messages.c.id.in_(message_ids))
            )
            await self._touch_conversation(conversation_id)

        return await self.list_messages(conversation_id)

    async def create_context_divider(
        self,
        conversation_id: str,
        request: ContextDividerCreateIn,
    ) -> ContextDividerOut:
        await self._require_message(conversation_id, request.message_id)
        existing = await self._context_divider_for_message(
            conversation_id,
            request.message_id,
        )
        if existing is not None:
            return existing

        divider_id = uuid4()
        created_at = now_utc()
        try:
            await self._session.execute(
                insert(conversation_context_dividers).values(
                    id=divider_id,
                    conversation_id=conversation_id,
                    message_id=request.message_id,
                    created_at=created_at,
                )
            )
        except IntegrityError:
            existing = await self._context_divider_for_message(
                conversation_id,
                request.message_id,
            )
            if existing is not None:
                return existing
            raise

        await self._touch_conversation(conversation_id)
        return ContextDividerOut(
            messageId=request.message_id,
            createdAt=millis_from_datetime(created_at),
        )

    async def delete_context_divider(
        self,
        conversation_id: str,
        message_id: str,
    ) -> None:
        await self._require_conversation(conversation_id)
        existing = await self._context_divider_for_message(conversation_id, message_id)
        if existing is None:
            return

        await self._session.execute(
            delete(conversation_context_dividers)
            .where(conversation_context_dividers.c.conversation_id == conversation_id)
            .where(conversation_context_dividers.c.message_id == message_id)
        )
        await self._touch_conversation(conversation_id)

    async def get_context_controls(
        self,
        conversation_id: str,
    ) -> tuple[ContextLength, str | None]:
        conversation = await self._require_conversation(conversation_id)
        divider_id = await self._latest_context_divider_message_id(conversation_id)
        return conversation.context_length, divider_id

    async def save_desktop_state(
        self, active_conversation_id: str | None
    ) -> DesktopStateOut:
        await self._ensure_desktop_state()

        if active_conversation_id is not None:
            await self._require_conversation(active_conversation_id)

        await self._session.execute(
            update(desktop_state)
            .where(desktop_state.c.id == 1)
            .values(
                active_conversation_id=active_conversation_id,
                updated_at=now_utc(),
            )
        )
        return DesktopStateOut(activeConversationId=active_conversation_id)

    async def _ensure_desktop_state(self) -> None:
        result = await self._session.execute(
            select(desktop_state.c.id).where(desktop_state.c.id == 1)
        )
        if result.scalar_one_or_none() is not None:
            return

        now = now_utc()
        await self._session.execute(
            insert(desktop_state).values(
                id=1,
                active_conversation_id=None,
                legacy_chat_data_imported_at=None,
                legacy_chat_data_import_hash=None,
                created_at=now,
                updated_at=now,
            )
        )

    async def _get_active_conversation_id(self) -> str | None:
        result = await self._session.execute(
            select(desktop_state.c.active_conversation_id).where(
                desktop_state.c.id == 1
            )
        )
        return cast(str | None, result.scalar_one_or_none())

    async def _require_folder(self, folder_id: str) -> FolderOut:
        result = await self._session.execute(
            select(conversation_folders).where(conversation_folders.c.id == folder_id)
        )
        row = result.mappings().first()
        if row is None:
            raise ApiError(404, "folder_not_found", "文件夹不存在。")
        return self._folder_out(row)

    async def _folders_sorted_by_activity(self) -> list[FolderOut]:
        folder_result = await self._session.execute(select(conversation_folders))
        folder_rows = folder_result.mappings().all()
        if not folder_rows:
            return []

        child_activity_result = await self._session.execute(
            select(
                conversations.c.folder_id,
                func.max(conversations.c.updated_at).label("child_updated_at"),
            )
            .where(conversations.c.folder_id.is_not(None))
            .group_by(conversations.c.folder_id)
        )
        child_activity_by_folder_id = {
            cast(str, row["folder_id"]): row["child_updated_at"]
            for row in child_activity_result.mappings().all()
        }

        def sort_key(row: Any) -> tuple[float, str]:
            folder_updated_at = cast(datetime, row["updated_at"])
            child_updated_at = child_activity_by_folder_id.get(cast(str, row["id"]))
            effective_updated_at = (
                max(folder_updated_at, child_updated_at)
                if isinstance(child_updated_at, datetime)
                else folder_updated_at
            )
            return -effective_updated_at.timestamp(), cast(str, row["id"])

        return [self._folder_out(row) for row in sorted(folder_rows, key=sort_key)]

    async def _require_conversation(self, conversation_id: str) -> ConversationOut:
        result = await self._session.execute(
            select(conversations).where(conversations.c.id == conversation_id)
        )
        row = result.mappings().first()
        if row is None:
            raise ApiError(404, "conversation_not_found", "会话不存在。")
        return self._conversation_out(row)

    async def _require_message(
        self, conversation_id: str, message_id: str
    ) -> MessageOut:
        result = await self._session.execute(
            select(messages)
            .where(messages.c.id == message_id)
            .where(messages.c.conversation_id == conversation_id)
        )
        row = result.mappings().first()
        if row is None:
            raise ApiError(404, "message_not_found", "消息不存在。")
        return self._message_out(row, await self._attachments_for_message(message_id))

    async def _messages_for_conversation(
        self, conversation_id: str
    ) -> list[MessageOut]:
        result = await self._session.execute(
            select(messages)
            .where(messages.c.conversation_id == conversation_id)
            .order_by(messages.c.sort_order.asc())
        )
        rows = result.mappings().all()
        message_ids = [cast(str, row["id"]) for row in rows]
        attachments_by_message_id = await self._attachments_for_messages(message_ids)
        return [
            self._message_out(
                row, attachments_by_message_id.get(cast(str, row["id"]), [])
            )
            for row in rows
        ]

    async def _message_ids_for_conversation(self, conversation_id: str) -> list[str]:
        result = await self._session.execute(
            select(messages.c.id).where(messages.c.conversation_id == conversation_id)
        )
        return [cast(str, row[0]) for row in result.all()]

    async def _context_divider_for_message(
        self,
        conversation_id: str,
        message_id: str,
    ) -> ContextDividerOut | None:
        result = await self._session.execute(
            select(conversation_context_dividers)
            .where(conversation_context_dividers.c.conversation_id == conversation_id)
            .where(conversation_context_dividers.c.message_id == message_id)
        )
        row = result.mappings().first()
        if row is None:
            return None
        return ContextDividerOut(
            messageId=cast(str, row["message_id"]),
            createdAt=millis_from_datetime(row["created_at"]),
        )

    async def _context_dividers_for_conversation(
        self,
        conversation_id: str,
    ) -> list[str]:
        result = await self._session.execute(
            select(conversation_context_dividers.c.message_id)
            .select_from(
                conversation_context_dividers.join(
                    messages,
                    messages.c.id == conversation_context_dividers.c.message_id,
                )
            )
            .where(conversation_context_dividers.c.conversation_id == conversation_id)
            .order_by(messages.c.sort_order.asc())
        )
        return [cast(str, row[0]) for row in result.all()]

    async def _latest_context_divider_message_id(
        self,
        conversation_id: str,
    ) -> str | None:
        result = await self._session.execute(
            select(conversation_context_dividers.c.message_id)
            .select_from(
                conversation_context_dividers.join(
                    messages,
                    messages.c.id == conversation_context_dividers.c.message_id,
                )
            )
            .where(conversation_context_dividers.c.conversation_id == conversation_id)
            .order_by(messages.c.sort_order.desc())
            .limit(1)
        )
        return cast(str | None, result.scalar_one_or_none())

    async def _next_message_sort_order(self, conversation_id: str) -> int:
        result = await self._session.execute(
            select(func.coalesce(func.max(messages.c.sort_order), -1)).where(
                messages.c.conversation_id == conversation_id
            )
        )
        return int(result.scalar_one()) + 1

    async def _replace_attachments(
        self,
        message_id: str,
        attachments: list[AttachmentIn] | None,
    ) -> None:
        await self._session.execute(
            delete(message_attachments).where(
                message_attachments.c.message_id == message_id
            )
        )

        if not attachments:
            return

        created_at = now_utc()
        await self._session.execute(
            insert(message_attachments),
            [
                {
                    "id": uuid4(),
                    "message_id": message_id,
                    "name": attachment.name,
                    "size": attachment.size,
                    "content": attachment.content,
                    "sort_order": index,
                    "created_at": created_at,
                }
                for index, attachment in enumerate(attachments)
            ],
        )

    async def _attachments_for_message(self, message_id: str) -> list[AttachmentOut]:
        return (await self._attachments_for_messages([message_id])).get(message_id, [])

    async def _attachments_for_messages(
        self, message_ids: list[str]
    ) -> dict[str, list[AttachmentOut]]:
        if not message_ids:
            return {}

        result = await self._session.execute(
            select(message_attachments)
            .where(message_attachments.c.message_id.in_(message_ids))
            .order_by(message_attachments.c.sort_order.asc())
        )
        by_message_id: dict[str, list[AttachmentOut]] = {}
        for row in result.mappings().all():
            message_id = cast(str, row["message_id"])
            by_message_id.setdefault(message_id, []).append(
                AttachmentOut(
                    name=cast(str, row["name"]),
                    size=cast(int, row["size"]),
                    content=cast(str, row["content"]),
                )
            )
        return by_message_id

    async def _attachment_rows_for_messages(
        self,
        message_ids: list[str],
    ) -> list[Any]:
        if not message_ids:
            return []

        result = await self._session.execute(
            select(message_attachments)
            .where(message_attachments.c.message_id.in_(message_ids))
            .order_by(
                message_attachments.c.message_id.asc(),
                message_attachments.c.sort_order.asc(),
            )
        )
        return list(result.mappings().all())

    async def _context_divider_rows_for_messages(
        self,
        conversation_id: str,
        message_ids: list[str],
    ) -> list[Any]:
        if not message_ids:
            return []

        result = await self._session.execute(
            select(conversation_context_dividers)
            .select_from(
                conversation_context_dividers.join(
                    messages,
                    messages.c.id == conversation_context_dividers.c.message_id,
                )
            )
            .where(conversation_context_dividers.c.conversation_id == conversation_id)
            .where(conversation_context_dividers.c.message_id.in_(message_ids))
            .order_by(messages.c.sort_order.asc())
        )
        return list(result.mappings().all())

    async def _touch_conversation(self, conversation_id: str) -> None:
        await self._session.execute(
            update(conversations)
            .where(conversations.c.id == conversation_id)
            .values(updated_at=now_utc())
        )

    async def _touch_folder_if_present(self, folder_id: str | None) -> None:
        if folder_id is None:
            return
        await self._touch_folder(folder_id)

    async def _touch_folder(self, folder_id: str) -> None:
        await self._session.execute(
            update(conversation_folders)
            .where(conversation_folders.c.id == folder_id)
            .values(updated_at=now_utc())
        )

    def _folder_out(self, row: Any) -> FolderOut:
        return FolderOut(
            id=cast(str, row["id"]),
            name=cast(str, row["name"]),
            createdAt=millis_from_datetime(row["created_at"]),
            updatedAt=millis_from_datetime(row["updated_at"]),
        )

    def _conversation_out(self, row: Any) -> ConversationOut:
        return ConversationOut(
            id=cast(str, row["id"]),
            title=cast(str, row["title"]),
            folderId=cast(str | None, row["folder_id"]),
            contextLength=context_length_from_db(
                cast(str | None, row["context_length"])
            ),
            createdAt=millis_from_datetime(row["created_at"]),
            updatedAt=millis_from_datetime(row["updated_at"]),
        )

    def _message_out(self, row: Any, attachments: list[AttachmentOut]) -> MessageOut:
        return MessageOut(
            id=cast(str, row["id"]),
            role=cast(MessageRole, row["role"]),
            content=cast(str, row["content"]),
            createdAt=millis_from_datetime(row["created_at"]),
            attachments=attachments or None,
        )


async def import_legacy_chat_data_once(
    session: AsyncSession,
    legacy_path: Path,
) -> bool:
    if not legacy_path.exists():
        return False

    file_bytes = legacy_path.read_bytes()
    if not file_bytes.strip():
        logger.warning("旧聊天记录文件为空，已跳过导入：%s", legacy_path)
        return False

    file_hash = hashlib.sha256(file_bytes).hexdigest()
    service = ChatHistoryService(session)
    await service._ensure_desktop_state()

    result = await session.execute(
        select(desktop_state.c.legacy_chat_data_import_hash).where(
            desktop_state.c.id == 1
        )
    )
    if result.scalar_one_or_none() == file_hash:
        return False

    result = await session.execute(select(func.count()).select_from(conversations))
    if int(result.scalar_one()) > 0:
        logger.info("数据库已有聊天记录，已跳过旧 chat-data.json 自动导入。")
        return False

    try:
        parsed = json.loads(file_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        logger.warning("旧聊天记录 JSON 损坏，已跳过导入：%s", legacy_path)
        return False

    try:
        legacy_data = normalize_legacy_chat_data(parsed)
    except ValueError:
        logger.warning("旧聊天记录 JSON 结构无效，已跳过导入：%s", legacy_path)
        return False

    imported_at = now_utc()

    for conversation in legacy_data["conversations"]:
        await session.execute(insert(conversations).values(**conversation))

    for message in legacy_data["messages"]:
        attachments = message.pop("attachments")
        await session.execute(insert(messages).values(**message))
        if attachments:
            await session.execute(insert(message_attachments), attachments)

    active_conversation_id = legacy_data["active_conversation_id"]
    await session.execute(
        update(desktop_state)
        .where(desktop_state.c.id == 1)
        .values(
            active_conversation_id=active_conversation_id,
            legacy_chat_data_imported_at=imported_at,
            legacy_chat_data_import_hash=file_hash,
            updated_at=imported_at,
        )
    )
    return True


def normalize_legacy_chat_data(data: Any) -> dict[str, Any]:
    if not is_record(data):
        raise ValueError("legacy chat data must be an object")

    raw_conversations = data.get("conversations")
    raw_messages = data.get("messages")
    raw_active_id = data.get("activeConversationId")
    now = now_utc()
    normalized_conversations: list[dict[str, Any]] = []
    conversation_ids: set[str] = set()

    if isinstance(raw_conversations, list):
        for item in raw_conversations:
            if not is_record(item) or not isinstance(item.get("id"), str):
                continue
            conversation_id = item["id"].strip()
            if not conversation_id or conversation_id in conversation_ids:
                continue
            created_at = datetime_from_millis(
                read_legacy_timestamp(item.get("createdAt"))
            )
            updated_at = datetime_from_millis(
                read_legacy_timestamp(item.get("updatedAt"))
            )
            normalized_conversations.append(
                {
                    "id": conversation_id,
                    "title": normalize_title(cast(str | None, item.get("title"))),
                    "context_length": "infinite",
                    "created_at": created_at,
                    "updated_at": updated_at,
                }
            )
            conversation_ids.add(conversation_id)

    normalized_messages: list[dict[str, Any]] = []
    if isinstance(raw_messages, dict):
        for conversation_id, items in raw_messages.items():
            if conversation_id not in conversation_ids or not isinstance(items, list):
                continue
            for sort_order, item in enumerate(items):
                message = normalize_legacy_message(
                    conversation_id, item, sort_order, now
                )
                if message is not None:
                    normalized_messages.append(message)

    active_conversation_id = (
        raw_active_id
        if isinstance(raw_active_id, str) and raw_active_id in conversation_ids
        else None
    )
    return {
        "conversations": normalized_conversations,
        "messages": normalized_messages,
        "active_conversation_id": active_conversation_id,
    }


def read_legacy_timestamp(value: Any) -> int | None:
    if isinstance(value, int | float) and value > 0:
        return int(value)
    return None


def normalize_legacy_message(
    conversation_id: str,
    item: Any,
    sort_order: int,
    fallback_time: datetime,
) -> dict[str, Any] | None:
    if not is_record(item):
        return None

    message_id = item.get("id")
    role = item.get("role")
    content = item.get("content")
    if (
        not isinstance(message_id, str)
        or not message_id.strip()
        or role not in ("system", "user", "assistant")
        or not isinstance(content, str)
    ):
        return None

    created_at = datetime_from_millis(read_legacy_timestamp(item.get("createdAt")))
    if created_at is None:
        created_at = fallback_time

    attachments = [
        attachment
        for attachment in (
            normalize_legacy_attachment(message_id, attachment, index, fallback_time)
            for index, attachment in enumerate(item.get("attachments") or [])
        )
        if attachment is not None
    ]
    return {
        "id": message_id.strip(),
        "conversation_id": conversation_id,
        "role": role,
        "content": content,
        "created_at": created_at,
        "updated_at": created_at,
        "sort_order": sort_order,
        "attachments": attachments,
    }


def normalize_legacy_attachment(
    message_id: str,
    item: Any,
    sort_order: int,
    created_at: datetime,
) -> dict[str, Any] | None:
    if not is_record(item):
        return None

    name = item.get("name")
    size = item.get("size")
    content = item.get("content")
    if not isinstance(name, str) or not name.strip() or not isinstance(content, str):
        return None
    if not isinstance(size, int) or size < 0:
        size = len(content.encode("utf-8"))

    return {
        "id": uuid4(),
        "message_id": message_id,
        "name": name.replace("\r", " ").replace("\n", " ").strip(),
        "size": size,
        "content": content,
        "sort_order": sort_order,
        "created_at": created_at,
    }
