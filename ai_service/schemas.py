from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

from agent_loop import RunReadinessResolveInternalIn as RunReadinessResolveInternalIn
from context_compression.models import (
    ContextCompressionRuntimeInternalIn,
    ContextWindowTokens,
)
from embedding_runtime import EmbeddingRuntimeInternalIn as EmbeddingRuntimeInternalIn
from harness.project_checks import InheritedProjectChecks
from harness.protocol import (
    GoalTurnInternalIn,
    SourceInputInternalIn,
    SubtaskInternalIn,
)

Sha256 = Annotated[
    str,
    StringConstraints(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    ),
]


class ModelsListInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    api_key: SecretStr = Field(alias="apiKey")
    base_url: str = Field(alias="baseUrl")


class ModelsListInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    models: list[str]


MAX_IMAGE_BYTES = 8 * 1024 * 1024


class ChatImageInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    media_type: Literal["image/png", "image/jpeg", "image/webp"] = Field(
        alias="mediaType"
    )
    width: int = Field(ge=1, le=4096, strict=True)
    height: int = Field(ge=1, le=4096, strict=True)
    data: str = Field(
        min_length=4,
        max_length=((MAX_IMAGE_BYTES + 2) // 3) * 4,
        pattern=r"^[A-Za-z0-9+/]+={0,2}$",
        repr=False,
    )

    @property
    def size(self) -> int:
        return (len(self.data) // 4) * 3 - (len(self.data) - len(self.data.rstrip("=")))

    @model_validator(mode="after")
    def valid_size(self) -> "ChatImageInternalIn":
        if len(self.data) % 4 != 0 or self.size > MAX_IMAGE_BYTES:
            raise ValueError("图片编码或大小无效。")
        return self


class ChatMessageInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str
    images: list[ChatImageInternalIn] = Field(
        default_factory=list,
        max_length=4,
        repr=False,
        exclude_if=lambda value: not value,
    )
    _retrieval: bool = PrivateAttr(default=False)


class PermissionRuleInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str | None = None
    scope: Literal["conversation", "workspace"]
    conversation_id: str | None = Field(default=None, alias="conversationId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    tool_name: str = Field(alias="toolName")
    subject: str
    match_type: Literal["literal", "glob"] = Field(alias="matchType")
    decision: Literal["allow", "ask", "deny"]
    created_from: Literal["user", "approval"] | None = Field(
        default=None,
        alias="createdFrom",
    )


class TeamProjectInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    project_id: str = Field(alias="projectId", min_length=1, max_length=160)
    workspace_id: str = Field(alias="workspaceId", min_length=1, max_length=160)
    workspace_path: str = Field(alias="workspacePath", min_length=1, repr=False)
    workspace_identity: Sha256 = Field(alias="workspaceIdentity")
    title: str = Field(max_length=160)
    approval_mode: Literal["ask", "auto", "yolo"] = Field(alias="toolApprovalMode")
    permission_rules: list[PermissionRuleInternalIn] = Field(
        alias="permissionRules", repr=False
    )


class SkillResourceRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    relative_path: str = Field(alias="relativePath", min_length=1, max_length=1024)
    media_type: str | None = Field(default=None, alias="mediaType", max_length=256)
    size: int = Field(ge=0, le=1_048_576)
    content: str | None = Field(default=None, repr=False)

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        path = PurePosixPath(value)
        if (
            "\\" in value
            or path.is_absolute()
            or any(part in {"", ".", ".."} for part in value.split("/"))
            or path.as_posix() != value
            or path.parts[0]
            not in {
                "references",
                "assets",
                "scripts",
                "modules",
                "README.md",
                "requirements.txt",
            }
        ):
            raise ValueError("Skill 资源路径必须是受控相对路径。")
        return value

    @model_validator(mode="after")
    def validate_text_size(self) -> "SkillResourceRuntimeInternalIn":
        if self.content is not None:
            encoded_size = len(self.content.encode("utf-8"))
            if encoded_size > 1_048_576 or encoded_size != self.size:
                raise ValueError("Skill 文本资源大小与声明不一致。")
        return self


class SkillRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=1024)
    version: str | None = Field(default=None, max_length=128)
    revision: int = Field(ge=1)
    content_sha256: Sha256 = Field(alias="contentSha256")
    base_path: str = Field(alias="basePath", min_length=1, max_length=8192, repr=False)
    instructions: str = Field(repr=False)
    allowed_tools: list[str] = Field(
        default_factory=list,
        alias="allowedTools",
        max_length=128,
    )
    resources: list[SkillResourceRuntimeInternalIn] = Field(
        default_factory=list,
        max_length=2048,
        repr=False,
    )
    explicitly_selected: bool = Field(alias="explicitlySelected")

    @field_validator("instructions")
    @classmethod
    def validate_instructions_size(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 256 * 1024:
            raise ValueError("Skill instructions 超过大小上限。")
        return value

    @model_validator(mode="after")
    def validate_unique_resources(self) -> "SkillRuntimeInternalIn":
        paths = [resource.relative_path for resource in self.resources]
        if len(paths) != len(set(paths)):
            raise ValueError("Skill 包含重复资源路径。")
        if any(not tool or len(tool) > 128 for tool in self.allowed_tools):
            raise ValueError("Skill allowedTools 无效。")
        return self


class McpStdioRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    command: str = Field(min_length=1, max_length=4096, repr=False)
    args: list[str] = Field(default_factory=list, max_length=256, repr=False)
    env: dict[str, str] = Field(default_factory=dict, max_length=256, repr=False)
    network_access: bool = Field(alias="networkAccess")

    @field_validator("env")
    @classmethod
    def validate_env(cls, value: dict[str, str]) -> dict[str, str]:
        for name, item in value.items():
            if (
                not name
                or len(name) > 256
                or not name.replace("_", "A").isalnum()
                or len(item.encode("utf-8")) > 64 * 1024
            ):
                raise ValueError("MCP stdio 环境变量无效。")
        return value


class McpHttpRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    url: str = Field(min_length=1, max_length=8192, repr=False)
    headers: dict[str, str] = Field(default_factory=dict, max_length=128, repr=False)


class McpServerRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=256)
    slug: str = Field(min_length=1, max_length=128)
    transport: Literal["stdio", "streamable_http"]
    config_revision: int = Field(alias="configRevision", ge=1)
    config_sha256: Sha256 = Field(alias="configSha256")
    stdio: McpStdioRuntimeInternalIn | None = Field(default=None, repr=False)
    http: McpHttpRuntimeInternalIn | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_transport_config(self) -> "McpServerRuntimeInternalIn":
        if self.transport == "stdio" and (self.stdio is None or self.http is not None):
            raise ValueError("MCP stdio 配置不完整。")
        if self.transport == "streamable_http" and (
            self.http is None or self.stdio is not None
        ):
            raise ValueError("MCP HTTP 配置不完整。")
        return self


class McpServerManagementInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    server: McpServerRuntimeInternalIn = Field(repr=False)
    workspace_id: str | None = Field(
        default=None,
        alias="workspaceId",
        min_length=1,
        max_length=128,
    )
    workspace_path: str | None = Field(
        default=None,
        alias="workspacePath",
        min_length=1,
        repr=False,
    )

    @model_validator(mode="after")
    def validate_runtime_context(self) -> "McpServerManagementInternalIn":
        has_workspace_id = self.workspace_id is not None
        has_workspace_path = self.workspace_path is not None
        if self.server.transport == "stdio" and not (
            has_workspace_id and has_workspace_path
        ):
            raise ValueError("MCP stdio 管理请求缺少工作区上下文。")
        if self.server.transport == "streamable_http" and (
            has_workspace_id or has_workspace_path
        ):
            raise ValueError("MCP HTTP 管理请求不得携带工作区上下文。")
        return self


class ExtensionDegradedReasonInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    server_id: str = Field(alias="serverId", min_length=1, max_length=128)
    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=512)


class AgentExtensionsSnapshotInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, frozen=True)

    schema_version: Literal[2] = Field(default=2, alias="schemaVersion")
    registry_revision: int = Field(alias="registryRevision", ge=1)
    snapshot_sha256: Sha256 = Field(alias="snapshotSha256")
    skills: list[SkillRuntimeInternalIn] = Field(
        max_length=50,
        repr=False,
    )
    mcp_servers: list[McpServerRuntimeInternalIn] = Field(
        alias="mcpServers",
        max_length=50,
        repr=False,
    )
    degraded_reasons: list[ExtensionDegradedReasonInternalIn] = Field(
        default_factory=list,
        alias="degradedReasons",
        max_length=50,
    )

    @model_validator(mode="after")
    def validate_unique_extensions(self) -> "AgentExtensionsSnapshotInternalIn":
        ids = [skill.id for skill in self.skills]
        if len(ids) != len(set(ids)):
            raise ValueError("Skill snapshot 包含重复 Skill。")
        server_ids = [server.id for server in self.mcp_servers]
        if len(server_ids) != len(set(server_ids)):
            raise ValueError("MCP snapshot 包含重复 Server。")
        return self


class McpProbeInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    server_id: str = Field(alias="serverId")
    runtime_status: Literal[
        "unknown", "starting", "connected", "degraded", "stopped"
    ] = Field(alias="runtimeStatus")
    negotiated_protocol_version: str | None = Field(
        default=None, alias="negotiatedProtocolVersion"
    )
    tool_count: int = Field(default=0, alias="toolCount")
    resource_count: int = Field(default=0, alias="resourceCount")
    prompt_count: int = Field(default=0, alias="promptCount")
    error_code: str | None = Field(default=None, alias="errorCode")
    message: str | None = None


class McpCapabilityInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    name: str
    description: str
    type: Literal["tool", "resource", "prompt"]
    input_schema: dict[str, object] | None = Field(
        default=None, alias="inputSchema", repr=False
    )


class McpCapabilityPageInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[McpCapabilityInternalOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class ContextProtectionInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    protected_message_indexes: list[Annotated[int, Field(ge=0)]] = Field(
        alias="protectedMessageIndexes"
    )

    @field_validator("protected_message_indexes")
    @classmethod
    def unique_indexes(cls, value: list[int]) -> list[int]:
        return list(dict.fromkeys(value))


class ChatStreamInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source_input: SourceInputInternalIn | None = Field(
        default=None, alias="sourceInput", repr=False
    )
    project_checks: bool = Field(default=False, alias="projectChecks", strict=True)
    inherited_project_checks: InheritedProjectChecks | None = Field(
        default=None, alias="inheritedProjectChecks", repr=False
    )
    goal_turn: GoalTurnInternalIn | None = Field(default=None, alias="goalTurn")
    read_only_subtasks: bool = Field(
        default=False, alias="readOnlySubtasks", strict=True
    )
    team_mode: Literal["read", "write"] | None = Field(default=None, alias="teamMode")
    team_tree: bool = Field(default=False, alias="teamTree", strict=True)
    team_projects: list[TeamProjectInternalIn] = Field(
        default_factory=list, alias="teamProjects", max_length=4, repr=False
    )
    team_target: TeamProjectInternalIn | None = Field(
        default=None, alias="teamTarget", repr=False
    )
    team_continuation: dict[str, Any] | None = Field(
        default=None, alias="teamContinuation", repr=False
    )
    subtask: SubtaskInternalIn | None = Field(default=None, repr=False)
    agent_loop_protocol: Literal[1] | None = Field(
        default=None, alias="agentLoopProtocol"
    )

    @field_validator("agent_loop_protocol", mode="before")
    @classmethod
    def strict_loop_version(cls, value: Any) -> Any:
        if value is not None and (type(value) is not int or value != 1):
            raise ValueError("Agent 循环协议版本无效。")
        return value

    api_key: SecretStr = Field(alias="apiKey")
    base_url: str = Field(alias="baseUrl")
    model: str
    context_window_tokens: ContextWindowTokens | None = Field(
        default=None,
        alias="contextWindowTokens",
        exclude_if=lambda value: value is None,
    )
    temperature: float = Field(ge=0, le=2)
    messages: list[ChatMessageInternalIn] = Field(min_length=1)
    conversation_id: str | None = Field(default=None, alias="conversationId")
    run_id: str | None = Field(default=None, alias="runId")
    workspace_path: str | None = Field(default=None, alias="workspacePath")
    workspace_platform: Literal["macos"] | None = Field(
        default=None,
        alias="workspacePlatform",
    )
    tool_approval_mode: Literal["ask", "auto", "yolo"] | None = Field(
        default=None,
        alias="toolApprovalMode",
    )
    collaboration_mode: Literal["chat", "plan", "goal"] = Field(
        default="chat",
        alias="collaborationMode",
    )
    goal_text: str | None = Field(default=None, alias="goalText", repr=False)
    goal_status: Literal[
        "idle",
        "running",
        "waiting_confirmation",
        "blocked",
        "completed",
    ] = Field(default="idle", alias="goalStatus")
    goal_state: dict[str, Any] | None = Field(default=None, alias="goalState")
    permission_rules: list[PermissionRuleInternalIn] = Field(
        default_factory=list,
        alias="permissionRules",
    )
    extensions: AgentExtensionsSnapshotInternalIn | None = Field(
        default=None,
        repr=False,
    )
    context_compression: ContextCompressionRuntimeInternalIn | None = Field(
        default=None,
        alias="contextCompression",
        repr=False,
    )
    rag: "RagChatInternalIn | None" = None
    context_protection: ContextProtectionInternalIn | None = Field(
        default=None, alias="contextProtection", repr=False
    )
    _memory_events: list[dict[str, Any]] = PrivateAttr(default_factory=list)

    @model_validator(mode="after")
    def validate_context_compression_scope(self) -> "ChatStreamInternalIn":
        images = [image for message in self.messages for image in message.images]
        if images and (
            self.subtask is not None
            or any(
                message.images and message.role != "user" for message in self.messages
            )
            or len(images) > 4
            or sum(image.size for image in images) > 2 * MAX_IMAGE_BYTES
        ):
            raise ValueError("图片超出用户消息的输入范围。")
        if self.context_protection and any(
            index >= len(self.messages)
            for index in self.context_protection.protected_message_indexes
        ):
            raise ValueError("受保护消息索引超出当前消息范围。")
        context = self.context_compression
        if context is None:
            return self
        if self.conversation_id is None:
            raise ValueError("上下文压缩需要当前会话。")
        if context.snapshot.conversation_id != self.conversation_id:
            raise ValueError("上下文压缩快照不属于当前会话。")
        return self

    @property
    def is_agent_request(self) -> bool:
        return all(
            value is not None
            for value in (
                self.conversation_id,
                self.run_id,
                self.tool_approval_mode,
            )
        )


class ApprovalDecisionInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision: Literal["approved", "denied"]
    decision_scope: Literal["once", "conversation", "workspace"] | None = Field(
        default=None,
        alias="decisionScope",
    )
    reason: str | None = None


class HostOperationResolutionInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    tool_call_id: str = Field(alias="toolCallId", min_length=1, max_length=256)
    status: Literal["succeeded", "failed", "cancelled", "interrupted"]
    result: dict[str, Any] = Field(default_factory=dict, repr=False)
    error_code: str | None = Field(
        default=None,
        alias="errorCode",
        max_length=128,
    )
    result_sha256: Sha256 = Field(alias="resultSha256")
    extensions: AgentExtensionsSnapshotInternalIn | None = Field(
        default=None,
        repr=False,
    )


class RuntimeHealthInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    runtime_instance_id: str = Field(alias="runtimeInstanceId")
    runtime_epoch: int = Field(alias="runtimeEpoch")
    started_at: int = Field(alias="startedAt")
    active_run_ids: list[str] = Field(alias="activeRunIds")
    active_job_ids: list[str] = Field(alias="activeJobIds")


class RuntimeActionInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    ok: bool = True
    status: str
    detail: dict[str, Any] = Field(default_factory=dict)


class LocalEmbeddingModelOut(BaseModel):
    """012-1 尚未验证可交付的本地模型，列表当前保持为空。"""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    model_id: str = Field(alias="modelId")


class RagCapabilitiesInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    available: bool
    vector_store: Literal["chroma_embedded", "chroma_sidecar"] = Field(
        alias="vectorStore"
    )
    supported_source_types: list[str] = Field(alias="supportedSourceTypes")
    supported_local_models: list[LocalEmbeddingModelOut] = Field(
        alias="supportedLocalModels"
    )
    max_files: int = Field(default=50_000, alias="maxFiles")
    max_chunks: int = Field(default=500_000, alias="maxChunks")
    checkpoint_version: str = Field(alias="checkpointVersion")


class RagWorkspaceInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_id: str = Field(alias="workspaceId", min_length=1)
    workspace_path: str = Field(alias="workspacePath", min_length=1, repr=False)


class RagSourceHandleInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source_id: str = Field(alias="sourceId", min_length=1)
    source_handle: str = Field(alias="sourceHandle", min_length=32, repr=False)
    content_sha256: Sha256 = Field(alias="contentSha256")
    size: int = Field(ge=0)
    media_type: str = Field(alias="mediaType", min_length=1)
    display_name: str = Field(alias="displayName", min_length=1, max_length=512)


class ChunkerInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    version: Literal["uikana-rag-chunker-v1"] = "uikana-rag-chunker-v1"
    target_chars: int = Field(default=1_200, alias="targetChars", ge=200, le=8_000)
    overlap_chars: int = Field(default=150, alias="overlapChars", ge=0, le=2_000)
    filter_policy_version: Literal["uikana-rag-filter-v1"] = Field(
        default="uikana-rag-filter-v1",
        alias="filterPolicyVersion",
    )

    @model_validator(mode="after")
    def validate_overlap(self) -> "ChunkerInternalIn":
        if self.overlap_chars >= self.target_chars:
            raise ValueError("切块重叠长度必须小于目标长度。")
        return self


class RagLimitsInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    max_files: int = Field(default=50_000, alias="maxFiles", ge=1, le=50_000)
    max_chunks: int = Field(default=500_000, alias="maxChunks", ge=1, le=500_000)
    max_text_bytes: int = Field(
        default=10 * 1024 * 1024,
        alias="maxTextBytes",
        ge=1,
        le=10 * 1024 * 1024,
    )
    max_document_bytes: int = Field(
        default=50 * 1024 * 1024,
        alias="maxDocumentBytes",
        ge=1,
        le=50 * 1024 * 1024,
    )


class RagCheckpointInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    version: str
    cursor: str | None = None
    last_content_sha256: Sha256 | None = Field(
        default=None,
        alias="lastContentSha256",
    )
    generation_key: Sha256 = Field(alias="generationKey")
    file_hashes: dict[str, Sha256] = Field(default_factory=dict, alias="fileHashes")
    updated_at: datetime = Field(alias="updatedAt")


class RagIndexTaskProgressInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    phase: Literal["queued", "scanning", "extracting", "embedding", "publishing"]
    scanned_files: int = Field(default=0, alias="scannedFiles")
    indexed_files: int = Field(default=0, alias="indexedFiles")
    skipped_files: int = Field(default=0, alias="skippedFiles")
    chunks: int = 0
    bytes: int = 0
    total_estimate: int | None = Field(default=None, alias="totalEstimate")


class RagIndexTaskInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    task_id: str = Field(alias="taskId", min_length=1)
    generation_id: str = Field(alias="generationId", min_length=1)
    scope: Literal["workspace", "global"]
    workspace: RagWorkspaceInternalIn | None = None
    sources: list[RagSourceHandleInternalIn] = Field(default_factory=list)
    embedding: EmbeddingRuntimeInternalIn = Field(repr=False)
    chunker: ChunkerInternalIn
    limits: RagLimitsInternalIn
    resume_checkpoint: RagCheckpointInternalIn | None = Field(
        default=None,
        alias="resumeCheckpoint",
    )

    @model_validator(mode="after")
    def validate_scope_inputs(self) -> "RagIndexTaskInternalIn":
        if self.scope == "workspace" and self.workspace is None:
            raise ValueError("工作区索引任务缺少 workspace。")
        if self.scope == "global" and not self.sources:
            raise ValueError("全局索引任务缺少 sources。")
        return self


class RagIndexTaskInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    task_id: str = Field(alias="taskId")
    generation_id: str = Field(alias="generationId")
    scope: Literal["workspace", "global"]
    status: Literal[
        "queued",
        "running",
        "succeeded",
        "failed",
        "cancelled",
        "interrupted",
    ]
    progress: RagIndexTaskProgressInternalOut
    checkpoint: RagCheckpointInternalIn | None = None
    error_code: str | None = Field(default=None, alias="errorCode")
    error_message: str | None = Field(default=None, alias="errorMessage")
    resumable: bool
    ready: bool
    created_at: datetime = Field(alias="createdAt")
    started_at: datetime | None = Field(default=None, alias="startedAt")
    finished_at: datetime | None = Field(default=None, alias="finishedAt")
    updated_at: datetime = Field(alias="updatedAt")


class RagSourceContentInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source_handle: str = Field(alias="sourceHandle", repr=False)
    content_sha256: Sha256 = Field(alias="contentSha256")
    size: int = Field(ge=0)
    expires_at: datetime = Field(alias="expiresAt")


class RagChatInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: str = Field(alias="requestId", min_length=1)
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    generation_ids: list[str] = Field(alias="generationIds", min_length=1)
    top_k: int = Field(alias="topK", ge=1, le=50)
    score_threshold: float = Field(alias="scoreThreshold", ge=0, le=1)
    max_context_chars: int = Field(alias="maxContextChars", ge=1_000, le=50_000)
    untrusted_context_policy: Literal["uikana_v1"] = Field(
        alias="untrustedContextPolicy"
    )
    embedding: EmbeddingRuntimeInternalIn | None = Field(default=None, repr=False)

    @field_validator("embedding", mode="before")
    @classmethod
    def normalize_incomplete_embedding(cls, value: Any) -> Any:
        if value is None or isinstance(value, EmbeddingRuntimeInternalIn):
            return value
        try:
            return EmbeddingRuntimeInternalIn.model_validate(value)
        except ValueError:
            return None


class RagCitationInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    citation_id: str = Field(alias="citationId")
    source_id: str = Field(alias="sourceId")
    source_scope: Literal["workspace", "global"] = Field(alias="sourceScope")
    display_name: str = Field(alias="displayName")
    relative_path: str | None = Field(default=None, alias="relativePath")
    page: int | None = None
    line_start: int | None = Field(default=None, alias="lineStart")
    line_end: int | None = Field(default=None, alias="lineEnd")
    section: str | None = None
    chunk_id: str = Field(alias="chunkId")
    content_sha256: Sha256 = Field(alias="contentSha256")
    score: float
    excerpt: str | None = Field(default=None, max_length=240)


class CommandJobRerunInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: UUID = Field(alias="requestId")
    source_job_id: str = Field(alias="sourceJobId")
    run_id: UUID = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    workspace_path: str = Field(alias="workspacePath")
    cwd: str = Field(max_length=4096)
    command: str = Field(max_length=16384)
    tool_approval_mode: Literal["ask", "auto", "yolo"] = Field(alias="toolApprovalMode")
    permission_rules: list[PermissionRuleInternalIn] = Field(alias="permissionRules")
    confirmed: bool


class WorkspacePreflightInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    workspace_path: str = Field(alias="workspacePath", min_length=1)
    workspace_platform: Literal["macos"] = Field(alias="workspacePlatform")
    checks: list[Literal["read", "write", "bash"]] = Field(min_length=1)


class WorkspacePreflightInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    access_status: Literal["ok", "missing", "denied", "partial"] = Field(
        alias="accessStatus"
    )
    runtime_owner: str = Field(alias="runtimeOwner")
    read_ok: bool = Field(alias="readOk")
    write_ok: bool = Field(alias="writeOk")
    bash_ok: bool = Field(alias="bashOk")
    error_code: str | None = Field(default=None, alias="errorCode")
    message: str | None = None


class FileChangeSnapshotInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    run_id: str = Field(alias="runId")
    change_id: str = Field(alias="changeId")
    phase: Literal["before", "after"]
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    content: str | None


class FileChangeSnapshotAckInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    run_id: str = Field(alias="runId")
    change_id: str = Field(alias="changeId")
    phase: Literal["before", "after"]
    persisted_sha256: Sha256 | None = Field(alias="persistedSha256")


class FileChangeSnapshotAckInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True
    status: Literal["acknowledged"] = "acknowledged"


def validate_file_change_relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if (
        not value
        or "\x00" in value
        or "\\" in value
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or path.as_posix() != value
    ):
        raise ValueError("文件变更路径必须是规范化工作区相对路径。")
    return value


class PrivateFileChangeSnapshotInternal(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    exists: bool
    sha256: Sha256 | None
    size: int = Field(ge=0, le=1_048_576)
    encoding: Literal["utf-8"] | None
    binary: Literal[False]
    truncated: Literal[False]
    snapshot_handle: str = Field(
        alias="snapshotHandle",
        min_length=43,
        max_length=256,
        pattern=r"^[A-Za-z0-9_-]+$",
    )

    @model_validator(mode="after")
    def validate_snapshot(self) -> "PrivateFileChangeSnapshotInternal":
        if self.exists and (self.sha256 is None or self.encoding != "utf-8"):
            raise ValueError("存在的快照必须包含 sha256 和 UTF-8 编码。")
        if not self.exists and (
            self.sha256 is not None or self.size != 0 or self.encoding is not None
        ):
            raise ValueError("不存在的快照不能包含文件正文元数据。")
        return self


class PrivateFileChangeEventBase(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(alias="schemaVersion")
    event_id: str = Field(alias="eventId")
    run_id: str = Field(alias="runId", min_length=1)
    conversation_id: str = Field(alias="conversationId", min_length=1)
    change_id: str = Field(alias="changeId", min_length=1)
    tool_call_id: str = Field(alias="toolCallId", min_length=1)
    tool_name: Literal["write_file", "edit_file"] = Field(alias="toolName")
    relative_path: str = Field(alias="relativePath")
    project_id: str | None = Field(
        default=None, alias="projectId", min_length=1, max_length=160
    )
    sequence: int = Field(ge=1)
    captured_at: int = Field(alias="capturedAt", ge=0)

    _validate_relative_path = field_validator("relative_path")(
        validate_file_change_relative_path
    )

    def validate_event_id(self, phase: str) -> None:
        if self.event_id != f"{self.run_id}:{self.change_id}:{phase}":
            raise ValueError("private 文件事件 eventId 与绑定字段不一致。")


class FileChangePrepareInternalEvent(PrivateFileChangeEventBase):
    kind: Literal["_file_change_prepare"]
    before: PrivateFileChangeSnapshotInternal
    planned_after_sha256: Sha256 = Field(alias="plannedAfterSha256")
    planned_after_size: int = Field(alias="plannedAfterSize", ge=0, le=1_048_576)

    @model_validator(mode="after")
    def validate_prepare(self) -> "FileChangePrepareInternalEvent":
        self.validate_event_id("prepare")
        return self


class FileChangeCommitInternalEvent(PrivateFileChangeEventBase):
    kind: Literal["_file_change_commit"]
    after: PrivateFileChangeSnapshotInternal

    @model_validator(mode="after")
    def validate_commit(self) -> "FileChangeCommitInternalEvent":
        self.validate_event_id("commit")
        if not self.after.exists:
            raise ValueError("commit after 快照必须存在。")
        return self


class FileChangeAbortInternalEvent(PrivateFileChangeEventBase):
    kind: Literal["_file_change_abort"]
    error_code: str = Field(alias="errorCode", min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def validate_abort(self) -> "FileChangeAbortInternalEvent":
        self.validate_event_id("abort")
        return self


PrivateFileChangeInternalEvent = Annotated[
    FileChangePrepareInternalEvent
    | FileChangeCommitInternalEvent
    | FileChangeAbortInternalEvent,
    Field(discriminator="kind"),
]
PRIVATE_FILE_CHANGE_INTERNAL_EVENT_ADAPTER: TypeAdapter[
    PrivateFileChangeInternalEvent
] = TypeAdapter(PrivateFileChangeInternalEvent)


class ToolStepInternalEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["tool_step_started", "tool_step_succeeded", "tool_step_failed"]
    event_id: str = Field(alias="eventId")
    run_id: str = Field(alias="runId")
    conversation_id: str = Field(alias="conversationId")
    tool_call_id: str = Field(alias="toolCallId")
    tool_name: str = Field(alias="toolName")
    relative_path: str | None = Field(default=None, alias="relativePath")
    error_code: str | None = Field(default=None, alias="errorCode")
    created_at: int = Field(alias="createdAt", ge=0)

    @field_validator("relative_path")
    @classmethod
    def validate_optional_path(cls, value: str | None) -> str | None:
        return validate_file_change_relative_path(value) if value is not None else None
