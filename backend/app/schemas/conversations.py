from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.context_compression import ContextTimelineEventOut
from app.schemas.rag import RagCitationOut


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
    model_config = ConfigDict(extra="forbid")

    name: str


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
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class ConversationCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    title: str
    folder_id: str | None = Field(default=None, alias="folderId")
    context_length: ContextLength = Field(default="infinite", alias="contextLength")
    created_at: int | None = Field(default=None, alias="createdAt")
    updated_at: int | None = Field(default=None, alias="updatedAt")


class ConversationUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str | None = None
    folder_id: str | None = Field(default=None, alias="folderId")
    context_length: ContextLength | None = Field(default=None, alias="contextLength")
    collaboration_mode: CollaborationMode | None = Field(
        default=None,
        alias="collaborationMode",
    )
    goal_text: str | None = Field(default=None, alias="goalText", max_length=4000)
    goal_status: GoalStatus | None = Field(default=None, alias="goalStatus")
    updated_at: int | None = Field(default=None, alias="updatedAt")


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    folder_id: str | None = Field(alias="folderId")
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    context_length: ContextLength = Field(alias="contextLength")
    rag_enabled: bool = Field(alias="ragEnabled")
    collaboration_mode: CollaborationMode = Field(
        default="chat", alias="collaborationMode"
    )
    goal_text: str | None = Field(default=None, alias="goalText")
    goal_status: GoalStatus = Field(default="idle", alias="goalStatus")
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
    completed_run_id: UUID | None = Field(default=None, alias="completedRunId")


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


class MessagesOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    messages: list[MessageOut]
    context_dividers: list[str] = Field(default_factory=list, alias="contextDividers")
    context_events: list[ContextTimelineEventOut] = Field(
        default_factory=list,
        alias="contextEvents",
    )


class ConversationBranchOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation: ConversationOut
    messages: list[MessageOut]
    context_dividers: list[str] = Field(alias="contextDividers")
    folder: FolderOut
    source_conversation: ConversationOut = Field(alias="sourceConversation")
    source_conversation_id: str = Field(alias="sourceConversationId")
    source_message_id: str = Field(alias="sourceMessageId")


class PlanOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    conversation_id: str = Field(alias="conversationId")
    source_message_id: str | None = Field(default=None, alias="sourceMessageId")
    assistant_message_id: str | None = Field(default=None, alias="assistantMessageId")
    status: PlanStatus
    revision: int
    content_markdown: str = Field(alias="contentMarkdown")
    managed_goal: bool = Field(default=False, alias="managedGoal")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    confirmed_at: int | None = Field(default=None, alias="confirmedAt")
    exited_at: int | None = Field(default=None, alias="exitedAt")


class ActivePlanOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    plan: PlanOut | None = None


class PlanDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision: Literal["revise", "start", "exit"]
    assistant_message_id: str | None = Field(default=None, alias="assistantMessageId")


class GoalTodoOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    text: str
    status: GoalTodoStatus


class GoalEvidenceOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    kind: GoalEvidenceKind
    summary: str
    command: str | None = None
    paths: list[str] = Field(default_factory=list)
    created_at: int = Field(alias="createdAt")


class GoalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    conversation_id: str = Field(alias="conversationId")
    status: GoalStatus
    user_prompt: str = Field(alias="userPrompt")
    summary: str = ""
    todos: list[GoalTodoOut] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    evidence_details: list[GoalEvidenceOut] = Field(
        default_factory=list,
        alias="evidenceDetails",
    )
    verification_status: GoalVerificationStatus = Field(
        default="unknown",
        alias="verificationStatus",
    )
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    completed_at: int | None = Field(default=None, alias="completedAt")
    stopped_at: int | None = Field(default=None, alias="stoppedAt")


class ActiveGoalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    goal: GoalOut | None = None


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
