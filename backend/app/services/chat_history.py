from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import ApiError
from app.models import (
    conversation_context_dividers,
    conversations,
    desktop_state,
    message_attachments,
    messages,
)
from app.schemas.conversations import (
    AttachmentIn,
    AttachmentOut,
    ContextDividerCreateIn,
    ContextDividerOut,
    ContextLength,
    ConversationCreateIn,
    ConversationOut,
    ConversationsOut,
    ConversationUpdateIn,
    DesktopStateOut,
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


def is_record(value: Any) -> bool:
    return isinstance(value, dict)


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
            activeConversationId=active_conversation_id,
        )

    async def create_conversation(
        self, request: ConversationCreateIn
    ) -> ConversationOut:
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
                    context_length=context_length_to_db(request.context_length),
                    created_at=created_at,
                    updated_at=updated_at,
                )
            )
        except IntegrityError as error:
            raise ApiError(409, "conversation_exists", "会话已存在。") from error

        return await self._require_conversation(conversation_id)

    async def update_conversation(
        self, conversation_id: str, request: ConversationUpdateIn
    ) -> ConversationOut:
        await self._require_conversation(conversation_id)
        values: dict[str, Any] = {
            "updated_at": datetime_from_millis(request.updated_at)
        }

        if request.title is not None:
            values["title"] = normalize_title(request.title)
        if request.context_length is not None:
            values["context_length"] = context_length_to_db(request.context_length)

        await self._session.execute(
            update(conversations)
            .where(conversations.c.id == conversation_id)
            .values(**values)
        )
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

    async def _touch_conversation(self, conversation_id: str) -> None:
        await self._session.execute(
            update(conversations)
            .where(conversations.c.id == conversation_id)
            .values(updated_at=now_utc())
        )

    def _conversation_out(self, row: Any) -> ConversationOut:
        return ConversationOut(
            id=cast(str, row["id"]),
            title=cast(str, row["title"]),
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
