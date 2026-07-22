from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

McpTransport = Literal["stdio", "streamable_http"]
McpRuntimeStatus = Literal["unknown", "starting", "connected", "degraded", "stopped"]
McpCapabilityType = Literal["tool", "resource", "prompt"]


class McpSecretValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    value: str = Field(repr=False, json_schema_extra={"writeOnly": True})


class McpStdioConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    command: str
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict, repr=False)
    secret_env_names: list[str] = Field(default_factory=list, alias="secretEnvNames")
    network_access: bool = Field(default=False, alias="networkAccess")


class McpHttpConfigIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    url: str = Field(repr=False)
    headers: dict[str, str] = Field(default_factory=dict, repr=False)
    secret_header_names: list[str] = Field(
        default_factory=list, alias="secretHeaderNames"
    )


class McpServerCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    slug: str
    transport: str = Field(json_schema_extra={"enum": ["stdio", "streamable_http"]})
    enabled: bool = False
    stdio: McpStdioConfigIn | None = None
    http: McpHttpConfigIn | None = None
    secret_values: list[McpSecretValueIn] = Field(
        default_factory=list, alias="secretValues", repr=False
    )


class McpServerUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str | None = None
    slug: str | None = None
    transport: str | None = Field(
        default=None,
        json_schema_extra={"enum": ["stdio", "streamable_http"]},
    )
    enabled: bool | None = None
    stdio: McpStdioConfigIn | None = None
    http: McpHttpConfigIn | None = None
    secret_values: list[McpSecretValueIn] = Field(
        default_factory=list, alias="secretValues", repr=False
    )
    clear_secret_names: list[str] = Field(
        default_factory=list, alias="clearSecretNames"
    )


class McpStdioConfigOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    command: str
    args: list[str]
    env: dict[str, str]
    secret_env_names: list[str] = Field(alias="secretEnvNames")
    network_access: bool = Field(alias="networkAccess")


class McpHttpConfigOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    url: str
    headers: dict[str, str]
    secret_header_names: list[str] = Field(alias="secretHeaderNames")


class McpSecretStateOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    configured: bool


class McpServerOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    slug: str
    transport: McpTransport
    enabled: bool
    stdio: McpStdioConfigOut | None
    http: McpHttpConfigOut | None
    secret_states: list[McpSecretStateOut] = Field(alias="secretStates")
    config_revision: int = Field(alias="configRevision")
    config_sha256: str = Field(alias="configSha256")
    runtime_status: McpRuntimeStatus = Field(alias="runtimeStatus")
    negotiated_protocol_version: str | None = Field(alias="negotiatedProtocolVersion")
    tool_count: int = Field(alias="toolCount")
    resource_count: int = Field(alias="resourceCount")
    prompt_count: int = Field(alias="promptCount")
    last_error_code: str | None = Field(alias="lastErrorCode")
    last_checked_at: int | None = Field(alias="lastCheckedAt")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")


class McpServerDetailOut(McpServerOut):
    pass


class McpServerPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[McpServerOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class McpProbeOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    server_id: str = Field(alias="serverId")
    runtime_status: McpRuntimeStatus = Field(alias="runtimeStatus")
    negotiated_protocol_version: str | None = Field(
        default=None, alias="negotiatedProtocolVersion"
    )
    tool_count: int = Field(default=0, alias="toolCount")
    resource_count: int = Field(default=0, alias="resourceCount")
    prompt_count: int = Field(default=0, alias="promptCount")
    error_code: str | None = Field(default=None, alias="errorCode")
    message: str | None = None


class McpCapabilityItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    description: str
    type: McpCapabilityType
    input_schema: dict[str, object] | None = Field(
        default=None, alias="inputSchema", repr=False
    )


class McpCapabilityPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[McpCapabilityItemOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class McpStdioRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    command: str = Field(repr=False)
    args: list[str] = Field(repr=False)
    env: dict[str, str] = Field(repr=False)
    network_access: bool = Field(alias="networkAccess")


class McpHttpRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    url: str = Field(repr=False)
    headers: dict[str, str] = Field(repr=False)


class McpServerRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    slug: str
    transport: McpTransport
    config_revision: int = Field(alias="configRevision")
    config_sha256: str = Field(alias="configSha256")
    stdio: McpStdioRuntimeInternalIn | None = Field(default=None, repr=False)
    http: McpHttpRuntimeInternalIn | None = Field(default=None, repr=False)


class McpServerManagementInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    server: McpServerRuntimeInternalIn = Field(repr=False)
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    workspace_path: str | None = Field(default=None, alias="workspacePath", repr=False)


class McpRuntimeContextIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_id: str | None = Field(default=None, alias="workspaceId")


class McpRuntimeSnapshotResult(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    revision: int
    servers: list[McpServerRuntimeInternalIn] = Field(repr=False)
    degraded_reasons: list[dict[str, str]] = Field(
        default_factory=list, alias="degradedReasons"
    )
