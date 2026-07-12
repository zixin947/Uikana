from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ModelsListInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: SecretStr = Field(alias="apiKey")
    base_url: str = Field(alias="baseUrl")


class ModelsListInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: list[str]


class ChatMessageInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class ChatStreamInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: SecretStr = Field(alias="apiKey")
    base_url: str = Field(alias="baseUrl")
    model: str
    temperature: float = Field(ge=0, le=2)
    messages: list[ChatMessageInternalIn] = Field(min_length=1)
