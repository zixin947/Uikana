from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from app.errors import ApiError
from app.schemas.conversations import (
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
)
from app.schemas.rag import (
    ConversationRagSettingsOut,
    RagCitationOut,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.rag import RAG_SETTINGS, pending_citations_relative
from app.store import JsonObject, LocalStore, now_ms

CONVERSATIONS_INDEX = "conversations/index.json"
FOLDERS_INDEX = "folders/index.json"
DESKTOP_STATE = "desktop-state.json"
COMMAND_JOBS_INDEX = "agent/command-jobs/index.json"


def normalize_id(value: str | None, prefix: str) -> str:
    text = (value or "").strip()
    return text or f"{prefix}_{uuid4().hex}"


def normalize_title(value: str | None) -> str:
    title = (value or "").strip()
    return title or "新对话"


def normalize_folder_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise ApiError(400, "invalid_folder_name", "文件夹名称不能为空。")
    return name


class ChatHistoryService:
    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def list_conversations(self) -> ConversationsOut:
        async with self._store.transaction():
            conversations = [
                self._conversation_out(item)
                for item in self._conversation_records()
                if item.get("deleted_at") is None
            ]
            conversations.sort(key=lambda item: (-item.updated_at, item.id))
            folders = self._folders_sorted_by_activity(conversations)
            state = self._store.read_json(DESKTOP_STATE, {})
            active_id = (
                state.get("activeConversationId") if isinstance(state, dict) else None
            )
            if active_id not in {item.id for item in conversations}:
                active_id = conversations[0].id if conversations else None
            return ConversationsOut(
                conversations=conversations,
                folders=folders,
                activeConversationId=active_id,
            )

    async def create_folder(self, request: FolderCreateIn) -> FolderOut:
        async with self._store.transaction():
            now = now_ms()
            record: JsonObject = {
                "id": f"folder_{uuid4().hex}",
                "name": normalize_folder_name(request.name),
                "kind": "manual",
                "workspace_id": None,
                "workspace_path": None,
                "created_at": now,
                "updated_at": now,
                "deleted_at": None,
            }
            folders = self._folder_records()
            folders.append(record)
            self._store.write_items(FOLDERS_INDEX, folders)
            return self._folder_out(record)

    async def update_folder(self, folder_id: str, request: FolderUpdateIn) -> FolderOut:
        async with self._store.transaction():
            folders = self._folder_records()
            record = self._find_active(
                folders, folder_id, "folder_not_found", "文件夹不存在。"
            )
            record["name"] = normalize_folder_name(request.name)
            record["updated_at"] = now_ms()
            self._store.write_items(FOLDERS_INDEX, folders)
            return self._folder_out(record)

    async def delete_folder(self, folder_id: str) -> None:
        async with self._store.transaction():
            folders = self._folder_records()
            record = self._find_active(
                folders, folder_id, "folder_not_found", "文件夹不存在。"
            )
            now = now_ms()
            conversations = self._conversation_records()
            for conversation in conversations:
                if (
                    conversation.get("folder_id") == folder_id
                    and conversation.get("deleted_at") is None
                ):
                    conversation["folder_id"] = None
            record["deleted_at"] = now
            record["updated_at"] = now
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._store.write_items(FOLDERS_INDEX, folders)

    async def create_conversation(
        self, request: ConversationCreateIn
    ) -> ConversationOut:
        async with self._store.transaction():
            folder: JsonObject | None = None
            if request.folder_id is not None:
                folder = self._require_folder_record(request.folder_id)
            workspace_id = (
                cast(str | None, folder.get("workspace_id"))
                if folder is not None and folder.get("kind") == "workspace"
                else None
            )
            workspace_path = (
                cast(str | None, folder.get("workspace_path"))
                if workspace_id is not None and folder is not None
                else None
            )
            now = now_ms()
            created_at = request.created_at or now
            record: JsonObject = {
                "id": normalize_id(request.id, "conv"),
                "title": normalize_title(request.title),
                "folder_id": request.folder_id,
                "workspace_id": workspace_id,
                "workspace_path": workspace_path,
                "workspace_platform": "macos",
                "context_length": request.context_length,
                "tool_approval_mode": "ask",
                "rag_enabled": self._default_rag_enabled(),
                "disabled_skill_ids": [],
                "disabled_mcp_server_ids": [],
                "extension_overrides_revision": 1,
                "extension_overrides_updated_at": created_at,
                "branched_from_conversation_id": None,
                "branched_from_message_id": None,
                "created_at": created_at,
                "updated_at": request.updated_at or created_at,
                "deleted_at": None,
            }
            conversations = self._conversation_records()
            if any(item.get("id") == record["id"] for item in conversations):
                raise ApiError(409, "conversation_exists", "会话已存在。")
            conversations.append(record)
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._store.write_json(
                DESKTOP_STATE,
                {
                    "activeConversationId": record["id"],
                    "recentWorkspaceId": workspace_id,
                },
            )
            if request.folder_id is not None:
                self._touch_folder(request.folder_id)
            return self._conversation_out(record)

    async def branch_conversation(
        self,
        conversation_id: str,
        request: ConversationBranchCreateIn,
    ) -> ConversationBranchOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            source = self._require_conversation_record(conversation_id, conversations)
            source_messages = self._current_messages(conversation_id)
            target_index = next(
                (
                    index
                    for index, message in enumerate(source_messages)
                    if message.get("id") == request.message_id
                ),
                None,
            )
            if target_index is None:
                raise ApiError(404, "message_not_found", "消息不存在。")

            folders = self._folder_records()
            folder_id = cast(str | None, source.get("folder_id"))
            if folder_id is None:
                now = now_ms()
                folder_id = f"folder_{uuid4().hex}"
                folder_record: JsonObject = {
                    "id": folder_id,
                    "name": normalize_title(cast(str, source.get("title"))),
                    "kind": "manual",
                    "workspace_id": None,
                    "workspace_path": None,
                    "created_at": now,
                    "updated_at": now,
                    "deleted_at": None,
                }
                folders.append(folder_record)
                source["folder_id"] = folder_id
            else:
                folder_record = self._find_active(
                    folders, folder_id, "folder_not_found", "文件夹不存在。"
                )

            now = now_ms()
            branch_id = f"conv_{uuid4().hex}"
            target_source = source_messages[target_index]
            branch: JsonObject = {
                "id": branch_id,
                "title": (
                    normalize_title(request.title)
                    if request.title is not None
                    else f"{source['title']} 的分支"
                ),
                "folder_id": folder_id,
                "workspace_id": source.get("workspace_id"),
                "workspace_path": source.get("workspace_path"),
                "workspace_platform": source.get("workspace_platform", "macos"),
                "context_length": source.get("context_length", "infinite"),
                "tool_approval_mode": source.get("tool_approval_mode", "ask"),
                "rag_enabled": source.get(
                    "rag_enabled",
                    self._default_rag_enabled(),
                ),
                "disabled_skill_ids": [],
                "disabled_mcp_server_ids": [],
                "extension_overrides_revision": 1,
                "extension_overrides_updated_at": now,
                "branched_from_conversation_id": conversation_id,
                "branched_from_message_id": request.message_id,
                "created_at": now,
                "updated_at": now,
                "deleted_at": None,
            }
            conversations.append(branch)

            id_map: dict[str, str] = {}
            copied: list[JsonObject] = []
            for order, source_message in enumerate(source_messages[: target_index + 1]):
                new_id = f"msg_{uuid4().hex}"
                id_map[cast(str, source_message["id"])] = new_id
                copied_message = {
                    **source_message,
                    "id": new_id,
                    "conversation_id": branch_id,
                    "sort_order": order,
                    "attachments": [
                        {**attachment}
                        for attachment in source_message.get("attachments", [])
                    ],
                }
                copied.append(copied_message)
                self._append_message(branch_id, "upsert", copied_message)

            source_dividers = self._divider_records(conversation_id)
            copied_dividers = [
                {
                    "message_id": id_map[item["message_id"]],
                    "created_at": item.get("created_at", now),
                }
                for item in source_dividers
                if item.get("message_id") in id_map
            ]
            self._write_dividers(branch_id, copied_dividers)
            folder_record["updated_at"] = now
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._store.write_items(FOLDERS_INDEX, folders)
            self._store.write_json(
                DESKTOP_STATE,
                {
                    "activeConversationId": branch_id,
                    "recentWorkspaceId": branch.get("workspace_id"),
                },
            )
            return ConversationBranchOut(
                conversation=self._conversation_out(branch),
                messages=[self._message_out(item) for item in copied],
                contextDividers=[item["message_id"] for item in copied_dividers],
                folder=self._folder_out(folder_record),
                sourceConversation=self._conversation_out(source),
                sourceConversationId=conversation_id,
                sourceMessageId=cast(str, target_source["id"]),
            )

    async def update_conversation(
        self,
        conversation_id: str,
        request: ConversationUpdateIn,
    ) -> ConversationOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            record = self._require_conversation_record(conversation_id, conversations)
            if "folder_id" in request.model_fields_set:
                if request.folder_id is not None:
                    self._require_folder_record(request.folder_id)
                old_folder = cast(str | None, record.get("folder_id"))
                record["folder_id"] = request.folder_id
                if old_folder is not None:
                    self._touch_folder(old_folder)
                if request.folder_id is not None:
                    self._touch_folder(request.folder_id)
            if request.title is not None:
                record["title"] = normalize_title(request.title)
            if request.context_length is not None:
                record["context_length"] = request.context_length
            if request.title is not None or request.context_length is not None:
                record["updated_at"] = request.updated_at or now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._conversation_out(record)

    async def update_conversation_rag_settings(
        self,
        conversation_id: str,
        enabled: bool,
    ) -> ConversationRagSettingsOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            record = self._require_conversation_record(conversation_id, conversations)
            record["rag_enabled"] = enabled
            record["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return ConversationRagSettingsOut(
                conversationId=conversation_id,
                enabled=enabled,
                updatedAt=datetime.now(UTC),
            )

    async def delete_conversation(
        self,
        conversation_id: str,
        *,
        confirm_terminate_jobs: bool = False,
        ai_client: AiServiceClient | None = None,
    ) -> None:
        async with self._store.transaction():
            conversations = self._conversation_records()
            record = self._require_conversation_record(conversation_id, conversations)
            jobs = self._store.read_items(COMMAND_JOBS_INDEX)
            running = [
                item
                for item in jobs
                if item.get("conversation_id") == conversation_id
                and item.get("status") == "running"
            ]
            if running and not confirm_terminate_jobs:
                raise ApiError(
                    409,
                    "conversation_has_running_jobs",
                    "会话仍有运行中的命令任务。",
                )
            if running:
                if ai_client is None:
                    raise ApiError(502, "command_job_kill_failed", "AI 运行时不可用。")
                for job in running:
                    try:
                        await ai_client.kill_command_job(cast(str, job["id"]))
                    except AiServiceError as error:
                        raise ApiError(
                            502,
                            "command_job_kill_failed",
                            "终止命令任务失败。",
                        ) from error
                now = now_ms()
                for job in running:
                    job["status"] = "killed"
                    job["updated_at"] = now
                    job["finished_at"] = now
                self._store.write_items(COMMAND_JOBS_INDEX, jobs)
            record["deleted_at"] = now_ms()
            state = self._store.read_json(DESKTOP_STATE, {})
            if (
                isinstance(state, dict)
                and state.get("activeConversationId") == conversation_id
            ):
                next_id = next(
                    (
                        item["id"]
                        for item in conversations
                        if item.get("deleted_at") is None
                        and item.get("id") != conversation_id
                    ),
                    None,
                )
                state["activeConversationId"] = next_id
                self._store.write_json(DESKTOP_STATE, state)
            self._store.write_items(CONVERSATIONS_INDEX, conversations)

    async def list_messages(self, conversation_id: str) -> MessagesOut:
        async with self._store.transaction():
            self._require_conversation_record(conversation_id)
            return self._messages_out(conversation_id)

    async def create_message(
        self, conversation_id: str, request: MessageCreateIn
    ) -> MessageOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            conversation = self._require_conversation_record(
                conversation_id, conversations
            )
            messages = self._current_messages(conversation_id)
            message_id = normalize_id(request.id, "msg")
            if any(item.get("id") == message_id for item in messages):
                raise ApiError(409, "message_exists", "消息已存在。")
            record: JsonObject = {
                "id": message_id,
                "conversation_id": conversation_id,
                "role": request.role,
                "content": request.content,
                "created_at": request.created_at or now_ms(),
                "sort_order": len(messages),
                "attachments": [
                    item.model_dump() for item in (request.attachments or [])
                ],
                "rag_citations": self._message_citations_for_create(
                    conversation_id,
                    request,
                    messages,
                    conversation,
                ),
            }
            self._append_message(conversation_id, "upsert", record)
            conversation["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._message_out(record)

    async def update_message(
        self,
        conversation_id: str,
        message_id: str,
        request: MessageUpdateIn,
    ) -> MessageOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            conversation = self._require_conversation_record(
                conversation_id, conversations
            )
            record = self._require_message_record(conversation_id, message_id)
            if request.content is not None:
                record["content"] = request.content
            if request.attachments is not None:
                record["attachments"] = [
                    item.model_dump() for item in request.attachments
                ]
            self._append_message(conversation_id, "upsert", record)
            conversation["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._message_out(record)

    async def delete_message(self, conversation_id: str, message_id: str) -> None:
        async with self._store.transaction():
            conversations = self._conversation_records()
            conversation = self._require_conversation_record(
                conversation_id, conversations
            )
            self._require_message_record(conversation_id, message_id)
            self._append_message(conversation_id, "delete", {"id": message_id})
            dividers = [
                item
                for item in self._divider_records(conversation_id)
                if item.get("message_id") != message_id
            ]
            self._write_dividers(conversation_id, dividers)
            conversation["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)

    async def truncate_messages(
        self,
        conversation_id: str,
        from_message_id: str,
        include_from: bool,
    ) -> MessagesOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            conversation = self._require_conversation_record(
                conversation_id, conversations
            )
            messages = self._current_messages(conversation_id)
            index = next(
                (
                    i
                    for i, item in enumerate(messages)
                    if item.get("id") == from_message_id
                ),
                None,
            )
            if index is None:
                raise ApiError(404, "message_not_found", "消息不存在。")
            start = index if include_from else index + 1
            removed_ids = {cast(str, item["id"]) for item in messages[start:]}
            for message_id in removed_ids:
                self._append_message(conversation_id, "delete", {"id": message_id})
            self._write_dividers(
                conversation_id,
                [
                    item
                    for item in self._divider_records(conversation_id)
                    if item.get("message_id") not in removed_ids
                ],
            )
            conversation["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._messages_out(conversation_id)

    async def create_context_divider(
        self,
        conversation_id: str,
        request: ContextDividerCreateIn,
    ) -> ContextDividerOut:
        async with self._store.transaction():
            self._require_conversation_record(conversation_id)
            self._require_message_record(conversation_id, request.message_id)
            dividers = self._divider_records(conversation_id)
            existing = next(
                (
                    item
                    for item in dividers
                    if item.get("message_id") == request.message_id
                ),
                None,
            )
            if existing is None:
                existing = {"message_id": request.message_id, "created_at": now_ms()}
                dividers.append(existing)
                self._write_dividers(conversation_id, dividers)
            return ContextDividerOut(
                messageId=request.message_id,
                createdAt=cast(int, existing["created_at"]),
            )

    async def delete_context_divider(
        self, conversation_id: str, message_id: str
    ) -> None:
        async with self._store.transaction():
            self._require_conversation_record(conversation_id)
            self._write_dividers(
                conversation_id,
                [
                    item
                    for item in self._divider_records(conversation_id)
                    if item.get("message_id") != message_id
                ],
            )

    async def get_context_controls(
        self, conversation_id: str
    ) -> tuple[ContextLength, str | None]:
        async with self._store.transaction():
            conversation = self._require_conversation_record(conversation_id)
            dividers = sorted(
                self._divider_records(conversation_id),
                key=lambda item: cast(int, item.get("created_at", 0)),
            )
            return (
                cast(ContextLength, conversation.get("context_length", "infinite")),
                cast(str | None, dividers[-1].get("message_id")) if dividers else None,
            )

    async def get_agent_runtime_context(
        self, conversation_id: str
    ) -> dict[str, str | None]:
        async with self._store.transaction():
            conversation = self._require_conversation_record(conversation_id)
            return {
                "workspacePath": cast(str | None, conversation.get("workspace_path")),
                "workspacePlatform": cast(
                    str, conversation.get("workspace_platform", "macos")
                ),
                "toolApprovalMode": cast(
                    str, conversation.get("tool_approval_mode", "ask")
                ),
            }

    async def save_desktop_state(
        self, active_conversation_id: str | None
    ) -> DesktopStateOut:
        async with self._store.transaction():
            if active_conversation_id is not None:
                self._require_conversation_record(active_conversation_id)
            state = self._store.read_json(DESKTOP_STATE, {})
            recent_workspace = (
                state.get("recentWorkspaceId") if isinstance(state, dict) else None
            )
            self._store.write_json(
                DESKTOP_STATE,
                {
                    "activeConversationId": active_conversation_id,
                    "recentWorkspaceId": recent_workspace,
                },
            )
            return DesktopStateOut(activeConversationId=active_conversation_id)

    def _conversation_records(self) -> list[JsonObject]:
        records = self._store.read_items(CONVERSATIONS_INDEX)
        default = self._default_rag_enabled()
        for record in records:
            record.setdefault("rag_enabled", default)
        return records

    def _folder_records(self) -> list[JsonObject]:
        return self._store.read_items(FOLDERS_INDEX)

    def _require_conversation_record(
        self,
        conversation_id: str,
        records: list[JsonObject] | None = None,
    ) -> JsonObject:
        return self._find_active(
            records or self._conversation_records(),
            conversation_id,
            "conversation_not_found",
            "会话不存在。",
        )

    def _require_folder_record(self, folder_id: str) -> JsonObject:
        return self._find_active(
            self._folder_records(), folder_id, "folder_not_found", "文件夹不存在。"
        )

    @staticmethod
    def _find_active(
        records: list[JsonObject],
        record_id: str,
        code: str,
        message: str,
    ) -> JsonObject:
        record = next(
            (
                item
                for item in records
                if item.get("id") == record_id and item.get("deleted_at") is None
            ),
            None,
        )
        if record is None:
            raise ApiError(404, code, message)
        return record

    def _messages_relative(self, conversation_id: str) -> str:
        safe_id = self._store.opaque_component(conversation_id)
        return f"conversations/{safe_id}/messages.jsonl"

    def _dividers_relative(self, conversation_id: str) -> str:
        safe_id = self._store.opaque_component(conversation_id)
        return f"conversations/{safe_id}/context-dividers.json"

    def _append_message(
        self, conversation_id: str, operation: str, message: JsonObject
    ) -> None:
        self._store.append_jsonl(
            self._messages_relative(conversation_id),
            {"op": operation, "message": message, "at": now_ms()},
        )

    def _current_messages(self, conversation_id: str) -> list[JsonObject]:
        current: dict[str, JsonObject] = {}
        for event in self._store.read_jsonl(self._messages_relative(conversation_id)):
            message = event.get("message")
            if not isinstance(message, dict) or not isinstance(message.get("id"), str):
                continue
            message_id = cast(str, message["id"])
            if event.get("op") == "delete":
                current.pop(message_id, None)
            else:
                current[message_id] = message
        return sorted(
            current.values(),
            key=lambda item: (
                cast(int, item.get("sort_order", 0)),
                cast(str, item["id"]),
            ),
        )

    def _require_message_record(
        self, conversation_id: str, message_id: str
    ) -> JsonObject:
        record = next(
            (
                item
                for item in self._current_messages(conversation_id)
                if item.get("id") == message_id
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "message_not_found", "消息不存在。")
        return record

    def _divider_records(self, conversation_id: str) -> list[JsonObject]:
        payload = self._store.read_json(
            self._dividers_relative(conversation_id), {"items": []}
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            return []
        return [item for item in payload["items"] if isinstance(item, dict)]

    def _write_dividers(self, conversation_id: str, dividers: list[JsonObject]) -> None:
        self._store.write_json(
            self._dividers_relative(conversation_id), {"items": dividers}
        )

    def _messages_out(self, conversation_id: str) -> MessagesOut:
        return MessagesOut(
            messages=[
                self._message_out(item)
                for item in self._current_messages(conversation_id)
            ],
            contextDividers=[
                cast(str, item["message_id"])
                for item in self._divider_records(conversation_id)
                if isinstance(item.get("message_id"), str)
            ],
        )

    def _conversation_out(self, record: JsonObject) -> ConversationOut:
        return ConversationOut(
            id=cast(str, record["id"]),
            title=cast(str, record["title"]),
            folderId=cast(str | None, record.get("folder_id")),
            workspaceId=cast(str | None, record.get("workspace_id")),
            workspacePath=cast(str | None, record.get("workspace_path")),
            contextLength=cast(ContextLength, record.get("context_length", "infinite")),
            ragEnabled=bool(record.get("rag_enabled", self._default_rag_enabled())),
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
        )

    def _folder_out(self, record: JsonObject) -> FolderOut:
        return FolderOut(
            id=cast(str, record["id"]),
            name=cast(str, record["name"]),
            kind=cast(Any, record.get("kind", "manual")),
            workspaceId=cast(str | None, record.get("workspace_id")),
            workspacePath=cast(str | None, record.get("workspace_path")),
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
        )

    def _message_out(self, record: JsonObject) -> MessageOut:
        attachments = record.get("attachments")
        parsed_attachments = (
            [AttachmentOut.model_validate(item) for item in attachments]
            if isinstance(attachments, list) and attachments
            else None
        )
        return MessageOut(
            id=cast(str, record["id"]),
            role=cast(Any, record["role"]),
            content=cast(str, record.get("content", "")),
            createdAt=cast(int, record["created_at"]),
            attachments=parsed_attachments,
            ragCitations=[
                RagCitationOut.model_validate(item)
                for item in record.get("rag_citations", [])
                if isinstance(item, dict)
            ],
        )

    def _message_citations_for_create(
        self,
        conversation_id: str,
        request: MessageCreateIn,
        current_messages: list[JsonObject],
        conversation: JsonObject,
    ) -> list[JsonObject]:
        if request.role != "assistant":
            return []
        pending_relative = pending_citations_relative(conversation_id)
        pending = self._store.read_json(pending_relative, {})
        self._store.delete(pending_relative)
        pending_request_id = conversation.pop("rag_pending_request_id", None)
        pending_target_user_message_id = conversation.pop(
            "rag_pending_target_user_message_id",
            None,
        )
        latest_user_message_id = next(
            (
                item.get("id")
                for item in reversed(current_messages)
                if item.get("role") == "user" and isinstance(item.get("id"), str)
            ),
            None,
        )
        if (
            not isinstance(pending, dict)
            or not isinstance(pending.get("requestId"), str)
            or not pending["requestId"].startswith("ragreq_")
            or pending["requestId"] != pending_request_id
            or pending.get("targetUserMessageId") != pending_target_user_message_id
            or pending.get("targetUserMessageId") != latest_user_message_id
        ):
            return []
        raw = pending.get("citations") if isinstance(pending, dict) else None
        return (
            [item for item in raw if isinstance(item, dict)]
            if isinstance(raw, list)
            else []
        )

    def _default_rag_enabled(self) -> bool:
        settings = self._store.read_json(RAG_SETTINGS, {})
        return bool(
            settings.get("defaultConversationEnabled", True)
            if isinstance(settings, dict)
            else True
        )

    def _folders_sorted_by_activity(
        self, conversations: list[ConversationOut]
    ) -> list[FolderOut]:
        folders = [
            self._folder_out(item)
            for item in self._folder_records()
            if item.get("deleted_at") is None
        ]
        activity = {
            folder.id: max(
                [folder.updated_at]
                + [
                    conversation.updated_at
                    for conversation in conversations
                    if conversation.folder_id == folder.id
                ]
            )
            for folder in folders
        }
        folders.sort(key=lambda folder: (-activity[folder.id], folder.id))
        return folders

    def _touch_folder(self, folder_id: str) -> None:
        folders = self._folder_records()
        record = self._find_active(
            folders, folder_id, "folder_not_found", "文件夹不存在。"
        )
        record["updated_at"] = now_ms()
        self._store.write_items(FOLDERS_INDEX, folders)
