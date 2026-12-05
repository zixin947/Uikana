from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from embedding_runtime import EmbeddingRuntimeInternalIn as EmbeddingRuntimeInternalIn

Sha256 = Annotated[
    str, StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
]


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


class RagSearchInternalIn(BaseModel):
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


class RagSearchRequest(RagSearchInternalIn):
    query: str = Field(min_length=1, max_length=4096)


class RagSearchResult(BaseModel):
    context: str
    citations: list[RagCitationInternalOut]
