from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AttachmentCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    name: str
    size: int = Field(gt=0, le=102400)
    conversation_id: str | None = Field(default=None, alias="conversationId")
    mime_type: str | None = Field(default=None, alias="mimeType")


class TextAttachmentCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: str
    content: str = Field(repr=False)
    conversation_id: str | None = Field(default=None, alias="conversationId")
    mime_type: str | None = Field(default=None, alias="mimeType")


class AttachmentOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    name: str
    size: int
    created_at: int = Field(alias="createdAt")


class AttachmentDetailOut(AttachmentOut):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    mime_type: str = Field(alias="mimeType")
    content: str


class DeleteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool = True
