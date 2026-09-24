# 当前会话上下文压缩系统

状态：契约已冻结，可进入分域实现

日期：2026-08-03

## 1. 理解摘要

- 本功能只压缩当前会话发送给模型的运行时上下文，不建立跨会话长期记忆。
- 自动压缩与手动 `/compact` 同时支持；自动压缩不弹确认框。
- 原始用户消息、助手消息、Thinking、附件元数据和现有业务记录永久保留在 LocalStore，不因压缩删除或改写。
- Business API 是压缩设置、任务、快照、激活指针和时间线事件的唯一事实源。
- AI Service 负责 token 预算、结构化摘要、实体提取、当前会话 Chroma 派生索引和模型上下文组装，不读取 Business Store。
- Chroma 只保存当前会话旧历史的可重建细节，不得成为摘要、覆盖边界或激活状态的唯一来源。
- 压缩只能发生在模型调用安全边界；不得打断 command、MCP、Skill 安装、文件变更审查、审批或 waiting_host/waiting_approval run。

## 2. 已确认决策

1. 作用域仅为当前 conversationId；禁止跨会话查询或共享摘要。
2. 默认策略为 `hybrid`，同时支持 `hierarchical` 与 `sliding_window`。
3. 自动压缩默认开启；手动命令为精确输入 `/compact`。
4. 自动压缩完成后在聊天时间线显示“上下文已压缩”事件，不弹窗。
5. JSON/JSONL 快照是唯一真源；不引入 Redis、PostgreSQL 或兼容双轨。
6. 压缩失败不替换活动快照；允许退化到安全滑动窗口。
7. 摘要模型可配置，`null` 表示沿用当前聊天模型；不硬编码特定模型。
8. Token 计数优先级为网关准确 usage、模型 tokenizer/元数据、保守估算；不把 `cl100k_base` 当作所有模型的统一算法。
9. 系统安全、工作区、扩展、权限、Plan、Goal、Todo、未完成事务、待审批、偏好、关键决策和失败原因属于固定保护上下文。
10. Thinking 可保存在聊天历史供用户查看，但永不作为压缩输入或下一轮模型上下文。

## 3. 非功能假设

- 单用户、本机 loopback 访问，数据不上传至 Uikana 自有服务器。
- 单会话可长期保留数万条消息；每次压缩只读取活动 divider 后的必要消息范围。
- 单个结构化快照正文最大 256 KiB，单次实体文档最多 500 条。
- 当前会话 Chroma 检索默认最多 12 条结果、总字符预算 8,000；强化压缩时降为 6 条、4,000 字符。
- 自动压缩模型调用默认超时 90 秒；超时不破坏旧上下文。
- 同一会话最多存在一个非终态压缩任务。
- 压缩模块由 business_api 与 ai_orchestration 共同维护；公开契约由 Business API 负责。

## 4. 显式非目标

- 不做跨会话记忆、用户画像或全局语义记忆。
- 不删除、覆盖或物理压缩原始消息 JSONL。
- 不用 Chroma 保存关键状态唯一副本。
- 不在本轮实现摘要内容手工编辑器。
- 不允许模型自行猜测任务阶段变化。
- 不在本轮新增 Redis、独立向量 sidecar 或新 tokenizer 重依赖。
- 不改变现有 context divider、Plan、Goal、RAG、Thinking、Agent Operation、审批和 run resume 的业务语义。

## 5. 当前实现与缺口

### 5.1 已有能力

- `Conversation.contextLength` 支持 `0/5/10/15/20/infinite`。
- Business API 在 `POST /api/v1/chat/stream` 中先应用最新 context divider，再按最近用户轮次裁剪。
- 原始消息写入 `conversations/<conversationHash>/messages.jsonl`，Thinking 与 RAG citation 可随消息恢复。
- Plan、Goal、Todo、权限、扩展、Agent Operation、command job 和 file change 均有独立结构化状态。
- AI runtime 已支持 `running/waiting_host/waiting_approval` 与同 run resume。
- AI Service 已内嵌 Chroma `PersistentClient`，通过 generation 目录实现派生索引和损坏隔离。
- Renderer 已有 context 设置浮层、context divider、Thinking、Goal/Plan 和 Agent 活动展示。

### 5.2 缺口

- 当前裁剪只按轮次，不知道实际 context window 或输入 token。
- 没有压缩设置、任务、快照、版本、激活指针、回滚或 stale 检测。
- 模型网关尚未统一输出 prompt/input usage。
- 当前 RAG 仅覆盖 workspace/global source，不支持 conversation-scoped history generation。
- Chat timeline 只有消息和 divider，没有持久化的上下文压缩事件。
- Chat request 由 Renderer携带全部消息，Business 只做临时裁剪，没有摘要事实源。
- 消息编辑、截断、清除上下文和 branch 尚不会使旧摘要失效。

## 6. 总体架构

```mermaid
flowchart LR
  F["Renderer\n设置 /compact 时间线"] -->|OpenAPI + SSE| B["Business API\n触发/锁/JSON快照/上下文组装"]
  B -->|internal HTTP| A["AI Service\n计数/摘要/实体/会话检索"]
  A --> C["Chroma\n当前会话派生历史"]
  B --> J["LocalStore\n快照唯一真源"]
  B -->|最终上下文| A
```

职责原则：

- Business API 决定是否触发、选取哪些消息、何时激活快照以及失败时如何降级。
- AI Service 不决定业务激活状态，只返回 token 预算、摘要结果和派生索引结果。
- Renderer 不发送 snapshotId、策略或 token 预算副本到 chat 请求。
- Electron shell 不参与本功能。

## 7. 术语与安全边界

- `turn`：一条 user 消息以及下一条 user 消息前的 assistant 回复；工具/事务状态使用结构化引用，不计作普通聊天 turn。
- `safe boundary`：没有活动工具调用，且不存在 `running/waiting_host/waiting_approval` run、pending approval、pending Agent Operation、运行 command job 或待决 file change。
- `protected context`：不可被摘要替代的系统与业务结构化状态。
- `active snapshot`：Business conversation 记录指向且 source hash 有效的唯一快照。
- `conversation memory generation`：与单一 conversationId 绑定的 Chroma 派生 generation。

压缩允许发生于：

1. 新模型调用创建 run 前。
2. AI runtime 已完成一批工具调用、准备下一次模型调用时。
3. Business 已记录明确阶段变化，且下一个安全边界到达时。
4. 用户执行 `/compact` 且当前会话处于安全状态时。

压缩禁止发生于：

- command、MCP tool、Skill/MCP 安装、下载或测试进行中。
- file change prepare/commit/审批尚未结束。
- approval 未解决。
- host operation 等待结果回灌。
- Plan 尚在生成或 Goal 完成门禁尚未决议。

## 8. 三种策略冻结

### 8.1 hierarchical

- 最近 5 个 user turns 使用原文。
- 第 6 至第 10 个 turns 生成结构化摘要层。
- 更早内容提取实体、重要决策、失败原因和历史细节后写 conversation Chroma。
- protected context 与关键轮次不受 5 turn 数量限制。
- Chroma 不可用时继续使用结构化摘要，不阻断聊天。

### 8.2 sliding_window

- 默认保留最近 10 个 user turns 原文。
- 旧消息仅从模型输入移除，原始 JSONL 永久保留。
- 不要求语义摘要或 conversation Chroma。
- 仍生成包含覆盖边界、token 和 protected context hash 的轻量快照，便于追踪与回滚。

### 8.3 hybrid（默认）

- 使用率 `>75%` 且 `<=90%`：标准压缩，保留最近 5 turns。
- 使用率 `>90%`：强化压缩，保留最近 3 turns。
- 标准压缩生成结构化摘要，并将更早细节写 conversation Chroma。
- 强化压缩重新压缩旧快照与新增 turns，并把大型工具输出替换成结果摘要、exit code、相对路径、校验值和 operationId 引用。
- 工具原始输出仍留在 command job/file change/operation 事实源，不复制进快照。

### 8.4 关键轮次

以下 messageId 由宿主规则标记为关键轮次：

- 已确认 Plan 的 source/assistant message。
- 当前 Goal 的起始 user message。
- 与未完成 Todo、pending approval、pending operation 或待决 file change 关联的消息。
- 最近一次明确用户偏好、关键决定或失败原因对应的来源消息。
- 上一快照中仍被引用的 `keyMessageIds`。

单次最多保留 20 个关键 turns。若 protected context 与关键 turns 已超过模型硬预算，返回 `context_protected_budget_exceeded`，不得静默丢弃。

## 9. 触发规则

### 9.1 Token 使用率

- `usageRatio > 0.75`：标准触发。
- `usageRatio > 0.90`：强化触发。
- 使用率以本次待发送完整上下文估算，包括系统 Prompt、工具 schema、扩展、Plan/Goal/Todo、快照、会话检索、最近消息和当前输入。

### 9.2 时间与新增上下文

距上次成功压缩超过 10 分钟，并满足任一条件：

- 新增至少 4 个完整 user turns。
- 新增上下文估算至少 8,000 tokens。

### 9.3 明确阶段变化

下列宿主事件设置 `pending_compression_reason`，不立即中断当前 run：

- Plan decision 从 pending/revising 进入 confirmed，开始执行。
- Todo 从 pending/in_progress 进入 completed。
- Goal 状态发生 running/waiting_confirmation/blocked/completed 转换。
- 一批 file changes 与对应验证全部进入终态。
- 长 command job 或 Agent Operation 进入终态。

阶段变化触发至少要求新增 2 个完整 turns 或 2,000 estimated tokens；否则记录原因并等待后续阈值。

### 9.4 手动 `/compact`

- Renderer 仅拦截 trim 后完全等于 `/compact` 的输入。
- 不创建 user message，不进入模型上下文。
- 跳过 usage/cooldown，但至少需要 divider 后 2 个完整 turns。
- 非安全边界返回 `409 context_compaction_busy`，不排队打断事务。

## 10. Token 计数

优先级固定：

1. Provider/网关返回的准确 prompt/input usage。
2. 模型元数据声明的 tokenizer adapter。
3. `uikana-conservative-v1` 保守估算。

规则：

- 网关流式响应末尾捕获 `usage_metadata`、`token_usage` 或 provider usage chunk。
- AI Service 维护 model capability resolver；已知模型可声明 context window 与 tokenizer family。
- 不存在 tokenizer 时，保守估算按 Unicode 类型与 UTF-8 byte 数计数，并为 message framing、工具 schema 和扩展增加 15% 安全余量。
- 未知模型 context window 使用 32,768 tokens 的保守值，除非 provider metadata 返回更准确值。
- 每个预算结果记录 `countMethod=provider_usage|tokenizer|estimated` 与 `counterVersion`。
- Provider 准确 usage 用于校准下一轮阈值，不允许作为当前调用前唯一依据。

## 11. 模型上下文组装顺序

发送给模型的顺序固定为：

1. 系统安全规则与 collaboration mode 规则。
2. workspace realpath 的安全投影、权限模式和扩展 snapshot。
3. 已确认 Plan、活动 Goal、Todo、验证状态和 pending Agent Operation 安全投影。
4. 当前活动结构化 compression snapshot。
5. 当前 conversation Chroma 检索出的相关历史细节。
6. protected/key 原始 turns。
7. 最近原始 turns。
8. 当前 user 输入与本轮附件上下文。

禁止：

- 把 Thinking 注入下一轮模型上下文。
- 把 API Key、绝对路径、private operation payload 或 raw command 写入 snapshot。
- 把 workspace/global RAG chunk 写入 conversation memory generation。
- 同时注入已被 snapshot 覆盖的普通原始消息，造成重复上下文。

## 12. Public OpenAPI 契约

所有 Python 属性使用 snake_case，公开 JSON 使用 camelCase alias，并设置：

```python
ConfigDict(extra="forbid", populate_by_name=True)
```

### 12.1 类型

```text
ContextCompressionStrategy = hierarchical | sliding_window | hybrid
ContextCompressionTrigger = auto_threshold | auto_time | stage_change | manual
ContextCompressionStrength = standard | aggressive
ContextCompressionStatus = queued | running | succeeded | failed | stale | superseded
ContextTokenCountMethod = provider_usage | tokenizer | estimated
```

### 12.2 设置

```text
GET /api/v1/conversations/{conversationId}/context-compression-settings
PUT /api/v1/conversations/{conversationId}/context-compression-settings
```

`ContextCompressionSettingsIn`：

```text
strategy: ContextCompressionStrategy
autoEnabled: bool
summarizerModel: string | null
expectedRevision: int
```

`ContextCompressionSettingsOut`：

```text
conversationId: string
strategy: ContextCompressionStrategy
autoEnabled: bool
summarizerModel: string | null
revision: int
activeSnapshotId: string | null
lastCompactedAt: int | null
pendingReason: string | null
updatedAt: int
```

默认值：`strategy=hybrid`、`autoEnabled=true`、`summarizerModel=null`、`revision=1`。

### 12.3 创建/查询压缩

```text
POST /api/v1/conversations/{conversationId}/context-compressions -> 202
GET  /api/v1/conversations/{conversationId}/context-compressions?cursor=&limit=20
GET  /api/v1/conversations/{conversationId}/context-compressions/{compressionId}
```

`ContextCompressionCreateIn`：

```text
requestId: UUID
expectedSettingsRevision: int
```

客户端不能指定 trigger、strength、source boundary 或 snapshot 正文；Business 设置 `trigger=manual` 并根据当前上下文决定 strength。

`ContextCompressionOut`：

```text
id: string
conversationId: string
status: ContextCompressionStatus
strategy: ContextCompressionStrategy
trigger: ContextCompressionTrigger
strength: ContextCompressionStrength
revision: int
sourceFromMessageId: string | null
sourceThroughMessageId: string
sourceMessageCount: int
sourceSha256: string
summarySha256: string | null
tokenCountMethod: ContextTokenCountMethod
counterVersion: string
contextWindowTokens: int
tokensBefore: int
tokensAfter: int | null
compressionRatio: float | null
recentRawTurns: int
keyMessageIds: list[string]
memoryGenerationId: string | null
memoryStatus: ready | degraded | unavailable
errorCode: string | null
createdAt: int
updatedAt: int
finishedAt: int | null
```

详情响应 additive 包含 `snapshot: ContextCompressionSnapshotOut | null`；列表响应不返回摘要正文。

### 12.4 激活/回滚

```text
PUT /api/v1/conversations/{conversationId}/context-compressions/active
```

`ContextCompressionActiveIn`：

```text
snapshotId: string | null
expectedRevision: int
```

- `snapshotId=null` 表示暂时不注入任何摘要，不删除快照。
- 只能激活同 conversation 且 status=succeeded、source hash 仍有效的快照。
- 成功返回更新后的 `ContextCompressionSettingsOut`。

### 12.5 消息历史

`MessagesOut` additive 增加：

```text
contextEvents: ContextTimelineEventOut[]
```

`ContextTimelineEventOut`：

```text
id: string
type: context_compacted
compressionId: string
trigger: ContextCompressionTrigger
strategy: ContextCompressionStrategy
strength: ContextCompressionStrength
tokensBefore: int
tokensAfter: int
compressionRatio: float
afterMessageId: string
createdAt: int
```

该事件不伪装成 system/user/assistant message，不进入模型上下文。

### 12.6 Chat 请求

`POST /api/v1/chat/stream` 请求体不新增 compression 字段。Renderer 不得发送 strategy、snapshotId、token count 或 `/compact` 文本。

### 12.7 错误码

```text
400 context_compaction_insufficient_context
400 context_compaction_invalid_strategy
404 context_compaction_not_found
409 context_compaction_busy
409 context_compaction_revision_conflict
409 context_compaction_stale
409 context_protected_budget_exceeded
503 context_compaction_service_unavailable
503 context_memory_degraded
```

`context_memory_degraded` 默认只作为可恢复提示，不阻断已有结构化快照聊天。

## 13. Public SSE 契约

顶层事件继续只使用 `message/delta/done/error/abort`。

### 13.1 开始

```json
{
  "kind": "context_compaction_started",
  "compressionId": "ctxc_xxx",
  "trigger": "auto_threshold",
  "strategy": "hybrid",
  "strength": "standard"
}
```

### 13.2 完成

```json
{
  "kind": "context_compaction_completed",
  "compressionId": "ctxc_xxx",
  "strategy": "hybrid",
  "strength": "standard",
  "tokensBefore": 85000,
  "tokensAfter": 41000,
  "compressionRatio": 0.5176,
  "timelineEvent": {}
}
```

### 13.3 降级

```json
{
  "kind": "context_compaction_degraded",
  "compressionId": "ctxc_xxx",
  "code": "context_compaction_service_unavailable",
  "message": "上下文压缩暂不可用，本轮已使用安全滑动窗口继续。",
  "fallback": "sliding_window"
}
```

- 自动压缩事件在正常 assistant `delta` 前发送。
- started/degraded 是运行状态，不写成聊天消息。
- completed 对应的 `timelineEvent` 必须持久化并在重载后可恢复。
- SSE 不返回 snapshot 正文、Chroma 文档、API Key、绝对路径或 private tool output。

## 14. Business -> AI 内部契约

### 14.1 预算预检

```text
POST /internal/v1/context-compression/estimate
```

`ContextEstimateInternalIn`：

```text
conversationId: string
model: string
segments: ContextSegmentInternalIn[]
toolSchemaBytes: int
extensionSchemaBytes: int
lastProviderUsage: ContextProviderUsageInternalIn | null
```

`ContextSegmentInternalIn`：

```text
kind: system | workspace | extensions | plan_goal | snapshot | memory | message | attachment | tool_result
content: string (repr=False)
```

`ContextEstimateInternalOut`：

```text
model: string
contextWindowTokens: int
inputTokens: int
usageRatio: float
countMethod: provider_usage | tokenizer | estimated
counterVersion: string
```

### 14.2 压缩

```text
POST /internal/v1/context-compression/compact
```

`ContextCompressionInternalIn`：

```text
requestId: string
conversationId: string
strategy: hierarchical | sliding_window | hybrid
strength: standard | aggressive
trigger: auto_threshold | auto_time | stage_change | manual
sourceMessages: ContextSourceMessageInternalIn[] (repr=False)
protectedContext: ContextProtectedStateInternalIn (repr=False)
previousSnapshot: ContextCompressionSnapshotInternalIn | null (repr=False)
summarizer: ContextSummarizerRuntimeInternalIn (repr=False)
embedding: EmbeddingRuntimeInternalIn | null (repr=False)
tokenBudget: ContextEstimateInternalOut
```

`ContextSummarizerRuntimeInternalIn` 使用当前 settings 的 baseUrl、当前 API Key `SecretStr` 与 `summarizerModel ?? currentModel`。Secret 不得进入 repr、日志、异常或返回值。

`ContextCompressionInternalOut`：

```text
snapshot: ContextCompressionDraftSnapshotInternalOut (repr=False)
recentRawMessageIds: list[string]
keyMessageIds: list[string]
memoryGenerationId: string | null
memoryStatus: ready | degraded | unavailable
tokensAfter: int
countMethod: provider_usage | tokenizer | estimated
counterVersion: string
warnings: list[string]
```

#### 14.2.1 草稿与完整快照的边界（2026-09-22 修订）

`InternalCompactDraft` 是语义名称，代码类型统一为
`ContextCompressionDraftSnapshotInternalOut`，与当前 AI 实现一致。
它只用于 compact 响应，不是可直接持久化或公开的完整 Snapshot。
两侧均使用 Python snake_case 属性、`Field(alias="camelCase")`，
`ConfigDict(extra="forbid", populate_by_name=True)`；不得放宽为忽略未知字段，
不得将缺失字段设为 optional 来弱化完整 Snapshot。

草稿精确字段如下；嵌套结构复用已有契约：

```text
schemaVersion: Literal[1]
strategyVersion: string
promptVersion: string
parentSnapshotId: string | null
compressedAt: int
model: string
summarizerModel: string
summary: ContextSummaryInternalOut (repr=False)
references: ContextSnapshotReferencesInternalOut
retention: ContextSnapshotRetentionInternalOut
integrity: ContextSnapshotIntegrityInternalOut
```

Business 的嵌套模型可复用对应 `ContextSummaryOut` 等类型，但 wire 字段、
必填性和校验约束须与真实 AI schema 对齐。草稿 JSON（camelCase、UTF-8）
不超过 256 KiB，完整快照补齐后仍须独立通过已有 256 KiB 限额。
AI 草稿明确不含 `compressionId`、`conversationId`、`coverage`、`tokens`；
这些字段出现在草稿中须由 strict 校验拒绝。

Business `ContextCompressionInternalOut.snapshot` 改为上述草稿类型，
外层其余字段不变。Business `_publish` 是补齐完整快照的唯一 owner：

- `compressionId`、`conversationId` 来自本地已创建任务及其绑定会话。
- `coverage` 来自任务冻结的消息边界、数量、source hash 与对应 divider；
  发布时复核原文 hash，失配沿用 stale 处理，不接受 AI 自报业务覆盖范围。
- `tokens.contextWindow/before` 来自本次 estimate；
  `after/countMethod/counterVersion` 来自已校验的 AI 响应外层。
- `compressionRatio = clamp(1 - after / before, 0, 1)`；
  `before == 0` 时为 `0`，与现有 `_publish` 保持一致。
- 补齐后通过 `ContextCompressionSnapshotOut` 完整校验和大小限制，
  再按既有事务提交 snapshot/index/active pointer/context event；
  草稿不得单独激活、落为完整快照或直接转发 Renderer。

`previousSnapshot`、Chat runtime `contextCompression.snapshot`、
公开详情 `snapshot` 和磁盘 snapshot 仍是完整 Snapshot，全部保持原字段语义。
公开 OpenAPI、SSE、window.api、LocalStore schema 均无变化，无数据迁移。
AI 不读取 Business Store，API Key 不进入草稿、完整快照或前端。

### 14.3 Chat runtime

`ChatStreamInternalIn` additive 增加可选：

```text
contextCompression: ContextCompressionRuntimeInternalIn | null
```

字段：

```text
snapshotId: string
snapshot: ContextCompressionSnapshotInternalIn (repr=False)
memoryGenerationId: string | null
memoryTopK: int
memoryMaxContextChars: int
```

AI consumer 保持 `extra=forbid`；执行顺序必须是 AI schema 先接受 optional 字段，Business 再激活真实发送，避免全量 422。

### 14.4 Provider usage

AI 网关在可用时产生私有 usage 结果：

```text
inputTokens, outputTokens, totalTokens, model, providerReported=true
```

Business 只持久化数值、模型名和计数方式，不持久化请求正文。

## 15. 快照 JSON Schema

LocalStore 路径：

```text
<data_dir>/store/v1/context-compression/
  index.json
  events.jsonl
  snapshots/<compressionId>.json
  journal/

<data_dir>/store/v1/conversations/<conversationHash>/
  messages.jsonl
  context-dividers.json
  context-events.jsonl
```

Conversation index additive 字段：

```text
context_compression_strategy: hierarchical | sliding_window | hybrid
context_compression_auto_enabled: bool
context_compression_summarizer_model: string | null
context_compression_revision: int
active_context_snapshot_id: string | null
last_context_compressed_at: int | null
pending_compression_reason: string | null
```

旧 conversation 读取时惰性补默认值，不迁移、不双写。

### 15.1 index.json item

```json
{
  "id": "ctxc_xxx",
  "conversation_id": "conv_xxx",
  "request_id": "uuid",
  "idempotency_key": "sha256",
  "status": "succeeded",
  "strategy": "hybrid",
  "trigger": "auto_threshold",
  "strength": "standard",
  "revision": 1,
  "source_from_message_id": "msg_a",
  "source_through_message_id": "msg_z",
  "source_message_count": 42,
  "source_sha256": "sha256",
  "summary_sha256": "sha256",
  "token_count_method": "provider_usage",
  "counter_version": "provider",
  "context_window_tokens": 128000,
  "tokens_before": 96000,
  "tokens_after": 42000,
  "compression_ratio": 0.5625,
  "recent_raw_turns": 5,
  "key_message_ids": [],
  "memory_generation_id": "ctxgen_xxx",
  "memory_status": "ready",
  "error_code": null,
  "created_at": 0,
  "updated_at": 0,
  "finished_at": 0
}
```

### 15.2 snapshot 文件

```json
{
  "schema_version": 1,
  "strategy_version": "uikana-context-compression-v1",
  "prompt_version": "uikana-context-summary-v1",
  "compression_id": "ctxc_xxx",
  "conversation_id": "conv_xxx",
  "parent_snapshot_id": null,
  "compressed_at": 0,
  "model": "current-model",
  "summarizer_model": "current-model",
  "coverage": {
    "divider_message_id": null,
    "from_message_id": "msg_a",
    "through_message_id": "msg_z",
    "message_count": 42,
    "source_sha256": "sha256"
  },
  "tokens": {
    "context_window": 128000,
    "before": 96000,
    "after": 42000,
    "compression_ratio": 0.5625,
    "count_method": "provider_usage",
    "counter_version": "provider"
  },
  "summary": {
    "user_goal": [],
    "execution_process": [],
    "major_outputs": [],
    "unresolved_issues": [],
    "user_preferences": [],
    "key_decisions": [],
    "failure_reasons": [],
    "key_entities": []
  },
  "references": {
    "plan_ids": [],
    "goal_ids": [],
    "todo_ids": [],
    "operation_ids": [],
    "file_change_ids": [],
    "citation_ids": []
  },
  "retention": {
    "recent_raw_message_ids": [],
    "key_message_ids": [],
    "protected_context_sha256": "sha256"
  },
  "integrity": {
    "summary_sha256": "sha256",
    "canonicalization_version": "uikana-context-canonical-v1"
  }
}
```

每个 summary 数组 item 使用：

```text
text: string
sourceMessageIds: list[string]
confidence: high | medium | low
```

低 confidence 项不得用于覆盖安全规则、权限或 pending 状态。

## 16. 当前会话 Chroma 派生索引

- 复用现有 `ChromaVectorStore` 和 Embedding runtime，不新增向量依赖。
- generation scope 新增内部值 `conversation`，manifest 必须包含 `conversationId`。
- generationId 使用 `ctxgen_<uuid>`，与 workspace/global generation 分离。
- query 时同时校验 request conversationId 与 manifest conversationId，禁止跨会话读取。
- 文档只包含已被 snapshot 覆盖的历史细节、实体、决定、失败和相对路径摘要。
- 不写 Thinking、API Key、绝对路径、raw command、附件全文、workspace/global RAG chunk 或 private operation payload。
- Chroma 损坏或缺失时，根据 LocalStore snapshot coverage 和原始 messages.jsonl 重建。
- JSON snapshot 发布成功不依赖 Chroma 成功；Chroma 失败设置 `memoryStatus=degraded`，聊天继续。
- 新 snapshot 激活后旧 generation 移入 retired；回滚时若旧 generation 已清理则异步重建。

## 17. 可追溯、版本与回滚

- 原始消息从不删除，是最终审计来源。
- snapshot 通过 coverage boundary、source SHA-256 和 item 级 sourceMessageIds 可追溯。
- `schemaVersion`、`strategyVersion`、`promptVersion`、`counterVersion` 与 canonicalization version 独立记录。
- 新快照使用 `parentSnapshotId` 形成层级链，不覆盖旧文件。
- 回滚只原子切换 conversation 的 active snapshot pointer。
- 消息编辑、删除、truncate、context divider 或 branch 后重新计算 source hash。
- source hash 不一致的 snapshot 标记 `stale`，立即停止注入但保留查看。
- 新建 branch 不继承 source conversation 的 active snapshot 或 Chroma generation；分支按自己的 message IDs 首次重建。
- 创建新 context divider 后，覆盖 divider 之前内容的 snapshot 失效，旧 Chroma generation 不再查询。

## 18. 幂等、并发与恢复

### 18.1 幂等

幂等键：

```text
sha256(conversationId + sourceSha256 + strategy + strength + promptVersion + summarizerModel)
```

- 同一幂等键已有 succeeded 记录时复用结果。
- 相同 requestId 重复 POST 返回同一任务。
- completed SSE 与 timeline event 使用 `compressionId` 幂等去重。

### 18.2 并发

- LocalStore 增加 per-conversation compression asyncio lock，并继续使用全局 fcntl transaction lock。
- 同一 conversation 只允许一个 queued/running 任务。
- 自动压缩遇到已有任务时等待既有任务，不创建第二个。
- 手动 `/compact` 遇到任务返回已有任务状态。
- active snapshot pointer 使用 `expectedRevision` 乐观锁。
- 压缩任务不持有 LocalStore transaction 跨越模型网络调用。

### 18.3 原子发布

1. transaction 内 claim 任务并记录 source hash。
2. transaction 外调用 AI Service。
3. transaction 内再次验证 source hash 和安全边界。
4. 原子写 snapshot、index、conversation active pointer、context event 与 task terminal event。
5. 任何一步失败均保留旧 active snapshot。

### 18.4 启动恢复

- queued/running compression 属于可安全重算任务，启动时按幂等键重新入队。
- 已有 snapshot 文件但 index 未完成，由 journal 恢复或移入 repair；不得自动激活无完整 index 的文件。
- active pointer 指向不存在/损坏 snapshot 时清空 pointer，记录 `context_compaction_recovery_required`，保留原消息并使用滑动窗口。
- Chroma generation 缺失只标记 degraded，并安排可重建任务。
- AI Service 重启导致当前 Agent run 中断时，run 按现有规则 interrupted；不得用 snapshot 假装恢复该 run。

## 19. 失败与降级策略

- 摘要模型失败、超时或 schema 校验失败：旧 active snapshot 保持，自动请求使用滑动窗口继续。
- summarizerModel 不可用时先回退当前聊天模型；两者都失败再滑动窗口。
- Chroma/Embedding 不可用：结构化 snapshot 继续使用，跳过历史细节检索。
- token estimator 不可用：使用 `uikana-conservative-v1`。
- source 在压缩期间变化：任务标记 `stale`，不激活，下一轮重新计算。
- protected context 自身超过硬预算：返回 `context_protected_budget_exceeded`，不删除保护状态。
- 自动压缩失败通过 SSE 返回中文可恢复提示，不产生裸 502。
- 手动失败通过任务状态和中文错误显示，可再次执行 `/compact`。

## 20. 隐私与安全

- API Key 仅通过 Keychain/env 获取，并以 `SecretStr/repr=False` 进入单次 internal 请求。
- snapshot、events、Chroma metadata、日志和 SSE 永不保存 secret。
- 工作区路径只使用相对路径或 workspaceId；绝对路径不得进入公开 schema 或 Chroma。
- Tool output 只保留安全结果摘要、exit code、hash、relativePath 和 operationId 引用。
- 附件正文与 RAG chunk 不进入长期 conversation snapshot。
- 摘要调用使用用户当前配置的模型供应商，隐私边界与普通聊天一致。
- 日志只记录 conversationId/compressionId、状态、token 数、模型名和错误码，不记录正文。

## 21. 任务卡 015-F：Frontend

标题   : 当前会话压缩设置、`/compact` 与时间线事件
影响域  : frontend
契约变更: 消费 context-compression settings/task/active API；消费 `context_compaction_*` SSE；`MessagesOut.contextEvents` additive；window.api 无变更
数据结构: Pinia 仅保存当前会话设置、任务和事件内存投影；禁止 localStorage 保存 snapshotId、摘要或业务状态
依赖新增: 无
验收   :
  - Context 设置浮层新增策略选项 hierarchical/sliding_window/hybrid、自动开关和摘要模型选择；默认 hybrid
  - 精确输入 `/compact` 时不创建 user message，POST manual compression 并清空输入
  - 生成中、waiting_host、waiting_approval 或服务不可用时禁止误触发并显示中文状态
  - 自动压缩不弹窗；收到 completed 后在消息时间线插入“上下文已压缩”事件
  - 事件展示 trigger、strategy、strength、before/after token 和压缩率，不展示摘要正文或私有信息
  - 刷新/切换会话通过 MessagesOut.contextEvents 和 API 恢复，不依赖 localStorage
  - 重复 compressionId 的 SSE/GET 结果幂等，不重复插入事件
  - degraded/failed/stale/busy/revision conflict 均有中文恢复路径
  - `cd apps/desktop && npm run typecheck`
  - `cd apps/desktop && npm run lint`
  - `cd apps/desktop && npm run build`
承接 Agent: frontend

建议文件范围：

- `apps/desktop/src/renderer/src/stores/chat.ts`
- `apps/desktop/src/renderer/src/stores/contextCompression.ts`（新增）
- `apps/desktop/src/renderer/src/components/chat/ChatComposer.vue`
- `apps/desktop/src/renderer/src/views/ChatView.vue`
- `apps/desktop/src/renderer/src/components/chat/ContextCompressionEvent.vue`（新增）
- 对应聚焦测试文件

Reviewer 重点：

- `/compact` 不进入消息历史或模型请求。
- 无业务状态 localStorage。
- 自动事件不弹 modal，不破坏现有 context divider、Plan/Goal 和 IME Enter。
- SSE 重复、切会话和迟到响应不会串状态。

## 22. 任务卡 015-B：Business API

标题   : 当前会话压缩控制面、快照事实源与 Chat preflight
影响域  : business_api
契约变更: 新增 context-compression OpenAPI；MessagesOut additive；chat SSE additive message.kind；AI internal client 增加 estimate/compact；ChatStreamIn 公共请求不变
数据结构: 新增 `context-compression/**`、conversation context events；conversation index additive settings/active pointer；原始 messages.jsonl 不变
依赖新增: 无
验收   :
  - 设置 GET/PUT 使用 expectedRevision，默认 hybrid/auto/null model
  - manual POST requestId 幂等；同会话任务串行
  - 自动阈值、10 分钟新增上下文、阶段变化和手动四类触发均有测试
  - active run、pending approval/operation/file change、running job 时压缩返回 busy 或延迟到安全边界
  - source hash 在 AI 调用前后复核；变化时 stale 且不激活
  - snapshot/index/conversation pointer/context event 原子提交，故障注入后旧 active snapshot 保持
  - message edit/delete/truncate/divider/branch 正确失效或不继承 snapshot
  - Chat context 严格按冻结顺序组装，不重复注入已覆盖消息
  - AI/Chroma 失败降级 sliding window，返回中文事件且不裸 502
  - API Key、绝对路径、Thinking、附件正文和 private operation payload 不落盘、不公开
  - `cd backend && uv run ruff check .`
  - `cd backend && uv run black --check .`
  - `cd backend && uv run mypy .`
  - `cd backend && uv run pytest -q`
承接 Agent: backend（消息首行必须为 `business_api`）

建议文件范围：

- `backend/app/schemas/context_compression.py`（新增）
- `backend/app/api/context_compression.py`（新增）
- `backend/app/services/context_compression.py`（新增）
- `backend/app/services/chat_history.py`
- `backend/app/api/chat.py`
- `backend/app/services/ai_client.py`
- `backend/app/store.py`
- `backend/app/main.py`
- `backend/tests/test_context_compression.py`（新增）
- Chat/history/fault-injection 相关测试

Reviewer 重点：

- Business 是唯一激活/持久化 owner；AI 不读 store。
- 网络调用期间不持有 LocalStore transaction。
- JSON 与 Chroma 不形成双主。
- 公共 ChatStreamIn 没有 snapshot/settings 副本。
- 自动压缩不会中断既有 Agent Operation 状态机。

### 22.1 最小修复补卡 015-B-DRAFT

```text
business_api
标题   : 修复 compact 响应草稿校验与完整快照发布的契约错位
影响域  : business_api
契约变更: 仅 internal ContextCompressionInternalOut.snapshot 改为
          ContextCompressionDraftSnapshotInternalOut；严格遵循 §14.2.1。
          public OpenAPI/SSE/window.api 不变。
数据结构: 草稿只在内存；完整 Snapshot 由 Business 补齐并沿用既有事务。
          JSON/JSONL schema、恢复策略和历史数据不变。
依赖新增: 无；禁止生产代码跨服务 import AI 模块或新增 AI SDK。
验收   :
  - 真实 AI 草稿省略四个 Business 字段时，Business client 校验通过。
  - _publish 补齐后完整 Snapshot 校验、原子持久化、详情读取均通过。
  - 草稿缺少 AI 必填字段或夹带四个 Business 字段/未知字段时拒绝。
  - previousSnapshot、runtime snapshot、公开 snapshot 仍要求完整结构。
  - source hash 变化仍 stale；无效响应/超限不替换旧 active snapshot。
承接 Agent: backend（business_api）
```

修改范围仅 `backend/app/schemas/context_compression.py`、
`backend/app/services/ai_client.py`、`backend/app/services/context_compression.py`
中本契约必要接入点及 `backend/tests/`。优先保留已有 `_publish` 补齐逻辑。
可并入当前 Business Key/旧 snapshot/timeout 同域卡，但不得扩大到阶段变化、
触发器或 AI 算法；不需要 frontend、ai_orchestration、shell 实现卡。

跨服务强制 gate：在测试中加载仓库真实
`ai_service/context_compression/models.py` 的
`ContextCompressionInternalOut`，构造合法草稿并执行
`model_dump_json(by_alias=True)`，将输出交给真实 Business
`ContextCompressionInternalOut.model_validate_json` 及 AI client 响应校验链路，
随后验证 `_publish` 完整快照。允许仅在测试中按文件路径隔离加载该纯 schema，
或用 AI 环境子进程生成输出；禁止维护手写的“AI 等价响应”替代此断言，
禁止两侧各自 mock 后宣称跨服务通过。测试还须用真实 AI 完整快照模型
校验 Business 发布结果可作为下一次 `previousSnapshot`。

Gate（在 `backend` 目录依次执行）：

```bash
uv run ruff check .
uv run black --check .
uv run mypy .
uv run pytest -q
```

Reviewer 重点：草稿/完整类型没有混用；四个字段仍由 Business 单一归属；
跨服务测试确实读取真实 AI schema；无敏感值日志、公开字段变化或 schema 放宽。
先完成同域修复与 gate，再交 Reviewer 复核；本卡无跨域等待项。

## 23. 任务卡 015-A：AI Orchestration

标题   : Token 预算、结构化压缩与当前会话 Chroma 检索
影响域  : ai_orchestration
契约变更: 新增 internal estimate/compact；ChatStreamInternalIn optional contextCompression；网关 usage 私有投影；public SSE 由 Business 生成
数据结构: `<data_dir>/rag/v1/chroma` 新增 scope=conversation 的可重建 generation；AI 不写 Business JSON/JSONL
依赖新增: 无；复用 Chroma、Embedding 和现有模型网关，不新增 Redis/tokenizer 重库
验收   :
  - provider usage、tokenizer adapter、保守 estimator 优先级及 counterVersion 正确
  - unknown model 使用保守 context window，不硬编码 cl100k 作为统一 tokenizer
  - hierarchical/sliding_window/hybrid 与 standard/aggressive 输出符合 turns 规则
  - snapshot 严格 schema、256 KiB 上限、sourceMessageIds 和 SHA 校验
  - Thinking、secret、绝对路径、附件全文、raw command、private operation payload 不进入摘要/Chroma
  - conversation generation query 强校验 conversationId，跨会话访问失败
  - Chroma corrupt/missing 可隔离并从原始来源重建，失败返回 degraded
  - Agent loop 只在全部工具终态后的模型调用边界压缩大型工具结果，不中断 command/MCP/Skill/file approval
  - contextCompression optional consumer 先落地；缺字段保持当前聊天兼容
  - `cd ai_service && uv run ruff check .`
  - `cd ai_service && uv run black --check .`
  - `cd ai_service && uv run mypy .`
  - `cd ai_service && uv run pytest -q`
承接 Agent: backend（消息首行必须为 `ai_orchestration`）

建议文件范围：

- `ai_service/context_compression/__init__.py`（新增）
- `ai_service/context_compression/models.py`（新增）
- `ai_service/context_compression/token_budget.py`（新增）
- `ai_service/context_compression/compressor.py`（新增）
- `ai_service/context_compression/prompts.py`（新增）
- `ai_service/context_compression/conversation_memory.py`（新增）
- `ai_service/schemas.py`
- `ai_service/main.py`
- `ai_service/runtime.py`
- `ai_service/graphs/chat.py`
- `ai_service/llm/openai_compatible.py`
- `ai_service/rag_vector_store.py`
- `ai_service/tests/test_context_compression.py`（新增）

Reviewer 重点：

- extra=forbid、SecretStr/repr=False 和日志脱敏。
- 不读取 Business Store，不持久化关键激活状态。
- Chroma 只做当前会话派生细节，并有严格 conversationId filter。
- in-run 压缩只发生在模型调用边界，不吞掉 pending ToolMessage。
- 模型输出摘要通过结构校验，不直接信任自由文本。

## 24. 执行顺序与暂停点

### Wave 1：契约驱动并行

1. Frontend 015-F 可立即实现类型、设置 UI、`/compact` 拦截、未就绪状态和时间线组件。
2. Business 015-B 先实现 schema、LocalStore、公开 API、timeline events 和 mocked AI client。
3. AI 015-A 可根据本文 internal schema 实现 optional consumer、token engine、compressor 和 conversation Chroma。

如只有一个持久 Backender 线程，必须按子域串行：

```text
business_api 基础控制面 -> Reviewer PASS
ai_orchestration internal engine -> Reviewer PASS
business_api Chat preflight 激活/跨域 contract test -> Reviewer PASS
```

不得在同一 Backender 消息中同时写 business_api 与 ai_orchestration。

### Pause 1

Business schema/OpenAPI/LocalStore 必须先通过，且不得真实发送 AI 尚未接受的 `contextCompression` 字段。

### Wave 2：AI consumer 与派生索引

AI optional schema、estimate、compact、usage 和 Chroma generation 全部 PASS 后，允许 Business 激活 internal 请求。

### Pause 2

完成 strict Business -> AI contract test：旧请求、无 snapshot 请求和有 snapshot 请求均不得 422。

### Wave 3：联调

1. 激活自动 preflight 与 SSE。
2. Frontend 接通真实 API，移除“集成未就绪”。
3. 执行手动、自动标准、自动强化、阶段变化、失败降级和重启恢复 E2E。

## 25. 跨域验收场景

1. 12 turns 的 hierarchical 会话：最近 5 turns 原文，第 6-10 turns 摘要，更早实体可检索。
2. sliding_window：仅最近 10 turns 发送，历史消息仍可完整查看。
3. hybrid 76%：自动标准压缩，不弹窗，时间线出现事件后继续回答。
4. hybrid 92%：保留 3 turns，大型工具输出变为安全摘要，最终回答正常。
5. `/compact`：不生成 user message，刷新后事件与活动快照恢复。
6. command/MCP/Skill install/file approval 进行中执行 `/compact`：返回 busy，不中断 run。
7. Plan 开始执行、Todo 完成、Goal 状态变化、文件批次验证和长任务完成分别触发 pending reason。
8. 摘要服务超时：旧快照保持，安全滑窗继续并显示中文 degraded。
9. Chroma 删除/损坏：摘要仍工作，历史细节检索降级并可重建。
10. 修改被覆盖消息：snapshot stale，不再注入，下一轮重新压缩。
11. 创建 divider：旧快照和旧 conversation memory 不再使用。
12. Fork：新会话不继承 snapshot/generation，只保留复制后的原消息。
13. 完整重启 Business/AI/Electron：JSON active snapshot 恢复；Chroma generation 可用或安全重建。
14. secret/绝对路径/Thinking 扫描：JSON、JSONL、Chroma、SSE 和日志均无泄漏。

## 26. Reviewer 总门禁

Frontend：

```text
cd apps/desktop
npm run typecheck
npm run lint
npm run build
```

Business API：

```text
cd backend
uv run ruff check .
uv run black --check .
uv run mypy .
uv run pytest -q
```

AI Orchestration：

```text
cd ai_service
uv run ruff check .
uv run black --check .
uv run mypy .
uv run pytest -q
```

残留与隐私扫描：

```text
rg -n "apiKey|Authorization|Bearer|workspacePath|reasoning_content" \
  <isolated-data-dir>/store/v1/context-compression \
  <isolated-data-dir>/rag/v1/chroma
```

Reviewer 必须确认：

- 原始 messages.jsonl 未被删改。
- JSON snapshot 是唯一真源，Chroma 可删除重建。
- `/compact` 不进入聊天消息。
- 自动压缩不弹窗、不产生重复事件。
- strict internal schema 没有上线顺序导致的 422 窗口。
- safe boundary 与 Agent Operation/run resume 没有竞态。
- 回滚、stale、故障注入和完整重启均有自动化覆盖。

## 27. 风险与缓解

### 摘要失真

- 结构化 schema、sourceMessageIds、confidence、source hash 和原始消息永久保留。
- 安全/权限/pending 状态不依赖模型摘要。

### Token 估算不准

- usage 优先、模型 adapter 次之、保守估算兜底；75% 阈值预留安全空间。

### 压缩与事务竞态

- per-conversation lock、安全边界二次检查、网络调用后 source hash 复核。

### Chroma 派生状态损坏

- JSON 快照独立可用；Chroma generation 隔离、quarantine 与重建。

### 额外模型成本与延迟

- 10 分钟 cooldown、足量新增上下文门槛、幂等复用和可配置 summarizer model。

## 28. Decision Log

1. 2026-08-03：用户确认仅当前会话，不做跨会话记忆。
2. 2026-08-03：用户确认自动与 `/compact` 同时支持，自动不弹窗。
3. 2026-08-03：用户确认原始消息永久保留，压缩只影响模型输入。
4. 2026-08-03：选择 JSON/JSONL 唯一真源，拒绝 Redis；Chroma 仅为派生历史细节。
5. 2026-08-03：冻结 hierarchical/sliding_window/hybrid，默认 hybrid。
6. 2026-08-03：冻结 75% 标准、90% 强化与 10 分钟 cooldown。
7. 2026-08-03：阶段变化必须由宿主事件产生，不由模型猜测。
8. 2026-08-03：压缩不得中断工具、审批或宿主事务。
9. 2026-08-03：tokenizer 必须按模型适配，未知模型使用保守估算，不统一硬编码 cl100k。
10. 2026-08-03：摘要模型默认当前模型，可在当前供应商模型列表中配置。
11. 2026-08-03：公开 chat 请求不携带压缩状态副本，Business 为唯一控制面。
12. 2026-08-03：branch 不继承活动 snapshot 或 conversation Chroma generation。
13. 2026-09-22：compact 响应冻结为 AI 草稿；Business 唯一补齐完整快照的
    compressionId/conversationId/coverage/tokens。仅修订 internal 响应消费类型，
    外部契约与存储不变；跨服务验收必须使用真实 AI schema 序列化输出。

## 29. 完成定义

2026-09-22 实码收尾以关联计划 `015-closeout-tasks.md` 为准：
已交付部分不重做；阶段生产接线、完整保护预算、语义记忆重建和任务恢复调度
分别按 015-C-B1 / 015-C-A / 015-C-B2 / 015-C-F 验收。
主计划以下条目是最终目标，不代表当前基线已全部通过。

- 三种策略、四类触发、安全边界、降级和回滚均通过测试。
- 自动与手动压缩均产生可恢复时间线事件。
- 原始历史完整，重启后活动快照恢复。
- Chroma 删除后仍可聊天并可重建历史细节。
- Plan/Goal/Todo、Thinking、RAG、Agent Operation 与 run resume 无行为回归。
- 前后端和 AI Service 全量 gate 通过，Reviewer 给出跨域 PASS。

契约已冻结，可进入上述分域实施；无待用户决定的阻塞项。
