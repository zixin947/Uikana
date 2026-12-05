from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from app.config import get_config
from app.errors import ApiError
from app.schemas.context_compression import ContextTimelineEventOut
from app.schemas.conversations import (
    AttachmentOut,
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
    GoalEvidenceOut,
    GoalOut,
    GoalStatus,
    GoalTodoOut,
    MessageCreateIn,
    MessageOut,
    MessagesOut,
    MessageUpdateIn,
    PlanDecisionIn,
    PlanOut,
)
from app.schemas.rag import (
    ConversationRagSettingsOut,
    RagCitationOut,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.context_compression import (
    context_events_relative,
    invalidate_active_context_snapshot,
    record_context_stage_change,
)
from app.services.images import ImageAttachments
from app.services.rag import RAG_SETTINGS, pending_citations_relative
from app.services.turn_anchors import (
    RESTORES,
    REWIND_HISTORY_MODES,
    bind_turn_message,
    workspace_identity,
)
from app.store import JsonObject, LocalStore, now_ms

CONVERSATIONS_INDEX = "conversations/index.json"
FOLDERS_INDEX = "folders/index.json"
DESKTOP_STATE = "desktop-state.json"
COMMAND_JOBS_INDEX = "agent/command-jobs/index.json"
PLANS_INDEX = "agent/plans/index.json"
PLANS_EVENTS = "agent/plans/events.jsonl"
GOALS_INDEX = "agent/goals/index.json"
GOALS_EVENTS = "agent/goals/events.jsonl"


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
                "tool_approval_mode": "auto" if get_config().kernel_binary else "ask",
                "rag_enabled": self._default_rag_enabled(),
                "collaboration_mode": "chat",
                "goal_text": None,
                "goal_status": "idle",
                "disabled_skill_ids": [],
                "disabled_mcp_server_ids": [],
                "extension_overrides_revision": 1,
                "extension_overrides_updated_at": created_at,
                "context_compression_strategy": "hybrid",
                "context_compression_auto_enabled": True,
                "context_compression_summarizer_model": None,
                "context_compression_revision": 1,
                "active_context_snapshot_id": None,
                "last_context_compressed_at": None,
                "pending_compression_reason": None,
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

    async def get_conversation(self, conversation_id: str) -> ConversationOut:
        async with self._store.transaction():
            return self._conversation_out(
                self._require_conversation_record(conversation_id)
            )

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
        *,
        branch_id: str | None = None,
        restored: bool = False,
    ) -> ConversationBranchOut:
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

        if branch_id is not None:
            existing = next(
                (item for item in conversations if item["id"] == branch_id), None
            )
            if existing is not None:
                raise ApiError(409, "turn_restore_conflict", "回合分支标识已被占用。")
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
        branch_id = branch_id or f"conv_{uuid4().hex}"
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
            "collaboration_mode": (
                "chat" if restored else source.get("collaboration_mode", "chat")
            ),
            "goal_text": None if restored else source.get("goal_text"),
            "goal_status": "idle" if restored else source.get("goal_status", "idle"),
            "disabled_skill_ids": [],
            "disabled_mcp_server_ids": [],
            "extension_overrides_revision": 1,
            "extension_overrides_updated_at": now,
            "context_compression_strategy": "hybrid",
            "context_compression_auto_enabled": True,
            "context_compression_summarizer_model": None,
            "context_compression_revision": 1,
            "active_context_snapshot_id": None,
            "last_context_compressed_at": None,
            "pending_compression_reason": None,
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
        if not restored:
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
            if request.collaboration_mode is not None:
                record["collaboration_mode"] = request.collaboration_mode
                if request.collaboration_mode != "goal":
                    if request.goal_status == "completed":
                        record["goal_status"] = "completed"
                    else:
                        record["goal_text"] = None
                        record["goal_status"] = "idle"
                        self._stop_active_goal(conversation_id)
            if "goal_text" in request.model_fields_set:
                text = (request.goal_text or "").strip()
                record["goal_text"] = text or None
                record["collaboration_mode"] = "goal" if text else "chat"
                record["goal_status"] = "running" if text else "idle"
                if text:
                    self._ensure_goal_record(
                        conversation_id,
                        user_prompt=text,
                        status="running",
                    )
                else:
                    self._stop_active_goal(conversation_id)
            if request.goal_status is not None:
                record["goal_status"] = request.goal_status
                if request.goal_status == "completed":
                    record["collaboration_mode"] = "chat"
                self._update_active_goal_status(
                    conversation_id,
                    request.goal_status,
                )
            if (
                request.title is not None
                or request.context_length is not None
                or request.collaboration_mode is not None
                or "goal_text" in request.model_fields_set
                or request.goal_status is not None
            ):
                record["updated_at"] = request.updated_at or now_ms()
            latest = self._require_conversation_record(conversation_id)
            for key, value in latest.items():
                if (
                    key.startswith("context_stage_")
                    or key == "pending_compression_reason"
                ):
                    record[key] = value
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

    async def get_active_plan(self, conversation_id: str) -> PlanOut | None:
        async with self._store.transaction():
            self._require_conversation_record(conversation_id)
            candidates = [
                item
                for item in self._plan_records()
                if item.get("conversation_id") == conversation_id
                and item.get("status") in {"pending", "revising"}
            ]
            if not candidates:
                return None
            candidates.sort(
                key=lambda item: (
                    cast(int, item.get("updated_at", 0)),
                    cast(str, item.get("id", "")),
                ),
                reverse=True,
            )
            return self._plan_out(candidates[0])

    async def create_plan(
        self,
        conversation_id: str,
        *,
        source_message_id: str | None,
        content_markdown: str,
        planner_source: tuple[str, str] | None = None,
    ) -> PlanOut:
        async with self._store.transaction():
            conversations = self._conversation_records()
            conversation = self._require_conversation_record(
                conversation_id,
                conversations,
            )
            if planner_source is not None:
                original = self.message_record(conversation_id, source_message_id or "")
                source_hash, workspace = planner_source
                if (
                    original is None
                    or original["role"] != "user"
                    or hashlib.sha256(original["content"].encode()).hexdigest()
                    != source_hash
                    or workspace
                    != workspace_identity(conversation.get("workspace_path"))
                ):
                    raise ApiError(
                        409,
                        "agent_run_options_conflict",
                        "规划期间目标输入或工作区已变化。",
                    )
            now = now_ms()
            plans = self._plan_records()
            for plan in plans:
                if plan.get("conversation_id") == conversation_id and plan.get(
                    "status"
                ) in {"pending", "revising"}:
                    plan["status"] = "exited"
                    plan["exited_at"] = now
                    plan["updated_at"] = now
                    self._append_plan_event("auto_exit", plan)
            record: JsonObject = {
                "id": f"plan_{uuid4().hex}",
                "conversation_id": conversation_id,
                "source_message_id": source_message_id,
                "assistant_message_id": None,
                "status": "pending",
                "revision": 1,
                "content_markdown": content_markdown.strip(),
                "created_at": now,
                "updated_at": now,
                "confirmed_at": None,
                "exited_at": None,
                **(
                    {
                        "managed_goal": True,
                        "source_sha": planner_source[0],
                        "planner_workspace": planner_source[1],
                    }
                    if planner_source
                    else {}
                ),
            }
            plans.append(record)
            conversation["collaboration_mode"] = "plan"
            conversation["updated_at"] = now
            self._store.write_items(PLANS_INDEX, plans)
            self._store.write_items(CONVERSATIONS_INDEX, conversations)
            self._append_plan_event("created", record)
            return self._plan_out(record)

    async def decide_plan(
        self,
        conversation_id: str,
        plan_id: str,
        request: PlanDecisionIn,
    ) -> PlanOut:
        async with self._store.transaction():
            self._require_conversation_record(conversation_id)
            plans = self._plan_records()
            record = self._require_plan_record(conversation_id, plan_id, plans)
            previous_status = record.get("status")
            now = now_ms()
            if request.assistant_message_id:
                record["assistant_message_id"] = request.assistant_message_id
            if request.decision == "start":
                record["status"] = "confirmed"
                record["confirmed_at"] = now
                record["exited_at"] = None
            elif request.decision == "revise":
                record["status"] = "revising"
                record["revision"] = cast(int, record.get("revision", 1)) + 1
                record["confirmed_at"] = None
                record["exited_at"] = None
            else:
                record["status"] = "exited"
                record["exited_at"] = now
            record["updated_at"] = now
            self._store.write_items(PLANS_INDEX, plans)
            self._append_plan_event(request.decision, record)
            record_context_stage_change(
                self._store,
                conversation_id,
                source=f"plan:{plan_id}",
                previous=previous_status,
                current=record["status"],
                reason="plan_execution",
                qualifies=record["status"] == "confirmed",
            )
            return self._plan_out(record)

    async def confirmed_plan_context(
        self,
        conversation_id: str,
        plan_id: str,
    ) -> str:
        async with self._store.transaction():
            self._require_conversation_record(conversation_id)
            record = self._require_plan_record(
                conversation_id,
                plan_id,
                self._plan_records(),
            )
            if record.get("status") != "confirmed":
                raise ApiError(409, "plan_not_confirmed", "计划尚未确认，不能执行。")
            content = cast(str, record.get("content_markdown", "")).strip()
            if not content:
                raise ApiError(409, "plan_not_confirmed", "计划内容为空，不能执行。")
            return content

    async def get_active_goal(self, conversation_id: str) -> GoalOut | None:
        async with self._store.transaction():
            conversation = self._require_conversation_record(conversation_id)
            record = self._active_goal_record(conversation_id)
            if record is not None:
                return self._goal_out(record)
            goal_text = conversation.get("goal_text")
            goal_status = cast(str, conversation.get("goal_status", "idle"))
            if (
                isinstance(goal_text, str)
                and goal_text.strip()
                and goal_status not in {"idle", "completed"}
            ):
                return self._goal_out(
                    self._ensure_goal_record(
                        conversation_id,
                        user_prompt=goal_text,
                        status=goal_status,
                    )
                )
            return None

    async def persist_goal_state(
        self,
        conversation_id: str,
        payload: dict[str, object],
    ) -> GoalOut:
        async with self._store.transaction():
            conversation = self._require_conversation_record(conversation_id)
            goal_text = cast(str | None, conversation.get("goal_text")) or "当前目标"
            record = self._ensure_goal_record(
                conversation_id,
                user_prompt=goal_text,
                status=cast(str, conversation.get("goal_status", "running")),
            )
            now = now_ms()
            summary = payload.get("summary")
            if isinstance(summary, str):
                record["summary"] = summary.strip()[:1000]
            verification_status = payload.get("verificationStatus")
            if verification_status in {"unknown", "pending", "passed", "failed"}:
                record["verification_status"] = verification_status
            raw_evidence = payload.get("evidence")
            if isinstance(raw_evidence, list):
                evidence_details = self._normalize_goal_evidence(raw_evidence)
                record["evidence_details"] = evidence_details
                record["evidence"] = [
                    cast(str, item["summary"]) for item in evidence_details
                ][:20]
            raw_evidence_details = payload.get("evidenceDetails")
            if isinstance(raw_evidence_details, list):
                evidence_details = self._normalize_goal_evidence(raw_evidence_details)
                record["evidence_details"] = evidence_details
                record["evidence"] = [
                    cast(str, item["summary"]) for item in evidence_details
                ][:20]
            raw_todos = payload.get("todos")
            if isinstance(raw_todos, list):
                record["todos"] = self._normalize_goal_todos(raw_todos)
            record["updated_at"] = now
            self._write_goal_record(record, event="state")
            return self._goal_out(record)

    async def set_goal_status(self, conversation_id: str, status: str) -> None:
        async with self._store.transaction():
            self.set_goal_status_in_transaction(conversation_id, status)

    def set_goal_status_in_transaction(self, conversation_id: str, status: str) -> None:
        conversations = self._conversation_records()
        conversation = self._require_conversation_record(
            conversation_id,
            conversations,
        )
        if conversation.get("goal_status") == status:
            return
        conversation["goal_status"] = status
        if status in {"completed", "idle"}:
            conversation["collaboration_mode"] = "chat"
            if status == "idle":
                conversation["goal_text"] = None
        else:
            conversation["collaboration_mode"] = "goal"
        conversation["updated_at"] = now_ms()
        self._store.write_items(CONVERSATIONS_INDEX, conversations)
        if status == "idle":
            self._stop_active_goal(conversation_id)
        elif status == "completed":
            goal_text = cast(str | None, conversation.get("goal_text"))
            if self._active_goal_record(conversation_id) is None and goal_text:
                self._ensure_goal_record(
                    conversation_id,
                    user_prompt=goal_text,
                    status="running",
                )
            self._update_active_goal_status(conversation_id, status)
        else:
            goal_text = cast(str | None, conversation.get("goal_text"))
            if goal_text:
                self._ensure_goal_record(
                    conversation_id,
                    user_prompt=goal_text,
                    status=status,
                )
            self._update_active_goal_status(conversation_id, status)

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
            return self.append_message_in_transaction(conversation_id, request)

    def append_message_in_transaction(
        self,
        conversation_id: str,
        request: MessageCreateIn,
        *,
        run_input: JsonObject | None = None,
    ) -> MessageOut:
        self._require_history_writable(conversation_id)
        conversations = self._conversation_records()
        conversation = self._require_conversation_record(conversation_id, conversations)
        messages = self._current_messages(conversation_id)
        message_id = normalize_id(request.id, "msg")
        previous = next(
            (item for item in messages if item.get("id") == message_id), None
        )
        if previous is not None:
            if (
                request.completed_run_id is not None
                and previous["role"] == request.role
                and previous["content"] == request.content
            ):
                bind_turn_message(
                    self._store,
                    conversation_id,
                    str(request.completed_run_id),
                    previous,
                )
                return self._message_out(previous)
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
            "rag_citations": self._message_citations_for_create(
                conversation_id,
                request,
                messages,
                conversation,
            ),
        }
        if image_ids:
            record["image_attachment_ids"] = image_ids
        if request.thinking is not None:
            record["thinking"] = request.thinking
        if run_input is not None:
            record["run_input"] = run_input
        if request.completed_run_id is not None:
            bind_turn_message(
                self._store, conversation_id, str(request.completed_run_id), record
            )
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
                invalidate_active_context_snapshot(self._store, conversation_id)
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
            invalidate_active_context_snapshot(self._store, conversation_id)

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

    def rewind_in_transaction(
        self, conversation_id: str, message_id: str, archive_id: str, restore_id: str
    ) -> JsonObject:
        messages = self._current_messages(conversation_id)
        original = self._require_message_record(conversation_id, message_id)
        self.branch_in_transaction(
            conversation_id,
            ConversationBranchCreateIn(
                messageId=messages[-1]["id"], title="回退前的会话"
            ),
            branch_id=archive_id,
            restored=True,
        )
        self._truncate_in_transaction(conversation_id, message_id, True, restore_id)
        return {"text": original["content"]}

    def restore_history_version(
        self, conversation_id: str, message_id: str
    ) -> tuple[str, int]:
        messages = self._current_messages(conversation_id)
        index = next(
            (i for i, row in enumerate(messages) if row["id"] == message_id), None
        )
        if index is None:
            raise ApiError(404, "message_not_found", "消息不存在。")
        encoded = json.dumps(
            [messages, self._divider_records(conversation_id)],
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
        return hashlib.sha256(encoded).hexdigest(), len(messages) - index

    def _truncate_in_transaction(
        self,
        conversation_id: str,
        message_id: str,
        include_from: bool,
        restore_id: str | None = None,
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
        self._require_history_writable(conversation_id, restore_id)
        for removed in removed_ids:
            self._append_message(conversation_id, "delete", {"id": removed}, restore_id)
        self._write_dividers(
            conversation_id,
            [
                item
                for item in self._divider_records(conversation_id)
                if item.get("message_id") not in removed_ids
            ],
            restore_id,
        )
        conversation["updated_at"] = now_ms()
        self._store.write_items(CONVERSATIONS_INDEX, conversations)
        if removed_ids:
            invalidate_active_context_snapshot(self._store, conversation_id)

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
                invalidate_active_context_snapshot(self._store, conversation_id)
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
            invalidate_active_context_snapshot(self._store, conversation_id)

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
                "collaborationMode": cast(
                    str,
                    conversation.get("collaboration_mode", "chat"),
                ),
                "goalText": cast(str | None, conversation.get("goal_text")),
                "goalStatus": cast(str, conversation.get("goal_status", "idle")),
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

    def _plan_records(self) -> list[JsonObject]:
        return self._store.read_items(PLANS_INDEX)

    def _goal_records(self) -> list[JsonObject]:
        return self._store.read_items(GOALS_INDEX)

    def _append_plan_event(self, event: str, record: JsonObject) -> None:
        self._store.append_jsonl(
            PLANS_EVENTS,
            {
                "event": event,
                "plan": {
                    key: value
                    for key, value in record.items()
                    if key
                    in {
                        "id",
                        "conversation_id",
                        "source_message_id",
                        "assistant_message_id",
                        "status",
                        "revision",
                        "created_at",
                        "updated_at",
                        "confirmed_at",
                        "exited_at",
                    }
                },
                "at": now_ms(),
            },
        )

    def _append_goal_event(self, event: str, record: JsonObject) -> None:
        self._store.append_jsonl(
            GOALS_EVENTS,
            {
                "event": event,
                "goal": {
                    key: value
                    for key, value in record.items()
                    if key
                    in {
                        "id",
                        "conversation_id",
                        "status",
                        "user_prompt",
                        "summary",
                        "todos",
                        "evidence",
                        "evidence_details",
                        "verification_status",
                        "created_at",
                        "updated_at",
                        "completed_at",
                        "stopped_at",
                    }
                },
                "at": now_ms(),
            },
        )

    def _active_goal_record(self, conversation_id: str) -> JsonObject | None:
        candidates = [
            item
            for item in self._goal_records()
            if item.get("conversation_id") == conversation_id
            and item.get("status") not in {"idle", "completed"}
            and item.get("stopped_at") is None
        ]
        if not candidates:
            return None
        candidates.sort(
            key=lambda item: (
                cast(int, item.get("updated_at", 0)),
                cast(str, item.get("id", "")),
            ),
            reverse=True,
        )
        return candidates[0]

    def _ensure_goal_record(
        self,
        conversation_id: str,
        *,
        user_prompt: str,
        status: str,
    ) -> JsonObject:
        records = self._goal_records()
        active_records = [
            item
            for item in records
            if item.get("conversation_id") == conversation_id
            and item.get("status") not in {"idle", "completed"}
            and item.get("stopped_at") is None
        ]
        active_records.sort(
            key=lambda item: (
                cast(int, item.get("updated_at", 0)),
                cast(str, item.get("id", "")),
            ),
            reverse=True,
        )
        existing = active_records[0] if active_records else None
        now = now_ms()
        if existing is not None:
            previous_status = existing.get("status")
            existing["user_prompt"] = user_prompt
            existing["status"] = status if status != "idle" else "running"
            existing["updated_at"] = now
            self._store.write_items(GOALS_INDEX, records)
            self._append_goal_event("updated", existing)
            record_context_stage_change(
                self._store,
                conversation_id,
                source=f"goal:{existing['id']}",
                previous=previous_status,
                current=existing["status"],
                reason="goal_changed",
                qualifies=True,
            )
            return existing
        record: JsonObject = {
            "id": f"goal_{uuid4().hex}",
            "conversation_id": conversation_id,
            "status": status if status != "idle" else "running",
            "user_prompt": user_prompt,
            "summary": "",
            "todos": [],
            "evidence": [],
            "evidence_details": [],
            "verification_status": "unknown",
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "stopped_at": None,
        }
        records.append(record)
        self._store.write_items(GOALS_INDEX, records)
        self._append_goal_event("created", record)
        return record

    def _write_goal_record(self, record: JsonObject, *, event: str) -> None:
        records = self._goal_records()
        previous = next(
            (item for item in records if item.get("id") == record.get("id")), {}
        )
        for index, item in enumerate(records):
            if item.get("id") == record.get("id"):
                records[index] = record
                break
        else:
            records.append(record)
        self._store.write_items(GOALS_INDEX, records)
        self._append_goal_event(event, record)
        conversation_id = str(record["conversation_id"])
        record_context_stage_change(
            self._store,
            conversation_id,
            source=f"goal:{record['id']}",
            previous=previous.get("status"),
            current=record.get("status"),
            reason="goal_changed",
            qualifies=True,
            terminal=record.get("status") in {"idle", "completed"},
        )
        old_todos = {item.get("id"): item for item in previous.get("todos", [])}
        for todo in record.get("todos", []):
            record_context_stage_change(
                self._store,
                conversation_id,
                source=f"todo:{record['id']}:{todo['id']}",
                previous=old_todos.get(todo["id"], {}).get("status"),
                current=todo.get("status"),
                reason="todo_completed",
                qualifies=todo.get("status") == "completed",
                terminal=todo.get("status") == "completed",
            )

    def _update_active_goal_status(self, conversation_id: str, status: str) -> None:
        record = self._active_goal_record(conversation_id)
        if record is None:
            return
        now = now_ms()
        record["status"] = status
        record["updated_at"] = now
        if status == "completed":
            record["completed_at"] = now
            record["stopped_at"] = None
        self._write_goal_record(record, event="status")

    def _stop_active_goal(self, conversation_id: str) -> None:
        record = self._active_goal_record(conversation_id)
        if record is None:
            return
        now = now_ms()
        record["status"] = "idle"
        record["updated_at"] = now
        record["stopped_at"] = now
        self._write_goal_record(record, event="stopped")

    @staticmethod
    def _normalize_goal_todos(raw_todos: list[object]) -> list[JsonObject]:
        todos: list[JsonObject] = []
        for index, item in enumerate(raw_todos[:50], start=1):
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            status = item.get("status")
            if status not in {"pending", "in_progress", "completed", "blocked"}:
                status = "pending"
            item_id = item.get("id")
            todos.append(
                {
                    "id": (
                        item_id
                        if isinstance(item_id, str) and item_id.strip()
                        else f"todo-{index}"
                    ),
                    "text": text.strip()[:500],
                    "status": status,
                }
            )
        return todos

    @staticmethod
    def _normalize_goal_evidence(raw_evidence: list[object]) -> list[JsonObject]:
        evidence: list[JsonObject] = []
        now = now_ms()
        for index, item in enumerate(raw_evidence[:50], start=1):
            if isinstance(item, str):
                summary = item.strip()
                if not summary:
                    continue
                evidence.append(
                    {
                        "id": f"evidence-{index}",
                        "kind": "manual",
                        "summary": summary[:1000],
                        "command": None,
                        "paths": [],
                        "created_at": now,
                    }
                )
                continue
            if not isinstance(item, dict):
                continue
            raw_summary = item.get("summary")
            if not isinstance(raw_summary, str) or not raw_summary.strip():
                continue
            summary = raw_summary
            kind = item.get("kind")
            if kind not in {"verification", "diff", "files", "manual"}:
                kind = "manual"
            item_id = item.get("id")
            command = item.get("command")
            raw_paths = item.get("paths")
            evidence.append(
                {
                    "id": (
                        item_id
                        if isinstance(item_id, str) and item_id.strip()
                        else f"evidence-{index}"
                    ),
                    "kind": kind,
                    "summary": summary.strip()[:1000],
                    "command": (
                        command.strip()[:1000]
                        if isinstance(command, str) and command.strip()
                        else None
                    ),
                    "paths": (
                        [
                            path.strip()[:500]
                            for path in raw_paths
                            if isinstance(path, str) and path.strip()
                        ][:20]
                        if isinstance(raw_paths, list)
                        else []
                    ),
                    "created_at": cast(int, item.get("created_at", now)),
                }
            )
        return evidence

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

    def _require_plan_record(
        self,
        conversation_id: str,
        plan_id: str,
        records: list[JsonObject],
    ) -> JsonObject:
        record = next(
            (
                item
                for item in records
                if item.get("id") == plan_id
                and item.get("conversation_id") == conversation_id
            ),
            None,
        )
        if record is None:
            raise ApiError(404, "plan_not_found", "计划不存在。")
        return record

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

    def _require_history_writable(
        self, conversation_id: str, restore_id: str | None = None
    ) -> None:
        if any(
            row["id"] != restore_id
            and row["conversation_id"] == conversation_id
            and row["state"] == "applying"
            and row.get("mode") in REWIND_HISTORY_MODES
            for row in self._store.read_items(RESTORES)
        ):
            raise ApiError(409, "turn_restore_busy", "该会话正在回退。")

    def _append_message(
        self,
        conversation_id: str,
        operation: str,
        message: JsonObject,
        restore_id: str | None = None,
    ) -> None:
        self._require_history_writable(conversation_id, restore_id)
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

    def run_input_messages(self, conversation_id: str) -> dict[str, JsonObject]:
        return {
            m["id"]: m
            for m in self._current_messages(conversation_id)
            if isinstance(m.get("run_input"), dict)
        }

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

    def _write_dividers(
        self,
        conversation_id: str,
        dividers: list[JsonObject],
        restore_id: str | None = None,
    ) -> None:
        self._require_history_writable(conversation_id, restore_id)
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
            contextEvents=[
                ContextTimelineEventOut.model_validate(item)
                for item in self._store.read_jsonl(
                    context_events_relative(self._store, conversation_id)
                )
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
            collaborationMode=cast(
                CollaborationMode, record.get("collaboration_mode", "chat")
            ),
            goalText=cast(str | None, record.get("goal_text")),
            goalStatus=cast(GoalStatus, record.get("goal_status", "idle")),
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
        )

    def _plan_out(self, record: JsonObject) -> PlanOut:
        return PlanOut(
            id=cast(str, record["id"]),
            conversationId=cast(str, record["conversation_id"]),
            sourceMessageId=cast(str | None, record.get("source_message_id")),
            assistantMessageId=cast(str | None, record.get("assistant_message_id")),
            status=cast(Any, record.get("status", "pending")),
            revision=cast(int, record.get("revision", 1)),
            contentMarkdown=cast(str, record.get("content_markdown", "")),
            managedGoal=record.get("managed_goal", False),
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
            confirmedAt=cast(int | None, record.get("confirmed_at")),
            exitedAt=cast(int | None, record.get("exited_at")),
        )

    def _goal_out(self, record: JsonObject) -> GoalOut:
        return GoalOut(
            id=cast(str, record["id"]),
            conversationId=cast(str, record["conversation_id"]),
            status=cast(Any, record.get("status", "running")),
            userPrompt=cast(str, record.get("user_prompt", "")),
            summary=cast(str, record.get("summary", "")),
            todos=[
                GoalTodoOut.model_validate(item)
                for item in self._normalize_goal_todos(
                    cast(list[object], record.get("todos", []))
                    if isinstance(record.get("todos"), list)
                    else []
                )
            ],
            evidence=[
                item
                for item in cast(list[object], record.get("evidence", []))
                if isinstance(item, str)
            ],
            evidenceDetails=[
                GoalEvidenceOut.model_validate(item)
                for item in self._normalize_goal_evidence(
                    cast(list[object], record.get("evidence_details", []))
                    if isinstance(record.get("evidence_details"), list)
                    else (
                        cast(list[object], record.get("evidence", []))
                        if isinstance(record.get("evidence"), list)
                        else []
                    )
                )
            ],
            verificationStatus=cast(
                Any,
                record.get("verification_status", "unknown"),
            ),
            createdAt=cast(int, record["created_at"]),
            updatedAt=cast(int, record["updated_at"]),
            completedAt=cast(int | None, record.get("completed_at")),
            stoppedAt=cast(int | None, record.get("stopped_at")),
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
