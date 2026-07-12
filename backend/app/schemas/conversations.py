from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DeleteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class ConversationCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    title: str
    created_at: int | None = Field(default=None, alias="createdAt")
    updated_at: int | None = Field(default=None, alias="updatedAt")


class ConversationUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str | None = None
    updated_at: int | None = Field(default=None, alias="updatedAt")


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    title: str
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class ConversationsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversations: list[ConversationOut]
    active_conversation_id: str | None = Field(alias="activeConversationId")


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
    created_at: int | None = Field(default=None, alias="createdAt")
    attachments: list[AttachmentIn] | None = None


class MessageUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str | None = None
    attachments: list[AttachmentIn] | None = None


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    role: Literal["system", "user", "assistant"]
    content: str
    created_at: int = Field(alias="createdAt")
    attachments: list[AttachmentOut] | None = None


class MessagesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[MessageOut]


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
