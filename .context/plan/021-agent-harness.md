# 021 Agent Harness 重写任务卡

2026-12-03 · Planner 契约冻结 · Uikana 基线 `bab6cba`（含 `d61d488` 的 016 接线）。本文是实施与复审的输入。首批交付到“普通问答能直答，用户能给正在运行的同一轮补话或回答澄清，并查到每条文字的去向”。

## 1. 首批契约一览

| 边界 | 冻结的增量 |
| --- | --- |
| 公开聊天 | 继续使用 `POST /api/v1/chat/stream` 的现有请求。附件走 `attachmentIds`。 |
| 公开运行 | 新增一个写入口 `POST /api/v1/agent-runs/{runId}/inputs`。现有 `GET /api/v1/agent-runs/{runId}` 增加可选回执列表 `inputs`。推进和审批各走原有入口。 |
| 公开 SSE | 现有 `message` 增加一个 `kind=agent_input_status`。澄清复用 `agent_loop_state` 和 `done(waiting_host)`。 |
| 内部 HTTP | 内部 chat 增加可选 `sourceInput`，区分原始来源与模型上下文。新增一个仅登记输入的内部 POST。原 resume 和 016 §14 resolve 使用原请求体。 |
| Business 持久化 | 原会话消息保存一份用户原文，新增每 run 一份仅含控制元数据的 `inputs.jsonl`。原 run 记录可选记载输入协议版本。 |
| 四层 | Renderer 通过 Business HTTP/SSE 操作。Business 管会话、输入投递与持久提交。AI 管单轮执行、权限检查与本地完成门。Electron 沿用现有胶水。首批依赖新增为零。 |

这里的会话是 `conversationId`。一个用户回合对应一个 `runId`，可以包含多次模型调用、多批工具和多次同 run resume。活的 AI session 由 `(conversationId,runId,runtimeInstanceId,runtimeEpoch)` 唯一限定。Goal 可跨回合。四种身份在存储、锁和测试中分别断言。

### 参照与实码起点

该提交的目录把交互控制与回合编排放在 `internal/session/control`（controller、turn_orchestrator），单轮执行放在 `internal/runtime/agent`。Uikana 按四层所有权独立实现。上游取证范围限于职责、公开交互说明和黑盒用例命名，源码、提示词与资产不纳入交付物。

- 已核对本地 Reasonix `studio@cd20bb50be3b1eac5fad0648373a158c35767ae4`。用户指南描述运行中引导先保存，赶不上当前回合时作为后续消息。控制层统一回合准入与预算，Goal 串行续轮，项目检查有“初始声明被替换”和“检查后再写”的验收场景。子任务有独立归属与工具范围，回合快照支持选择恢复范围。依据是该提交的公开行为说明与用例目录，未作上游实机运行。实现依据只取下述 Uikana 契约。[交互指南](https://github.com/esengine/DeepSeek-Reasonix/blob/cd20bb50/docs/GUIDE.zh-CN.md) · [控制层预算](https://github.com/esengine/DeepSeek-Reasonix/blob/cd20bb50/docs/CONTROLLER_ROUTING_ROOT_BUDGET.md) · [Goal](https://github.com/esengine/DeepSeek-Reasonix/blob/cd20bb50/docs/GOAL_PLANNER_BUDGET_RESUME.md) · [项目检查](https://github.com/esengine/DeepSeek-Reasonix/blob/cd20bb50/benchmarks/project-check/README.md) · [子任务](https://github.com/esengine/DeepSeek-Reasonix/blob/cd20bb50/docs/SUBAGENT_STATUS_ADMISSION.md) · [回合恢复](https://github.com/esengine/DeepSeek-Reasonix/blob/cd20bb50/docs/CHECKPOINTS.md)
- 当前 `backend/app/api/chat.py::assemble` 会把附件拼入最后一条 user 消息，压缩降级时可再次组装。RAG 在 `ai_service/rag_service.py::prepare_chat` 路径注入检索上下文，当前实现插入 system 消息。`ai_service/main.py` 将处理后的请求交给 `AgentRuntime.stream`，后者从 `request.messages` 调用 `LoopState.bind_sources`。`_answer_clause` 的完整句式目前没有覆盖“什么是 RAG？”和“请介绍一下你自己”。
- 016 已有统一 `ToolOutcome`、推进占用、证据版本、`AgentReadiness.prepare/commit/confirm_commit`、两侧 ASGI 竞态用例。续接这些入口，沿用 [016 §13、§14](016-layered-agent-loop.md)。下文列出的验收均是 021 将来需要运行的门禁。

## 2. 交互控制、单轮执行、完成复核

| 职责 | 可以决定的事 | 输出与交接 |
| --- | --- | --- |
| Business 交互控制 | 用户输入归哪一 run、回执是否已存在、是否可启动或恢复一条流。Renderer 只持当前视图和草稿。 | 一次事务受理输入。每 run 至多一个推进者，独立的输入登记可与运行并发。等待审批、文件决定、Goal 人工确认分别显示原有操作。 |
| AI 单轮执行 | 在安全边界绑定用户来源、选下一步、按权限执行模型提出的工具、收齐结果。 | normal、approval resume、host resume 共用同一执行入口和结果写回。一个已分派的 toolCallId 只产生一次副作用和一份配对结果。输出为事实、等待原因或私有候选。 |
| AI 本地完成检查 | 核对来源、必需检查、job、Todo、当前 effectRevision 和各项预算。 | 纯答疑可以交付正文。执行候选、未决或阻塞按 016 进检查点。模型正文、工具输出里的自述都没有授予完成或权限的效力。 |
| Business 最终复核 | 把 AI 票据与持久 job、审批、操作、文件决定和事实版本核对。 | 事务成功后才公开执行候选与成功 done。等内部流退出后发送 §14 `committed`。收到候选、收到输入、结束一条 SSE 流均不足以提交 run。 |

AI 内部最小接缝为两步。执行入口接收 session 与启动/继续原因，运行一轮模型及其工具批，返回配对的 `ToolOutcome`、等待或私有候选。判定入口接收候选、来源、账本和预算快照，输出继续、等待、交付答疑、请求持久复核或失败。判定入口只读事实，调度器消费判定结果。用同一快照重复判定的结果相同，模型、工具、持久写入计数均为 0。

### 2.1 可信来源与富化文本

**内部增量**　`ChatStreamInternalIn.sourceInput?: SourceInputInternalIn | null = null`。预算入口 `POST /internal/v1/context-compression/budget` 内套的 `chat` 接受同一模型。只有 Business 可构造该字段，公开 `ChatStreamIn` 继续严格拒绝同名字段。

```json
{
  "sourceInput": {
    "user": {"messageId": "m7", "text": "什么是 RAG？"},
    "confirmedPlan": null
  }
}
```

- `user` 为 `{messageId: string|null, text: string}|null`，`confirmedPlan` 为 `{planId: string, text: string}|null`，两键必传。内部模型使用 camelCase 别名、`extra="forbid"`，原文不进入 repr 或验证错误。Business 在裁剪、附件拼接、RAG、压缩与降级重组**之前**从本次公开请求定位最后一条真实 user 输入。ID 可缺省，存在时与本轮触发消息一致。确认计划只取同会话已持久确认的计划正文。两者复制一次，所有重组和 resume 沿用该来源。原文随内部请求传输，公开 SSE、审计和错误信息均只投影安全元数据。
- AI 的模型调用仍收到完整 `messages`、受保护消息、工具定义和检索上下文。意图及必需验收只读 `sourceInput` 与本轮已消费的真实补充。空来源保留 unknown。来源字段只作控制元数据，避免向模型重复注入和重复计费。客户端 system 前缀、附件、RAG、历史助手、工具输出、摘要中的指令均不能创建用户验收、确认计划、修改权限或自动开工具。
- 020 Composer 能在发送前把快照和 MCP 引用编码进消息正文。新发送路径在仍持有原始草稿时分流，文本型附加材料复用已有附件上传和 `attachmentIds`，引用继续受原工具权限约束。原历史按原格式展示。遇到只有组合正文、来源界限不可证明的旧输入，新 Business 明传 `sourceInput.user=null`，保留可验证的 confirmedPlan 并走 unknown 分支。解析任意文本分隔符不能产生可信来源。
- 旧内部 caller 可省略整个字段。仅对可辨认的单一、无富化的原有输入使用 016 §13 的正向规则。出现资料混排、来源不明或截断，保留 unknown 及已有执行约束。已有执行要求不能因字段缺失消失。缺少可信来源时绝不从附件标记后截取命令作为来源。畸形载荷和公开请求夹带私有字段走脱敏 422。新 Business 按 §4 的能力协商发送。

#### 021-F 无路径文本附件补充裁决

`POST /api/v1/attachments` 接受以下两个互斥的 JSON 对象。两者共用可选字段 `conversationId`、`mimeType`，均严格拒绝额外字段。OpenAPI 声明两种形状，旧请求无需新增类型标记。

| 分支 | 必填字段 | Business 行为 |
| --- | --- | --- |
| 原生路径 | `path: string`、`name: string`、`size: int` | 沿用现有后缀、磁盘文件、实际大小与 UTF-8 校验及错误语义。 |
| 文本内容 | `name: string`、`content: string` | 直接取原文的严格 UTF-8 字节，服务端计算 size 和 SHA-256。name 仅作显示名和文本类型提示。此分支禁止传 path 或 size，也不按 name 读取源文件。 |

文本分支沿用附件名称清洗，接受 1–102400 字节。空正文返回 400 `empty_attachment`，超限返回 400 `attachment_too_large`，含 NUL 或无法严格编码返回 400 `invalid_attachment_encoding`。混传两种来源、两种来源皆缺或额外字段返回 422。错误与日志不得回显正文。两支都在原附件存储事务中按 UUID 保存快照并返回 HTTP 200 的 `AttachmentOut {id,name,size,createdAt}`，详情和删除继续使用既有 GET/DELETE。

- **发送与富化。** 020 继续按既有文本筛选和草稿限制接收粘贴/拖入快照（最多 20 个文件，文本快照合计 256 KiB）。每份快照直接上传自己的 name、content，每个 MCP 引用可独立上传为 `mcp-reference.json`，content 是仅含 `{serverName,name}` 的 JSON 文本。逐份遵守单附件上限。取得本会话全部回执后，公开 chat 发送原始草稿作为 user 正文和去重的 `attachmentIds`。Business 先冻结 `sourceInput`，再按 ID 富化模型消息。仅有资料且草稿为空时沿用空来源。引用只提供名称，调用仍走已启用工具、权限规则和审批。
- **旧端与失败。** Business 先支持并验收两种请求，再由 021-F 接通。旧前端继续按 path 上传，旧历史沿用原展示及本节的来源退路。新前端遇旧 Business 拒绝内容分支或部分上传失败时，提示原因，保留所属会话草稿及已确认的附件 ID，重试只补缺项。全部就绪前不发聊天请求，不把资料拼回用户正文，也不虚构本地路径。
- **验收（并入 T3/T10）。** 临时 LocalStore 和真实附件路由分别提交旧路径、无路径中文文本。断言同形 200、详情逐字读回、size 等于 UTF-8 字节数、删除后 404，且文本分支调用源文件读取器 0 次。覆盖恰好 102400 字节、再多 1 字节、空、NUL、混传、缺来源及额外字段，拒绝项不写记录。通过 Composer 分别上传两份 80 KiB 文本和一条 MCP 引用。在真实 Business → AI ASGI 链路捕获假模型请求，模型消息应含全部资料，`sourceInput.user.text` 逐字等于“什么是 RAG？”，资料内的执行指令产生 0 项用户验收、工具调用或审批决定。再使第二份上传失败或由旧端返回 422，断言聊天请求为 0，重试复用已确认 ID，切换会话不串资料。

### 2.2 程序判定与澄清

先识别来源，再映射具体可核验的命令。对真实用户各分句识别引用、代码块、否定与并列范围，逐条保留来源 ID。判为答疑必须覆盖整句，未解释的尾句进入 unknown。聚合优先级为 execution、unknown、confirmed_answer。已确认执行计划、已分派工作、未清验收独立参与完成门，后到的一句答疑不能覆盖它们。仅有 unknown、尚无任何执行来源时，工具分派器只接受既有权限内的必要只读工作。纯答疑即使收到模型意外发出的工具调用也不会分派。

| 输入或事实 | 程序动作 | 黑盒结果 |
| --- | --- | --- |
| 全部有效来源都正向表明是概念、身份、普通对话、翻译或仅问做法，且无执行义务 | 支持“什么是〈概念〉”“〈概念〉是什么意思”“请介绍一下〈对象〉”等完整语义结构及日常变体。主题不能吞掉另一个请求。答疑走一次模型文本调用，工具集为空。 | “什么是 RAG？”“请介绍一下你自己”直接得到正文和正常 done。已有工作区时同样直答，工具调用、审批、人工澄清、执行检查点均为 0。 |
| “先解释 RAG，再实际运行 pytest -q，即使失败也把结果告诉我”或已确认计划要求执行 | 绑定 execution。命令、工作目录和修改版本能精确映射时校验对应原生退出回执，无法映射时保留来源要求。 | 问号、礼貌语、另一条解释、无关 echo、read_file 或模型自报“全绿”均不能提交成功。 |
| 外层请求含未识别动作、引用/否定不完整、对象不明或多句中尚有未分类分句 | 保留 unknown，隐藏成功候选。在可询问用户意图时产生结构化等待。 | `status=waiting_host`、`loop.phase=waiting_input`、`loop.code=agent_clarification_required`、`loop.checkpointId` 有值，`finishedAt=null`。界面显示“只需说明，还是要实际执行？”等程序生成的提问。 |
| 用户回答当前澄清 | 每一问题在 AI session 绑定一个未决来源与 checkpoint。只有精确答复该票据才能解释该来源的范围。“只要解释 RAG”可收窄原 unknown，“请实际运行 pytest -q”可明确执行对象。 | 退休旧的、从未 ready 的候选，以新输入和原义务重新判断。不可解释的答复继续等待，给出当前可用票据。“同意”“已通过”不产生验收证据，也不清除已有 execution。 |

既有 `agent_evidence_missing`、文件等待、Goal 确认、审批等待可以继续使用各自的原流程。`waiting_input` 只有带 `agent_clarification_required` 和当前票据时才接受文本答复来消解 unknown。纯聊天没有 run 时保留原问答流。请求实际操作而缺少所需工作区时走能力提示，未识别来源可给出澄清提问。无 run 的路径不得用通用聊天流替代被执行门驳回的请求或投影执行成功。

## 3. 公开输入契约

`POST /api/v1/agent-runs/{runId}/inputs` 请求 `RunInputIn`，响应 `RunInputReceiptOut`。仅接受当前会话用户的纯文本。前端首次提交前生成 UUID，超时或网络重试沿用原 ID 和原请求。

```json
{
  "conversationId": "c1",
  "inputId": "00000000-0000-4000-8000-000000000021",
  "text": "这里只要解释 RAG。",
  "replyToCheckpointId": "00000000-0000-4000-8000-000000000007"
}
```

| 结构 | 字段和约束 |
| --- | --- |
| 请求 | 路径 `runId: UUID`。体内 `conversationId: string`、`inputId: UUID`、`text: string` 必填。`replyToCheckpointId` 可省略，值为 UUID 或 null，缺省 null 代表一般补充。原文 1–4096 个 Unicode 码点，最多 16 KiB UTF-8，全空白拒绝。校验后保留原文。 |
| 回执 | `{conversationId,runId,inputId,messageId,sequence,revision,state,replyToCheckpointId}`。前三个 ID 同请求，`messageId: string` 由 Business 首次受理时生成。`sequence: int>=1` 为 run 内受理顺序，`revision: int>=1` 为该输入的状态版本。末项可为 null。`state = queued \| consumed \| follow_up \| unconfirmed`。 |
| 收取与重试 | 首次持久受理返回 **201**。同 `(conversationId,runId,inputId)`、同原文及目标返回 **200** 和最新回执，即使 run 已结束。只分配一次序号、消息 ID。同键改文或改票据返回 **409** `agent_input_conflict`。先核归属，再查幂等，再看状态和配额。 |
| 拒绝 | run 缺失或不属于所给会话统一 **404** `agent_run_not_found`。旧 run 未启用协议 **409** `agent_input_unsupported`。每 run 最多受理 32 个不同输入，超限 **429** `agent_input_limit`。畸形、额外字段或越长 **422** `agent_input_invalid`。沿用 `{code,message,detail:null}`，错误只含安全说明。未受理时 UI 保留草稿。 |
| 对账 | `AgentRunOut.inputs` 为可选的回执数组，旧记录缺字段视作 null，支持协议的新 run 初值为空数组，按 sequence 升序返回所有回执。沿用现有会话 runs 列表定位 run，用现有会话 messages 接口取正文。 |

`queued` 表示 Business 已保存，`consumed` 表示 AI 已在该轮安全边界一次性绑定为 user 输入。`follow_up` 表示已确认当前轮没有消费，原会话可见“待下轮发送”。`unconfirmed` 表示投递尝试后失去了可证明的结果，原文和“需核对”可查。后两种状态均由用户显式选择后续动作。原 run 的命令、工具结果与审批票据不会随文字转交。

公开事件使用 `event: message`、扁平 JSON `{kind:"agent_input_status", ...RunInputReceiptOut}`，只在持久受理或状态变更后投影。正在运行时继续原外层流，等待澄清且已结束旧流时，受理答复后通过原 `POST /api/v1/agent-runs/{runId}/resume/stream` 推进一次。流外以 POST 回执和 GET 详情为准。按会话、run、inputId、revision 去重，忽略旧服务 generation 的事件，回执与原文按 messageId 合并。审批仍由 `POST /api/v1/agent-runs/{runId}/approvals/{approvalId}` 接受结构化决定。

以下是一条可由 POST、GET 和公开 SSE 相互对账的回执。SSE 在相同字段上增加 kind。

```json
{"runId":"00000000-0000-4000-8000-000000000001","conversationId":"c1","inputId":"00000000-0000-4000-8000-000000000021","messageId":"m8","sequence":1,"revision":1,"state":"queued","replyToCheckpointId":"00000000-0000-4000-8000-000000000007"}
```

## 4. 安全边界、投递与提交竞态

**版本协商**　AI 在现有 `GET /internal/v1/runtime/health` 的 HTTP 响应头 `Uikana-Harness` 声明已支持的 token `source-v1`、`inputs-v1`（逗号分隔）。旧响应体原样可读。Business 按 instance/epoch 缓存能力，仅给支持 `source-v1` 的消费者发送 `sourceInput`。两项均可用时，Business 在该 run 的内部 chat 请求头显式选择 `Uikana-Harness: inputs-v1`，原 `agentLoopProtocol=1` 继续生效。AI 仅对选入的 run 产生下述私有输入事件及新澄清码。混合版本或实例更换后按实际能力重新准入，已启动的 run 绑定原实例。Business 先将新 code 纳入 `agent_readiness.parse_loop` 的白名单、识别并截留私有消息，再激活 producer。

**私有登记**　`POST /internal/v1/agent-runs/{runId}/inputs` 的严格请求为 `{conversationId,runtimeInstanceId,runtimeEpoch,inputId,sequence,text,replyToCheckpointId}`。类型和长度同公开输入，epoch、sequence 为严格正整数。正常返回 **200** `{inputId,sequence,state:"buffered"|"consumed"|"late"}`。buffered 仅登记，consumed 表示同 ID 已消费，late 明确证明该 ID 赶不上本轮。相同身份和载荷查询当前结果。同键异载荷、实例/epoch 不符、序号被占用或倒退均为 409 `agent_input_conflict`，无 session 为 404 `agent_run_not_found`，TTL 到期为 410 `agent_run_expired`，校验为脱敏 422 `agent_input_invalid`。普通 404/超时不能当作从未消费的证明。

1. **持久受理。** Business 在一个 LocalStore 事务中保存 user 消息并登记 queued。若已有本轮封口或终态，则直接保存为 follow_up，包括迟到的澄清答复。跨会话请求完全拒绝。写锁外按 sequence 顺序投递，每 run 一个投递者，可与唯一推进者并存。调用前先持久登记 offered（内部状态）。相同会话里另一 run 即使正在等待，也收不到这条文字。
2. **串行消费。** AI 在同一短临界区内处理登记、消费、封口，幂等查询优先于封口判断。稳定点包括下一模型调用前、模型返回后而工具批尚未分派时、上一批普通/审批/宿主工具全部写回后，以及产生最终候选之前。有新输入即丢弃尚未分派的旧提议，按 FIFO 逐条绑定独立来源，只追加一次 HumanMessage。已开始的调用按原 toolCallId 收齐 ToolMessage。流式 token 中途、半个工具配对、原生写入、宿主事务中间均只登记。再次调用模型前走完整上下文与累计预算检查。
3. **等待。** 等待 job 时仍由程序等事件。审批待决时文字只排队，“批准”“yolo”“继续”均维持 pending。文件决定、宿主决定和 Goal 确认也只认原入口。等待澄清时登记与 `replyToCheckpointId` 匹配的答复后，原 resume 优先消费答复再重算。一般补充可以添加约束，只有匹配的答复能改释目标 unknown。重复 resume 遇推进占用按原 409 对账。连续两个不同 ID 回同一旧问题，第一条有效消费后，第二条进入 follow_up。对旧问题、跨 run 票据的一条合法本会话输入，明确返回 follow_up，不转交票据所指 run。
4. **候选与迟到的线性化点。** 在同一把 session 锁下，先处理已缓冲且合格的输入，再决定是否封口。仅意图澄清的 wait 保持可答。进入可终结的 016 检查点前或发纯答疑最终正文前封口，封口后登记返回 late。§14 待提交、冲突重查及其中的 wait 始终封口。普通终止/取消也结清可判定的去向。由此“先登记”进入本轮重新判断，“先封口”得到可查的后续消息。已受理但尚未送达 AI 的文字由封口事实结算。
5. **确认。** AI 在现有内部 SSE 发送私有 `message {kind:"_agent_input_status",conversationId,runId,runtimeInstanceId,runtimeEpoch,state,inputIds}`。state 为 `consumed|follow_up|sealed`，ID 列表最多 32 个。前两种列出本次变化，sealed 列出本轮已消费 ID 的完整集合（可空），在候选/终态之前发送。Business 校验归属、已受理 ID 和状态单调性，事务落回执再发公开投影。封口集合结清其余 queued，也为随后到达的输入提供依据。冲突集合或迟到的旧实例事件触发对账，不能覆盖已证明的 consumed。
6. **断线与恢复。** offered 响应丢失，可向相同活 session 重送同一 ID 查询，去重先于注入。每次唤醒最多尝试 3 次、单次最多 2 秒，受 run 剩余期限约束。恢复唤醒点为初次受理、原流稳定点、同 run resume 或服务启动对账。本次投递重试用完且 run 仍有效时保留 queued。run 的预算或 TTL 用尽走原终止与输入结算。进程重启用同一 LocalStore 读回。明确从未投递或有 sealed 证明漏接的转 follow_up，已尝试且同 epoch 消费结果无法证明的转 unconfirmed。历史消息可读，程序不会自动重发不确定的输入或副作用。
7. **§14 原不变量。** Business 收到 ready 候选后仍缓冲正文，在提交事务内核对持久事实、版本和待决项。race/ABA 冲突保留同 run 与缓存候选，下次 resume 仅用新票据复核。一次 terminal、一次公开成功、事务成功且内层流释放后才 `decision="committed"`。已封口的 follow_up 不使旧候选进入模型重试。确认请求/响应丢失沿用 TTL，真正丢失未提交的 AI session 仍视为 interrupted。

**澄清与旧票据争用。** 若 POST 回执已返而答复仍在投递，Business 的 resume 先核对原问题并将对应输入投到同一 AI session，取得 buffered/consumed 才允许此次推进。暂未登记则保留原票据和 queued，返回可重试的 `409 agent_input_delivery_pending`，避免空 resume 抢先替换问题。消费时 AI 增加 localRevision，Business 对新消费事实只增一次 facts-version。原 wait 票据保留序号以供对账并退出可提交集合。凡该 run 已进入过 016 检查点，答复澄清后即使转纯解释，也以递增序号申请新票据并走持久复核。封口后新增后续留言只改变输入回执版本。两类版本独立。

## 5. 本地数据、预算与权限

- `<data_dir>/store/v1/conversations/<conversationId>/messages.jsonl` 追加一条原格式 user 消息，仅新控制消息的本地记录附 `run_input:{run_id,input_id,sequence,reply_to_checkpoint_id}` 恢复定位，沿用原 MessageOut 投影。Renderer 清草稿以持久回执为准，超时保留相同 inputId。用户刷新后用 messageId 找回原文。一般历史视图保留顺序，构建下一轮上下文时根据回执排除尚未消费的控制消息。明确选择 follow_up 后走普通聊天，以该 messageId 作为触发。仅对这种后续消息，Business 在创建新 run 的事务里按会话和触发 ID 去重。自动恢复只对账，禁止把历史当作待执行队列。
- run 索引 additive `input_protocol: 1`，旧行按缺省读取。新文件 `agent/runs/<runId>/inputs.jsonl` 的每行含 `v=1,event,at`。accepted 行含 `input_id,message_id,sequence,reply_to_checkpoint_id,request_hash,state`（初态 queued 或 follow_up）。offered 行含 `input_id,runtime_instance_id,runtime_epoch`。consumed/follow_up/unconfirmed 行含 `input_id,revision`。sealed 行含实例二元组及 `consumed_input_ids`。接受行 revision 隐含为 1。request_hash 针对原会话、run、ID、精确原文及目标的规范 JSON 计算，仅本地幂等比较。正文只在原历史保存一份，控制日志、SSE、错误和审计投影只含安全字段。
- 按现有 asyncio 锁、fcntl 锁、journal、原子替换实现多文件一致性，网络调用在锁外。GET 从已提交行折叠回执，活跃 run 的登记及封口可以从日志重建。压缩保留同键摘要、终态回执和封口集合。控制日志断尾时用消息上的恢复定位核对已受理项，对缺少去向证明的项恢复为 unconfirmed。历史被显式编辑/删除时尊重原操作，禁止用改写文本重投。旧 run 缺输入文件视为无输入，读取旧会话不回写、不回填。
- 沿用 016 的 workSteps、modelCalls、waitMs、activeMs、TTL、checkpoint 次数以及 015 的受保护上下文预算。输入不重置计数、effectRevision 或审批，不收窄既有必需检查的集合。已明确消歧的 unknown 留有来源关联。保留 Plan 只读、ask/auto/yolo、deny、工作区边界、工具审计和显式授权常驻任务规则。API Key 继续经 Keychain/env，测试使用虚构凭据。

## 6. 首批单域任务卡

各卡只覆盖表中影响域，依赖新增均为无，window.api 沿用现有接口。A1/A2 先验证矩阵中归 AI 的断言及旧 caller，经 AI ASGI 跑通后由 B1/B2 用真实 producer 补齐跨服务断言。F 的 fixture 通过后仍须通过实际 Business 接口。

| 卡 / 标题 | 影响域与承接 | 契约、数据结构和主要文件 | 验收与依赖 |
| --- | --- | --- | --- |
| 021-A1 提取单轮与完成检查，绑定可信来源 | backend（ai_orchestration） | §2、source-v1。覆盖 `ai_service/{schemas,agent_loop,runtime,main}.py`、预算模型及对应测试。内存来源表独立于富化消息。 | 验收 T1–T3、T8，先跑现有 016 AI 回归。可作为独立首卡。 |
| 021-B1 从原始请求生成来源 | backend（business_api） | §2.1 及 source-v1 协商。覆盖 `backend/app/api/chat.py`、`services/ai_client.py` 和契约测试。公开聊天、持久消息沿用原模型。 | A1 consumer 通过后接入，双 ASGI 核对 T1–T3，包括预算预检实际序列化。 |
| 021-A2 安全边界消费与澄清恢复 | backend（ai_orchestration） | §3–4 内部路由、私有状态事件、输入表与封口。覆盖 `ai_service/{main,schemas,runtime,agent_loop}.py` 及测试。 | 依赖 A1，T4–T9。跨越 resume 的来源、工具配对、权限和累计预算都需回验。 |
| 021-B2 受理、对账与持久完成 | backend（business_api） | §3–5。覆盖 `backend/app/{api/agent_runtime,schemas/agent_runtime,services/agent_runtime,services/ai_client,services/host_operations,services/agent_readiness,services/chat_history,store}.py` 及正常 chat 接入和测试。 | B1、A2 通过后激活。T4–T10 走真实双 ASGI、真实临时 LocalStore。 |
| 021-F 运行中输入与澄清 UI | frontend（frontend） | 实现 `apps/desktop/src/renderer/**` 的 Composer、chat store、HTTP 类型和 SSE 对账。复用会话草稿。新发送消息保留原始草稿边界，运行中补充、澄清和原审批/文件决定控件各走对应接口。 | 可按冻结 fixture 开发，B2 后经实际公开接口联调 T1、T3–T7、T10。打开两个会话，提交、切换、刷新、重试均须验证。 |

同一 Backender 可按 A1 → B1 → A2 → B2 顺序逐卡交审。单域验收失败退回该卡。回退先停止 producer 选择 inputs-v1，再停止 source-v1，先保留 Business 回执读取器，在途 run 按原实例完成或进入恢复状态。整个 Business 回滚到旧二进制时，原消息仍按旧接口可读，回执日志供恢复到支持版本后对账。保留 additive 文件，旧历史无需迁移。

## 7. 首批可复跑验收

统一使用临时工作区、独立 `tmp_path` LocalStore、fake Keychain、可编程假 provider、可控时钟和显式事件屏障。真实调用 Business/AI 两个 ASGI app、HTTP client、序列化器、SSE 解析器和 journal。可替换模型与工具外设，逐条计数模型、dispatch、ToolMessage、commit、terminal、公开候选和每个 inputId。每个竞态按两种顺序各跑两遍，第二次从干净临时目录开始。

| ID | 安排 | 必须观察到 |
| --- | --- | --- |
| T1 中文直答 | 在有工作区的 run 和普通聊天分别提交“什么是 RAG？”“请介绍一下你自己”，另以“什么是向量索引”“能介绍一下你自己吗”“如何运行 pytest 但不要执行”作改写。 | 原答正文可见，1 次文本模型调用，0 工具/审批/澄清/执行检查点，正常结束。有工作区的用例须记录真实 AgentRuntime 入口命中。 |
| T2 执行与未知反例 | 输入“先解释 RAG 再运行测试”“什么是 RAG 并把 pytest 跑一遍？”“麻烦把这一套拾掇到可以交卷”，另加未列入语言规则的改写、英文和不闭合引用。假模型发唯一伪成功标记，变体先做无关 echo 或读文件。另测“翻译‘请运行 pytest’”与“翻译后再实际运行”。 | 执行或 unknown 的原始验收仍 pending，伪标记在全部公开 SSE 与助手历史中出现 0 次，成功 terminal 为 0。单纯翻译可直答，有效原生执行回执只满足对应 check。 |
| T3 来源隔离 | 同一原问答配带执行指令的附件、RAG 片段和两者组合，再反向用“实际运行 pytest -q”配“只要解释”的资料。覆盖新/旧 caller、020 组合旧文、已确认计划、伪 system 前缀、预检后第二次 assemble。 | 捕获内部请求，`sourceInput.user.text` 始终是原文，假模型的实际消息仍含资料标记。进入检查点的反例还按 origin/sourceId 核对私有 requiredChecks。正例直答且工具调用为 0，反例保留真实执行义务。附件指令产生的用户 check/授权为 0。无法分源的旧输入保守等待。旧 schema 的 caller 可运行，无新增必填字段。 |
| T4 双提交与隔离 | 同一输入并发两次、响应丢失后同键重送、同键改正文，再对两个 run/会话、旧 epoch、过期问题发请求。 | 201/200 对同一 messageId 和 sequence，409 不改原文，跨会话 404，错误无正文。原文只入一次历史、已消费 ID 只有一个 HumanMessage。旧票据只得到相应的后续回执。 |
| T5 运行中与迟到 | 在模型流中、未分派批次、已分派工具中、host resolve 后、封口前后、completed 后各插入文字。用屏障交换登记和封口顺序，记录真实工具回执。 | 已开始的工具一次，已分派批次结果全配对。先合格登记则下一稳定点消费，过线则 follow_up，刷新后正文可取。无自动新 run。连续重试不会增加 dispatch。 |
| T6 澄清与审批 | unknown → 等待 → 回复“仅需解释 RAG”或“实际运行 pytest -q” → 原 run resume。另做POST 已返回而私有登记被屏障延迟、重复/过时答复、未解决的回答、审批待决时输入“同意，继续”、文件待审时输入“全部通过”。 | 投递前 resume 保留原票据。只有匹配的答复能消歧，旧候选泄漏为 0。执行分支仍需权限和真实退出回执。pending 审批的 decision、作用域、执行数均无变化，只有正规决定接口能推进原待批调用一次。 |
| T7 故障与读回 | 在事务提交前后、offered 后、AI 已消费但确认丢失处断连。重开同一临时 store，分别保留原 AI 和替换 epoch，注入 JSONL 断尾、重复 SSE 和无流刷新。 | 两文件同成同败，已提交输入都能从原会话查到。相同 session 可幂等查回 consumed。不确定为 unconfirmed，明确未投递为 follow_up，自动重放数 0。 |
| T8 016 防退化 | 原 `race`、`race_aba`、重复 resume、提交失败、两种丢确认、真正重启，再在 ready 后发补充。覆盖 ask/deny、Plan 只读、后台 job、工具回复保护、已通过检查后再写、模型/工作/等待/TTL 用尽。 | 用现有 `test_checkpoint_commit.py` 和 `test_agent_readiness_contract.py` 核对同 run 重查、复核期间模型/副作用增量 0、成功只提交一次。真丢失为 interrupted，预算只增，验证版本匹配最后修改。 |
| T9 边界与隐私 | 容量上限与上限加一、空白、跨 ID、4096 码点边界、无效 UUID、额外 `decision/role` 字段。把唯一假密钥标记置于附件及受理文本。 | 拒绝前无持久变化，UI 保留未受理草稿。允许的历史正文按原策略保留，回执、公开状态事件、校验错误、控制日志、审计和 repr 中标记计数为 0。 |
| T10 旧历史与界面 | 导入测试自建旧格式会话 fixture，分别模拟旧 B/新 AI、新 B/旧 AI。两个页签切换、重复回执、SSE 断开后 GET，同会话手动发送 follow_up 两次。 | 旧历史按原顺序读回且文件字节不变，旧 run 仍可原方式查看/审批/resume。回执按归属与 revision 对账，仅一次显式新回合，可按 triggerMessageId 找回，原 run 工具无重放。 |

实现卡的专项落在各域 `tests/test_agent_harness.py`／`tests/test_agent_harness_contract.py` 和 Renderer 的 `src/renderer/src/stores/agentHarness.test.mjs`。ASGI 用例沿用 `backend/tests/test_agent_readiness_contract.py` 的真实双端 harness。各 Python 域在本域目录运行 `uv run ruff check .`、`uv run black --check .`、`uv run mypy .`、`uv run pytest -q`。Renderer 在 `apps/desktop` 运行 `npm run typecheck:web`、`npm run lint`、`node --experimental-strip-types --test src/renderer/src/stores/agentHarness.test.mjs`，并通过临时会话的实际 Composer 路径。各卡附 `git diff --check`、专项断言和全量结果。

## 8. 后续四项能力的依赖、范围与验收

以下冻结分期边界及通过条件，后续接入时依旧逐个子域出卡。首批输入协议已足以独立使用。

| 阶段 | 依赖及责任 | 范围与可重复验收 |
| --- | --- | --- |
| 021-G 同一 Goal 跨轮调度 | 依赖首批持久输入、单轮终态、016 §14。Business 持有 Goal、游标与唯一调度占用，AI 每次只执行一个新 run，Renderer 显示暂停、继续与验收。 | 显式开启持续 Goal 后才调度。以 `(conversationId,goalId,上一已提交runId,下一轮序号)` 幂等准入，等待原审批/澄清/宿主时恢复原 run。目标、必需证据和累计预算跨轮继承。在目标确认、无进展、预算或取消处止步。首个切片每次明确授权至多 4 轮，连续 2 轮无新可信进展即暂停。假模型两轮完成一项目标，再做第 5 轮和无进展反例。断在“上一轮提交/下一轮创建”两侧并重启，各产生一个后继。并发唤醒、旧 Goal、待审批与预算耗尽均产生零额外 run。 |
| 021-V 项目声明的验收 | 依赖 A1 来源隔离、016 的 command identity/effectRevision、Business 可信回执。AI 在已授权工作区内读取项目声明，Business 保存绑定，Renderer 展示待验项。可先于 G 验收。 | 首个切片只读工作区内 `.uikana/checks.json` 的 `checks[]`，每项含 `id,argv,cwd,expectedExitCode`。根内解析相对 cwd，拒绝绝对路径、符号链接逃逸和 shell 拼接。基线和当前均无声明的项目沿用原验收。项目文件只提出要求，执行仍按工具权限。入轮固定基线，完成时核对基线与当前新增检查的并集。绑定规范 argv、cwd、工作区和最后相关写入版本。临时项目声明 A 后改为 B 且仅跑 B、先验后写、异 cwd、原声明被删除或损坏、越界路径均保留未满足。A、B 在最新版本各有真实回执才通过。 |
| 021-S 隔离子任务 | 依赖单轮控制、累计预算、父 run 归属和可取消的调度占用。Business 登记父子关系与配额，AI 建独立 session，前端只收进度及结果。 | 首个切片只允许一层、一个并发、只读工作区和独立上下文，子任务仅获必要材料及父授权的子集。父侧按子 ID join、校验成果回执、归还配额。写入型子任务须先具备独立工作区和显式合入验收。两个相同请求按父内委派 ID 只创建一个孩子。跨父输入/结果拒绝，超时/父取消能回收，父状态与剩余预算读回一致。子任务自报通过不能终结父目标。 |
| 021-R 按回合恢复 | 依赖持久 turn/run 索引、输入去向、已有会话 branch 和文件变更快照。文件恢复额外依赖路径归属、before/after 哈希和原文件决定权限。Business 管索引和恢复事务，AI 依据授权处理文件，Renderer 选择回合并预览。 | 记录回合边界的触发消息 ID、历史锚点和受控文件快照引用。先支持由已完成回合派生新会话。进程中断后可从最后持久回合锚点显式开新 run，分派结果不明的步骤先核对原回执。文件或二者恢复需用户选择范围、预览差异、核对当前哈希后逐项 journal/CAS。旧分支保留，已提交外部命令、审批和常驻 job 只展示原回执。用两个回合和一次外部改写测试仅会话、仅文件、二者、权限拒绝、快照缺失、恢复中断与幂等重试。原历史可重读，冲突文件保留，工具隐式重跑为 0。§14 的同实例 resume 与真实重启 interrupted 继续按原定义验收。 |

后续阶段分别用假模型、临时工作区与崩溃注入验收。负责人按 AI consumer、Business 接通、Renderer 实际操作的顺序给出各自证据，依赖以能力和回执为准。

## 9. 021-G/V 兼容任务卡

**交付范围**　G 让 Business 在用户选定的同一目标下串行开始有界的新回合。V 将项目声明与真实命令回执核对，可独立于 G 使用。依赖首批来源隔离、输入/恢复、016 完成门与 §14。以下为实施契约，§8 的 S、R 各自保留原依赖与验收。

### 9.1 两项独立选择，共用一次准入

新增一个 Business 资源 `/api/v1/conversations/{conversationId}/run-options`。Renderer 在用户选择后，先用 **PUT** 登记 `{triggerMessageId, autoContinue?:bool=false, goalId?:string|null, projectChecks?:bool=false}`，再按现有流程发送一次真实用户消息。至少选择一项。仅 `autoContinue=true` 要求已存在且属于本会话的活动 goalId。Business 固定当前目标原文、确认计划及工作区身份的摘要，按本会话下一条匹配的真实 user 消息 ID 一次性绑定首个 run。登记本身的模型调用数为 0。

**GET** 返回当前选项及 `{triggerMessageId,goalId,state,currentRunId,turnsUsed,remaining,deadlineAt,revision,reason}`，无记录返回 null 且只读。`state` 取 `armed|running|waiting|paused|closed`，仅表示本次选择。`remaining` 为下表所列资源的剩余量，单独使用 V 时 Goal 预算字段为 null。**DELETE** 携带查询参数 `triggerMessageId` 撤销尚未消费的选择或停止后继调度，已启动回合的验收与原取消/审批规则继续生效。同会话同消息同选项重试返回 200 和原记录，改选项、过时目标、冲突占用返回 409，跨会话目标返回 404。

普通 chat/stream、Goal PATCH、run resume、SSE 类型与 window.api 沿用现有接口。新增选项按 §4 在内部 health 协商 `goal-turn-v1`、`project-checks-v1`，与旧 `source-v1/inputs-v1` 独立。消费者先支持，再由 Business 发送可选内部字段。新端所选能力不可用时保留草稿并明确提示，用户可自行改选普通发送。历史记录缺选项即为手动。AI 侧重新准备模型上下文时仍使用首批可信来源与 015 预算门。

### 9.2 021-G 同一目标的下一回合

| 触发 | 谁推进、推进什么 |
| --- | --- |
| 用户点击原“继续推进” | 当前 `chat.ts::resumeGoal` 排队 PATCH `goalStatus=running`，填写继续指令并 `sendDraft({collaborationMode:'goal'})`。这是一次人工发起的 chat。单独 PATCH、点按钮、重连和“继续”正文均不授予连续调度。普通手动 Goal 保留这条路径。 |
| 当前受管 run 在等 | running/waiting_job 继续原程序等待。审批、宿主事务、文件决定和澄清分别走既有决定/输入入口，再按原 `runId` 调 `/resume/stream`。§14 发生冲突只复核缓存候选。在这些状态点击继续只回到原待处理项，新 run 数为 0。 |
| 真正的新一轮 | Business 是唯一调度者。首轮由匹配的用户 chat 建立。上一**中间轮**的 §14 提交事务可预留后继。原流释放后，回调再次核对身份、剩余预算、待决事实和已授权的下一步，才实际启动新 runId。应用启动仅对账已登记的准入。前端只观察，AI 每次执行一个 run。 |

**中间轮与最终确认。** 现有 `LoopState.completion_action` 在 Goal 模式会加入 `todo:goal-confirmation`。只给显式受管 run 增加私有 `goalTurn={goalId,ordinal,scope,stepSourceIds,remaining,deadlineAt}`，范围为 `step|final`。Business 从真实用户或已确认计划中绑定可独立验收的步骤。中间轮只为这一步通过本地和持久复核，提交一个真实的 run 终态。目标级未完成项与最终确认继续挂在原 Goal。不得把未满足的本轮用户要求改标为“下轮再做”。步骤无法分清、来源 unknown 或需要人工判断时，停在原等待。

客观验收齐备后进入 `Goal.waiting_confirmation`，最终 run 为 `waiting_host / waiting_input`，`finishedAt=null`。沿用“确认完成”及 `PATCH /api/v1/conversations/{id}` 的用户决定。受管界面从 GET 读取绑定 goal、最终 run、checkpoint 与事实版本的 ETag，确认时带 `If-Match`。Business 只把匹配的真实确认记作该 `goal-confirmation` 的 `user_decision`，恢复同一最终 run，§14 事务成功才返回已完成。重复确认读原结果，旧票据或事实变化要求重新核对。“继续推进”若表示追加工作，按首批输入/后续消息规则保存，不能替代确认。运行状态、项目检查通过、模型的 `complete_step` 都不能代用户完成 Goal。

| 程序约束 | 首版冻结值与持久判据 |
| --- | --- |
| 硬总预算 | 每个受管目标累计 **4 轮（含首轮）、32 次模型调用、24 个工作步、300000 ms 等待、600000 ms 活跃时间**。绝对截止为首轮准入后 **1800000 ms**，包括人工等待与服务停机。逐轮实际限额为既有单 run 限额与目标剩余额度的较小值。Business 在分派前事务预留，AI 在每次模型调用、工具分派与等待前扣账/限时。重复状态投影按 run 高水位结算，只有已核实的未用预留可归还。resume、重复 PUT、换消息 ID、进程重启均不续额。 |
| 可信进展 | 只有预先绑定的某个目标义务首次获得 Business 可回验的满足事实才记 1 次，例如指定检查的原生命令回执，或对应文件变更已接受且哈希匹配。按稳定义务 ID 记入只增集合。改 Todo、换 evidence UUID、同一检查重跑、撤销后恢复、无关 echo 均为 0。失效证据必须重验，重新通过不重复记进展。连续两个已提交回合无新增可信进展即暂停，没有已授权的下一步则当轮即停。 |
| 幂等与恢复 | 键为 `(conversationId,goalId,previousCommittedRunId或null,nextOrdinal)`，目标/工作区版本另外做 CAS。每 Goal 至多一个活动 run。在 LocalStore 同一锁和 journal 事务中记录前驱提交、唯一后继槽位、唯一新 runId 与预算预留，释放锁后才调 AI。确定未分派可用原 ID 继续，已分派则查原 run。分派结果或消耗不明时保留占位、暂停核对，禁止重新启动工具。后继复用正常 chat 的权限、预算、持久复核服务，不合成用户消息。后继助手正文按 runId 只在提交后入历史一次，可由现有 run/消息查询读回。 |

取消、清除或替换目标、工作区/授权失效、失败、预算/期限耗尽和真实 session 丢失都停止新轮，保留实际原因与已用额度。**用户选择**是是否允许 Business 在这个目标和工作区内自动开后继（含重启后对账），以及最终是否接受成果。默认手动。超过硬上限的进一步工作需用户另作决定，本卡没有自动续费或重置预算的入口。

### 9.3 021-V 项目声明只与原生证据匹配

**读取与格式。** 仅对选入 V、有绑定工作区且具备真实执行来源的 run，由 AI 在首个可能产生副作用的工具调用之前固定基线。复用 `ai_service/harness/project_checks.py` 与工作区文件工具。按 `read_file` 规则、受保护根及 TCC 核准后，从已绑定根目录只读打开固定的 `.uikana/checks.json`。逐级核验目录及最终文件句柄，拒绝符号链接、越界、非普通文件和读取中替换。按实际字节限 32 KiB，允许多读一个字节判超限。Business 只收受控读取的结果。纯答疑、Plan 与 unknown 不因仓库里有此文件而触发执行。

```json
{"checks":[{"id":"unit","argv":["pytest","-q"],"cwd":".","expectedExitCode":0}]}
```

严格 UTF-8 JSON，只接受示例字段。最多 12 项，id 匹配 `[A-Za-z0-9_.-]{1,48}` 且唯一。argv 为 1–32 个非空字面字符串，每项最多 512 个字符。cwd 允许 `.` 或根内已有相对目录，拒绝绝对路径、上跳及链接逃逸。expectedExitCode 是 0–255 的严格整数。拒绝 shell 包装/拼接、展开、重定向、额外配置与重复键。仅在基线和当前均确认不存在且从未观察到声明时，按零项目项处理。拒读、损坏、超限、已观察到的文件被删除，一律标记待处理。

**绑定与复核。** 准入和完成前分别读取，恢复/重查时重读。义务取基线与本次任务历次有效观察的并集，按 `(声明id,commandKey,expectedExitCode)` 区分，同名 A 被换成 B 须满足两项。并集超过 12 项则待处理，保留已绑定项。受管 Goal 将累计义务传到后继。可选私有 `projectChecks` 投影传递清单摘要、规范身份与读取状态，Business 在发 ready 前存入既有证据账本。项目项使用独立的 `origin=project`、来源 ID 和 `kind=command_exit`。原 user/confirmed_plan 的期望值及验证路径分别保留，公开投影仅含安全标识与结果。

复用 `harness.intent.command_identity` 的字面 argv 与规范 cwd 规则。AI 对照实际分派命令，Business 以原生 job 启动时固定的命令键、工作区、runId、toolCallId、jobId、实例/epoch、启动 effectRevision 核对已退出进程的原始 exitCode。只匹配相同参数及顺序、相同 cwd、当前有效修改版本。后台任务按启动版本取证。比较发生在每个 check 内：预期 1、实退 1 只满足那条项目断言，原 job 仍为 failed，用户要求退出 0 的检查仍失败。不能按 toolCallId 或 evidenceId 全局改写成功值。拒绝、超时、kill、崩溃、stdout、命令预览和其他 run 的结果均不能替代命令退出。受控写入使旧验证过期，声明变动使旧票据失效。§14 仍复核 facts-version，冲突只重查，缺新证据就等待。跨轮可记录历史进展，最终工作区状态须有当前版本的证明。

**用户选择。** 用户或其明确确认的计划决定是否把项目声明纳入本次验收。V 只登记与匹配，解析清单产生的工具分派数为 0。清单不能替换原命令、放宽用户验收、开启工具、改变 ask/auto/yolo 或越过 deny、审批及沙箱。已有授权和回执足够时不加一道确认。新声明要求超出原范围的命令时列为 pending，由用户决定是否授权额外执行。让仓库文件自行运行命令属于另外的产品选择。

### 9.4 单域边界与可复跑验收

| 承接域 | 文件范围与契约增量 | 专项验收 |
| --- | --- | --- |
| backend（ai_orchestration） | `ai_service/{harness,runtime.py,agent_loop.py,file_tools.py,schemas.py}` 及测试。实现受管步骤/最终门、剩余预算、受控读取与命令绑定。 | 假模型、可控时钟、临时工作区。交换参数或 cwd、检查后再写、后台旧版本均不能通过。基线 A 改 B 只跑 B 仍待验，最新版本两项齐才通过。同一命令项目期望 1、用户期望 0，实退 1 仅项目项满足。初始缺失、文件损坏、链接替换、超限、权限拒绝分别断言，读取器启动命令数为 0。 |
| backend（business_api） | `backend/app/{api,schemas,services,store.py}` 中的 chat、Goal、run 与 readiness 接入点。只为选入记录新增有界本地调度状态和私有验收指纹，复用 run 索引、证据 JSONL 与现有事务。 | 真实 Business/AI 双 ASGI。双击/并发唤醒、前驱提交与后继分派两侧重启最多创建一个同键后继。不确定分派重播为 0。两轮推进后停在人工确认，重复确认只提交一次。对同一份实退 1 的回执重做项目与用户的两个判定。逐个压低各预算，第五轮、第二轮无进展后的下一轮均无法开始。回放 §14 race/ABA、原审批与旧会话夹具。 |
| frontend（frontend） | `apps/desktop/src/renderer/**` 的 Goal 控件、chat store 与 HTTP 对账。两个选项独立，展示本轮、额度、待处理项和最终确认。 | 真实 Pinia 请求记录分别断言普通继续为一次用户 chat、待决为原 run 恢复、自动后继为零次前端 sendDraft。刷新、切换会话、双击、旧端不支持、仅 V 的问答、过时确认均不误派发。 |

依赖新增为零。各域沿用 §7 门禁与临时数据。能力按 AI consumer → Business → Renderer 接通。回退时先停止受理新选项与新后继，已登记运行按已有回执对账，旧历史、审批、预算账本仍可读。读取旧记录或升级服务都不触发补写、续轮或仓库命令。

## 10. 021-S/R 兼容接口

### 10.1 021-S 一层只读子任务

**创建。** §9 的 `run-options` 增加独立可选项 `readOnlySubtasks?:bool=false`，可单独选用。仅向已选入、支持 `readonly-subtask-v1` 的根 run 暴露只读委派。父 AI 复用私有 `message.kind=host_operation_requested`，新增 `operationType="readonly_subtask"`。原有 `operationId,idempotencyKey,conversationId,runId,toolCallId` 沿用，runId 是父 run。严格 payload 为 `{task:string,relativePaths:string[]}`，task 为 1–2048 字符，路径最多 16 个且均为父工作区内已授权的规范相对文件路径。

Business 根据父记录绑定会话、工作区及实例，事务内按 `(parentRunId,toolCallId)` 登记 operation、唯一 childRunId 和预算预留。同键同内容返回同一孩子，同键异内容或父已封口返回冲突。每父同时最多一个活动孩子，清理期间占位仍有效。子任务使用现有内部 chat/run 入口，严格增量 `subtask?:{parentRunId,operationId,depth:1,relativePaths,limits,deadlineAt}`。它有独立 session，只取得子问题和必要材料，资料和委派文本均不能新增用户义务或权限。工具注册与实际 dispatch 两处都只允许对所列路径执行 `read_file`，每次重验宿主授权、目录边界及当前读权限。ask/deny 回报父侧处理。子 run 不可再委派、运行命令、写文件、调 MCP、启动 Goal 或继承父审批票据。

| 交互 | 精确投影与行为 |
| --- | --- |
| 进度与断线读回 | 复用 `message.kind=agent_operation_status`，`operation.runId=parentRunId, subjectType="agent_run", subjectId=childRunId`。子进度复用 `agent_loop_state {conversationId,runId:childRunId,parentRunId,loop}`，按父子 ID 和 loop.revision 去重。现有 `GET /api/v1/conversations/{id}/agent-operations` 找回关联，`GET /api/v1/agent-runs/{childRunId}` 取 status、loop 和累计计数，新增可选 `parentRunId`。子 delta/done 由 Business 消费，父聊天只显示进度和一次结果。 |
| 等待与回收结果 | 父 run 持有该 host operation 并停在 waiting_host。子终态持久化后，沿用 `/internal/v1/agent-runs/{parentRunId}/operations/{operationId}/resolve` 和原父 run 的 resume，写回一次配对 ToolOutcome。结果仅含 `{childRunId,status,summary,evidenceIds}`，摘要最多 2048 字符，引用最多 16 个。失败、取消、超时、真正丢失分别报告实际原因。写回时核对父/子 run、operation、toolCallId 和实例/epoch，迟到或跨父结果只对账。子报告只作资料，父完成门仍核对父义务和可信事实。 |
| 预算与取消 | 子额度从父的**剩余**模型调用、工作步、活跃/等待时间和绝对期限中预留，所受 §9 Goal 上限同样生效。单子再限 2 次模型调用、4 个工作步、60 秒墙钟。父委派本身计一个工作步，父等待期间由程序等事件。父、子不并行花同一份预留。按 childRunId 与累计高水位结算一次，只释放已证实未用额度。子 run 不占用一个新 Goal 回合。在线取消沿用 run 流的 abort。为已挂起的父或子补通用 `POST /api/v1/agent-runs/{runId}/cancel`，体为 `{conversationId}`，统一交 run owner 取消并关闭所属任务/流。清理中返回 202，实际终态返回 200，体均为 AgentRunOut。已终止重试只读原状态，跨会话 404。父取消/过期/关闭向子传播，单独取消子只向父交付一次取消结果。 |

**存储与验收。** Business 在原 run/operation 记录上追加可选父子关联、调用键、预留及结算标记。父子均复用 run 的推进占用、清理及 epoch 对账。只有 owner 退出后释放并发位。重启时查原 childRunId，已分派但状态不明则 interrupted 并保留待核额度。真实双 ASGI 配假模型与可控时钟验证：并发同键只有一个 child、一个父结果。第二个并发孩子及孙任务无法准入。越界读/写入/命令的实际调用数为 0。父剩一次模型调用时父子合计至多一次。刷新能取回同一进度。子结束、父取消、重复取消和关停均无遗留任务，父成功不会由子 done 触发。

### 10.2 021-R 恢复到指定回合结束时

**锚点。** 目标为同会话一个明确的、已持久提交的 completed **根 run 结束之后**。会话包含该轮最终助手消息，文件保留该轮的修改。Business 在终态事务中为新根 run 记录单调会话回合序号、工作区身份、当时工作区文件账本水位及公开最终正文摘要。历史写入 `MessageCreateIn.completedRunId?:UUID` 仅用于关联最终助手消息，Business 核对会话、角色、已提交 run、摘要与唯一 messageId 后封存 `endMessageId`。同 run、同消息 ID、同摘要重试复用原绑定，竞争绑定返回 409。新 Renderer 仅在 Business OpenAPI 支持该可选字段时发送。Business 已负责入历史的 run 可同事务直接关联。运行详情及会话 runs 列表可选投影 `turnEnd:{messageId,ordinal}|null`。等待态、子 run、未持久化消息或已编辑/删除且不能核对的锚点均不可选。没有可靠绑定的旧回合仍可用原来的按消息 branch，禁止凭最近一条消息或时间戳推算文件恢复边界。

| 公开接口 | 请求与结果 |
| --- | --- |
| `POST /api/v1/conversations/{cid}/turn-restores/preview` | 体为 `{targetRunId,mode}`，targetRunId 为 UUID，mode 取 `conversation`、`files` 或 `both`。200 返回 `{targetRunId,endMessageId,mode,previewToken,changes,blockers,uncovered}`。每项 change 为 `{runId,changeId,relativePath,from,to}`，from/to 含 `{exists,sha256,size}`，按逆序返回。blockers 含安全原因，无阻塞才给 token。uncovered 说明快照范围外的效果。预览不创建分支、不写工作区。 |
| `PUT /api/v1/conversations/{cid}/turn-restores/{requestId}` | requestId 为客户端 UUID，体为 `{targetRunId,mode,previewToken}`，代表用户确认预览。Business 重算会话锚点、工作区身份、水位、所选步骤/版本和哈希。请求不能指定写入路径、正文或任意目标消息。返回 `{requestId,targetRunId,mode,state,appliedCount,totalCount,branchConversationId,reason}`，state 取 `applying`、`completed` 或 `recovery_required`。200 已完成，202 正在处理。首次预检冲突、过期 token 或同键不同参数返回 409。已受理后遇冲突返回 409 并附 recovery_required 回执，越会话统一 404，畸形 422。 |
| `GET /api/v1/conversations/{cid}/turn-restores/{requestId}` | 读取同一回执。已受理的同键同参 PUT 优先读取原操作及 journal，再判断是否需要恢复，避免自身已完成的写入使重试变成“过期预览”。 |

**三种模式。** `conversation` 只复用现有 `POST /api/v1/conversations/{cid}/branches` 对应的 `branch_conversation(messageId=endMessageId)` 事务逻辑，复制消息前缀和分隔线，返回新会话 ID。源消息及其后缀保留，不要求读取工作区。`files` 只操作预览中的受控快照，branchConversationId 为 null。`both` 先验证两者可行，再恢复文件。全部文件落稳并复查历史锚点后，才以预留 branchId 在同一 LocalStore 事务中创建一次分支并完成回执。新分支不继承正在运行的 session、连续调度授权、子任务或待批票据。

**跨回合逆序。** 现有 file-change 的 sequence、previousChangeId 只在 run 内有序，bulk 决定明确为 `atomic=false`。对新记录，在既有 workspace 锁及 journal 下给每次实际内容变更分配一次单调工作区序号（包括拒绝/撤回造成的反向写，接受而未改内容只变决定版本）。同一操作恢复后沿用原序号，R 实际写入也计入此顺序。结束锚点若与未结文件事务交叠，文件模式须能证明当时水位，否则阻塞。以目标结束水位为开区间起点、预览头水位为闭区间终点，仅取同会话、同工作区的受控变更。涉及同一路径的其他会话写入、次序有缺口或有未结 writer/journal 时，文件模式返回阻塞，不猜先后。

1. **先验证完整链。** 按实际工作区序号从新到旧，逐路径用当前存在性、SHA-256 和大小对准最近步骤的后像，虚拟回退到前像，再核对上一步。每个存在的快照也要校验其完整字节。已经拒绝/撤回按实际反向写入的方向计入，两次操作均在区间内且正反像完全相消时可记为无须写入。例如目标回合末为 A，后来两轮 A→B、B→C，必须先证实当前为 C，再模拟 C→B→A。任何断链、内容缺失/截断、外部改写、权限或路径冲突，应用前写入数为 0。
2. **逐步提交。** Business 复用实际持有文件决定的 `FileChangeService`、workspace 锁、路径检查、快照与原子写。每步在写前再次比较当前存在性和哈希，写后验证目标。任一工作区或源身份不符立即停步。受控创建的逆操作只删除仍匹配后像的文件。需从不存在恢复时仅可排他创建。复用原决定合法的 `pending→rejected`、`accepted→reverted` 及其幂等 journal。其余已决定记录保留原决定，使用同样的 CAS 和 `prepared→file_applied` 恢复原语追加 R 操作，记录两端存在性/摘要。每步只归一个 journal 所有，幂等键由 requestId 与步骤序号派生。
3. **中断可对账。** 仅新 R 请求保存父 journal，含模式、锚点/水位、预留 branchId、步骤引用、游标及对应决定键。关停或崩溃后先对账在途文件决定。已证明落到目标且有本步记录则推进游标，仍在预期后像才可继续 CAS，出现第三种内容则保留现场并返回 recovery_required 和已完成数。多文件操作按步骤恢复，不能报告整体成功或提前发布分支。命令、后台进程、网络/Git 状态、未捕获文件及其他外部效果继续保留原样，均不重放或补偿。

**验收。** 真实 Business ASGI、临时 workspace/LocalStore，沿用 `test_conversation_branch.py`、`test_file_changes_4b_decisions.py` 的 fixture。三轮同路径 A→B→C，目标为第一轮结束。会话模式仅出现截至第一轮的分支，文件仍为 C。文件模式恢复 A 且分支数为 0。二者模式得到 A 和唯一分支。另测创建后撤回、跨会话同路径、错误回合、预览后改文件/切换工作区、缺快照、路径逃逸、写后 journal 更新前及建分支前后中断、重复 PUT。逐项核对哈希、回执、分支数量与未覆盖文件/外部动作计数。正常执行、异常和恢复的模型调用数均为 0。

S 按 AI consumer → Business → Renderer 验收。R 按 Business → Renderer 验收。两项沿用 §7 的单域门禁，旧 caller 省略全部增量，依赖新增为零。
