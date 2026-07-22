from pydantic import BaseModel, ConfigDict, Field


class ConversationExtensionOverridesIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    disabled_skill_ids: list[str] = Field(alias="disabledSkillIds", max_length=50)
    disabled_mcp_server_ids: list[str] = Field(
        alias="disabledMcpServerIds", max_length=20
    )
    expected_revision: int = Field(alias="expectedRevision", ge=1)


class ConversationExtensionOverridesOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    disabled_skill_ids: list[str] = Field(alias="disabledSkillIds")
    disabled_mcp_server_ids: list[str] = Field(alias="disabledMcpServerIds")
    revision: int
    updated_at: int = Field(alias="updatedAt")
