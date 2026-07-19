from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

Sha256 = str


class RagSettingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    enabled: bool
    embedding_provider: Literal["online", "local"] = Field(alias="embeddingProvider")
    online_base_url: str | None = Field(alias="onlineBaseUrl")
    online_model: str | None = Field(alias="onlineModel")
    embedding_dimensions: int | None = Field(alias="embeddingDimensions")
    has_online_api_key: bool = Field(alias="hasOnlineApiKey")
    local_model_id: str | None = Field(alias="localModelId")
    local_model_status: Literal["not_downloaded", "downloading", "ready", "failed"] = (
        Field(alias="localModelStatus")
    )
    local_model_bytes: int | None = Field(alias="localModelBytes")
    default_conversation_enabled: bool = Field(alias="defaultConversationEnabled")
    top_k: int = Field(alias="topK")
    score_threshold: float = Field(alias="scoreThreshold")
    max_context_chars: int = Field(alias="maxContextChars")
    chunker_version: str = Field(alias="chunkerVersion")
    updated_at: datetime = Field(alias="updatedAt")


class RagSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    enabled: bool
    embedding_provider: Literal["online", "local"] = Field(alias="embeddingProvider")
    online_base_url: str | None = Field(alias="onlineBaseUrl")
    online_model: str | None = Field(alias="onlineModel")
    embedding_dimensions: int | None = Field(
        alias="embeddingDimensions", ge=1, le=65_536
    )
    online_api_key: SecretStr | None = Field(
        default=None,
        alias="onlineApiKey",
        repr=False,
        json_schema_extra={"writeOnly": True},
    )
    clear_online_api_key: bool = Field(default=False, alias="clearOnlineApiKey")
    local_model_id: str | None = Field(alias="localModelId")
    default_conversation_enabled: bool = Field(alias="defaultConversationEnabled")
    top_k: int = Field(default=20, alias="topK", ge=1, le=50)
    score_threshold: float = Field(default=0.35, alias="scoreThreshold", ge=0, le=1)
    max_context_chars: int = Field(
        default=24_000, alias="maxContextChars", ge=1_000, le=50_000
    )


class RagLimitsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    max_files: int = Field(alias="maxFiles")
    max_chunks: int = Field(alias="maxChunks")


class RagGenerationSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    scope: Literal["global", "workspace"]
    workspace_id: str | None = Field(alias="workspaceId")
    status: Literal["ready", "active", "retired", "corrupt"]
    file_count: int = Field(alias="fileCount")
    chunk_count: int = Field(alias="chunkCount")
    updated_at: datetime = Field(alias="updatedAt")


class RagCheckpointOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    version: str
    cursor: str | None = None
    last_content_sha256: Sha256 | None = Field(default=None, alias="lastContentSha256")
    updated_at: datetime = Field(alias="updatedAt")


class RagTaskProgressOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    phase: str
    scanned_files: int = Field(alias="scannedFiles", ge=0)
    indexed_files: int = Field(alias="indexedFiles", ge=0)
    skipped_files: int = Field(alias="skippedFiles", ge=0)
    chunks: int = Field(ge=0)
    bytes: int = Field(ge=0)
    total_estimate: int | None = Field(default=None, alias="totalEstimate", ge=0)


class RagTaskOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    kind: Literal["index", "rebuild", "repair", "local_model_download"]
    scope: Literal["global", "workspace", "all", "local_model"]
    workspace_id: str | None = Field(alias="workspaceId")
    generation_id: str | None = Field(alias="generationId")
    status: Literal[
        "queued", "running", "succeeded", "failed", "cancelled", "interrupted"
    ]
    progress: RagTaskProgressOut
    checkpoint: RagCheckpointOut | None
    error_code: str | None = Field(alias="errorCode")
    error_message: str | None = Field(alias="errorMessage")
    resumable: bool
    created_at: datetime = Field(alias="createdAt")
    started_at: datetime | None = Field(alias="startedAt")
    finished_at: datetime | None = Field(alias="finishedAt")
    updated_at: datetime = Field(alias="updatedAt")


class RagStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    availability: Literal["disabled", "not_ready", "ready", "degraded", "unavailable"]
    reason_code: str | None = Field(alias="reasonCode")
    active_workspace_id: str | None = Field(alias="activeWorkspaceId")
    global_generation: RagGenerationSummaryOut | None = Field(alias="globalGeneration")
    workspace_generation: RagGenerationSummaryOut | None = Field(
        alias="workspaceGeneration"
    )
    queued_task_count: int = Field(alias="queuedTaskCount")
    running_task: RagTaskOut | None = Field(alias="runningTask")
    indexed_file_count: int = Field(alias="indexedFileCount")
    indexed_chunk_count: int = Field(alias="indexedChunkCount")
    limits: RagLimitsOut
    updated_at: datetime = Field(alias="updatedAt")


class RagSourceCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    local_path: str = Field(alias="localPath", min_length=1, repr=False)
    display_name: str = Field(alias="displayName", min_length=1, max_length=512)
    expected_size: int = Field(alias="expectedSize", ge=0)
    expected_sha256: Sha256 | None = Field(default=None, alias="expectedSha256")


class RagSourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    scope: Literal["global"] = "global"
    display_name: str = Field(alias="displayName")
    media_type: str = Field(alias="mediaType")
    size: int
    content_sha256: Sha256 = Field(alias="contentSha256")
    status: Literal["pending", "indexed", "failed", "deleted"]
    error_code: str | None = Field(alias="errorCode")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class RagSourcePageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[RagSourceOut]
    next_cursor: str | None = Field(alias="nextCursor")


class RagTaskPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[RagTaskOut]
    next_cursor: str | None = Field(alias="nextCursor")


class RagReindexIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    scope: Literal["global", "workspace", "all"]
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    reason: Literal["manual", "settings_changed", "repair"] = "manual"


class RagLocalModelDownloadIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    model_id: str = Field(alias="modelId", min_length=1)
    revision: str = Field(min_length=1)


class ConversationRagSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    enabled: bool


class ConversationRagSettingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    enabled: bool
    updated_at: datetime = Field(alias="updatedAt")


class RagCitationOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    citation_id: str = Field(alias="citationId")
    source_id: str = Field(alias="sourceId")
    source_scope: Literal["workspace", "global"] = Field(alias="sourceScope")
    display_name: str = Field(alias="displayName")
    relative_path: str | None = Field(alias="relativePath")
    page: int | None
    line_start: int | None = Field(alias="lineStart")
    line_end: int | None = Field(alias="lineEnd")
    section: str | None
    chunk_id: str = Field(alias="chunkId")
    content_sha256: Sha256 = Field(alias="contentSha256")
    score: float
    excerpt: str | None = Field(max_length=240)

    @field_validator("relative_path")
    @classmethod
    def validate_relative_path(cls, value: str | None) -> str | None:
        if value is not None and (value.startswith("/") or ".." in value.split("/")):
            raise ValueError("引用路径必须是安全的工作区相对路径。")
        return value


class LocalEmbeddingModelOut(BaseModel):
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
    max_files: int = Field(alias="maxFiles")
    max_chunks: int = Field(alias="maxChunks")
    checkpoint_version: str = Field(alias="checkpointVersion")


class RagSourceContentInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source_handle: str = Field(alias="sourceHandle", repr=False)
    content_sha256: Sha256 = Field(alias="contentSha256")
    size: int
    expires_at: datetime = Field(alias="expiresAt")


class RagCheckpointInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    version: str
    cursor: str | None = None
    last_content_sha256: Sha256 | None = Field(
        default=None,
        alias="lastContentSha256",
    )
    generation_key: Sha256 = Field(alias="generationKey")
    file_hashes: dict[str, Sha256] = Field(alias="fileHashes")
    updated_at: datetime = Field(alias="updatedAt")


class RagIndexTaskInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    task_id: str = Field(alias="taskId")
    generation_id: str = Field(alias="generationId")
    scope: Literal["workspace", "global"]
    status: Literal[
        "queued", "running", "succeeded", "failed", "cancelled", "interrupted"
    ]
    progress: RagTaskProgressOut
    checkpoint: RagCheckpointInternalIn | None
    error_code: str | None = Field(alias="errorCode")
    error_message: str | None = Field(alias="errorMessage")
    resumable: bool
    ready: bool
    created_at: datetime = Field(alias="createdAt")
    started_at: datetime | None = Field(alias="startedAt")
    finished_at: datetime | None = Field(alias="finishedAt")
    updated_at: datetime = Field(alias="updatedAt")
