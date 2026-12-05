from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ContextWindowTokens = Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: str | None = Field(default=None, alias="apiKey")
    base_url: str | None = Field(default=None, alias="baseUrl")
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    available_models: list[str] | None = Field(default=None, alias="availableModels")
    model_context_windows: dict[ModelId, ContextWindowTokens | None] | None = Field(
        default=None, alias="modelContextWindows"
    )
    clear_api_key: bool = Field(default=False, alias="clearApiKey")


class SettingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    has_api_key: bool = Field(alias="hasApiKey")
    base_url: str = Field(alias="baseUrl")
    model: str
    temperature: float
    available_models: list[str] = Field(alias="availableModels")
    model_context_windows: dict[ModelId, ContextWindowTokens] = Field(
        default_factory=dict,
        alias="modelContextWindows",
        exclude_if=lambda value: not value,
    )
