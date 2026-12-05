from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)

from embedding_runtime import EmbeddingRuntimeInternalIn

ContextWindowTokens = Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]
Sha256 = Annotated[
    str,
    StringConstraints(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    ),
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ContextSegmentInternalIn(_StrictModel):
    kind: Literal[
        "system",
        "workspace",
        "extensions",
        "plan_goal",
        "snapshot",
        "memory",
        "message",
        "attachment",
        "tool_result",
    ]
    content: str = Field(repr=False)


class ContextProviderUsageInternalIn(_StrictModel):
    input_tokens: int = Field(alias="inputTokens", ge=0)
    output_tokens: int = Field(alias="outputTokens", ge=0)
    total_tokens: int = Field(alias="totalTokens", ge=0)
    model: str
    provider_reported: Literal[True] = Field(alias="providerReported")


class ContextEstimateInternalIn(_StrictModel):
    conversation_id: str = Field(alias="conversationId", min_length=1)
    model: str = Field(min_length=1)
    context_window_tokens: ContextWindowTokens | None = Field(
        default=None, alias="contextWindowTokens"
    )
    segments: list[ContextSegmentInternalIn] = Field(repr=False)
    tool_schema_bytes: int = Field(alias="toolSchemaBytes", ge=0)
    extension_schema_bytes: int = Field(alias="extensionSchemaBytes", ge=0)
    last_provider_usage: ContextProviderUsageInternalIn | None = Field(
        default=None,
        alias="lastProviderUsage",
    )


class ContextEstimateInternalOut(_StrictModel):
    model: str
    context_window_tokens: int = Field(alias="contextWindowTokens", ge=1)
    input_tokens: int = Field(alias="inputTokens", ge=0)
    usage_ratio: float = Field(alias="usageRatio", ge=0)
    count_method: Literal["provider_usage", "tokenizer", "estimated"] = Field(
        alias="countMethod"
    )
    counter_version: str = Field(alias="counterVersion")


class ContextSourceMessageInternalIn(_StrictModel):
    id: str = Field(min_length=1)
    role: Literal["system", "user", "assistant"]
    content: str = Field(repr=False)
    created_at: int = Field(alias="createdAt")


class ContextProtectedStateInternalIn(_StrictModel):
    key_message_ids: list[str] = Field(default_factory=list, alias="keyMessageIds")
    plan_ids: list[str] = Field(default_factory=list, alias="planIds")
    goal_ids: list[str] = Field(default_factory=list, alias="goalIds")
    operation_ids: list[str] = Field(default_factory=list, alias="operationIds")
    approval_ids: list[str] = Field(default_factory=list, alias="approvalIds")


class ContextSummarizerRuntimeInternalIn(_StrictModel):
    base_url: str = Field(alias="baseUrl", repr=False)
    model: str
    context_window_tokens: ContextWindowTokens | None = Field(
        default=None, alias="contextWindowTokens"
    )
    api_key: SecretStr = Field(alias="apiKey", repr=False)


class ContextSummaryItemInternalOut(_StrictModel):
    text: str = Field(repr=False, max_length=4096)
    source_message_ids: list[str] = Field(alias="sourceMessageIds", max_length=50)
    confidence: Literal["high", "medium", "low"]


class ContextSummaryInternalOut(_StrictModel):
    user_goal: list[ContextSummaryItemInternalOut] = Field(
        alias="userGoal", max_length=500
    )
    execution_process: list[ContextSummaryItemInternalOut] = Field(
        alias="executionProcess", max_length=500
    )
    major_outputs: list[ContextSummaryItemInternalOut] = Field(
        alias="majorOutputs", max_length=500
    )
    unresolved_issues: list[ContextSummaryItemInternalOut] = Field(
        alias="unresolvedIssues", max_length=500
    )
    user_preferences: list[ContextSummaryItemInternalOut] = Field(
        alias="userPreferences", max_length=500
    )
    key_decisions: list[ContextSummaryItemInternalOut] = Field(
        alias="keyDecisions", max_length=500
    )
    failure_reasons: list[ContextSummaryItemInternalOut] = Field(
        alias="failureReasons", max_length=500
    )
    key_entities: list[ContextSummaryItemInternalOut] = Field(
        alias="keyEntities", max_length=500
    )


class ContextSnapshotReferencesInternalOut(_StrictModel):
    plan_ids: list[str] = Field(alias="planIds")
    goal_ids: list[str] = Field(alias="goalIds")
    todo_ids: list[str] = Field(alias="todoIds")
    operation_ids: list[str] = Field(alias="operationIds")
    file_change_ids: list[str] = Field(alias="fileChangeIds")
    citation_ids: list[str] = Field(alias="citationIds")


class ContextSnapshotRetentionInternalOut(_StrictModel):
    recent_raw_message_ids: list[str] = Field(alias="recentRawMessageIds")
    key_message_ids: list[str] = Field(alias="keyMessageIds")
    protected_context_sha256: Sha256 = Field(alias="protectedContextSha256")


class ContextSnapshotIntegrityInternalOut(_StrictModel):
    summary_sha256: Sha256 = Field(alias="summarySha256")
    canonicalization_version: str = Field(alias="canonicalizationVersion")


class ContextSnapshotCoverageInternalOut(_StrictModel):
    divider_message_id: str | None = Field(alias="dividerMessageId")
    from_message_id: str | None = Field(alias="fromMessageId")
    through_message_id: str = Field(alias="throughMessageId")
    message_count: int = Field(alias="messageCount", ge=1)
    source_sha256: Sha256 = Field(alias="sourceSha256")


class ContextSnapshotTokensInternalOut(_StrictModel):
    context_window: int = Field(alias="contextWindow", ge=1)
    before: int = Field(ge=0)
    after: int = Field(ge=0)
    compression_ratio: float = Field(alias="compressionRatio", ge=0)
    count_method: Literal["provider_usage", "tokenizer", "estimated"] = Field(
        alias="countMethod"
    )
    counter_version: str = Field(alias="counterVersion")


class ContextCompressionSnapshotInternalIn(_StrictModel):
    schema_version: Literal[1] = Field(alias="schemaVersion")
    strategy_version: str = Field(alias="strategyVersion")
    prompt_version: str = Field(alias="promptVersion")
    compression_id: str = Field(alias="compressionId")
    conversation_id: str = Field(alias="conversationId")
    parent_snapshot_id: str | None = Field(alias="parentSnapshotId")
    compressed_at: int = Field(alias="compressedAt")
    model: str
    summarizer_model: str = Field(alias="summarizerModel")
    coverage: ContextSnapshotCoverageInternalOut
    tokens: ContextSnapshotTokensInternalOut
    summary: ContextSummaryInternalOut = Field(repr=False)
    references: ContextSnapshotReferencesInternalOut
    retention: ContextSnapshotRetentionInternalOut
    integrity: ContextSnapshotIntegrityInternalOut

    @model_validator(mode="after")
    def validate_size(self) -> ContextCompressionSnapshotInternalIn:
        if len(self.model_dump_json(by_alias=True).encode("utf-8")) > 256 * 1024:
            raise ValueError("上下文压缩快照超过大小上限。")
        return self


class ContextCompressionDraftSnapshotInternalOut(_StrictModel):
    schema_version: Literal[1] = Field(alias="schemaVersion")
    strategy_version: str = Field(alias="strategyVersion")
    prompt_version: str = Field(alias="promptVersion")
    parent_snapshot_id: str | None = Field(alias="parentSnapshotId")
    compressed_at: int = Field(alias="compressedAt")
    model: str
    summarizer_model: str = Field(alias="summarizerModel")
    summary: ContextSummaryInternalOut = Field(repr=False)
    references: ContextSnapshotReferencesInternalOut
    retention: ContextSnapshotRetentionInternalOut
    integrity: ContextSnapshotIntegrityInternalOut

    @model_validator(mode="after")
    def validate_size(self) -> ContextCompressionDraftSnapshotInternalOut:
        if len(self.model_dump_json(by_alias=True).encode("utf-8")) > 256 * 1024:
            raise ValueError("上下文压缩快照超过大小上限。")
        return self


class ContextCompressionInternalIn(_StrictModel):
    request_id: str = Field(alias="requestId", min_length=1)
    conversation_id: str = Field(alias="conversationId", min_length=1)
    strategy: Literal["hierarchical", "sliding_window", "hybrid"]
    strength: Literal["standard", "aggressive"]
    trigger: Literal["auto_threshold", "auto_time", "stage_change", "manual"]
    source_messages: list[ContextSourceMessageInternalIn] = Field(
        alias="sourceMessages",
        min_length=1,
        repr=False,
    )
    protected_context: ContextProtectedStateInternalIn = Field(
        alias="protectedContext", repr=False
    )
    previous_snapshot: ContextCompressionSnapshotInternalIn | None = Field(
        default=None, alias="previousSnapshot", repr=False
    )
    summarizer: ContextSummarizerRuntimeInternalIn = Field(repr=False)
    embedding: EmbeddingRuntimeInternalIn | None = Field(default=None, repr=False)
    token_budget: ContextEstimateInternalOut = Field(alias="tokenBudget")
    selected_range: bool = Field(default=False, alias="selectedRange", strict=True)

    @model_validator(mode="after")
    def validate_key_sources(self) -> ContextCompressionInternalIn:
        ids = {message.id for message in self.source_messages}
        if not set(self.protected_context.key_message_ids).issubset(ids):
            raise ValueError("关键消息不属于当前压缩来源。")
        return self


class ContextCompressionInternalOut(_StrictModel):
    snapshot: ContextCompressionDraftSnapshotInternalOut = Field(repr=False)
    recent_raw_message_ids: list[str] = Field(alias="recentRawMessageIds")
    key_message_ids: list[str] = Field(alias="keyMessageIds")
    memory_generation_id: str | None = Field(alias="memoryGenerationId")
    memory_status: Literal["ready", "degraded", "unavailable"] = Field(
        alias="memoryStatus"
    )
    tokens_after: int = Field(alias="tokensAfter", ge=0)
    count_method: Literal["provider_usage", "tokenizer", "estimated"] = Field(
        alias="countMethod"
    )
    counter_version: str = Field(alias="counterVersion")
    warnings: list[str] = Field(max_length=50)


class ContextCompressionRuntimeInternalIn(_StrictModel):
    embedding: EmbeddingRuntimeInternalIn | None = Field(default=None, repr=False)
    snapshot_id: str = Field(alias="snapshotId", min_length=1)
    snapshot: ContextCompressionSnapshotInternalIn = Field(repr=False)
    memory_generation_id: str | None = Field(alias="memoryGenerationId")
    memory_top_k: int = Field(alias="memoryTopK", ge=1, le=12)
    memory_max_context_chars: int = Field(
        alias="memoryMaxContextChars", ge=1000, le=8000
    )

    @model_validator(mode="after")
    def validate_snapshot_id(self) -> ContextCompressionRuntimeInternalIn:
        if self.snapshot.compression_id != self.snapshot_id:
            raise ValueError("上下文压缩快照标识不一致。")
        return self


class ContextMemoryRebuildInternalIn(_StrictModel):
    request_id: str = Field(alias="requestId", min_length=1)
    conversation_id: str = Field(alias="conversationId", min_length=1)
    snapshot_id: str = Field(alias="snapshotId", min_length=1)
    source_sha256: Sha256 = Field(alias="sourceSha256")
    messages: list[ContextSourceMessageInternalIn] = Field(repr=False)
    embedding: EmbeddingRuntimeInternalIn = Field(repr=False)


class ContextMemoryRebuildInternalOut(_StrictModel):
    request_id: str = Field(alias="requestId")
    conversation_id: str = Field(alias="conversationId")
    snapshot_id: str = Field(alias="snapshotId")
    source_sha256: Sha256 = Field(alias="sourceSha256")
    memory_generation_id: str = Field(alias="memoryGenerationId")
