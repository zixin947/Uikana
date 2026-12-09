from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

from app.errors import ApiError
from app.schemas.conversations import (
    AttachmentOut,
    ChildConversationIn,
    CollaborationMode,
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
    FolderWorkspaceIn,
    MessageCreateIn,
    MessageOut,
    MessagesOut,
    MessageUpdateIn,
)
from app.schemas.rag import (
    ConversationRagSettingsOut,
    RagCitationOut,
)
from app.schemas.vault import VaultAttribution
from app.services.images import ImageAttachments
from app.services.rag import RAG_SETTINGS
from app.services.vault import vault_attributions_path
from app.services.workspace_settings import (
    canonical_workspace_path,
    find_workspace_folder,
    register_workspace,
    require_idle_workspace,
    workspace_access_status,
    workspace_key,
)
from app.store import JsonObject, LocalStore, now_ms

CONVERSATIONS_INDEX = "conversations/index.json"
FOLDERS_INDEX = "folders/index.json"
DESKTOP_STATE = "desktop-state.json"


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
        name = normalize_folder_name(request.name)
        async with self._store.transaction():
            now = now_ms()
            folders = self._folder_records()
            path = None
            workspace_id = None
            if request.workspace_path is not None:
                path = canonical_workspace_path(request.workspace_path)
                workspace_id = workspace_key(path)
                existing = find_workspace_folder(folders, workspace_id)
                if existing is not None:
                    return self._folder_out(existing)
                register_workspace(self._store, path, now)
            record: JsonObject = {
                "id": f"folder_{uuid4().hex}",
                "name": name,
                "kind": "workspace" if path else "manual",
                "workspace_id": workspace_id,
                "workspace_path": path,
                "created_at": now,
                "updated_at": now,
                "deleted_at": None,
            }
            folders.append(record)
            self._store.write_items(FOLDERS_INDEX, folders)
            return self._folder_out(record)

    async def update_folder_workspace(
        self, folder_id: str, request: FolderWorkspaceIn
    ) -> FolderOut:
        async with self._store.transaction():
            folders = self._folder_records()
            folder = self._find_active(
                folders, folder_id, "folder_not_found", "项目不存在。"
            )
            path = canonical_workspace_path(request.workspace_path)
            if path == folder.get("workspace_path"):
                return self._folder_out(folder)
            workspace_id = workspace_key(path)
            if find_workspace_folder(folders, workspace_id) is not None:
                raise ApiError(
                    409, "workspace_project_exists", "该目录已关联其他项目。"
                )

            conversations = self._conversation_records()
            inheriting = [
                item
                for item in conversations
                if item.get("folder_id") == folder_id
                and item.get("deleted_at") is None
                and item.get("workspace_binding_mode") == "project"
            ]
            for item in inheriting:
                require_idle_workspace(self._store, cast(str, item["id"]))

            timestamp = now_ms()
            register_workspace(self._store, path, timestamp)
            folder.update(
                kind="workspace",
                workspace_id=workspace_id,
                workspace_path=path,
                updated_at=timestamp,
            )
            for item in inheriting:
                item.update(workspace_id=workspace_id, workspace_path=path)
            self._store.write_items(FOLDERS_INDEX, folders)
            if inheriting:
                self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return self._folder_out(folder)

    async def require_folder(self, folder_id: str) -> None:
        """项目不存在或已删除时报 404。"""
        async with self._store.transaction():
            self._require_folder_record(folder_id)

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
                    conversation.pop("workspace_binding_mode", None)
            record["deleted_at"] = now
            record["updated_at"] = now
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._store.write_items(FOLDERS_INDEX, folders)

    async def create_conversation(
        self, request: ConversationCreateIn
    ) -> ConversationOut:
        if request.mode == "chat" and request.folder_id is not None:
            raise ApiError(400, "chat_mode_project", "纯对话不能绑定项目。")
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
                "mode": request.mode,
                "folder_id": request.folder_id,
                "workspace_id": workspace_id,
                "workspace_path": workspace_path,
                "workspace_platform": "macos",
                "context_length": request.context_length,
                "tool_approval_mode": "auto",
                "rag_enabled": request.mode == "agent" and self._default_rag_enabled(),
                "collaboration_mode": "chat",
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
            if folder is not None:
                record["workspace_binding_mode"] = "project"
            conversations = self._conversation_records()
            if any(item.get("id") == record["id"] for item in conversations):
                raise ApiError(409, "conversation_exists", "会话已存在。")
            conversations.append(record)
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            if request.activate:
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

    async def get_conversation(self, conversation_id: str) -> ConversationOut:
        async with self._store.transaction():
            return self._conversation_out(
                self._require_conversation_record(conversation_id)
            )

    async def list_children(self, parent_id: str) -> list[ConversationOut]:
        async with self._store.transaction():
            rows = self._conversation_records()
            self._require_conversation_record(parent_id, rows)
            return sorted(
                [
                    self._conversation_out(row)
                    for row in rows
                    if row.get("parent_id") == parent_id
                    and row.get("deleted_at") is None
                ],
                key=lambda item: item.updated_at,
                reverse=True,
            )

    async def ancestors(self, conversation_id: str) -> list[ConversationOut]:
        async with self._store.transaction():
            rows = self._conversation_records()
            return [
                self._conversation_out(row)
                for row in self._ancestors(conversation_id, rows)
            ]

    def _ancestors(
        self, conversation_id: str, rows: list[JsonObject]
    ) -> list[JsonObject]:
        current = self._require_conversation_record(conversation_id, rows)
        found: list[JsonObject] = []
        while parent_id := current.get("parent_id"):
            if len(found) >= 2:
                raise ApiError(409, "child_depth_exceeded", "子会话最多嵌套两级。")
            current = self._require_conversation_record(cast(str, parent_id), rows)
            found.append(current)
        return found

    async def create_child(
        self, parent_id: str, request: ChildConversationIn
    ) -> ConversationOut:
        async with self._store.transaction():
            rows = self._conversation_records()
            parent = self._require_conversation_record(parent_id, rows)
            ancestors = self._ancestors(parent_id, rows)
            if parent.get("mode") == "chat":
                raise ApiError(
                    400, "child_agent_required", "请在 Agent 会话中创建子会话。"
                )
            if len(ancestors) >= 2:
                raise ApiError(409, "child_depth_exceeded", "子会话最多嵌套两级。")
            self._require_child_capacity(parent_id, rows)
            now = now_ms()
            child = {
                "id": "conv_" + uuid4().hex,
                "title": normalize_title(request.title),
                "parent_id": parent_id,
                "depth": len(ancestors) + 1,
                "read_only": request.read_only or bool(parent.get("read_only")),
                "mode": "agent",
                "folder_id": parent.get("folder_id"),
                "workspace_id": parent.get("workspace_id"),
                "workspace_path": parent.get("workspace_path"),
                "workspace_platform": "macos",
                "workspace_binding_mode": (
                    "explicit" if parent.get("workspace_path") else "isolated"
                ),
                "context_length": parent.get("context_length", "infinite"),
                "tool_approval_mode": parent.get("tool_approval_mode", "auto"),
                "rag_enabled": parent.get("rag_enabled", self._default_rag_enabled()),
                "collaboration_mode": "chat",
                "disabled_skill_ids": list(parent.get("disabled_skill_ids", [])),
                "disabled_mcp_server_ids": list(
                    parent.get("disabled_mcp_server_ids", [])
                ),
                "extension_overrides_revision": 1,
                "extension_overrides_updated_at": now,
                "created_at": now,
                "updated_at": now,
                "deleted_at": None,
            }
            rows.append(child)
            self._store.write_items(CONVERSATIONS_INDEX, rows)
            return self._conversation_out(child)

    @staticmethod
    def _require_child_capacity(parent_id: str, rows: list[JsonObject]) -> None:
        if (
            sum(
                row.get("parent_id") == parent_id and row.get("deleted_at") is None
                for row in rows
            )
            >= 32
        ):
            raise ApiError(409, "child_count_exceeded", "此会话的子会话数量已达上限。")

    async def branch_conversation(
        self,
        conversation_id: str,
        request: ConversationBranchCreateIn,
    ) -> ConversationBranchOut:
        async with self._store.transaction():
            return self.branch_in_transaction(conversation_id, request)

    def branch_in_transaction(
        self,
        conversation_id: str,
        request: ConversationBranchCreateIn,
    ) -> ConversationBranchOut:
        conversations = self._conversation_records()
        source = self._require_conversation_record(conversation_id, conversations)
        if isinstance(parent_id := source.get("parent_id"), str):
            self._require_child_capacity(parent_id, conversations)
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
        folder_record: JsonObject | None = None
        if source.get("mode") == "chat":
            folder_id = None
        elif folder_id is not None:
            folder_record = self._find_active(
                folders, folder_id, "folder_not_found", "文件夹不存在。"
            )
        elif not source.get("parent_id"):
            now = now_ms()
            folder_id = f"folder_{uuid4().hex}"
            folder_record = {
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

        now = now_ms()
        branch_id = f"conv_{uuid4().hex}"
        target_source = source_messages[target_index]
        branch: JsonObject = {
            "id": branch_id,
            "mode": source.get("mode", "agent"),
            "parent_id": source.get("parent_id"),
            "depth": source.get("depth", 0),
            "read_only": source.get("read_only", False),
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
            "collaboration_mode": source.get("collaboration_mode", "chat"),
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
        if source.get("workspace_binding_mode") == "project":
            branch["workspace_binding_mode"] = "project"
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
        if folder_record is not None:
            folder_record["updated_at"] = now
            self._store.write_items(FOLDERS_INDEX, folders)
        self._store.write_items(CONVERSATIONS_INDEX, conversations)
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
            folder=(
                self._folder_out(folder_record) if folder_record is not None else None
            ),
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
            if record.get("parent_id") and "folder_id" in request.model_fields_set:
                raise ApiError(
                    409, "child_workspace_inherited", "子会话使用父会话的项目。"
                )
            if record.get("mode") == "chat" and (
                request.folder_id is not None
                or request.collaboration_mode in {"plan", "goal"}
            ):
                raise ApiError(
                    400, "chat_mode_project", "纯对话不能绑定项目或执行任务。"
                )
            if "folder_id" in request.model_fields_set:
                if request.folder_id is not None:
                    self._require_folder_record(request.folder_id)
                old_folder = cast(str | None, record.get("folder_id"))
                record["folder_id"] = request.folder_id
                if old_folder != request.folder_id:
                    record.pop("workspace_binding_mode", None)
                if old_folder is not None:
                    self._touch_folder(old_folder)
                if request.folder_id is not None:
                    self._touch_folder(request.folder_id)
            if request.title is not None:
                record["title"] = normalize_title(request.title)
            if request.context_length is not None:
                record["context_length"] = request.context_length
            if request.collaboration_mode is not None:
                record["collaboration_mode"] = request.collaboration_mode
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
            if enabled and record.get("mode") == "chat":
                raise ApiError(400, "chat_mode_rag", "纯对话不能启用知识检索。")
            record["rag_enabled"] = enabled
            record["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            return ConversationRagSettingsOut(
                conversationId=conversation_id,
                enabled=enabled,
                updatedAt=datetime.now(UTC),
            )

    async def delete_conversation(self, conversation_id: str) -> None:
        async with self._store.transaction():
            conversations = self._conversation_records()
            record = self._require_conversation_record(conversation_id, conversations)
            if any(
                child.get("parent_id") == conversation_id
                and child.get("deleted_at") is None
                for child in conversations
            ):
                raise ApiError(409, "child_sessions_exist", "请先删除此会话的子会话。")
            runtime = self._store.kernel_runtime
            if runtime and any(
                turn.run.conversation_id == conversation_id
                for turn in runtime.active.values()
            ):
                raise ApiError(409, "kernel_turn_busy", "请先停止当前会话的回合。")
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
            return self.append_message_in_transaction(conversation_id, request)

    def append_message_in_transaction(
        self,
        conversation_id: str,
        request: MessageCreateIn,
    ) -> MessageOut:
        conversations = self._conversation_records()
        conversation = self._require_conversation_record(conversation_id, conversations)
        messages = self._current_messages(conversation_id)
        message_id = normalize_id(request.id, "msg")
        previous = next(
            (item for item in messages if item.get("id") == message_id), None
        )
        if previous is not None:
            raise ApiError(409, "message_exists", "消息已存在。")
        image_ids = self._validate_images(
            conversation_id, request.role, request.image_attachment_ids, messages
        )
        record: JsonObject = {
            "id": message_id,
            "conversation_id": conversation_id,
            "role": request.role,
            "content": request.content,
            "created_at": request.created_at or now_ms(),
            "sort_order": len(messages),
            "attachments": [item.model_dump() for item in (request.attachments or [])],
        }
        if image_ids:
            record["image_attachment_ids"] = image_ids
        if request.thinking is not None:
            record["thinking"] = request.thinking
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
            if request.thinking is not None:
                record["thinking"] = request.thinking
            if request.attachments is not None:
                record["attachments"] = [
                    item.model_dump() for item in request.attachments
                ]
            if request.image_attachment_ids is not None:
                record["image_attachment_ids"] = self._validate_images(
                    conversation_id, record["role"], request.image_attachment_ids
                )
            self._append_message(conversation_id, "upsert", record)
            conversation["updated_at"] = now_ms()
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            if {
                "content",
                "attachments",
                "image_attachment_ids",
            } & request.model_fields_set:
                self._reset_kernel_session(conversation_id)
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
            self._reset_kernel_session(conversation_id)

    async def truncate_messages(
        self,
        conversation_id: str,
        from_message_id: str,
        include_from: bool,
    ) -> MessagesOut:
        async with self._store.transaction():
            self._truncate_in_transaction(
                conversation_id, from_message_id, include_from
            )
            return self._messages_out(conversation_id)

    def _truncate_in_transaction(
        self,
        conversation_id: str,
        message_id: str,
        include_from: bool,
    ) -> None:
        conversations = self._conversation_records()
        conversation = self._require_conversation_record(conversation_id, conversations)
        messages = self._current_messages(conversation_id)
        index = next(
            (i for i, row in enumerate(messages) if row["id"] == message_id), None
        )
        if index is None:
            raise ApiError(404, "message_not_found", "消息不存在。")
        start = index if include_from else index + 1
        removed_ids = {cast(str, item["id"]) for item in messages[start:]}
        for removed in removed_ids:
            self._append_message(conversation_id, "delete", {"id": removed})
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
        if removed_ids:
            self._reset_kernel_session(conversation_id)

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
                self._reset_kernel_session(conversation_id)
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
            self._reset_kernel_session(conversation_id)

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
        self,
        conversation_id: str,
        operation: str,
        message: JsonObject,
    ) -> None:
        self._store.append_jsonl(
            self._messages_relative(conversation_id),
            {"op": operation, "message": message, "at": now_ms()},
        )

    def message_record(
        self, conversation_id: str, message_id: str
    ) -> JsonObject | None:
        return next(
            (
                row
                for row in self._current_messages(conversation_id)
                if row["id"] == message_id
            ),
            None,
        )

    def image_references(self, conversation_id: str) -> dict[str, list[str]]:
        return self._image_refs(self._current_messages(conversation_id))

    @staticmethod
    def _image_refs(messages: list[JsonObject]) -> dict[str, list[str]]:
        return {
            message["id"]: message["image_attachment_ids"]
            for message in messages
            if message.get("role") == "user" and message.get("image_attachment_ids")
        }

    def _validate_images(
        self,
        conversation_id: str,
        role: str,
        images: list[UUID],
        messages: list[JsonObject] | None = None,
    ) -> list[str]:
        if not images:
            return []
        if role != "user":
            raise ApiError(422, "image_role_invalid", "图片附件仅可用于用户消息。")
        service = ImageAttachments(self._store)
        references = (
            self._image_refs(messages)
            if messages is not None
            else self.image_references(conversation_id)
        )
        ids = [str(image) for image in images]
        service.authorize(
            ids,
            service.records(),
            conversation_id,
            {image for values in references.values() for image in values},
        )
        return ids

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

    def _reset_kernel_session(self, conversation_id: str) -> None:
        key = hashlib.sha256(conversation_id.encode()).hexdigest()
        self._store.delete(f"kernel/conversations/{key}.json")

    def _write_dividers(
        self,
        conversation_id: str,
        dividers: list[JsonObject],
    ) -> None:
        self._store.write_json(
            self._dividers_relative(conversation_id), {"items": dividers}
        )

    def _messages_out(self, conversation_id: str) -> MessagesOut:
        return MessagesOut(
            messages=[
                self._message_out(item, conversation_id)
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
            mode="chat" if record.get("mode") == "chat" else "agent",
            parentId=record.get("parent_id"),
            depth=record.get("depth", 0),
            readOnly=bool(record.get("read_only")),
            folderId=cast(str | None, record.get("folder_id")),
            workspaceId=cast(str | None, record.get("workspace_id")),
            workspacePath=cast(str | None, record.get("workspace_path")),
            contextLength=cast(ContextLength, record.get("context_length", "infinite")),
            ragEnabled=bool(record.get("rag_enabled", self._default_rag_enabled())),
            collaborationMode=cast(
                CollaborationMode, record.get("collaboration_mode", "chat")
            ),
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
        )

    def _folder_out(self, record: JsonObject) -> FolderOut:
        path = cast(str | None, record.get("workspace_path"))
        return FolderOut(
            id=cast(str, record["id"]),
            name=cast(str, record["name"]),
            kind=cast(Any, record.get("kind", "manual")),
            workspaceId=cast(str | None, record.get("workspace_id")),
            workspacePath=path,
            accessStatus=workspace_access_status(Path(path)) if path else "unknown",
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
        )

    def _message_out(
        self, record: JsonObject, conversation_id: str | None = None
    ) -> MessageOut:
        attachments = record.get("attachments")
        parsed_attachments = (
            [AttachmentOut.model_validate(item) for item in attachments]
            if isinstance(attachments, list) and attachments
            else None
        )
        attributions = (
            self._store.read_json(
                vault_attributions_path(self._store, conversation_id, record["id"]), []
            )
            if conversation_id and record["role"] == "assistant"
            else []
        )
        return MessageOut(
            id=cast(str, record["id"]),
            role=cast(Any, record["role"]),
            content=cast(str, record.get("content", "")),
            thinking=cast(str | None, record.get("thinking")) or None,
            createdAt=cast(int, record["created_at"]),
            attachments=parsed_attachments,
            imageAttachmentIds=[
                UUID(item) for item in record.get("image_attachment_ids", [])
            ],
            ragCitations=[
                RagCitationOut.model_validate(item)
                for item in record.get("rag_citations", [])
                if isinstance(item, dict)
            ],
            vaultAttributions=[
                VaultAttribution.model_validate(item) for item in attributions
            ],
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
