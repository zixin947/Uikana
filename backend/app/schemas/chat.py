from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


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
    goal_text: str | None = Field(default=None, alias="goalText", max_length=4000)
    plan_id: str | None = Field(default=None, alias="planId")
    goal_planning: bool = Field(default=False, alias="goalPlanning", strict=True)
    goal_planner_model: str | None = Field(
        default=None, alias="goalPlannerModel", min_length=1, max_length=160
    )
