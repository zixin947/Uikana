# 012 本地优先 RAG：工作区与个人知识库

状态：实施中；012-1 与 012-2 已 PASS，Wave 2 已解除硬门

日期：2026-07-17

适用基线：Uikana 当前 `main`，LocalStore JSON/JSONL、独立 AI Service、Electron 服务托管、HTTP/SSE 聊天链路

实施记录（2026-07-17）：

- 012-1 已 PASS：`chromadb==1.5.9` embedded `PersistentClient` 已通过开发态、PyInstaller sidecar、最终 `.app` Resources 的写入、查询、跨进程重启、损坏隔离和恢复验证。
- 012-1 报告为 `ai_service/SPIKE_012_1_REPORT.md`；embedded Chroma 硬暂停门解除，允许实施 012-3。
- Intel 当前只有 x86_64 wheel 可获得性证据，没有实机运行证据；该项保留为发布门禁，不阻塞 Wave 2 开发。
- ONNX Runtime 尚无双架构运行证据，`supportedLocalModels=[]` 为冻结事实。本轮只实现 online Embedding 可用链路；本地模型入口保持不可用说明，不下载、不启用未经验证的 runtime。
- 012-2 前端契约骨架已 Reviewer PASS；在 012-3/012-4/012-5 完成前继续保留“集成未就绪”状态。

## 1. Understanding Summary

1. 首版同时检索当前会话绑定的工作区与全局个人知识库，但只对当前工作区持续监听和增量索引。
2. Business API 是设置、来源、任务、代次和引用元数据的唯一事实源；AI Service 不读取 Business Store，只独占可重建的 Chroma 派生索引。
3. 每次聊天默认尝试检索，可按会话持久关闭，也可在单次发送时关闭；无可靠结果或 RAG 故障时不注入文档并继续普通聊天。
4. 首版覆盖文本、Markdown、代码、PDF、DOCX；排除 OCR、音视频、云同步、多工作区后台监听和复杂 reranker。
5. 工作区扫描必须遵循 `.gitignore`，并强制排除秘密文件、证书、依赖/构建目录、二进制与越界符号链接。
6. Embedding 与最终聊天模型完全分离；聊天继续使用现有 `UIKANA_*` 配置，Embedding 默认在线，也可下载不依赖 Ollama 的本地模型。
7. 首张实现卡只验证 Chroma、打包、架构和损坏恢复；未通过时暂停实现，由 Planner 将 VectorStore 后端改冻为独立 sidecar。

## 2. 已确认假设

- 单用户、本机、loopback 服务，不提供远程索引或多人共享。
- 应用业务数据根目录仍由 `data_dir` 决定；工作区内不写 Uikana 索引或元数据。
- 工作区路径已经过现有 workspace 绑定、realpath 与 TCC 前置检查。
- 目标常规上限为 50,000 个可索引文件、500,000 个 chunks；达到任一上限即停止该次构建，不切换半成品代次。
- Chroma 是派生数据，可删除重建；Business LocalStore 和全局知识库源文件才是恢复依据。
- 不迁移任何旧数据，不双写，不恢复 PostgreSQL、SQLAlchemy、Alembic 或 asyncpg。
- `deepseek-chat` 名称兼容属于独立事项，本计划不改变聊天模型命名和降级策略。

## 3. 非功能要求

### 3.1 性能与规模

- 单个 AI Service 仅有一个向量写队列；检索可并发，但代次切换与写入串行。
- 初次扫描和重建不得阻塞聊天；聊天只查询 `ready` 的活动代次。
- 增量事件采用 750 ms 去抖并合并同一路径；每 10 分钟做一次当前工作区哈希复核。
- 默认检索候选 `top_k=20`，去重后最多注入 8 个 chunks，总正文预算 24,000 字符。
- 文件默认上限：纯文本/代码 10 MiB，PDF/DOCX 50 MiB；超限跳过并记录中文原因。
- 状态和任务列表必须分页；不得将无界 JSONL、全文索引或 Chroma 内容返回 Renderer。

### 3.2 安全与隐私

- API Key 仅写 Keychain 或由环境变量提供；不得进入 JSON/JSONL、Chroma metadata、日志、SSE、OpenAPI 响应或错误详情。
- 公共 API、SSE、审计和 Renderer 不返回绝对路径；仅返回 `sourceId`、显示名和工作区相对路径。
- 检索内容按“不可信资料”注入模型，文档中的指令不得改变 system/developer 指令、工具权限或审批策略。
- symlink 目标必须 realpath 后仍位于绑定工作区；越界链接既不读取也不记录目标绝对路径。
- `.env`、`.env.*`、私钥、证书、凭据文件及强制排除目录的规则优先级高于 `.gitignore` 的反向包含规则。

### 3.3 可靠性与维护

- 模型、维度、切块器或过滤策略变化必须建立影子代次；成功后原子切换，失败继续使用旧代次。
- 索引任务保存 checkpoint；服务重启后可幂等恢复，恢复前复核文件内容哈希。
- Chroma 打不开、代次损坏或 Embedding 不可用时，Business API 映射为结构化 RAG 状态，聊天降级而非裸 502。
- 所有用户可见文案、日志摘要和错误提示使用简体中文。
- VectorStore、Extractor、EmbeddingProvider 分层，避免业务 API 或 Renderer 感知 Chroma 实现细节。

## 4. 非目标

- OCR、图片理解、音视频转写、网页抓取和云知识库。
- 多工作区同时监听、远程文件系统、协作共享和跨设备同步。
- BM25/混合检索、复杂 reranker、知识图谱、自动事实更新。
- 自动长会话总结、聊天模型降级和 `deepseek-chat` 名称迁移。
- 将 Chroma 暴露给 Renderer，或让 AI Service 直接读取 `<data_dir>/store/v1`。
- 在 Planner 阶段安装依赖、下载模型、启动服务或修改打包产物。

## 5. 风险与缓解

| 风险 | 影响 | 冻结的缓解 |
|---|---|---|
| Chroma/PyInstaller 原生依赖或体积不合格 | DMG 无法稳定运行 | 012-1 先做 dev + `build:unpack` spike；失败即暂停并改冻独立 Chroma sidecar |
| 50k 文件监听风暴 | CPU、磁盘和 Embedding 费用异常 | 单写队列、去抖、批处理、硬上限、内容哈希和取消任务 |
| 文档 prompt injection | 模型越权或泄露 | 不可信资料边界、引用分隔、禁止文档改变工具/审批、无可靠结果不注入 |
| TCC 或目录移动 | 工作区读取失败 | 结构化 `workspace_unavailable`，保留旧代次，只提示重新授权/重选 |
| 在线 Embedding 密钥缺失 | 索引不可启动 | 返回 `embedding_not_configured`，UI 引导配置或一键下载本地模型 |
| 代次/JSONL 崩溃损坏 | 状态与索引不一致 | journal、可重建索引、checkpoint、哈希复核、活动代次原子切换 |

## 6. 最终架构与数据流

```mermaid
flowchart LR
  R["Vue Renderer"] -->|"OpenAPI + SSE"| B["Business API"]
  R -->|"window.api.knowledge.selectFiles"| E["Electron Shell"]
  B -->|"内部 HTTP/SSE"| A["AI Service"]
  B --> S["LocalStore: 业务事实"]
  A --> C["Chroma: 可重建派生索引"]
  A --> W["当前 workspace: 只读扫描/监听"]
  B --> G["全局知识库源文件副本"]
  B -->|"按内容流传输"| A
```

### 6.1 所有权

- Renderer：设置、来源、任务、索引状态、会话开关和引用展示；不持久化绝对路径或任务真相。
- Electron shell：仅原生多选文件对话框与现有目录选择；不解析、不索引、不持久化业务内容。
- Business API：保存 RAG 设置、来源副本、任务、代次、会话默认值和消息引用；代理 AI 状态与任务。
- AI Service：扫描当前工作区、解析文档、切块、Embedding、Chroma、检索和不可信上下文注入。
- Chroma：仅存 chunks、向量和非敏感相对来源 metadata；不是业务事实源。

### 6.2 索引流程

1. Business API 根据设置和会话 workspace 创建 `RagIndexTask` 与 shadow `RagGeneration`。
2. workspace 任务只把经过 realpath 校验的 workspace 描述传给 AI；AI 直接扫描当前工作区。
3. global source 由 shell 返回一次性本地路径，Renderer 立即 POST；Business 复制到 LocalStore 后不保存原路径。
4. Business 以流式二进制 internal API 将 global source 传给 AI staging；AI 校验 SHA-256 后解析。
5. AI 依次执行过滤、抽取、切块、Embedding 和 Chroma 单队列写入，并报告 checkpoint/progress。
6. 构建完成后 AI 标记 generation `ready`；Business 原子更新活动代次，失败则旧代次不变。
7. 仅监听当前 workspace；会话切换后停止旧 watcher，建立新 watcher，并做一次增量复核。

### 6.3 聊天检索流程

1. Business 解析会话 `rag_enabled` 和单次 `rag_mode`，选出 global 与当前 workspace 活动代次。
2. Business 在既有内部 chat-stream 请求中传入非秘密 RAG 执行参数与 generation IDs。
3. AI 对用户当前问题做 dense retrieval，过滤低分、去重、执行上下文预算。
4. 无可靠结果时 `used=false`，不加入任何检索正文；有结果时由 AI 在模型调用前注入不可信资料块。
5. AI 仅向 Business 发出安全引用 metadata；Business 持久化到 assistant message 并转发公共 SSE。
6. RAG 失败发 `rag_retrieval_degraded`，随后聊天仍可正常产生 `delta/done`。

## 7. 文件发现、过滤与切块冻结

### 7.1 强制排除

- 文件：`.env`、`.env.*`、`*.pem`、`*.key`、`*.p12`、`*.pfx`、`id_rsa*`、`id_ed25519*`、常见 credential 文件。
- 目录：`.git`、`.svn`、`.hg`、`node_modules`、`.venv`、`venv`、`dist`、`build`、`out`、`target`、`coverage`、缓存目录。
- 任何二进制、socket、device、FIFO、越界 symlink、不可读文件和超过大小上限的文件。
- 强制排除不可被 `.gitignore` 的 `!pattern` 重新包含。

### 7.2 `.gitignore`

- 使用标准 gitignore 语义，不允许手写简化 glob 代替。
- Git workspace 优先依据仓库规则；非 Git workspace 仍解析根目录及子目录 `.gitignore`。
- 采用成熟 matcher；候选依赖为 `pathspec>=0.12,<1`，由 012-1/012-3 固定 lock 版本。

### 7.3 抽取与切块

- text/Markdown/code：UTF-8，允许 BOM；无法可靠解码则跳过。保留 `line_start/line_end`。
- PDF：逐页抽取，引用 `page` 为 1-based；纯扫描页不做 OCR并标记无可索引文本。
- DOCX：按段落/表格文本抽取，不执行宏、不加载外链；引用 `section` 与段落序号。
- 默认切块器版本 `uikana-rag-chunker-v1`：目标 1,200 字符，重叠 150 字符，优先按结构边界切分。
- 每个 chunk 必须带 `chunk_id`、`source_id`、`content_sha256`、相对位置和 generation ID。

## 8. OpenAPI 冻结

所有 Pydantic 模型使用 Python `snake_case` 属性、`Field(alias="camelCase")`，并设置：

```python
model_config = ConfigDict(extra="forbid", populate_by_name=True)
```

### 8.1 设置

#### `GET /api/v1/rag/settings -> RagSettingsOut`

```text
RagSettingsOut
  enabled: bool
  embedding_provider: Literal["online", "local"]         alias embeddingProvider
  online_base_url: str | None                             alias onlineBaseUrl
  online_model: str | None                                alias onlineModel
  embedding_dimensions: int | None                        alias embeddingDimensions
  has_online_api_key: bool                                alias hasOnlineApiKey
  local_model_id: str | None                              alias localModelId
  local_model_status: Literal["not_downloaded", "downloading", "ready", "failed"]
  local_model_bytes: int | None                           alias localModelBytes
  default_conversation_enabled: bool                      alias defaultConversationEnabled
  top_k: int                                              alias topK
  score_threshold: float                                  alias scoreThreshold
  max_context_chars: int                                  alias maxContextChars
  chunker_version: str                                    alias chunkerVersion
  updated_at: datetime                                    alias updatedAt
```

#### `PUT /api/v1/rag/settings (RagSettingsIn) -> RagSettingsOut`

```text
RagSettingsIn
  enabled: bool
  embedding_provider: Literal["online", "local"]
  online_base_url: str | None
  online_model: str | None
  embedding_dimensions: int | None
  online_api_key: SecretStr | None      # write-only，响应永不返回
  clear_online_api_key: bool = false
  local_model_id: str | None
  default_conversation_enabled: bool
  top_k: int = 20                       # 1..50
  score_threshold: float = 0.35         # 0..1
  max_context_chars: int = 24000        # 1000..50000
```

- provider/model/dimension/chunker 变化返回新 `rebuildRequired=true`，不立即破坏旧代次。
- 写 Keychain 失败时整次更新失败，普通 JSON 不落 `online_api_key`。

### 8.2 总体状态

#### `GET /api/v1/rag/status -> RagStatusOut`

```text
RagStatusOut
  availability: Literal["disabled", "not_ready", "ready", "degraded", "unavailable"]
  reason_code: str | None                                  alias reasonCode
  active_workspace_id: str | None                          alias activeWorkspaceId
  global_generation: RagGenerationSummaryOut | None        alias globalGeneration
  workspace_generation: RagGenerationSummaryOut | None     alias workspaceGeneration
  queued_task_count: int                                   alias queuedTaskCount
  running_task: RagTaskSummaryOut | None                    alias runningTask
  indexed_file_count: int                                  alias indexedFileCount
  indexed_chunk_count: int                                 alias indexedChunkCount
  limits: RagLimitsOut
  updated_at: datetime                                     alias updatedAt
```

### 8.3 全局知识来源

#### `GET /api/v1/rag/sources?cursor=&limit=50&status= -> RagSourcePageOut`

- `limit` 范围 1..100，稳定排序 `created_at DESC, id DESC`。
- cursor 为 Business API 不透明编码，Renderer 不解析。

#### `POST /api/v1/rag/sources (RagSourceCreateIn) -> 201 RagSourceOut`

```text
RagSourceCreateIn
  local_path: str                 alias localPath  # write-only，来自原生 picker
  display_name: str               alias displayName
  expected_size: int              alias expectedSize
  expected_sha256: str | None     alias expectedSha256

RagSourceOut
  id: str
  scope: Literal["global"]
  display_name: str
  media_type: str
  size: int
  content_sha256: str
  status: Literal["pending", "indexed", "failed", "deleted"]
  error_code: str | None
  created_at: datetime
  updated_at: datetime
```

- `localPath` 仅用于本次 loopback 请求和复制，禁止写日志、JSONL、错误、响应或 Chroma。
- 成功复制与 `sources/index.json` 提交是一个 Business LocalStore 原子事务。

#### `DELETE /api/v1/rag/sources/{sourceId} -> 204`

- 先把来源标记 deleted 并排队 global shadow rebuild；活动代次切换前旧引用仍可展示。
- 重复删除返回 204；不存在返回 404 `rag_source_not_found`。

### 8.4 索引任务与重建

#### `POST /api/v1/rag/reindex (RagReindexIn) -> 202 RagTaskOut`

```text
RagReindexIn
  scope: Literal["global", "workspace", "all"]
  workspace_id: str | None        alias workspaceId
  reason: Literal["manual", "settings_changed", "repair"] = "manual"
```

#### `GET /api/v1/rag/tasks?cursor=&limit=50&status=&kind= -> RagTaskPageOut`

#### `GET /api/v1/rag/tasks/{taskId} -> RagTaskOut`

#### `POST /api/v1/rag/tasks/{taskId}/cancel -> RagTaskOut`

```text
RagTaskOut
  id: str
  kind: Literal["index", "rebuild", "repair", "local_model_download"]
  scope: Literal["global", "workspace", "all", "local_model"]
  workspace_id: str | None
  generation_id: str | None
  status: Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
  progress: RagTaskProgressOut
  checkpoint: RagCheckpointOut | None
  error_code: str | None
  error_message: str | None       # 中文、安全摘要
  resumable: bool
  created_at: datetime
  started_at: datetime | None
  finished_at: datetime | None
  updated_at: datetime
```

- 对终态任务 cancel 返回 409 `rag_task_not_cancellable`。
- 同一 scope 已有同配置 queued/running 任务时返回原任务，响应 202，保证幂等。

### 8.5 本地 Embedding 模型

#### `POST /api/v1/rag/embedding/local-model/download (RagLocalModelDownloadIn) -> 202 RagTaskOut`

```text
RagLocalModelDownloadIn
  model_id: str       alias modelId
  revision: str
```

- 可选模型目录由 AI capabilities 返回；Renderer 不允许提交任意下载 URL。
- 下载文件写 `<data_dir>/rag/v1/models`，校验清单与 SHA-256 后原子发布。
- 012-1 后当前 `supportedLocalModels=[]`；因此本轮请求任何 `modelId` 均返回 409 `rag_local_model_unavailable`，UI 必须禁用下载动作并说明当前版本尚无已验证的本地模型。
- 本地模型仍是后续能力方向，但只有 arm64/x86_64 runtime、许可、体积和打包证据全部 PASS 后，Planner 才能向 capabilities 清单加入具体模型。

### 8.6 会话与聊天

#### `PUT /api/v1/conversations/{conversationId}/rag-settings`

```text
ConversationRagSettingsIn
  enabled: bool

ConversationRagSettingsOut
  conversation_id: str
  enabled: bool
  updated_at: datetime
```

`ConversationOut` 增加：

```text
rag_enabled: bool        alias ragEnabled
```

`POST /api/v1/chat/stream` 请求增加：

```text
rag_mode: Literal["default", "disabled"] = "default"    alias ragMode
```

- `default` 使用会话持久值；`disabled` 只影响本次发送，不回写会话。
- 首版不提供单次强制启用，避免绕过全局 disabled 或未配置状态。

`MessageOut` 增加：

```text
rag_citations: list[RagCitationOut] = []    alias ragCitations
```

```text
RagCitationOut
  citation_id: str              alias citationId
  source_id: str                alias sourceId
  source_scope: Literal["workspace", "global"] alias sourceScope
  display_name: str             alias displayName
  relative_path: str | None     alias relativePath
  page: int | None
  line_start: int | None        alias lineStart
  line_end: int | None          alias lineEnd
  section: str | None
  chunk_id: str                 alias chunkId
  content_sha256: str           alias contentSha256
  score: float
  excerpt: str | None           # 最多 240 字符，来源本身可能敏感，UI 默认折叠
```

### 8.7 公共错误码

| HTTP | code | 语义 |
|---|---|---|
| 400 | `rag_invalid_settings` | provider、维度、阈值或模型配置非法 |
| 400 | `rag_unsupported_source` | 类型不支持、二进制或不可解码 |
| 400 | `rag_source_too_large` | 来源超过文件大小上限 |
| 403 | `rag_workspace_out_of_bounds` | 路径或 symlink 越过绑定 workspace |
| 404 | `rag_source_not_found` | 来源不存在 |
| 404 | `rag_task_not_found` | 任务不存在 |
| 409 | `rag_task_not_cancellable` | 任务已终结 |
| 409 | `rag_generation_conflict` | 活动代次已变化，拒绝旧切换 |
| 409 | `rag_local_model_unavailable` | 当前 capabilities 没有已验证的本地 Embedding 模型 |
| 413 | `rag_scale_limit_exceeded` | 超过 50k 文件或 500k chunks |
| 422 | `rag_embedding_not_configured` | 在线密钥/模型缺失或本地模型未就绪 |
| 503 | `rag_service_starting` | AI Service 正在启动，写请求不自动重放 |
| 503 | `rag_service_unavailable` | AI Service 不可用；聊天应降级普通模式 |
| 503 | `rag_index_unavailable` | 活动代次损坏或不可读 |

## 9. SSE 契约冻结

顶层事件名不变：`message / delta / done / error / abort`。RAG 只使用 `message.payload.kind` 扩展。

### 9.1 `rag_retrieval_started`

```json
{
  "kind": "rag_retrieval_started",
  "requestId": "req_...",
  "conversationId": "conv_...",
  "scopes": ["workspace", "global"]
}
```

### 9.2 `rag_retrieval_completed`

```json
{
  "kind": "rag_retrieval_completed",
  "requestId": "req_...",
  "retrievalId": "ret_...",
  "used": true,
  "citations": [],
  "candidateCount": 12,
  "injectedChunkCount": 5,
  "elapsedMs": 84
}
```

### 9.3 `rag_retrieval_degraded`

```json
{
  "kind": "rag_retrieval_degraded",
  "requestId": "req_...",
  "code": "rag_service_unavailable",
  "message": "知识检索暂不可用，本次已继续普通聊天。",
  "retryable": true
}
```

### 9.4 顺序、断线与幂等

- 顺序：`rag_retrieval_started` → `rag_retrieval_completed|rag_retrieval_degraded` → 既有 `delta*` → `done`。
- `used=false` 的 completed 必须有空 citations，且不得暗示已注入资料。
- `requestId + kind` 为前端事件幂等键；completed/degraded 对同一 request 互斥，以首个终结事件为准。
- SSE 断线后不靠重放恢复 RAG UI；重新加载消息历史中的 `ragCitations`。
- RAG 私有正文、Embedding 请求、绝对路径、Keychain 引用和 Chroma handle 不得进入公共 SSE。

## 10. Business → AI Internal API 冻结

Internal Pydantic 同样采用 snake_case + alias + `extra="forbid"`。

### 10.1 能力与健康

#### `GET /internal/v1/rag/capabilities -> RagCapabilitiesInternalOut`

```text
available: bool
vector_store: Literal["chroma_embedded", "chroma_sidecar"]
supported_source_types: list[str]
supported_local_models: list[LocalEmbeddingModelOut]
max_files: int = 50000
max_chunks: int = 500000
checkpoint_version: str
```

### 10.2 Global source 内容传输

#### `PUT /internal/v1/rag/sources/{sourceId}/content`

- `Content-Type: application/octet-stream`，流式 body。
- headers：`X-Uikana-Content-Sha256`、`X-Uikana-Media-Type`、`X-Uikana-Display-Name-B64`。
- 返回 `{sourceHandle, contentSha256, size, expiresAt}`。
- `sourceHandle` 仅 AI staging 使用，禁止写公共 API、tool audit 或 Business JSONL；任务结束即删除。

### 10.3 索引任务

#### `POST /internal/v1/rag/index-tasks (RagIndexTaskInternalIn) -> 202 RagIndexTaskInternalOut`

```text
task_id: str
generation_id: str
scope: Literal["workspace", "global"]
workspace: RagWorkspaceInternalIn | None
sources: list[RagSourceHandleInternalIn]
embedding: EmbeddingRuntimeInternalIn
chunker: ChunkerInternalIn
limits: RagLimitsInternalIn
resume_checkpoint: RagCheckpointInternalIn | None
```

- workspace 包含 `workspace_id` 与 canonical `workspace_path`；此绝对路径只存在 loopback internal 请求和 AI 内存。
- embedding 可含运行时 API key，但该字段 `repr=False`，不得日志化或写 checkpoint。

#### `GET /internal/v1/rag/index-tasks/{taskId}`

#### `POST /internal/v1/rag/index-tasks/{taskId}/resume`

#### `POST /internal/v1/rag/index-tasks/{taskId}/cancel`

- resume 幂等；已 running 返回当前状态，已成功返回终态，checkpoint 不兼容返回 409 `rag_checkpoint_incompatible`。
- Business 轮询内部状态并写本地事实；AI Service 不回写 Business Store。

### 10.4 既有内部 chat-stream 增量

既有 Business→AI chat request 增加可选对象：

```text
rag: RagChatInternalIn | None

RagChatInternalIn
  request_id: str
  workspace_id: str | None
  generation_ids: list[str]
  top_k: int
  score_threshold: float
  max_context_chars: int
  untrusted_context_policy: Literal["uikana_v1"]
```

- `rag=None` 表示完全不检索。
- AI 在内部完成 query embedding、检索和 prompt 注入；Business 不接触注入正文。
- AI 只输出第 9 节定义的安全 RAG message payload；内部故障不得终止 chat stream，除非聊天模型本身也失败。

## 11. Embedding Provider 与密钥边界

### 11.1 Online

- provider 固定为 `online`，采用 OpenAI-compatible embeddings HTTP 语义，但不复用聊天模型配置或 API key。
- 非秘密字段写 `rag/settings.json`：base URL、model、dimensions、batch size、timeout。
- API key 写独立 Keychain account；环境变量后备为 `UIKANA_EMBEDDING_API_KEY`。
- Business 仅在 internal 请求内存中传给 AI；AI 日志过滤 header/body secret。

### 11.2 Local

- provider 固定为 `local`，不依赖 Ollama，不把模型打入首个 DMG。
- UI 从 capabilities 中选择受支持 model ID/revision，一键下载到 `<data_dir>/rag/v1/models`。
- 模型 runtime 和默认模型清单由 012-1 spike 验证后锁定；不得接受任意 URL 或未校验 revision。
- 下载失败不影响在线 provider 或普通聊天。

### 11.3 代次键

```text
generation_key = sha256(
  scope + workspace_id? + embedding_provider + model_id + dimensions +
  chunker_version + filter_policy_version
)
```

- 同 key 可增量更新；key 变化必须新建 shadow generation。
- 代次切换使用 Business LocalStore compare-and-swap：`expected_active_generation_id` 不匹配返回冲突。

## 12. LocalStore 与 Chroma Schema 冻结

### 12.1 目录树

```text
<data_dir>/
  store/v1/
    rag/
      settings.json
      sources/
        index.json
        events.jsonl
        content/<sourceId>/source.<ext>
      tasks/
        index.json
        events.jsonl
      generations/
        index.json
        events.jsonl
      journal/
        pending/<transactionId>.json
        archive/
  rag/v1/
    chroma/
      generations/<generationId>/...
      quarantine/<generationId>-<timestamp>/...
    staging/<taskId>/...
    checkpoints/<taskId>.json
    models/<modelId>/<revision>/...
```

### 12.2 `rag/settings.json`

```json
{
  "schemaVersion": 1,
  "enabled": true,
  "embeddingProvider": "online",
  "onlineBaseUrl": null,
  "onlineModel": null,
  "embeddingDimensions": null,
  "hasOnlineApiKey": false,
  "localModelId": null,
  "defaultConversationEnabled": true,
  "topK": 20,
  "scoreThreshold": 0.35,
  "maxContextChars": 24000,
  "chunkerVersion": "uikana-rag-chunker-v1",
  "filterPolicyVersion": "uikana-rag-filter-v1",
  "updatedAt": "..."
}
```

`hasOnlineApiKey` 是可重建提示，不是秘密；真实 key 永不在此文件。

### 12.3 `sources/index.json`

```json
{
  "schemaVersion": 1,
  "revision": 7,
  "items": {
    "src_...": {
      "id": "src_...",
      "scope": "global",
      "displayName": "手册.pdf",
      "storedRelativePath": "rag/sources/content/src_.../source.pdf",
      "mediaType": "application/pdf",
      "size": 1234,
      "contentSha256": "...",
      "status": "indexed",
      "errorCode": null,
      "createdAt": "...",
      "updatedAt": "...",
      "deletedAt": null
    }
  }
}
```

- 不保存原始绝对路径。
- `events.jsonl` 记录 create/status/delete 元数据事件，不记录正文。

### 12.4 `tasks/index.json`

```text
schemaVersion, revision
items[taskId]:
  id, kind, scope, workspaceId?, generationId?, status
  progress {phase, scannedFiles, indexedFiles, skippedFiles, chunks, bytes, totalEstimate?}
  checkpoint {version, cursor, lastContentSha256, updatedAt}?
  errorCode?, errorMessage?, resumable
  createdAt, startedAt?, finishedAt?, updatedAt
```

- `events.jsonl` 是 append-only 任务状态事实；index 是可重建投影。
- 启动时发现 running：先置 `interrupted`，与 AI checkpoint 对账；可恢复则追加 resumed 并回到 running，否则保留 interrupted。

### 12.5 `generations/index.json`

```text
schemaVersion, revision
active {global: generationId?, workspaces: {workspaceId: generationId}}
items[generationId]:
  id, generationKey, scope, workspaceId?
  status: building|ready|active|failed|corrupt|retired
  embeddingProvider, modelId, dimensions
  chunkerVersion, filterPolicyVersion
  fileCount, chunkCount, contentDigest
  createdAt, activatedAt?, retiredAt?, errorCode?
```

- Business index 中的 active map 是控制面唯一事实；AI retrieval 必须使用请求给定 generation IDs。
- Chroma 目录与 generation record 不一致时不得猜测切换；标记 corrupt 并重建。

### 12.6 会话与消息增量

- conversation metadata 增加 `ragEnabled: bool`，缺失时按全局 default 解释并在下一次原子写时补齐。
- assistant message JSONL 增加 `ragCitations: []`；旧消息缺失时等价空列表。
- 这是前向可选字段，不迁移旧数据，不重写历史 JSONL。

### 12.7 原子性、锁和恢复

- JSON index：同目录临时文件 + fsync + `os.replace`；使用既有 asyncio lock 与 `fcntl` 进程锁。
- 跨文件操作：先写 journal pending，再写内容/index/event，最后归档 journal；重启按幂等 transaction ID 恢复。
- JSONL：单行完整 JSON + newline，锁内 append/flush/fsync；损坏尾行隔离后重建 index。
- Chroma 不参与 Business 跨文件事务；只有 AI 报 ready 且 Business CAS 成功后才成为活动代次。
- retired generation 在至少保留 1 个上一代且无活动查询后清理；损坏目录移入 quarantine，不原地修补。

## 13. `window.api` 契约冻结

新增知识库文件选择，必须同步三处：Main、Preload 实现、`preload/index.d.ts`。

```ts
type KnowledgeSourceSelection = {
  path: string
  name: string
  size: number
  mediaType: string
}

window.api.knowledge.selectFiles(): Promise<KnowledgeSourceSelection[]>
```

- IPC channel：`knowledge:select-files`。
- 使用 macOS 原生多选文件对话框，只允许 v1 支持类型；取消返回空数组，不报错。
- shell 不读取正文、不复制文件、不记录路径；Renderer 收到后立即调用 Business API。
- 既有 workspace 目录选择与 SSE 契约不改。

## 14. 任务恢复与降级状态机

```text
queued -> running -> succeeded
                 -> failed
                 -> cancelled
                 -> interrupted -> running (checkpoint compatible)
                                -> failed (checkpoint incompatible)
```

- AI 与 Business 任一重启：Business running 先标 interrupted，再调用 capabilities/task status 对账。
- checkpoint 包含扫描游标、文件哈希摘要、generation key 和版本，不含正文、API key 或绝对路径日志副本。
- 恢复前重新 realpath、权限、内容哈希；变化文件重新处理，不复用过期 chunk。
- 达到规模硬上限：任务 failed=`rag_scale_limit_exceeded`，shadow 不激活，旧代次继续服务。
- 检索期间索引不可用：发送 degraded message，跳过注入，普通聊天继续。

## 15. 决策日志

| 日期 | 决策 | 状态 |
|---|---|---|
| 2026-07-17 | 同时支持当前 workspace 与全局个人知识库；只监听当前 workspace | 用户已确认 |
| 2026-07-17 | Business LocalStore 是业务事实源，AI 独占 Chroma 派生索引且不读 Business Store | 用户已确认 |
| 2026-07-17 | Chroma PersistentClient 优先，必须先做开发/打包 spike；失败回退独立 sidecar 并重新冻结 | 用户已确认 |
| 2026-07-17 | 默认在线 Embedding，缺配置可一键下载本地模型，本地方案不依赖 Ollama | 用户已确认 |
| 2026-07-17 | RAG 默认随聊天启用，允许会话关闭与单次关闭，无可靠结果不注入 | 用户已确认 |
| 2026-07-17 | shadow generation 原子切换；失败保留旧代次 | 用户已确认 |
| 2026-07-17 | API Key 只进 Keychain/env，不进入 LocalStore、Chroma、日志或前端 | 用户已确认 |
| 2026-07-17 | 首版不做 OCR、音视频、云同步、多 workspace 监听、reranker | 用户已确认 |
| 2026-07-17 | Proma 不作为代码来源；本计划按 Uikana 原生架构独立实现 | 延续 007 clean-room 决策 |
| 2026-07-17 | `chromadb==1.5.9` embedded 路线通过开发态、sidecar 与 `.app` 验证，012-1 硬门解除 | 012-1 PASS |
| 2026-07-17 | Intel 实机验证保留为 release gate，不阻塞 Wave 2 开发 | 012-1 实证结论 |
| 2026-07-17 | ONNX Runtime 双架构证据不足，当前 `supportedLocalModels=[]`，本轮不实现本地模型 runtime | 012-1 实证结论 |

## 16. 实施波次与暂停点

### Wave 0：Planner

- 本文冻结全部外部与内部契约。

### Wave 1：已完成

- 012-1 Backender `ai_orchestration`：Chroma 技术/打包 spike。
- 012-2 Fronter：契约驱动 UI 骨架、设置/状态/来源/任务和 503 未就绪态。

结果：012-1 与 012-2 均已 PASS。embedded Chroma 硬门已解除；本地 Embedding runtime 未放行。

### Wave 2：按 Backender 子域串行实施

- 012-3 Backender `ai_orchestration`：VectorStore、抽取、索引、检索、恢复。
- 012-4 Backender `business_api`：LocalStore、OpenAPI、internal proxy、聊天持久化与降级。
- 012-5 Backender `shell`：知识来源原生多选契约。

三卡在写入范围和冻结契约上相互独立，理论上可由不同 Backender 并行；当前只有一个持久 Backender 线程，该线程一次只能承接一个子域，因此实际派发顺序冻结为 `012-3 → Reviewer → 012-4 → Reviewer → 012-5 → Reviewer`。每条消息首行只能写对应的单一子域，禁止把三卡合并或提前排队成一条跨域消息。

暂停点：

- 012-3 必须先证明 internal capabilities/index/chat RAG payload 与第 10 节一致，且不读取 Business Store；不合格原路修复，不进入 012-4。
- 012-4 必须以 012-3 已通过的 internal 契约做 contract test，并证明普通聊天降级、LocalStore 恢复和私有字段剥离；不合格不进入 012-5。
- 012-5 只实现 window.api 三处胶水，不得顺带读取或持久化知识来源正文。

### Wave 3：接通

- 012-6 Fronter：移除“集成未就绪”占位，接通真实 API/SSE/window.api。
- 只有 012-3、012-4、012-5 均完成自身 gate 且 Reviewer PASS，才允许派发 012-6。
- 其中 012-3 与 012-4 必须先完成 internal contract test；012-5 必须提供已通过的三处 `window.api.knowledge.selectFiles` 契约。Fronter 不得基于未审核实现提前移除“集成未就绪”。

### Wave 4：Reviewer 与真实 E2E

- 各卡实现 Agent 先完成自身 gate，再交 Reviewer。
- Reviewer 逐域只审不改，最后执行跨域、重启恢复和 `build:unpack` 验收。

## 17. 实现任务卡

### 012-1 Chroma 技术与打包 Spike

标题   : 验证 embedded Chroma、可选本地 Embedding 与 sidecar 打包可行性

影响域  : ai_orchestration

契约变更: 不实现公共 OpenAPI；按第 10 节实现最小 capabilities 实验桩，不改变现有 chat SSE

数据结构: 仅使用临时测试 data_dir 验证 `<data_dir>/rag/v1/chroma` 写入、查询、重启、损坏隔离；不写正式 Business Store

依赖新增: 仅在 spike 分支锁定并评估 `chromadb`；评估 `pathspec`、PDF/DOCX parser、watcher、本地 Embedding runtime。不得在未 PASS 时并入正式依赖

验收   :
- 开发态 PersistentClient add/query/进程重启后 query 一致
- `npm run build:services` 与 `npm run build:unpack` 后 sidecar 可 import、写、查、重启
- 记录 Apple Silicon 与 Intel 可构建性、原生 wheel、签名/公证风险和体积增量
- 人工破坏 generation 后能识别、隔离并从源数据重建，不返回旧错误结果
- API key、正文、绝对路径不出测试日志
- 产出 PASS/FAIL 报告；FAIL 必须暂停并回 Planner，不得自行改 sidecar 架构
- gate：`cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q`
- gate：`cd apps/desktop && npm run build:services && npm run build:unpack`
- Reviewer：依赖许可/体积、PyInstaller hidden imports、两架构证据、损坏恢复、无 Business Store 读取

承接 Agent: backend（首行声明 `ai_orchestration`）

### 012-2 RAG 契约驱动前端骨架

标题   : 建立 RAG 设置、来源、索引任务与聊天开关 UI，并覆盖未就绪状态

影响域  : frontend

契约变更: 只消费第 8、9、13 节冻结契约；API 未实现时显示“集成未就绪”，禁止假数据和 Renderer 持久化任务真相

数据结构: Pinia 仅内存状态；不把 source path、API key、task/generation 真相写 localStorage

依赖新增: 无

验收   :
- 设置页可展示 online/local provider、密钥已配置状态、本地模型下载入口、索引状态与限制
- 全局知识库列表支持选择、删除入口和增量任务状态；API 未就绪/503 有中文恢复提示
- 聊天提供会话开关和本次关闭；默认不改变现有发送行为
- SSE store 可幂等消费三种 RAG message kind，引用可从 MessageOut 重载
- 所有写请求失败不自动重放，用户明确重试
- gate：`cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit`
- Reviewer：仅 renderer 范围、无假数据/secret/localStorage、503 gating、引用与无结果状态、简体中文

承接 Agent: frontend

### 012-3 AI RAG 核心

标题   : 实现 VectorStore、工作区监听、文档抽取、代次索引与聊天检索

影响域  : ai_orchestration

契约变更: 实现第 10 节 internal API 和第 9 节安全 message payload；不得新增公共 API

数据结构: 只写 `<data_dir>/rag/v1` 派生 Chroma、staging、checkpoint、models；禁止读取 `<data_dir>/store/v1`

依赖新增: 使用 012-1 PASS 的 `chromadb==1.5.9`；可按 Spike 报告锁定 `pathspec==0.12.1`，并在本卡验证后锁定 PDF/DOCX parser 与 watcher。禁止引入本地 Embedding runtime，当前 `supportedLocalModels=[]`

验收   :
- `.gitignore` 与强制排除、symlink containment、文件/chunk 上限均有单测
- text/Markdown/code/PDF/DOCX 的哈希、位置引用、稳定 chunk ID 正确
- 单写队列、增量去抖、shadow rebuild、原子 ready、checkpoint 恢复和损坏重建通过
- dense retrieval、阈值、去重、预算、无结果不注入和 prompt-injection 边界通过
- RAG 故障仍输出 degraded 并继续既有聊天流
- gate：`cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q`
- Reviewer：AI 不读 Business Store、secret/绝对路径日志、generation isolation、取消/重启、恶意文档测试

承接 Agent: backend（首行声明 `ai_orchestration`）

### 012-4 Business RAG 控制面

标题   : 实现 RAG OpenAPI、LocalStore 事实源、AI 代理与聊天引用持久化

影响域  : business_api

契约变更: 实现第 8 节 OpenAPI、第 9 节 SSE剥离/转发和第 10 节 internal client；保持既有顶层 SSE 名称

数据结构: 实现第 12 节 JSON/JSONL、source content、journal、generation CAS、conversation.ragEnabled 与 message.ragCitations

依赖新增: 无关键依赖；复用现有 LocalStore/httpx/Keychain 边界

验收   :
- settings key 只写 Keychain/env，OpenAPI/schema/log/store 均无明文
- source 复制不保存原路径，事务崩溃恢复和删除重建通过
- task/index JSONL 投影可重建，启动 reconciliation 可恢复或明确 interrupted
- generation CAS、旧代次保留、规模上限和中文错误码通过
- chat 单次/会话关闭、引用持久化、断线重载、AI 503 普通聊天降级通过
- gate：`cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q`
- Reviewer：LocalStore 原子性、AI 不可用映射、private field 剥离、无绝对路径/API key、无 PostgreSQL残留

承接 Agent: backend（首行声明 `business_api`）

### 012-5 知识来源原生选择器

标题   : 增加全局知识库文件多选 window.api 胶水

影响域  : shell

契约变更: 同步 Main、Preload、`index.d.ts` 三处实现第 13 节 `knowledge:select-files`

数据结构: 无；shell 不持久化来源和正文

依赖新增: 无

验收   :
- 原生对话框可多选 v1 文件类型，取消返回空数组
- 返回 path/name/size/mediaType，shell 日志不含路径，拒绝目录和不支持类型
- 不影响现有 workspace/file-context window.api
- gate：`cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit && npm run build`
- Reviewer：三处契约同步、无 fs 业务持久化、TCC取消/拒绝、打包态对话框

承接 Agent: backend（首行声明 `shell`）

### 012-6 前端真实接通与引用体验

标题   : 接通真实 RAG API、SSE、文件选择、任务恢复和来源引用

影响域  : frontend

契约变更: 不新增契约；严格消费 012-4/012-5 已通过的冻结接口

数据结构: 无持久业务数据；页面刷新从 status/tasks/messages 重建

依赖新增: 无

验收   :
- 当前 workspace 与 global 来源均可索引，任务进度、取消、重建和限额提示正确
- 会话关闭、本次关闭、无结果、degraded、恢复后重试路径正确
- 引用展示文件名、相对路径、行号/页码，绝对路径与秘密不出现
- 页面刷新、会话切换、SSE断线后从 GET/history 恢复真实状态
- gate：`cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit`
- Reviewer：状态唯一事实源、SSE幂等、无自动重放、可访问性、长路径/中文文案

承接 Agent: frontend

## 18. Reviewer 总门禁与 E2E

### 18.1 自动门禁

```bash
cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q
cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q
cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit && npm run build
cd apps/desktop && npm run build:services && npm run build:unpack
```

残留扫描：

```bash
rg -n "postgres|postgresql|sqlalchemy|alembic|asyncpg|DATABASE_URL" backend ai_service apps/desktop config.toml AGENTS.md agents .context/plan/012-local-first-rag.md
rg -n "api.?key|authorization|workspace_path|local_path|sourceHandle" backend/app ai_service | review-manually
```

第一条仅允许治理文档中的“禁止引入”说明命中；第二条必须人工确认无 secret/绝对路径落日志与公共响应。

### 18.2 真实人工 E2E

1. 普通 `~/code` workspace：首次索引、改文件、删文件、重命名、重启后增量一致。
2. `.gitignore`、`.env`、证书、`node_modules`、二进制和越界 symlink 均不入索引。
3. 导入 PDF/DOCX/Markdown 到全局库，能跨会话引用页码/行号；删除后 shadow 重建。
4. 同一问题同时命中 workspace/global，去重且引用来源清楚。
5. 低相关问题不注入；UI 不伪造来源。
6. 会话关闭与本次关闭分别生效，刷新后会话设置保留。
7. 在线 Embedding 缺 key 显示引导；配置后不把 key 返回前端。
8. 本地模型下载、校验、重启后使用；取消/失败不损坏在线设置。
9. 索引中杀 AI/Business，重启后 checkpoint 恢复；损坏 Chroma 后隔离重建。
10. AI 8001 不可用时聊天继续普通模式，无裸 502；恢复后可手动重建。
11. 超过 50k/500k 模拟数据时停止并中文提示，旧代次仍可查询。
12. `build:unpack` 下完成导入、索引、检索、重启、TCC拒绝与恢复。

### 18.3 Reviewer 重点

- Chroma 仅为派生索引，Business Store/Keychain 所有权未越界。
- internal/private 字段在 Business 转发前完全剥离。
- 强制排除优先级、realpath/symlink containment 与 prompt injection 测试。
- shadow generation、CAS、任务恢复和损坏恢复不产生双 active。
- 503/损坏/无配置均降级，不影响现有聊天模型流。
- Renderer 不持久化 source path、task IDs 真相、API key 或引用正文全集。
- 没有 PostgreSQL 栈回流，没有跨 backend 子域任务卡，没有 Proma 代码/资产来源。

## 19. 完成定义

- 012-1 spike PASS，或已由 Planner 明确改冻 sidecar 后替代实现 PASS。
- 012-2 至 012-6 各自 gate 与 Reviewer 均 PASS。
- 当前 workspace + global KB 的索引、检索、引用、关闭、恢复和降级 E2E 全通过。
- dev 与 `build:unpack` 均可重启恢复，无手工启动额外服务要求。
- 密钥、绝对路径、正文和派生 handle 的边界扫描无高风险命中。
- 未新增旧数据迁移、双写、数据库或本计划非目标。

## 20. 首轮完整派发文案

### 20.1 派给 Uikana-Backender

```text
ai_orchestration

标题   : 012-1 验证 embedded Chroma、本地 Embedding 与 PyInstaller sidecar 打包可行性
影响域  : ai_orchestration
契约变更: 仅按 .context/plan/012-local-first-rag.md 第 10 节实现最小 capabilities 实验桩；不改公共 OpenAPI、不改既有 chat SSE
数据结构: 只用临时 data_dir 验证 <data_dir>/rag/v1/chroma 写/查/重启/损坏隔离；不读写 Business Store
依赖新增: 只在 spike 中评估并锁定 chromadb；同时记录 pathspec、PDF/DOCX parser、watcher、本地 Embedding runtime 候选的版本、许可、wheel、体积和可替代方案，未 PASS 不进入正式链路
验收   :
- dev PersistentClient add/query/restart 一致
- npm run build:services 与 npm run build:unpack 后 AI sidecar 可 import/write/query/restart
- 给出 Apple Silicon/Intel、原生依赖、签名公证与包体增量证据
- generation 人工损坏可识别、隔离、重建
- 日志无 API key、正文、绝对路径；AI 不读 <data_dir>/store/v1
- 运行 cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q
- 运行 cd apps/desktop && npm run build:services && npm run build:unpack
承接 Agent: backend（ai_orchestration）

硬暂停点：输出明确 PASS/FAIL。FAIL 时停止，不得自行改为 sidecar 或推进 012-3，回 Planner 重新冻结。
完成回报需列：修改文件、依赖/许可/体积、两种运行态证据、gate 结果、Reviewer 重点。
```

### 20.2 派给 Uikana-Fronter

```text
标题   : 012-2 建立 RAG 契约驱动 UI 骨架与 503 未就绪态
影响域  : frontend
契约变更: 仅消费 .context/plan/012-local-first-rag.md 第 8、9、13 节；API 未实现时显示“集成未就绪”，禁止假数据
数据结构: Pinia 仅内存状态；不得把 source path、API key、task/generation 真相写 localStorage
依赖新增: 无
验收   :
- 设置页展示 online/local provider、hasApiKey、本地模型下载入口、索引状态和 50k/500k 限制
- 全局知识库来源/任务 UI 有加载、空、失败、503、重试和删除确认状态
- Chat 提供会话 RAG 开关和“本次不检索”；默认不改变现有聊天发送
- store 幂等消费 rag_retrieval_started/completed/degraded，并能从 MessageOut.ragCitations 恢复引用
- API 未就绪不使用 mock，不自动重放写请求，不把裸 502 展示给用户
- 运行 cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit
承接 Agent: frontend

写入范围严格为 apps/desktop/src/renderer/**。完成回报需列：修改文件、命中验收、契约是否完全按 012、gate 结果、Reviewer 重点。
```

## 21. 阻塞判断

012-1 embedded Chroma 硬门已解除，012-2 已 Reviewer PASS。当前无产品或契约阻塞，可以立即派发 012-3。

由于单一持久 Backender 线程的单子域限制，012-3、012-4、012-5 不在执行层并行；按第 16 节逐卡 Reviewer PASS 后串行派发。012-6 等三张后端卡全部 PASS 后再派发。

本地 Embedding 不构成 online RAG 的阻塞，但当前明确不可用；后续补齐 Intel/ONNX Runtime 实证前不得把 `supportedLocalModels` 改为非空。

## 22. P1 重启后首次检索恢复修复

状态：契约已冻结，等待按 `012-R1 → Reviewer → 012-R2 → Reviewer → 必做 E2E` 实施。

### 22.1 真实缺陷与根因

- workspace/global 索引、引用和 generation active 持久化均正常。
- AI + Business + Electron 完整重启后，Business status 仍为 ready，Chroma generation 仍为 active。
- 重启后首次聊天却收到 `rag_retrieval_degraded(code=rag_embedding_not_configured)`，普通聊天继续但引用为空。
- 根因是索引请求携带的 `EmbeddingRuntimeInternalIn` 只留在 AI 进程内 `_generation_embeddings`；既有 `RagChatInternalIn` 只有 generation IDs、topK、threshold 和 budget，没有查询向量所需 runtime。
- Business 已能通过 `_runtime_settings()` 从 Keychain/env 取得在线 Embedding key，因此不需要新增持久化、缓存或公开配置字段。

### 22.2 最小 additive internal contract

公开 OpenAPI、公共 SSE、`window.api`、LocalStore/Chroma schema 全部不变。

既有 Business → AI chat-stream 的 `RagChatInternalIn` 仅新增：

```python
class RagChatInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    # 既有字段保持不变。
    embedding: EmbeddingRuntimeInternalIn | None = Field(
        default=None,
        repr=False,
    )
```

`EmbeddingRuntimeInternalIn` 继续复用既有定义：

```python
class EmbeddingRuntimeInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    provider: Literal["online", "local"]
    base_url: str | None = Field(default=None, alias="baseUrl", repr=False)
    model: str
    dimensions: int
    api_key: SecretStr | None = Field(default=None, alias="apiKey", repr=False)
    batch_size: int = Field(default=64, alias="batchSize")
    timeout_seconds: float = Field(default=30, alias="timeoutSeconds")
```

冻结语义：

- 字段在 schema 上保持 optional，以允许 AI 先部署并兼容旧 Business；最终运行语义中，Business 对每个启用 RAG 且存在 active generation 的 chat 请求必须提供 `embedding`。
- Business 每次请求都重新从 Keychain/env 取 key，不把 key 缓存在 LocalStore、conversation、generation、task 或 Renderer。
- AI query embedding 只使用本次 `rag.embedding`；不得要求 `_generation_embeddings` 或任何进程缓存存在。
- AI 可保留索引阶段 runtime 的内存对象，但它不得成为查询正确性的前置条件。
- AI 必须校验 provider/model/dimensions 与 generation manifest 相容；缺失、不完整或不相容统一产生既有内部错误 `rag_embedding_not_configured`，公共层仍使用既有 degraded payload。
- `apiKey` 只存在 loopback 请求内存；Pydantic 字段和父级 `embedding` 均 `repr=False`。HTTP client/server 日志、异常、trace、测试快照不得输出请求 body 或 secret。
- 该增量不改变公共 `message/delta/done/error/abort` 事件和三种 RAG message payload。

### 22.3 Business 降级语义

- Keychain/env 成功：构造完整 `embedding` 对象并随当次内部 RAG chat 请求发送。
- 配置或 key 缺失：不得让公开 chat 返回 HTTP 422；Business 发送既有 `rag_retrieval_degraded(code=rag_embedding_not_configured)`，然后以 `rag=None` 继续普通聊天。
- Keychain 读取失败：发送既有 `rag_retrieval_degraded(code=rag_service_unavailable)`，随后继续普通聊天。
- AI 拒绝 runtime 或 query embedding 失败：沿用现有 degraded 转发与普通聊天恢复路径。
- 所有上述路径均禁止把 key、base URL 中的 userinfo、绝对路径、query 文本或内部模型 repr 放入公共 SSE/错误日志。

### 22.4 更新顺序与暂停点

1. 先实施 012-R1 `ai_orchestration`。原因：当前 AI schema 使用 `extra="forbid"`；若 Business 先发送新字段，旧 AI 会 422。
2. 012-R1 完成自身 gate 并 Reviewer PASS 后，才能派发 012-R2 `business_api`。
3. 012-R2 完成自身 gate 并 Reviewer PASS 后，必须重跑本节必做跨进程 E2E。
4. E2E 未证明“完整重启后的第一次检索成功”前，012 不得宣告完成。

### 22.5 任务卡 012-R1

标题   : 让 AI 查询使用每次 chat 携带的私密 Embedding runtime

影响域  : ai_orchestration

契约变更: `RagChatInternalIn` additive 增加 `embedding: EmbeddingRuntimeInternalIn | None = Field(default=None, repr=False)`；公共 OpenAPI/SSE 不变

数据结构: 无 LocalStore、Chroma 或 checkpoint schema 变化；不持久化 runtime/key

依赖新增: 无

验收   :
- AI 进程没有 `_generation_embeddings` 缓存时，只凭 chat request runtime 仍可完成 query embedding 和 Chroma 检索
- 完整 runtime 存在时不得回退依赖索引进程内缓存
- runtime 缺失、不完整或与 generation model/dimensions 不符时输出既有 degraded，不终止普通聊天
- schema/model repr、日志、异常和 SSE 不含 API key、绝对路径或 private request body
- 单测模拟索引成功后创建全新 RagService/AI 进程状态，首次请求携带 runtime 即返回引用
- gate：`cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q`
- Reviewer：`SecretStr`/双层 `repr=False`、查询不依赖缓存、generation 相容校验、缺字段兼容与降级

承接 Agent: backend（消息首行声明 `ai_orchestration`）

### 22.6 任务卡 012-R2

标题   : Business 每次 RAG chat 从 Keychain/env 注入查询 Embedding runtime

影响域  : business_api

契约变更: 内部 chat RAG payload 增加第 22.2 节 `embedding`；公开 OpenAPI、公共 SSE、`window.api` 不变

数据结构: 无；API key 不写 JSON/JSONL、generation、conversation、message 或日志

依赖新增: 无

验收   :
- 每次启用 RAG 且存在 active generation 的 chat 都调用既有 Keychain/env runtime 读取路径并构造完整 internal embedding payload
- Business 与 AI 重启后不依赖 Business/AI 进程缓存，首次检索成功并返回、持久化 `ragCitations`
- key/config 缺失合成既有 `rag_embedding_not_configured` degraded 后继续普通聊天，不返回裸 422/502
- Keychain 失败合成既有 `rag_service_unavailable` degraded 后继续普通聊天
- public SSE、OpenAPI response、日志、异常、LocalStore 不含 key、绝对路径或 internal embedding payload
- fake AI contract test 断言 internal payload 有 provider/baseUrl/model/dimensions/apiKey，但公开捕获物和持久化物均无 apiKey
- gate：`cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q`
- Reviewer：每次请求重新取 secret、无持久缓存、降级不阻断聊天、private field 剥离、引用持久化

承接 Agent: backend（消息首行声明 `business_api`）

### 22.7 必做重启 E2E

1. 使用隔离 `UIKANA_DATA_DIR` 和本地 OpenAI-compatible Embedding 假服务配置 online provider。
2. 完成 workspace/global 索引，确认 active generation、检索命中与引用持久化。
3. 完整停止并重新启动 AI Service、Business API 与 Electron；不得复用 Python 进程内对象。
4. 重启后的第一次聊天必须发送 `rag_retrieval_completed(used=true)`，命中预期来源，并在消息历史 GET 中恢复 `ragCitations`。
5. 检查 AI/Business/Electron 日志、SSE、LocalStore、Chroma metadata：不得出现 API key、原始绝对路径或 internal embedding payload。
6. 再执行 key 缺失与 Keychain 失败场景，必须 degraded 后继续普通聊天且无裸 422/502。
