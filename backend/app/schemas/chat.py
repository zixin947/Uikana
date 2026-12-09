from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.vault import VaultFocus


class ChatMessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    role: Literal["system", "user", "assistant"]
    content: str
    image_attachment_ids: list[UUID] | None = Field(
        default=None, alias="imageAttachmentIds", max_length=4
    )


class ChatStreamIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    messages: list[ChatMessageIn] = Field(min_length=1)
    attachment_ids: list[UUID] = Field(default_factory=list, alias="attachmentIds")
    conversation_id: str | None = Field(default=None, alias="conversationId")
    rag_mode: Literal["default", "disabled"] = Field(
        default="default",
        alias="ragMode",
    )
    skill_ids: list[str] = Field(default_factory=list, alias="skillIds", max_length=50)
    collaboration_mode: Literal["chat", "plan", "goal"] = Field(
        default="chat",
        alias="collaborationMode",
    )
    reset_session: bool = Field(default=False, alias="resetSession")
    # 调用方能显示提问卡片时开放原生 ask，Agent 可在回合中向用户提问。
    ask_user: bool = Field(default=False, alias="askUser")
    resume_goal: bool = Field(default=False, alias="resumeGoal")
    vault_focus: VaultFocus | None = Field(default=None, alias="vaultFocus")
    assistant_message_id: str | None = Field(
        default=None, alias="assistantMessageId", max_length=160
    )
