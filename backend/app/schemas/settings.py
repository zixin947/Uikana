from pydantic import BaseModel, ConfigDict, Field


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: str | None = Field(default=None, alias="apiKey")
    base_url: str | None = Field(default=None, alias="baseUrl")
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    available_models: list[str] | None = Field(default=None, alias="availableModels")
    clear_api_key: bool = Field(default=False, alias="clearApiKey")


class SettingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    has_api_key: bool = Field(alias="hasApiKey")
    base_url: str = Field(alias="baseUrl")
    model: str
    temperature: float
    available_models: list[str] = Field(alias="availableModels")
