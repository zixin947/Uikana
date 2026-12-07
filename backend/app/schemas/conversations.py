from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.agent_runtime import WorkspaceAccessStatus
from app.schemas.rag import RagCitationOut
from app.schemas.vault import VaultAttribution


class DeleteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


ContextLength = Literal[0, 5, 10, 15, 20, "infinite"]
CollaborationMode = Literal["chat", "plan", "goal"]
GoalStatus = Literal["idle", "running", "waiting_confirmation", "blocked", "completed"]
PlanStatus = Literal["pending", "confirmed", "revising", "exited"]
GoalTodoStatus = Literal["pending", "in_progress", "completed", "blocked"]
GoalVerificationStatus = Literal["unknown", "pending", "passed", "failed"]
GoalEvidenceKind = Literal["verification", "diff", "files", "manual"]


def context_length_to_db(value: ContextLength) -> str:
    return str(value)


def context_length_from_db(value: str | None) -> ContextLength:
    if value == "0":
        return 0
    if value == "5":
        return 5
    if value == "10":
        return 10
    if value == "15":
        return 15
    if value == "20":
        return 20
    return "infinite"


class FolderCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    workspace_path: str | None = Field(default=None, alias="workspacePath")


class FolderWorkspaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_path: str = Field(alias="workspacePath")


class FolderUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


class FolderOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    kind: Literal["manual", "workspace"] = "manual"
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    access_status: WorkspaceAccessStatus = Field(
        default="unknown", alias="accessStatus"
    )
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class ConversationCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    title: str
    mode: Literal["agent", "chat"] = "agent"
    activate: bool = True
    folder_id: str | None = Field(default=None, alias="folderId")
    context_length: ContextLength = Field(default="infinite", alias="contextLength")
    created_at: int | None = Field(default=None, alias="createdAt")
    updated_at: int | None = Field(default=None, alias="updatedAt")


class ChildConversationIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = Field(min_length=1, max_length=200)
    read_only: bool = Field(default=True, alias="readOnly")


class ChildSteerIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid", populate_by_name=True, str_strip_whitespace=True
    )

    run_id: UUID = Field(alias="runId")
    text: str = Field(min_length=1, max_length=16_384)


class ConversationUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str | None = None
    folder_id: str | None = Field(default=None, alias="folderId")
    context_length: ContextLength | None = Field(default=None, alias="contextLength")
    collaboration_mode: CollaborationMode | None = Field(
        default=None,
        alias="collaborationMode",
    )
    updated_at: int | None = Field(default=None, alias="updatedAt")


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    mode: Literal["agent", "chat"] = "agent"
    parent_id: str | None = Field(
        default=None, alias="parentId", exclude_if=lambda value: value is None
    )
    depth: int = Field(default=0, ge=0, le=2, exclude_if=lambda value: value == 0)
    read_only: bool = Field(
        default=False, alias="readOnly", exclude_if=lambda value: not value
    )
    folder_id: str | None = Field(alias="folderId")
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    context_length: ContextLength = Field(alias="contextLength")
    rag_enabled: bool = Field(alias="ragEnabled")
    collaboration_mode: CollaborationMode = Field(
        default="chat", alias="collaborationMode"
    )
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class ConversationsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversations: list[ConversationOut]
    folders: list[FolderOut]
    active_conversation_id: str | None = Field(alias="activeConversationId")


class ConversationBranchCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    message_id: str = Field(alias="messageId")
    title: str | None = None


class AttachmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    size: int = Field(ge=0)
    content: str


class AttachmentOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    size: int
    content: str


class MessageCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    role: Literal["system", "user", "assistant"]
    content: str
    thinking: str | None = None
    created_at: int | None = Field(default=None, alias="createdAt")
    attachments: list[AttachmentIn] | None = None
    image_attachment_ids: list[UUID] = Field(
        default_factory=list, max_length=4, alias="imageAttachmentIds"
    )


class MessageUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    content: str | None = None
    thinking: str | None = None
    attachments: list[AttachmentIn] | None = None
    image_attachment_ids: list[UUID] | None = Field(
        default=None, max_length=4, alias="imageAttachmentIds"
    )


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    role: Literal["system", "user", "assistant"]
    content: str
    thinking: str | None = None
    created_at: int = Field(alias="createdAt")
    attachments: list[AttachmentOut] | None = None
    image_attachment_ids: list[UUID] = Field(
        default_factory=list,
        alias="imageAttachmentIds",
        exclude_if=lambda value: not value,
    )
    rag_citations: list[RagCitationOut] = Field(
        default_factory=list,
        alias="ragCitations",
    )
    vault_attributions: list[VaultAttribution] = Field(
        default_factory=list,
        alias="vaultAttributions",
        exclude_if=lambda value: not value,
    )


class MessagesOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    messages: list[MessageOut]
    context_dividers: list[str] = Field(default_factory=list, alias="contextDividers")


class ConversationBranchOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation: ConversationOut
    messages: list[MessageOut]
    context_dividers: list[str] = Field(alias="contextDividers")
    folder: FolderOut | None
    source_conversation: ConversationOut = Field(alias="sourceConversation")
    source_conversation_id: str = Field(alias="sourceConversationId")
    source_message_id: str = Field(alias="sourceMessageId")


class ContextDividerCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    message_id: str = Field(alias="messageId")


class ContextDividerOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    message_id: str = Field(alias="messageId")
    created_at: int = Field(alias="createdAt")


class MessagesTruncateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_message_id: str = Field(alias="fromMessageId")
    include_from: bool = Field(alias="includeFrom")


class DesktopStateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    active_conversation_id: str | None = Field(alias="activeConversationId")


class DesktopStateOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    active_conversation_id: str | None = Field(alias="activeConversationId")
