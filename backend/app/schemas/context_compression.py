from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from app.schemas.settings import ContextWindowTokens

ContextCompressionStrategy = Literal["hierarchical", "sliding_window", "hybrid"]
ContextCompressionTrigger = Literal[
    "auto_threshold", "auto_time", "stage_change", "manual"
]
ContextCompressionStrength = Literal["standard", "aggressive"]
ContextCompressionStatus = Literal[
    "queued", "running", "succeeded", "failed", "stale", "superseded"
]
ContextTokenCountMethod = Literal["provider_usage", "tokenizer", "estimated"]
ContextMemoryStatus = Literal["ready", "degraded", "unavailable"]
ContextConfidence = Literal["high", "medium", "low"]


class ContextCompressionSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    strategy: ContextCompressionStrategy
    auto_enabled: bool = Field(alias="autoEnabled")
    summarizer_model: str | None = Field(default=None, alias="summarizerModel")
    expected_revision: int = Field(alias="expectedRevision", ge=1)


class ContextCompressionSettingsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    strategy: ContextCompressionStrategy
    auto_enabled: bool = Field(alias="autoEnabled")
    summarizer_model: str | None = Field(alias="summarizerModel")
    revision: int
    active_snapshot_id: str | None = Field(alias="activeSnapshotId")
    last_compacted_at: int | None = Field(alias="lastCompactedAt")
    pending_reason: str | None = Field(alias="pendingReason")
    updated_at: int = Field(alias="updatedAt")


class ContextCompressionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: UUID = Field(alias="requestId")
    expected_settings_revision: int = Field(alias="expectedSettingsRevision", ge=1)
    from_message_id: str | None = Field(
        default=None, alias="fromMessageId", min_length=1, max_length=160
    )
    through_message_id: str | None = Field(
        default=None, alias="throughMessageId", min_length=1, max_length=160
    )


class ContextCompressionActiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    snapshot_id: str | None = Field(alias="snapshotId")
    expected_revision: int = Field(alias="expectedRevision", ge=1)


class ContextSummaryItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    text: str
    source_message_ids: list[str] = Field(alias="sourceMessageIds")
    confidence: ContextConfidence


class ContextSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    user_goal: list[ContextSummaryItemOut] = Field(alias="userGoal")
    execution_process: list[ContextSummaryItemOut] = Field(alias="executionProcess")
    major_outputs: list[ContextSummaryItemOut] = Field(alias="majorOutputs")
    unresolved_issues: list[ContextSummaryItemOut] = Field(alias="unresolvedIssues")
    user_preferences: list[ContextSummaryItemOut] = Field(alias="userPreferences")
    key_decisions: list[ContextSummaryItemOut] = Field(alias="keyDecisions")
    failure_reasons: list[ContextSummaryItemOut] = Field(alias="failureReasons")
    key_entities: list[ContextSummaryItemOut] = Field(alias="keyEntities")


class ContextSnapshotCoverageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    divider_message_id: str | None = Field(alias="dividerMessageId")
    from_message_id: str | None = Field(alias="fromMessageId")
    through_message_id: str = Field(alias="throughMessageId")
    message_count: int = Field(alias="messageCount", ge=1)
    source_sha256: str = Field(alias="sourceSha256", min_length=64, max_length=64)


class ContextSnapshotTokensOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    context_window: int = Field(alias="contextWindow", ge=1)
    before: int = Field(ge=0)
    after: int = Field(ge=0)
    compression_ratio: float = Field(alias="compressionRatio", ge=0)
    count_method: ContextTokenCountMethod = Field(alias="countMethod")
    counter_version: str = Field(alias="counterVersion")


class ContextSnapshotReferencesOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    plan_ids: list[str] = Field(alias="planIds")
    goal_ids: list[str] = Field(alias="goalIds")
    todo_ids: list[str] = Field(alias="todoIds")
    operation_ids: list[str] = Field(alias="operationIds")
    file_change_ids: list[str] = Field(alias="fileChangeIds")
    citation_ids: list[str] = Field(alias="citationIds")


class ContextSnapshotRetentionOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    recent_raw_message_ids: list[str] = Field(alias="recentRawMessageIds")
    key_message_ids: list[str] = Field(alias="keyMessageIds")
    protected_context_sha256: str = Field(alias="protectedContextSha256")


class ContextSnapshotIntegrityOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    summary_sha256: str = Field(alias="summarySha256")
    canonicalization_version: str = Field(alias="canonicalizationVersion")


class ContextCompressionSnapshotOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(alias="schemaVersion")
    strategy_version: str = Field(alias="strategyVersion")
    prompt_version: str = Field(alias="promptVersion")
    compression_id: str = Field(alias="compressionId")
    conversation_id: str = Field(alias="conversationId")
    parent_snapshot_id: str | None = Field(alias="parentSnapshotId")
    compressed_at: int = Field(alias="compressedAt")
    model: str
    summarizer_model: str = Field(alias="summarizerModel")
    coverage: ContextSnapshotCoverageOut
    tokens: ContextSnapshotTokensOut
    summary: ContextSummaryOut
    references: ContextSnapshotReferencesOut
    retention: ContextSnapshotRetentionOut
    integrity: ContextSnapshotIntegrityOut


class ContextCompressionOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    conversation_id: str = Field(alias="conversationId")
    status: ContextCompressionStatus
    strategy: ContextCompressionStrategy
    trigger: ContextCompressionTrigger
    strength: ContextCompressionStrength
    revision: int
    source_from_message_id: str | None = Field(alias="sourceFromMessageId")
    source_through_message_id: str = Field(alias="sourceThroughMessageId")
    source_message_count: int = Field(alias="sourceMessageCount")
    source_sha256: str = Field(alias="sourceSha256")
    summary_sha256: str | None = Field(alias="summarySha256")
    token_count_method: ContextTokenCountMethod = Field(alias="tokenCountMethod")
    counter_version: str = Field(alias="counterVersion")
    context_window_tokens: int = Field(alias="contextWindowTokens")
    tokens_before: int = Field(alias="tokensBefore")
    tokens_after: int | None = Field(alias="tokensAfter")
    compression_ratio: float | None = Field(alias="compressionRatio")
    recent_raw_turns: int = Field(alias="recentRawTurns")
    key_message_ids: list[str] = Field(alias="keyMessageIds")
    memory_generation_id: str | None = Field(alias="memoryGenerationId")
    memory_status: ContextMemoryStatus = Field(alias="memoryStatus")
    error_code: str | None = Field(alias="errorCode")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
    finished_at: int | None = Field(alias="finishedAt")


class ContextCompressionDetailOut(ContextCompressionOut):
    snapshot: ContextCompressionSnapshotOut | None = None


class ContextCompressionPageOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[ContextCompressionOut]
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class ContextTimelineEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    type: Literal["context_compacted"]
    compression_id: str = Field(alias="compressionId")
    trigger: ContextCompressionTrigger
    strategy: ContextCompressionStrategy
    strength: ContextCompressionStrength
    tokens_before: int = Field(alias="tokensBefore")
    tokens_after: int = Field(alias="tokensAfter")
    compression_ratio: float = Field(alias="compressionRatio")
    after_message_id: str = Field(alias="afterMessageId")
    created_at: int = Field(alias="createdAt")


class ContextCompactionStartedEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["context_compaction_started"]
    compression_id: str = Field(alias="compressionId")
    trigger: ContextCompressionTrigger
    strategy: ContextCompressionStrategy
    strength: ContextCompressionStrength


class ContextCompactionCompletedEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["context_compaction_completed"]
    compression_id: str = Field(alias="compressionId")
    strategy: ContextCompressionStrategy
    strength: ContextCompressionStrength
    tokens_before: int = Field(alias="tokensBefore", ge=0)
    tokens_after: int = Field(alias="tokensAfter", ge=0)
    compression_ratio: float = Field(alias="compressionRatio", ge=0)
    timeline_event: ContextTimelineEventOut = Field(alias="timelineEvent")


class ContextCompactionDegradedEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: Literal["context_compaction_degraded"]
    compression_id: str = Field(alias="compressionId")
    code: str
    message: str
    fallback: Literal["sliding_window"]


class ContextSegmentInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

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


class ContextProviderUsageInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    input_tokens: int = Field(alias="inputTokens", ge=0)
    output_tokens: int = Field(alias="outputTokens", ge=0)
    total_tokens: int = Field(alias="totalTokens", ge=0)
    model: str
    provider_reported: Literal[True] = Field(alias="providerReported")


class ContextEstimateInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    conversation_id: str = Field(alias="conversationId")
    model: str
    context_window_tokens: ContextWindowTokens | None = Field(
        default=None,
        alias="contextWindowTokens",
        exclude_if=lambda value: value is None,
    )
    segments: list[ContextSegmentInternalIn] = Field(repr=False)
    tool_schema_bytes: int = Field(alias="toolSchemaBytes", ge=0)
    extension_schema_bytes: int = Field(alias="extensionSchemaBytes", ge=0)
    last_provider_usage: ContextProviderUsageInternalIn | None = Field(
        default=None, alias="lastProviderUsage"
    )


class ContextEstimateInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    model: str
    context_window_tokens: int = Field(alias="contextWindowTokens", ge=1)
    input_tokens: int = Field(alias="inputTokens", ge=0)
    usage_ratio: float = Field(alias="usageRatio", ge=0)
    count_method: ContextTokenCountMethod = Field(alias="countMethod")
    counter_version: str = Field(alias="counterVersion")


class ContextBudgetInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    estimate: ContextEstimateInternalOut
    protected_tokens: int = Field(alias="protectedTokens", ge=0)
    output_reserve_tokens: int = Field(alias="outputReserveTokens", ge=0)
    fits: bool


class ContextEmbeddingInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    provider: Literal["online"] = "online"
    base_url: str = Field(alias="baseUrl", repr=False)
    model: str
    dimensions: int = Field(ge=1, le=65_536)
    api_key: SecretStr = Field(alias="apiKey", repr=False)
    batch_size: int = Field(default=64, alias="batchSize", ge=1, le=256)
    timeout_seconds: float = Field(default=30, alias="timeoutSeconds", gt=0, le=300)

    def wire(self) -> dict[str, object]:
        return {
            **self.model_dump(mode="json", by_alias=True),
            "apiKey": self.api_key.get_secret_value(),
        }


class ContextSourceMessageInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    role: Literal["system", "user", "assistant"]
    content: str = Field(repr=False)
    created_at: int = Field(alias="createdAt")


class ContextProtectedStateInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    plan_ids: list[str] = Field(default_factory=list, alias="planIds")
    goal_ids: list[str] = Field(default_factory=list, alias="goalIds")
    operation_ids: list[str] = Field(default_factory=list, alias="operationIds")
    approval_ids: list[str] = Field(default_factory=list, alias="approvalIds")
    key_message_ids: list[str] = Field(default_factory=list, alias="keyMessageIds")


class ContextMemoryRebuildInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: str = Field(alias="requestId", min_length=1)
    conversation_id: str = Field(alias="conversationId", min_length=1)
    snapshot_id: str = Field(alias="snapshotId", min_length=1)
    source_sha256: str = Field(alias="sourceSha256", pattern=r"^[0-9a-f]{64}$")
    messages: list[ContextSourceMessageInternalIn] = Field(repr=False)
    embedding: ContextEmbeddingInternalIn = Field(repr=False)


class ContextMemoryRebuildInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: str = Field(alias="requestId")
    conversation_id: str = Field(alias="conversationId")
    snapshot_id: str = Field(alias="snapshotId")
    source_sha256: str = Field(alias="sourceSha256")
    memory_generation_id: str = Field(alias="memoryGenerationId", min_length=1)


class ContextSummarizerRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    base_url: str = Field(alias="baseUrl", repr=False)
    model: str
    context_window_tokens: ContextWindowTokens | None = Field(
        default=None,
        alias="contextWindowTokens",
        exclude_if=lambda value: value is None,
    )
    api_key: SecretStr = Field(alias="apiKey", repr=False)


class ContextCompressionDraftSnapshotInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(alias="schemaVersion")
    strategy_version: str = Field(alias="strategyVersion")
    prompt_version: str = Field(alias="promptVersion")
    parent_snapshot_id: str | None = Field(alias="parentSnapshotId")
    compressed_at: int = Field(alias="compressedAt")
    model: str
    summarizer_model: str = Field(alias="summarizerModel")
    summary: ContextSummaryOut = Field(repr=False)
    references: ContextSnapshotReferencesOut
    retention: ContextSnapshotRetentionOut
    integrity: ContextSnapshotIntegrityOut

    @model_validator(mode="after")
    def validate_draft(self) -> "ContextCompressionDraftSnapshotInternalOut":
        for items in self.summary.model_dump().values():
            if len(items) > 500:
                raise ValueError("摘要条目超过安全上限。")
            for item in items:
                if len(item["text"]) > 4096 or len(item["source_message_ids"]) > 50:
                    raise ValueError("摘要条目超过安全上限。")
        for digest in (
            self.retention.protected_context_sha256,
            self.integrity.summary_sha256,
        ):
            if len(digest) != 64 or any(
                char not in "0123456789abcdef" for char in digest
            ):
                raise ValueError("摘要校验值无效。")
        if len(self.model_dump_json(by_alias=True).encode("utf-8")) > 256 * 1024:
            raise ValueError("压缩草稿超过安全大小限制。")
        return self


class ContextCompressionInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: str = Field(alias="requestId")
    conversation_id: str = Field(alias="conversationId")
    strategy: ContextCompressionStrategy
    strength: ContextCompressionStrength
    trigger: ContextCompressionTrigger
    source_messages: list[ContextSourceMessageInternalIn] = Field(
        alias="sourceMessages", repr=False
    )
    protected_context: ContextProtectedStateInternalIn = Field(
        alias="protectedContext", repr=False
    )
    previous_snapshot: ContextCompressionSnapshotOut | None = Field(
        default=None, alias="previousSnapshot", repr=False
    )
    summarizer: ContextSummarizerRuntimeInternalIn = Field(repr=False)
    embedding: ContextEmbeddingInternalIn | None = Field(default=None, repr=False)
    token_budget: ContextEstimateInternalOut = Field(alias="tokenBudget")
    selected_range: bool = Field(default=False, alias="selectedRange", strict=True)


class ContextCompressionInternalOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    snapshot: ContextCompressionDraftSnapshotInternalOut = Field(repr=False)
    recent_raw_message_ids: list[str] = Field(alias="recentRawMessageIds")
    key_message_ids: list[str] = Field(alias="keyMessageIds")
    memory_generation_id: str | None = Field(alias="memoryGenerationId")
    memory_status: ContextMemoryStatus = Field(alias="memoryStatus")
    tokens_after: int = Field(alias="tokensAfter", ge=0)
    count_method: ContextTokenCountMethod = Field(alias="countMethod")
    counter_version: str = Field(alias="counterVersion")
    warnings: list[str] = Field(max_length=50)
