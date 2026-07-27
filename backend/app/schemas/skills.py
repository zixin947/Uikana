from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.mcp import McpServerRuntimeInternalIn


class SkillValidationErrorOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    code: str
    message: str
    field: str | None = None


class SkillResourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    relative_path: str = Field(alias="relativePath")
    media_type: str | None = Field(default=None, alias="mediaType")
    size: int
    binary: bool


class SkillOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    description: str
    license: str | None
    compatibility: str | None
    metadata: dict[str, str]
    allowed_tools: list[str] = Field(alias="allowedTools")
    enabled: bool
    version: str | None
    content_sha256: str = Field(alias="contentSha256")
    validation_status: Literal["valid", "invalid"] = Field(alias="validationStatus")
    validation_errors: list[SkillValidationErrorOut] = Field(alias="validationErrors")
    resource_count: int = Field(alias="resourceCount")
    total_bytes: int = Field(alias="totalBytes")
    revision: int
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class SkillDetailOut(SkillOut):
    instructions: str = Field(repr=False)
    resources: list[SkillResourceOut]


class SkillPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[SkillOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class SkillCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    description: str
    instructions: str = Field(repr=False)
    license: str | None = None
    compatibility: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
    allowed_tools: list[str] = Field(default_factory=list, alias="allowedTools")
    enabled: bool = True


class SkillImportLocalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    path: str = Field(min_length=1, max_length=8192)
    enabled: bool = True


class SkillImportUrlIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    url: str = Field(min_length=1, max_length=8192)
    enabled: bool = True


class SkillUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str | None = None
    description: str | None = None
    instructions: str | None = Field(default=None, repr=False)
    license: str | None = None
    compatibility: str | None = None
    metadata: dict[str, str] | None = None
    allowed_tools: list[str] | None = Field(default=None, alias="allowedTools")
    enabled: bool | None = None
    expected_revision: int = Field(alias="expectedRevision", ge=1)


class SkillValidationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    skill_id: str = Field(alias="skillId")
    validation_status: Literal["valid", "invalid"] = Field(alias="validationStatus")
    validation_errors: list[SkillValidationErrorOut] = Field(alias="validationErrors")
    content_sha256: str = Field(alias="contentSha256")
    resource_count: int = Field(alias="resourceCount")
    total_bytes: int = Field(alias="totalBytes")


class SkillResourceContentOut(SkillResourceOut):
    content: str | None = Field(default=None, repr=False)


class SkillResourcePageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[SkillResourceOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class SkillResourceRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    relative_path: str = Field(alias="relativePath")
    media_type: str | None = Field(default=None, alias="mediaType")
    size: int
    content: str | None = Field(default=None, repr=False)


class SkillRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    revision: int
    name: str
    description: str
    version: str | None
    content_sha256: str = Field(alias="contentSha256")
    base_path: str = Field(alias="basePath", repr=False)
    instructions: str = Field(repr=False)
    allowed_tools: list[str] = Field(alias="allowedTools")
    resources: list[SkillResourceRuntimeInternalIn] = Field(repr=False)
    explicitly_selected: bool = Field(alias="explicitlySelected")


class AgentExtensionsSnapshotInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[2] = Field(default=2, alias="schemaVersion")
    registry_revision: int = Field(alias="registryRevision", ge=1)
    snapshot_sha256: str = Field(alias="snapshotSha256")
    skills: list[SkillRuntimeInternalIn] = Field(repr=False)
    mcp_servers: list[McpServerRuntimeInternalIn] = Field(
        default_factory=list, alias="mcpServers", repr=False
    )
    degraded_reasons: list[dict[str, str]] = Field(
        default_factory=list, alias="degradedReasons"
    )
