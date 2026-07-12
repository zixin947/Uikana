from pydantic import BaseModel, ConfigDict, Field


class ModelsListIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: str | None = Field(default=None, alias="apiKey")
    base_url: str | None = Field(default=None, alias="baseUrl")


class ModelsListOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    models: list[str]
