# 015 收尾：阶段事件、完整预算、会话记忆与恢复调度

状态：契约冻结，可分域实施；基线 `3c9dbbe`，核对日期 2026-09-22。
主计划：`015-current-conversation-context-compression.md`。
本文件仅补充下述实码缺口；冲突处以本收尾契约为准，其余沿用主计划。

2026-10-24 状态裁决：015-C-A仍为REVIEW_FAIL，015-C-B2未开始。
native共享rebuild双取消提前释放writer锁，以及approval/host resume缺失ToolMessage
name/保护metadata/facts两项先按`016-layered-agent-loop.md`的016-A0修复重验。
顺序收敛为016-A0 → 016-A1 → 016-B → 015-C-B2；不得以静态门禁通过宣称A已PASS。
本文件其他015功能契约保留，016仅接管上述缺陷与Agent Loop相关衔接。

## 1. 理解锁与边界

- 用户已确认先补代码功能，不做 Release、打包、更新源或远端调整。
- 只作用于当前会话；原始历史和完整 snapshot 仍由 Business JSON/JSONL 持久化。
- 已通过的真实 JSON 摘要、自动阈值/时间、`/compact`、草稿/完整快照、
  Key 解包、空摘要拒绝、脱敏及失败旧快照保护不得重新实现。
- 本轮补阶段生产接线、完整上下文保护预算、记忆安全重建与任务恢复执行。
- AI 不读 Business Store；前端不提供业务事实或密钥；shell 无改动。
- 不绕审批，不打断 command/MCP/Skill/Diff/operation，不恢复已中断的 Agent run。
- 无新增依赖、无破坏性业务 schema、无旧数据迁移、无 Redis/PG。

假设：单用户、单 Business 进程拥有 LocalStore；沿用现有文件锁与事务 journal。
同一持久 Backender 每次仅接一个子域。既有 gate 数量是历史结果，本轮必须重跑，
不得把用户给出的 AI 345 / Business 301 当作本轮验收结果。
开放问题：无阻塞；网络 Embedding 只复用已启用配置，不自动启用付费服务或下载模型。

## 2. 实码差距与验收矩阵

| 项 | 当前证据 | 剩余缺口 | 必做验收 / owner |
| --- | --- | --- | --- |
| 阶段消费 | `backend/app/services/context_compression.py:prepare_chat` 已判断 pending reason 和新增量 | pending reason 未接业务阶段变化，只见恢复路径写入 | Plan/Goal/Todo/任务生产路径各触发一次；重复投递不重触发；B1 |
| 阶段生产 | `chat_history.py:decide_plan/persist_goal_state/set_goal_status`；`agent_runtime.py:_apply_job_status`；`agent_operations.py` 有持久终态 | 未在同一业务事务中标记压缩阶段进展 | 终态与 pending 标记原子提交，断电回放不漏不重；B1 |
| 预算输入 | `context_compression.py:prepare_chat/_execute_claimed` 传 messages，`toolSchemaBytes=0` | 缺实际 AI system/工具、保护状态完整预算；扩展字节不是最终 schema | 巨大工具 schema/附件/当前输入均计入；A+B2 |
| 保护状态 | `_protected_context` 仅 Plan/Goal/operation/approval IDs；AI 返回 `keyMessageIds=[]` | 来源关键原文和 Todo/待决变更未形成完整保留集合 | >20 个关键 turns 不静默截断；保护区超限明确阻断；B1+A+B2 |
| 最终调用 | `ai_service/runtime.py:_continue_session` 直接传 session.messages/tools；`graphs/chat.py` 同样缺最终预算门 | run 工具输出和 resume 后上下文可继续膨胀 | 每次模型调用前检查；工具声明/结果配对完整；A |
| Chroma 隔离 | `rag_vector_store.py:validate/query/quarantine` 已隔离损坏代次 | `prepare_chat` 捕获异常直接返回，Business 不知缺失且无来源重建 | 损坏只隔离目标代次、摘要继续、Business 安全重建；A+B2 |
| 语义检索 | `memory.py:_embedding` 是 SHA256 字节的 32 维向量，manifest 标记 `uikana-conversation-hash-v1` | 不是语义 Embedding；不满足 §16 复用 Embedding runtime；conversationId 也未写 manifest | 真正调用已有 embedding adapter；无配置只摘要降级；跨会话查询拒绝；A+B2 |
| 恢复 | `initialize` 仅 running→queued；`main.py` 在 AI/settings 创建前无依赖初始化 | 无 worker，queued 可永久挂起 | 重启 queued/running 各完成一次，无新 requestId；B1 |
| 前端 | `contextCompression.ts` 已加载活动状态/消费 SSE，现有测试覆盖基础入口 | 后台恢复没有 SSE 时缺持续 GET 对账；预算阻断需精确文案 | 活跃会话有界轮询、切换取消、409 不自动发消息；F |

本轮修复不是重新建设 RAG。hash 可继续用于标识/完整性校验，但不能作为相似度向量。
主计划未明确要求新的独立关键词引擎，本轮不新增它；无语义能力时诚实仅用结构化摘要。

## 3. 冻结：阶段事件与安全边界

1. 在实际业务状态提交事务内调用轻量 `record_context_stage_change`，
   不在 hook 中调用 AI、不嵌套 LocalStore transaction。
2. 生产点：Plan 非 confirmed→confirmed；Todo 非 completed→completed；
   Goal 实际状态变化；耗时 >=30 秒的 command job/operation 进入终态。
   普通 token/delta、重复相同状态、仅工具 started 不产生事件。
3. 文件批次仅在所属 run 终态、关联文件决定全部落实、且存在成功的结构化验证证据时
   标记 `file_batch_verified`；不得靠模型正文声称验证或仅 accepted 状态推断。
   当前无证据则不触发此原因，仍可由 run/Goal/阈值触发，不另造验证产品。
4. 最小原因枚举：`plan_execution|todo_completed|goal_changed|file_batch_verified|long_task_finished`。
   同一会话合并为 pending，保留最高未消费序号；来源 ID/状态版本用于去重。
   不用时间戳单独作幂等键；旧记录首次观察只建 baseline，不制造历史阶段风暴。
5. 当前 run 活跃/等待审批/等待宿主时仅记录。持久快照压缩在下一个无活动 run 的
   新模型调用前执行；这是第一版保守安全边界，不尝试暂停活动 run 做持久摘要。
   活动 run 的工具回灌后可做 §4 的无副作用预算缩减，不改变 run ID 或审批状态。
6. 继续沿用至少新增 2 个完整 turns 或 2,000 估算 tokens 的阶段触发门槛。
   自动关闭时只记录 pending，不执行自动压缩；`/compact` 仍复用原入口。
7. 创建任务捕获 `stage_sequence`；成功发布只消费该序号，不清除执行中到达的新事件。
   失败/忙/不足新增量不消费。run/审批/operation busy 检查与 claim 在同一事务内。
8. 已落实且无待决事务的 accepted 文件变更不能永久阻止压缩；
   使用现有 apply/journal/operation 状态确认落实，不能简单把 accepted 全部当作 idle。

## 4. 冻结：完整预算与原文保护

两次检查：Business 发起完整请求预检，AI 在实际模型调用前最终检查。
最终检查覆盖首次 chat、普通非 Agent chat、每次 Agent 循环和审批/host resume。
最终组装器负责计入：系统安全、workspace、权限、扩展和实际工具 schema、
Plan/Goal/Todo、snapshot、RAG/会话记忆、历史、附件、当前输入、工具调用/结果 framing。
预检尚无动态 MCP schema 时只能估算；最终检查必须使用真正传给 gateway 的 tools。

- protected 集合：所有 system、安全/权限、当前用户完整输入及其附件、Plan/Goal/Todo
  活跃状态和来源关键 turns、未完成事务与全部未匹配工具调用、仍有效 keyMessageIds。
- Business 从已持久事实构建关键消息并在截窗前保留；无显式来源映射的偏好/决定/失败
  至少保留已有 snapshot 对应完整结构化项，不由模型猜原文 ID。
- “最多20个关键 turns”是软目标，不是静默丢弃上限；超额保留并计入 protected。
- 可缩减区：检索片段、已完整结束的旧非关键 turns、已完成工具的大型输出；
  顺序先检索、再旧 turns、再工具输出。工具输出替代物保留 tool_call_id、
  工具名、终态/退出码及现有事实 ID，不保留 raw command；不可制造缺少结果的 tool_call。
- 未完成工具配对不可删、不可摘要；判断条件来自 runtime 对象而非文本匹配。
- 硬预算 `inputTokens + outputReserveTokens <= contextWindowTokens`；
  reserve 用当前请求/模型配置的输出上限，无值取 `min(4096, floor(window * 0.1))`。
  provider 旧 usage 仅作校准，不能替代当前 payload 估算。
- 缩减后仍超限则 `context_protected_budget_exceeded`；不调用模型、不删历史、
  不输出伪成功。阶段压缩失败或旧 snapshot 回退也必须经过最终预算门。
- 运行时受保护路径/权限可供执行使用，但不得进入 snapshot、conversation Chroma、
 公开错误、预算日志；日志只记计数/ID/错误码。

### 4.1 最小 additive internal diff

所有新增模型使用 `ConfigDict(extra="forbid", populate_by_name=True)`，
Python snake_case + camelCase alias；正文对象 `repr=False`，Key 复用 `SecretStr`。

```text
ChatStreamInternalIn.contextProtection?: ContextProtectionInternalIn = null
ContextProtectionInternalIn:
  protectedMessageIndexes: list[int >= 0]   # 去重，校验索引落在 chat.messages 范围

POST /internal/v1/context-compression/budget
ContextBudgetInternalIn:
  chat: ChatStreamInternalIn (repr=False)
ContextBudgetInternalOut:
  estimate: ContextEstimateInternalOut
  protectedTokens: int >= 0
  outputReserveTokens: int >= 0
  fits: bool
```

复用真实 chat schema，不复制第二份 system/workspace/extensions 配置；无模型调用、
无工具执行、无 MCP 启动。AI 强制保护 system/当前输入/未完成配对，不信任索引缩小保护范围。
Business 预检在 run record 创建前发送已组装 payload，无需伪造 runId。
完整 Plan/Goal/Todo 等使用现有 goalState/confirmed Plan 消息；
新增保护索引只标记其对应消息，不增加正文持久化副本。
`ContextCompressionInternalIn.protectedContext` additive `keyMessageIds: list[str]=[]`；
AI retention 与外层 keyMessageIds 必须带回此集合，校验 ID 属于输入来源。
compact 请求/响应草稿与完整 Snapshot 的其他结构保持 015-B-DRAFT 不变。
旧 estimate 接口保留供现有任务调用，不再充当 chat 完整预算的唯一依据。

## 5. 冻结：会话记忆恢复与真正 Embedding

- 重用 RAG 已启用的全局 Embedding adapter/config；每次 query/rebuild 由 Business
  从 Keychain/env 取 runtime secret，仅走 internal。禁止依赖上次进程内 Key 缓存。
- 无配置/服务关闭/模型不可用/维度变化时不自动安装、切供应商或下载；
  `memoryStatus=degraded`，结构化 snapshot 继续使用，且继续受最终预算约束。
- 已配置 online embedding 按既有授权执行必要的索引/查询；不额外启用供应商。
  不把摘要模型自动当 embedding 模型；生成/查询模型与维度必须匹配。
- `uikana-conversation-hash-v1` 代次视为不可用于语义检索的派生缓存，不迁移向量，
  按同一有界重建流程替换。manifest additive `conversationId` 与 adapter/model/dimensions；
  无会话身份或身份不匹配拒绝查询，不仅验证 generation ID 前缀。
- 不更改 workspace/global generation 行为。仅隔离损坏 conversation generation，
  不清空整个 Chroma 根目录。
- Business 提供已覆盖历史的脱敏投影；AI 二次清洗后只存安全历史细节。
  原始消息、Thinking、raw command、private operation payload、附件全文、Key、
  绝对路径不能原样复制到 Chroma。source hash 仅用于版本核对，不泄漏正文。

### 5.1 最小 internal diff 与通知

```text
ContextCompressionRuntimeInternalIn.embedding?: EmbeddingRuntimeInternalIn = null
  # 使用现有 RAG runtime 的字段/secret 约定，不新增 Key 存储

POST /internal/v1/context-compression/memory/rebuild
ContextMemoryRebuildInternalIn:
  requestId: string
  conversationId: string
  snapshotId: string
  sourceSha256: Sha256
  messages: ContextSourceMessageInternalIn[] (repr=False)
  embedding: EmbeddingRuntimeInternalIn (repr=False)
ContextMemoryRebuildInternalOut:
  requestId: string
  conversationId: string
  snapshotId: string
  sourceSha256: Sha256
  memoryGenerationId: string
```

成功返回 200；400 `context_memory_limit_exceeded`（上限/输入无效）；
409 `context_memory_rebuild_conflict`（相同 requestId 不同输入）；
503 `context_memory_degraded`（embedding/索引不可用），错误体不包含正文或私有路径。
同 requestId + 相同脱敏内容摘要 + 模型/维度返回同结果，不重复写/计费；
AI 可用派生任务元数据记完成状态，不存 Key、不读 Business Store。

AI 检索失败时发私有 `message.kind="_context_memory_degraded"`：
`{conversationId,snapshotId,memoryGenerationId,code:"context_memory_degraded"}`。
Business 校验所属会话和当前快照后消费、剥离私有事件、标记重建 pending，
不得透传内部 payload。检索错误不会阻断本轮摘要聊天。
公开 additive message kind `context_memory_status`：
`{conversationId,compressionId,memoryStatus:"ready"|"degraded"|"unavailable",
code:null|"context_memory_degraded",message:string}`，仅投影安全中文提示；
后台无流时依靠现有 GET compression detail/list 取 `memoryStatus` 对账。
不复用声称“安全滑窗”的 compaction_degraded 描述记忆降级，以免误导。

### 5.2 有界与停止

- 单次最多 2,000 条安全来源消息、序列化正文总共 8 MiB；
  超限停止并保持 degraded，不把部分索引标为完整 ready，不启动无限分页。
- AI 写队列全局 1 个任务，批量不超过 128 chunks；重建 deadline 60 秒。
  query deadline 3 秒，到期用摘要继续。每批检查取消/过期标志，发布前再次检查。
- 请求取消/Business 关停/会话删除/active snapshot 变化使结果失去发布资格。
  取消 to_thread 不等于终止底层线程：必须有批间取消标志和最终 publish fence；
  阻塞中的 native 调用不承诺立即结束，但完成后也不得发布过期代次。
- Business 只在 snapshotId/sourceSha256/当前指针仍一致时更新记录里的
  memory_generation_id/status；不重写不可变 snapshot、不改其摘要/覆盖边界。
- 缺失/损坏仅当前会话被使用时入队；不启动全历史会话扫库/付费重建。

## 6. 冻结：LocalStore、调度和关停

沿用压缩 index/events/journal，不删改既有字段；新增内部可选字段默认零/空：

```text
conversation:
  context_stage_sequence: int = 0
  context_stage_consumed_sequence: int = 0
  context_stage_sources: object = {}  # source kind/id -> 最后状态指纹与单调序号
compression task:
  stage_sequence: int = 0
  attempt_count: int = 0
  next_attempt_at: int|null = null
  memory_rebuild: null | {
    request_id, source_sha256, status: pending|running|failed|succeeded,
    attempt_count, next_attempt_at, error_code
  }
```

阶段来源 map 每会话最多 1,024 项；优先淘汰已消费且终态的来源。
溢出不丢未消费原因，合并 pending 并从业务事实重建 baseline；
已终态对象的相同写入不得算状态变化，不能靠有限去重缓存独自判断。
events.jsonl additive 内部事件 `stage_pending/stage_consumed/recovery_queued/
recovery_failed/memory_rebuild_pending/memory_rebuild_finished`，
公共 SSE 不直接复用这些 ledger 记录。事件只记录 ID/序号/计数/状态/错误码。
索引与事件由现有 transaction/journal 提交；恢复不重新追加相同逻辑事件。
无需新业务目录、无需数据迁移；旧记录读时补默认值。

调度规则：

1. `main.py` 先 LocalStore/journal 恢复，再有 AI client/settings 依赖的 worker；
   Agent run/operation reconciliation 完成后才调度压缩。
2. running→queued 保留 compressionId/requestId/source hash；worker 全局并发1，
   每会话1。按 createdAt/id 稳定顺序每次最多取20项，不在启动时创建无界 asyncio tasks。
3. 原手动同步调用与恢复 worker 共用 claim/会话锁/任务执行器；
   同一个 queued 任务只可有一个执行者。新 chat 若遇恢复占用，不等无限锁：
   使用旧快照或安全窗口，再执行最终预算检查。
4. 网络调用不持 store transaction；执行前/发布前均检查会话存在、busy、
   source hash/settings revision/active parent。历史变更则 stale，不偷换来源重跑。
5. 崩溃中断消耗一次 attempt；最多3次，间隔5/30/120秒（含首次恢复等待），
   attempt/next_attempt_at 持久化，重启不重置。AI 未健康不增加尝试，每30秒探测一次。
   busy 只延后不消耗 attempt；超过上限 failed，用户显式 `/compact` 才建新任务。
6. 记忆重建同样最多3次/同一来源版本；多条重复 degraded 只生成一个重建请求。
7. 关停先停止接单/调度，最多等待5秒，取消未完成 HTTP 并禁止旧执行者发布；
   任务保留 queued 与已有 attempt，下一启动恢复。不得重放 host operation。
8. 压缩失败不消费阶段、不清 active snapshot；应用重启不能产生双 timeline event。
9. 保持原始 messages/snapshot 不自动删除；本轮不新增大规模日志压缩或 GC 产品。
   恢复使用现有 index/journal，不每次轮询全量读取 JSONL。

## 7. 外部契约与错误恢复

- OpenAPI 路由和请求/响应字段不变，snapshot schema 不变；window.api 无变更。
- 使用既有 409 `context_protected_budget_exceeded`：
  若外层 SSE 已开始则发 `error` JSON `{code,message}` 后结束，不再发成功 done；
  若尚未开始则 HTTP 409。失败提示“关键上下文超过模型容量，请减少附件或输入，
  或选择更大上下文模型后重试。”不自动更换模型、不自动重发用户消息。
- 记忆降级使用 §5.1 唯一 additive public message.kind，前端不依赖内部 generation。
- 恢复任务仍使用原 queued/running/succeeded/failed/stale 状态；
  不对外发明 interrupted 压缩状态，不把任务失败混同 Agent run interrupted。
- 安全窗口只删可压缩区，不静默裁切系统/当前输入/关键原文；无法安全缩减必须错误。

## 8. 单域任务卡

### 015-C-B1：阶段接线与恢复执行器

标题   : 接通宿主阶段生产事件和压缩任务恢复
影响域  : business_api
契约变更: §3/§6 内部持久元数据；公开 API/SSE/window.api 无变化
数据结构: 既有 index/events additive 字段，原子提交与启动恢复；无迁移
依赖新增: 无
验收   : 矩阵阶段/恢复项；100次重复事件只触发一次；压缩中新增事件不被消费；
         100个 queued 任务最多1个并发且内存取20项；busy不抢占；三次失败熔断；
         claim/写snapshot/激活/发timeline前后故障注入；关停晚到结果不能激活
承接 Agent: backend（消息首行 `business_api`）

文件范围：`backend/app/services/context_compression.py`、
`chat_history.py`、`agent_runtime.py`、`agent_operations.py`、`file_changes.py`、
`backend/app/main.py`、必要 `dependencies.py`/store 接入、`backend/tests/**`。
阶段 hook 必须嵌入实际持久状态变化，不通过另发模拟事件冒充覆盖。
本卡不发送尚未实现的 §4/§5 新字段，不改 AI/Renderer。

### 015-C-A：最终预算与可重建语义记忆

标题   : 守住每次模型调用预算并修复会话记忆语义与恢复接口
影响域  : ai_orchestration
契约变更: §4.1、§5.1 的 strict optional consumer、budget/rebuild endpoint 和私有通知
数据结构: Chroma conversation manifest additive身份/模型元数据及可重建任务幂等元数据
依赖新增: 无；复用现有 embedding adapter，禁用 hash 相似度
验收   : 首次/普通chat/多轮工具/resume调用前预算；关键原文完整；
         未配对工具不裁剪；保护超限0次模型调用；旧usage不能掩盖新大输入；
         真embedding假服务验证模型/维度；无配置无网络调用、诚实摘要降级；
         missing/corrupt隔离、跨会话拒绝、重复requestId、取消/超时发布fence
承接 Agent: backend（消息首行 `ai_orchestration`）

文件范围：`ai_service/context_compression/**`、`schemas.py`、`main.py`、
`runtime.py`、`graphs/chat.py`、`agent_prompt.py`、必要 `dependencies.py`、
`rag_vector_store.py`/既有 embedding adapter 的最小复用、`ai_service/tests/**`。
禁止改 Business Store；shared vector store 改动必须回归 workspace/global RAG。
安全投影在 AI 写 Chroma 前再次验证，不持久化请求的 secret runtime。

### 015-C-B2：完整预检与记忆重建接通

标题   : 从业务事实组装保护上下文并激活 AI 新契约
影响域  : business_api
契约变更: §4.1/§5.1 caller 与 public context_memory_status；
          公共 OpenAPI 请求/响应、window.api 不变
数据结构: 消费 B1 调度元数据；安全来源投影只走 internal；不改 snapshot schema
依赖新增: 无
验收   : keyMessageIds保留；完整payload预检后仍有AI最终门；附件重复计数/漏计均测试；
         已配置embedding每次从Keychain/env解包；无配置0次外部embedding；
         损坏→本轮摘要→有界重建→下一轮语义检索；历史变化结果不发布；
         私有事件剥离、重启Key不丢、跨服务真实schema校验、原始历史字节未变
承接 Agent: backend（消息首行 `business_api`）

文件范围：`backend/app/services/context_compression.py`、`ai_client.py`、
`rag.py` 的 runtime配置复用、`backend/app/api/chat.py`/resume 代理、
`backend/app/schemas/context_compression.py`、`backend/tests/**`。
必须 A Reviewer PASS 后才发送新字段/调用新 endpoint，防 strict 422。
Business 独占 source hash/coverage/active pointer 和重建发布决定。

### 015-C-F：恢复状态对账与预算阻断提示

标题   : 让当前会话准确展示恢复、记忆降级与预算错误
影响域  : frontend
契约变更: 消费 §5.1 message.kind 与既有409/SSE error；无新业务请求参数
数据结构: 仅 Pinia 内存，不写snapshot/任务/Key到localStorage
依赖新增: 无
验收   : 当前会话有queued/running或记忆degraded时2秒GET，连续失败退避到10秒；
         每轮只取最近20条加已知活动任务detail，最多10个detail，不并发堆叠；
         连续2分钟停止轮询并保留手动刷新；切会话/卸载/服务异常取消请求；
         返回会话/恢复前台重新GET；旧响应不能覆盖新会话；
         预算错误保留输入和历史、不给伪成功、不自动重放；事件与GET去重
承接 Agent: frontend

文件范围仅 `apps/desktop/src/renderer/**`，重点 `stores/contextCompression.ts`、
`stores/chat.ts`、压缩事件组件及既有聚焦测试。不重做设置页或 `/compact`。
记忆降级与压缩失败区分显示；后台无SSE也能通过GET收敛。

## 9. Gates 与 Reviewer

每张 Business 卡在 `backend` 执行，AI 卡在 `ai_service` 执行：

```bash
uv run ruff check .
uv run black --check .
uv run mypy .
uv run pytest -q
```

Frontend 在 `apps/desktop` 执行：

```bash
node --experimental-strip-types src/renderer/src/stores/contextCompression.test.mjs
npm run typecheck
npm run lint
npm run build
```

全卡另做 `git diff --check`；build 是现有前端编译，不运行 build:unpack/build:mac。
Reviewer 只审不改，门禁失败退回原域。重点：
锁顺序/claim唯一性/关停fence；final gateway参数确被完整计数；
保护原文与tool配对；真实AI模型输出经Business模型校验；Key/Thinking/raw command/
绝对路径canary在snapshot/Chroma/JSONL/日志/public SSE中均无泄漏。
不能仅两侧各mock通过；用真实schema和httpx跨ASGI链路或隔离测试服务，
仅外部LLM/embedding provider用固定假服务，测试不花真实网络费用。

手工 E2E（实施完成后主线程安排，不由Planner启动服务）：
1. Plan开始执行→Todo完成→工具终态→下一条聊天只产生一个阶段压缩事件。
2. 审批/MCP/Skill/Diff进行中不压缩；完成后关键原文/权限未丢，run无异常重启。
3. 超大附件/工具schema/长工具输出：安全缩减或明确预算错误，不裸502、不漏工具结果。
4. 删/损坏当前会话generation：本轮摘要可用，修复后恢复语义检索；
   另一会话及workspace/global索引不受影响；关闭Embedding时显示降级且0次联网。
5. 故障注入queued/running及publish中断→重启→只一个snapshot/timeline；
   AI不可用不会热循环；三次失败停止；关停不继续后台发布。

## 10. 顺序、并行与失败处置

首批并行：`015-C-F` 给 Fronter，`015-C-B1` 给持久 Backender。
前端按冻结契约写测试，API未激活显示真实未就绪状态，不造业务数据。
Backender 唯一顺序：B1 gate/Reviewer → A gate/Reviewer → B2 gate/Reviewer。
不能把两个 backend 子域放在同一条派发消息；B2是严格consumer先行后的激活点。
F可一直并行，但真实接通必须等B2，再跨域E2E和最终Reviewer。

失败处置：新internal consumer未PASS则B2禁止激活；预算门失败必须阻断模型调用，
不得回滚为无预算模式；Chroma错误降级摘要，不回退hash向量；worker错误停止调度并
保留queued/旧snapshot，不清数据；业务回退只回退本卡接入点，不恢复不安全路径。
无schema破坏，不需用户再次批准；不提交、不推送、不改远端、不派Release任务。

## 11. Decision Log

- 沿用已确认015而非重做压缩系统；只补本次代码证据支撑的缺口。
- 采用持久阶段标记+安全边界消费，拒绝事件一到即打断run或模型猜阶段。
- 采用preflight+最终gateway检查，拒绝仅消息计数或旧usage作为硬预算。
- 采用现有全局Embedding配置与摘要降级，拒绝hash向量冒充语义检索；
  不扩展新RAG产品/新付费配置/跨会话记忆。
- 采用现有journal+单worker+有限重试，拒绝重启无界扫库/无限重建。
- 采用4张单域卡（Business分基础/激活两张）防止strict消费者未就绪导致422。
