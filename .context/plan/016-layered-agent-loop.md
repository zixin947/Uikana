# 016 分层 Agent Loop 与可信完成闭环

状态：PLAN_READY；仅文档，契约冻结。日期：2026-10-24。
实码基线：`8870d02`。关联：015 主计划、`015-closeout-tasks.md`。
初始015-C-A阻断及衔接见§7；最新实施状态以§13为准。
不以静态门禁或测试数量代替验收。

## 1. 已确认理解与非目标

- 用户已确认采用分层 Agent Loop，理解锁成立，无需重新需求问答。
- 单用户、本机 Electron → Business HTTP/SSE → AI；Business 独占业务 JSON/JSONL。
- 统一 normal、approval resume、host resume 的工具结果、状态和完成检查。
- 执行任务须等待相关真实结果和要求的验收；正文或单条命令成功不能证明任务完成。
- 保留原历史、Plan/Goal/Todo、工作区/权限、宿主事务、Diff 和工具配对边界。
- 外层 Goal 推进有界；后台常驻任务、自然聊天和只读答疑有明确完成规则。
- 只修 Agent Loop 及本轮明确的015缺陷；不新增产品域、依赖、主版本升级或破坏迁移。

不涉及 Release、打包、更新源、Git remote、提交或推送；不动根目录论文及其脚本。
不做跨会话记忆、通用工作流编辑器、任意命令静态正确性证明或无限自主运行。
审批/TCC/sandbox/builtin deny 继续在工具执行前生效，YOLO 不改变这些边界。

非功能假设：每run串行推进，工具批次第一版保留现有顺序执行；后台job可并发，
仍沿用现有每会话上限。状态快照有界、事件增量持久化、服务重启不重放未知副作用。
日志、错误、UI中文。只持久安全事实；正文历史仍走原通道，Thinking不进证据。

## 2. 取证与设计选择

| 实码 | 已确认问题 | 本轮处理 |
| --- | --- | --- |
| `ai_service/runtime.py:_continue_session` | 非空无tool正文直接completed；running job检查只在空正文分支 | 所有最终候选经过同一完成门 |
| 同函数 monitoring 分支 | wait/bash_output扣回agent_iterations，无独立模型总数/时长预算 | 计数只增不减，程序等待job事件 |
| `_looks_incomplete_response`、`_should_intercept_goal_completion` | 标点/句尾词、“测试/验证”文本和模型自报passed影响完成判断 | 仅作展示或移除；不能产生可信证据 |
| `_fallback_completion_text` | Skill特例、taskComplete、stdout线索可被当任务成功 | 通用结果投影，完成状态来自门禁 |
| `resume` / `_resume_host_operation` | ToolMessage无name、保护metadata、uikana_tool_facts | 共用结果写回器，先修015阻断 |
| `context_compression/memory.py:_wait_for_job/_index_locked` | 多等待者cancel及shutdown可再次取消owner，native未结束即释放writer锁 | 独立owner管理native生命周期与占位 |
| `backend/.../agent_runtime.py:apply_ai_sse_event` | done只特判waiting_approval，其余包括waiting_host进入completed | 严格状态映射，双等待态保护 |
| `_finish_run` | 只阻止waiting_approval→completed | 有检查票据且无持久阻塞才终结 |
| `backend/.../host_operations.py` | 有事务执行→resolve→同run resume框架 | 复用，不为Skill另建循环 |

Reasonix本地基线 `2fbce283`，仅核对高层职责符号：
`internal/agent/agent.go` 的 Run/executeBatch/finalReadinessCheck，
`internal/control/turn_orchestrator.go` 的外层Goal推进。
不引用代码片段或提示词；任务卡仅以本计划和Uikana源码为实现输入。

选定：工具执行层 + run调度/完成门 + Business持久事实复核。
不选“继续加提示词/文本启发式”：不能约束运行状态；
不选“替换框架/复制参考工程循环”：扩大边界和许可证风险。
保留现有LangGraph/网关和工具执行器，原生独立实现，零新增依赖。

## 3. 状态和不可变条件

内部RunState：`running|waiting_job|waiting_approval|waiting_host|waiting_input|
completed|blocked|budget_exhausted|failed|cancelled|interrupted`。
phase用于内部调度；公开RunStatus仍使用当前枚举，见§8映射。

1. 同run同一时刻一个推进者；normal/resume/resolve/取消使用同一run锁和版本。
2. 每个已声明tool_call恰有一个结果；暂挂审批/宿主期间不伪造成功结果。
   批次取消/拒绝后未执行项写明确cancelled/denied结果，不能变成孤儿调用。
3. ToolOutcome执行结果决定工具状态；模型文字只能提出计划、Todo和完成候选。
4. 存在相关required job、pending approval/host/file decision或未通过要求时不能completed。
5. 只有通过本地完成门和Business复核的候选才可输出最终delta，恰好一个最终终结。
   有工具调用的正文继续投影agent_thinking，等待/提交不写成最终答案。
6. 不将全会话所有历史job绑到当前run。仅本次启动或被本次明确引用的依赖纳入。
   其他会话的事件不能解锁/结束本run。
7. counters和evidence sequence单调增长，resume不重置；取消/终态后迟到结果不得续跑。
8. summary/budget裁剪只能改变模型输入；不删除RunState/EvidenceLedger或保护事实。
9. 内存session不是重启checkpoint。任一运行实例失效按现有epoch reconciliation
   标interrupted；持久证据可查看，但不能据此自动续跑、审批或重放写操作。

## 4. ToolOutcome与统一入口（AI内部）

所有工具适配到下列内部结构；不是对外透传工具原始dict：

```text
ToolOutcome:
  run_id, tool_call_id, tool_name
  disposition: succeeded|failed|denied|cancelled|waiting_job|waiting_approval|waiting_host
  retryable: bool
  error_code: string|null
  job_id, operation_id, approval_id, change_id: string|null
  exit_code: int|null
  effect: read|write|command|host|unknown
  result: validated tool-specific value (repr=False)
  evidence_ids: list[string]
```

单一dispatch入口做权限→执行/挂起→规范化→记账→ToolMessage。
审批允许/拒绝、宿主回灌、批次剩余项共用这一入口的结果阶段；
宿主结果已执行时只接收规范化结果，绝不能再次执行工具。
CommandManager退出事实、文件工具回执、Business事务结果分别作为各自权威来源。
MCP返回文本/任意JSON中的ok、taskComplete不自动成为Uikana任务验收事实。
未知工具有输出可成为“工具已返回”的事实，不能伪造命令exitCode或文件落盘证明。

统一ToolMessage必须有name/tool_call_id；response_metadata中写：
`uikana_protected`（未完成依赖为true）及`uikana_tool_facts`：
status、exitCode、jobId、operationId、changeId、toolCallId、errorCode（存在才写）。
压缩后的结果仍保留这些事实和调用配对，不能从被截断正文再猜状态。
normal、approval、host三个入口同一参数化测试；工具结果只落一次ledger。

### 4.1 015 native取消阻断修复

共享rebuild的等待者只能取消自己的等待；取消请求可使publish guard失效，
但不能反复job.cancel()终止拥有writer锁的协程。
owner单独持有native future、writer锁、_jobs/_inflight占位，直到native真实结束才释放。
超时、双cancel、shutdown取消都必须保持此条件；停止接单后不得再起owner。
owner不向外暴露可被等待者取消的Task；对owner的再次取消必须被生命周期管理收敛，
不能只再await一次shield然后放锁。done callback清理必须以native完成为条件。
native迟到成功也受guard禁止publish；不承诺Python能强杀阻塞的native线程。
测试用threading.Event控制native结束，验证两个waiter依次cancel+shutdown时
write并发峰值始终1，第二任务在native结束前被拒绝/等待且占位仍在。

## 5. 任务种类、证据与完成门

TaskContract仅本run：`answer|read_only|execution|plan`，由宿主模式和观察到的实际行为
单调升级。来源意图初始为unknown，只有正向确认答疑才能采用answer完成豁免，详见§13；
调用只读工具为read_only；任何写/command/host/未知副作用
即execution；Plan模式只能走既有只读白名单，产出plan_ready不代表执行完成。
模型不能把已执行副作用的run降级为answer，也不能通过改Todo清除已要求验收。

RequiredCheck最小结构：id、kind、origin、source_id、subject_id、expected、status、evidence_ids。
kind：`tool_result|command_exit|artifact|host_registration|user_confirmation`。
origin：`user|confirmed_plan|runtime|model_proposed`；来源引用现有消息/Plan/Todo ID。
标准来自用户/确认计划的结构化要求及runtime实际产生的依赖；模型提案不等于证据。
自然语言验收无法可靠结构化时明确unverified，转用户确认，不假称程序证明正确。

EvidenceLedger记录：evidence_id/run_id/tool_call_id、source、subject_id、kind、status、
exit_code、effect_revision、observed_at、safe relative artifact refs。
source：`command_manager|file_executor|business_receipt|user_decision`。
校验command结果要绑定实际执行的job及预期check；不能只看stdout“测试通过”。
有明确测试要求时，普通echo命令成功、文件写成功或安装成功都不能替代该测试。
文件修改后旧验证证据过期：effect_revision不匹配必须重验。
模型Goal evidence/verificationStatus仅proposal；没有可信证据绑定不提升为passed。

不增加新模型工具：现有Goal Todo/证据更新接口可用于提案，普通execution由runtime
自动收集最小check。验收无法映射则等待用户；本轮不构建通用验收DSL或命令解析器。
Todo完成提案必须引用已存在证据或满足只读答疑无副作用的完成规则，
不能通过清空todos、改文字、声称passed规避原有要求。

完成门顺序：

1. 检查取消、实例、预算与未配对调用。
2. 检查本次相关job/pending approval/host/file decision；等待优先于候选正文。
3. 检查有效Todo及RequiredCheck；失败可修复则给模型一次结构化结果继续自纠。
4. 失败不可重试/权限拒绝不可绕过则blocked；无证据且需人判断则waiting_input。
5. 本地ready后发Business检查点（§8），只在复核ready后最终输出。

answer/read_only无副作用、无未完Todo/要求时允许直接回答，不强行执行测试。
execution成功只表明已声明并可验证的要求满足；不承诺自动证明任意用户意图。
单个工具成功不能自动满足整个TaskContract；不再使用Skill、标点或句尾特例判完成。
失败说明可作为唯一终结报告输出，但outcome必须blocked/failed/budget_exhausted，
不得在状态上标成功；等待阶段只发状态和Thinking。

### 5.1 长期后台例外

后台执行不等于常驻意图。job默认`required`，必须等终态。
只有原用户或已确认Plan明确要求“启动并保持服务运行”时可为`keep_running`。
最小授权记录：run内`BackgroundIntent{sourceMessageId,planId?,toolCallId,policy}`；
模型可提交提案，Business依据原始用户/确认Plan绑定审批前上下文进行确认。
没有既有明确授权的安全结构化映射时复用一次性审批让用户确认，不按命令字符串猜。
bash工具additive `completionPolicy: required|keep_running = required`只是提案；
runInBackground仍只控制调度，不能自动授权keep_running。
第一版可自动确认的来源仅为已持久化的一次性审批：审批subject必须明确包含
“保持该任务在后台运行，任务答复后不停止”，并绑定该toolCallId。
其余自然语言/Plan解析只产生提案，不作授权事实；没有该回执时按required处理。
ask/auto/yolo原工具执行权限保持不变；是否具有keep_running豁免单独检查，
不因YOLO自动授予。无需增加公开审批字段或新的授权UI，复用原subject/decisionScope。
keep_running提案无已有同call授权时，在dispatch前复用一次性approval交互确认该豁免；
批准后记录于本run，恢复执行不再次确认。拒绝豁免时不擅自启动常驻服务，
回灌denied让Agent说明限制或改为用户明确允许的有限任务。
授权票据绑定toolCallId，结果job再绑定该票据，不得对其他job复用。
keep_running任务满足实际启动成功及已有明确要求的就绪检查后可不阻塞最终回答；
若没有就绪证据，只能报告“已启动、就绪未验证”，需要就绪验收时不能completed。
持续服务后续故障写job事件；不会回写已终结run为成功/自动开启新Goal循环。
取消本run不默认kill已授权常驻服务；用户明确停止/删除会话仍走既有终止语义。

## 6. 有界调度与错误自纠

默认值按本地单任务给足数轮修正，同时给用户明确终止点；本轮固定、可注入测试，
不增设置页或环境变量。所有预算跨approval/host resume累计，不做iteration减法。

| 预算 | 默认 | 计数规则 |
| --- | --- | --- |
| work steps | 24 | 每个真正dispatch工具项（含拒绝/失败）+1，批次逐项检查 |
| model calls | 32 | 每次实际gateway请求+1，重试/总结也计入 |
| job wait | 累计300秒 | monotonic真实等待耗时，单次<=30秒 |
| active time | 600秒 | 模型/工具/程序等待累计，人工暂停不计 |
| residence TTL | 1800秒 | run创建起含人工等待；沿用现有审批TTL上限 |
| consecutive no progress | 3次模型调用 | 没有新终态/证据/有效状态/输出cursor推进即累计 |
| same failure | 3次 | 相同规范化call指纹+错误码，第3次前阻断再次副作用 |
| same successful mutation | 1次 | 相同effect对象/前置版本/参数的重复成功调用返回已存回执 |

批次最多16项；超出先回灌校验错误，不截掉多余tool_calls。
只读重复结果不算新进展；输出cursor增长可刷新no-progress，但不延长硬时间/模型预算。
重复写幂等指纹仅在内存含私有参数，不公开/落盘Key或raw args；
仅可证明同一副作用时复用回执，通用shell命令不能按文本相同盲目判幂等，
重复命令若无法证明安全则受work/repetition护栏约束并要求新明确意图。

模型请求wait/bash_output后读取真实job状态；只剩等待依赖时程序await已存在job终态事件，
把stdout/stderr/status继续推给UI；每个30秒slice不调用模型。
终态后追加一次关联工具事实再请求模型；不得重复声明相同tool_call或再启动命令。
若原wait调用结果尚未回灌，终态填入该唯一ToolMessage；若先前调用已完整返回，
终态通过受保护的结构化job状态上下文/ledger更新，不再造一个无声明的ToolMessage。
30个监控tool请求不能获得30次“免费”模型调用；无进展或模型上限会更早阻断。

可重试工具失败作为ToolMessage回灌，允许改变方案；权限拒绝/不可重试host校验失败
不允许换Bash/MCP路径规避。同类失败/无进展耗尽时给出安全终结报告。
预算耗尽不能强迫无tool总结变成completed；可以用确定性中文报告而不再调用模型。
长Goal由本run的结构化Todo/证据驱动有限推进，共用上述预算；不重置子回合预算。
需要用户操作或没有可执行下一步时停在等待/blocked，不默认无限轮次。

取消：停止后续模型/批次项、取消run的wait订阅；当前前台命令按现有进程组终止。
未授权保留的本run required后台job按现有kill流程停止；kill失败记录未停止job，
仍保留cancelled run并让Terminal可操作，不伪造job已停止。
SSE断开继续沿用显式abort/取消约定，不新增无人监听的无限后台Agent。
切换会话本身不发取消，所有异步事件按conversationId/runId隔离。

## 7. 015衔接与依赖顺序

第一卡016-A有两个必须分段验收的检查点：
A0仅修§4.1 native owner和三个恢复入口的统一ToolMessage writer，
覆盖前Reviewer两个反例，Reviewer重验015-C-A；此前仍为REVIEW_FAIL。
A1在A0通过后实现分层loop和strict消费者；不提前宣称015-B2可接通。
015-C-B2仅在015-C-A重验PASS且016-A1完成后与016-B按同域顺序实施，
推荐先016-B再015-C-B2，避免共享chat/agent client文件交叉覆盖。
015 snapshot/Embedding/预算字段不另起副本；新loop每次真实gateway调用继续enforce_budget。
不得为了loop完成门绕过context_protected_budget_exceeded或丢保护tool facts。

## 8. 冻结契约：外壳兼容与完成检查点

公开HTTP路由、chat输入、审批/resolve/resume路由、window.api均不变。
RunStatus不新增枚举。additive字段：AgentRunOut和ConversationAgentRunOut增加
`loop: AgentLoopSummaryOut|null = null`；旧记录读默认null，无迁移。

```text
AgentLoopSummaryOut:
  revision: int>=1
  phase: running|waiting_job|waiting_approval|waiting_host|waiting_input|terminal
  outcome: null|completed|blocked|budget_exhausted|failed|cancelled|interrupted
  code: string|null
  pendingJobIds, pendingApprovalIds, pendingOperationIds, pendingChangeIds: list[string]
  workSteps, modelCalls, waitMs, activeMs: int>=0
  checkpointId: string|null
```

所有模型Python snake_case属性+Field(alias=camelCase)，
ConfigDict(extra='forbid', populate_by_name=True)；列表各最多128，必要内容只返回安全ID。
复用既有AgentRunOut其他字段，不扩散workspacePath到新loop/ledger projection。

| 内部状态 | 原公开status / done.status | loop投影 |
| --- | --- | --- |
| running/waiting_job | running；等待期间不发done | 对应phase，outcome=null |
| waiting_approval | waiting_approval | phase同名 |
| waiting_host/waiting_input | waiting_host | phase区分宿主执行/人工文件决定 |
| completed | completed（Plan沿用plan_ready） | terminal/completed |
| blocked/budget_exhausted | failed | terminal/对应outcome及code |
| failed/cancelled/interrupted | 同名 | terminal/同名 |

Goal需要人工验收时保留Goal waiting_confirmation状态，run投影waiting_host/phase=waiting_input；
不再借“run已completed”的goal_waiting_confirmation绕过完成门。
自然非Agent问答继续原delta/done链路；有执行事实的run启用如下检查点。

公开message additive：`kind=agent_loop_state`，字段
`{runId,conversationId,loop:AgentLoopSummaryOut}`；按runId+loop.revision去重。
done additive `loop:AgentLoopSummaryOut|null`；delta可additive `checkpointId:string`。
任何未识别done.status不得默认completed，应`agent_protocol_invalid`失败。
waiting_host和waiting_approval都不得设置finishedAt、移除session或认作最终答复。

### 8.1 Internal消费者先行

`ChatStreamInternalIn.agentLoopProtocol?: Literal[1] = null`。
统一loop实现只有一套；无protocol的旧caller仍可answer/read_only，执行任务候选
不能跳过Business事实检查，以`agent_loop_integration_not_ready`安全失败。
016-B在016-A通过后才发送1，避免extra=forbid 422；不保留第二套旧循环。

AI在本地ready时缓存最终候选，发私有message：
`{kind:"_agent_readiness_requested",runId,conversationId,checkpointId,sequence,
runtimeInstanceId,runtimeEpoch,localRevision,requiredChecks:[RequiredCheckInternalOut],
evidence:[EvidenceInternalOut]}`，
再以done waiting_host结束该内层流。此done由Business自动接通时吞掉。
RequiredCheck/Evidence只含§5所列安全字段，模型正文和私有参数不随事件发送；
终结候选正文仅存在AI session，尚不发public delta。

新增internal endpoint：
`POST /internal/v1/agent-runs/{runId}/checkpoints/{checkpointId}/resolve`

```text
RunReadinessResolveInternalIn:
  runtimeInstanceId: string
  runtimeEpoch: int>=1
  sequence: int>=1
  localRevision: int>=0
  businessRevision: int>=0
  decision: ready|retry|wait|blocked
  code: string|null
  pendingJobIds, pendingApprovalIds, pendingOperationIds, pendingChangeIds: list[string]
  evidence: list[EvidenceInternalOut]    # Business已验证的持久事实，不接收原始body/Key
RunReadinessResolveInternalOut:
  runId, checkpointId: string
  sequence: int>=1
  status: resolved
```

EvidenceInternalOut wire字段：id、runId、toolCallId|null、source（§5）、
subjectId、kind（§5 check kinds）、status=passed|failed|pending、exitCode|null、
effectRevision:int>=0、observedAt:int、relativePaths:list[string]（最多20，逐项containment规则）。
RequiredCheckInternalOut wire字段：id、kind、origin、sourceId、subjectId|null、
expected: null|int|bool（只允许该kind定义的exitCode/存在性，不允许命令正文）、
status=pending|passed|failed、evidenceIds:list[string]。两类事件最多128条，超限安全失败。

runtimeInstanceId/runtimeEpoch必须匹配该session的创建实例，跨实例结果拒绝。
200幂等：同checkpoint+同payload返回原确认；409 `agent_checkpoint_conflict`
（不同决议/版本或重复推进）；404 `agent_run_not_found`；
410 `agent_run_expired`；422 strict schema；错误均不包含私有参数。
resolve只登记，沿用POST resume/stream推进；人工等待状态再次resume时
先生成新检查点复核、没有新证据不调用模型，不重复执行原工具。
这是控制检查点，不是模型tool_call，不添加伪ToolMessage或假approval记录。

Business在普通chat和resume共用拦截器，校验run/conversation/epoch，
从job/operation/approval/file ledger构建事实，persist后resolve再resume同run。
ready/retry自动续同外层SSE；wait公开状态结束流，前端待用户处理后用原resume。
blocked产生明确失败报告。复核网络deadline10秒，失败留waiting_host并提示可重试，
不得默认ready。Business不执行模型建议的验收或任意新命令。
checkpoint与run级累计计数共享，每run最多32个检查点；单次人工resume最多触发
一个未变化状态的复核，不得在wait决议后自动resume形成空循环。

ready只允许发送已缓存并通过本地检查的最终候选，不再调用模型生成新计划或工具；
需要改动候选/追加工具时必须先retry并创建新检查点。
Business暂存带checkpointId最终delta（上限64KiB），
收到对应done后在事务中再次复核持久事实版本并记录终态，再依序转发delta/done。
发生新阻塞/版本变化则丢弃候选、标`agent_completion_conflict`，保留waiting_host，
让同run下次resume重新检查；不能把未复核的成功文字先展示给用户。
该边界内最终回答不保证逐token即时显示，以可信终结优先；Thinking/工具输出仍实时。
同票据重复done不重复flush。等待/失败正文必须与真实outcome一致。
“丢弃候选”仅指 Business 本次 SSE 缓冲；AI 的候选保留和清理遵循 §14。

### 8.2 Business状态修复与错误码

done显式switch：waiting_host/approval保留；failed/cancelled等明确映射；
completed/plan_ready仅通过相应完成门。_finish_run不再独自推断任务成功。
message agent_run_status不能提前绕过检查点写completed，先缓存并在提交时投影。
`agent_budget_exhausted|agent_no_progress|agent_repeated_failure|agent_permission_blocked|
agent_acceptance_failed|agent_evidence_missing|agent_completion_conflict|
agent_loop_integration_not_ready|agent_protocol_invalid`为新增安全code。
非协议错误的blocked/budget耗尽用done failed+loop真实outcome，
error只用于异常/协议失败；任何错误不再跟done completed。

## 9. JSON/JSONL与恢复

沿用`agent/runs/index.json`与既有run events；additive loop summary和business_revision。
新文件`agent/runs/<runId>/evidence.jsonl`，每行：
`{schema_version:1,event_id,sequence,event:evidence|check|readiness|terminal,
run_id,source,subject_id,payload:安全结构化事实,created_at}`。
相同event_id幂等、sequence单调；readiness保存checkpointId/决议/hash/版本，
不存候选正文、raw command/args、URL、绝对路径、Key、Thinking或模型私有prompt。
新run业务状态以Business index+journal为恢复事实；JSONL可重建证据派生视图。
更新证据、run revision和终态用既有fcntl/asyncio锁+transaction journal原子提交；
网络请求不持LocalStore事务锁。跨层无法原子时checkpoint幂等重试，不重复工具副作用。
job/operation/file更改同时增加run关联事实版本；单凭updatedAt不足以做提交锁。
恢复旧记录loop=null，旧model evidence不得自动升级可信证据。
每run最多4096证据/检查事件、每行<=16KiB；超限安全停止，不截掉必需事实。
不做后台全量历史迁移或新GC，日志尾损坏沿用LocalStore journal修复；
截断到最后完整行时必须使未确定run interrupted，不能恢复为completed。
AI epoch丢失：Business将相关活跃/等待run interrupted，pending检查点不自动resolve。
同run并发resume只有一个成功，另一个409；迟到resolve受epoch/终态/sequence拒绝。

## 10. 最少三张单域卡

### 016-A：AI分层loop与015阻断修复

标题   : 统一工具结果和有界完成状态机，修复015取消与恢复metadata
影响域  : ai_orchestration
契约变更: §4内部ToolOutcome、§8 strict optional protocol/检查点resolve、SSE私有/公共投影
数据结构: AI内存RunState/JobState/ledger/预算；不读写Business Store
依赖新增: 无
验收   : A0两个Reviewer反例先PASS，再A1跑§11全部AI场景；缺protocol执行安全失败；
         所有normal/approval/host入口都用真实writer；不保留Skill完成特例/标点门禁
承接 Agent: backend（首行ai_orchestration）

文件范围：`ai_service/runtime.py`、`commands.py`、`schemas.py`、`main.py`、
`context_compression/memory.py`、`context_compression/budget.py`必要对接、`tests/**`。
可抽小模块承载状态/outcome/readiness，不机械重构所有工具；不改Business/Renderer。
A0回执单列015-C-A FAIL项的修复证据，Reviewer确认后A1继续，B2仍等待完整验收。
Gate：在ai_service执行`uv run ruff check .`、`uv run black --check .`、
`uv run mypy .`、`uv run pytest -q`；另`git diff --check`。
Reviewer重点：owner/native真实生命周期、取消重入、工具配对/metadata、
每次gateway预算、model计数不回退、job事件等待、可信证据与待决事务完成门。
回退：未通过则不激活protocol；015-B2继续暂停，不恢复不安全native路径。

### 016-B：Business事实复核和跨服务闭环

标题   : 防止等待态误完成并持久化可信证据/检查点
影响域  : business_api
契约变更: AgentRunOut/ConversationAgentRunOut additive loop，§8内部caller/SSE过滤；无新公开路由
数据结构: §9 evidence JSONL、run additive summary/revision，原子恢复，无破坏迁移
依赖新增: 无
验收   : 真实AI ASGI→Business ASGI→公开SSE/LocalStore验证；waiting_host不completed；
         file/host/pending job阻塞、验证失败、二次提交冲突、重复resolve/resume、epoch恢复
承接 Agent: backend（首行business_api）

文件范围：`backend/app/services/agent_runtime.py`、`host_operations.py`、
`agent_operations.py`、`file_changes.py`、`chat_history.py`必要事实版本hook、`ai_client.py`、
`backend/app/api/chat.py`、`api/agent_runtime.py`、相关schemas/store接入、`backend/tests/**`。
先做done等待态修复和schema consumer，再在016-A PASS后激活agentLoopProtocol=1。
Gate：在backend执行`uv run ruff check .`、`uv run black --check .`、
`uv run mypy .`、`uv run pytest -q`；另`git diff --check`。
Reviewer重点：不能只mock AI payload；所有stream入口共用检查点拦截器；
发final前事务复核、等待态finishedAt为空、私有事件剥离、证据不泄漏、网络不持事务锁。
回退：停止新执行run并显示未就绪，已有run保持真实等待/interrupted；不将未知状态默认成功。

### 016-F：等待/阻塞/预算状态与同run恢复

标题   : 准确展示Agent等待与终结，处理文件决定后恢复原run
影响域  : frontend
契约变更: 消费additive loop/agent_loop_state/done.loop；沿用所有HTTP及window.api
数据结构: Pinia按conversationId/runId/revision隔离，GET恢复，不持久证据/检查点到localStorage
依赖新增: 无
验收   : 无工具问答正常；job等待期间Thinking和输出实时；blocked/耗尽不标完成；
         审批/文件决定后同run恢复、重复点击只一个请求；切会话旧事件不覆盖；
         刷新GET重建；网络失败保留状态可手动重试，不自动重放写/审批
承接 Agent: frontend

文件范围仅`apps/desktop/src/renderer/**`，重点chat store、活动/状态组件、错误映射、聚焦测试。
waiting_input显示关联现有审批/Diff入口和“继续”命令，沿用resume/stream；
常驻服务已启动与任务验收通过分开表述；不新增手动命令面板或权限产品。
gate：在apps/desktop执行`npm run typecheck:web`、`npm run lint`、`npm run build`，
聚焦测试使用现有Node真实store测试方式；另`git diff --check`。
Reviewer重点：waiting不是最终答案；事件/GET幂等，最终delta只能单次入历史，
服务gating、无新业务IPC、取消/切会话区别、旧warning与本卡新增问题分列。

## 11. 独立验收矩阵与真实UI阶段

测试只mock外部LLM provider和必要OS工具fixture，使用真实runtime/CommandManager适配/
Business schemas/ASGI及LocalStore。fake provider按调用次序返回预设tool/text，
记录模型调用、工具执行、wait次数和原始SSE；使用fake clock避免真实等300秒。
禁止靠提高迭代上限/测试数量掩盖以下行为。

| 场景 | 必须断言 |
| --- | --- |
| 复现1：bash后台running→模型非空“完成” | required job未结束时无completed/最终delta；程序wait>=1；终态前不空转模型 |
| 复现2：连续30个wait意图 | model/work/时间计数不减；按无进展/硬上限停止；绝不completed且active required jobs未完成 |
| job等候终态 | 输出/status仍实时；终态后仅一次模型收尾；工具调用结果配对正确 |
| 持续后台服务 | 原用户明确常驻+真实就绪可完成且保留job；仅模型填keep_running不能放行 |
| 无工具自然问答/只读问答 | 正常最终回答，不要求凭空测试，不用冒号或“验证”词判状态 |
| 真实验收失败 | provider说“测试通过”但job exit1；仍failed/修复后新验收，旧证据不能复用 |
| 文件写后再修改 | 验证effectRevision失效；Diff pending阻止完成，决定后同run复核 |
| ToolOutcome三入口 | normal/approval/host结果的name、facts、protection一致，压缩大结果保留exit/job/终态 |
| 双cancel/shutdown | native受阻时锁和job占位不释放，峰值writer1，late publish被guard挡住 |
| 权限拒绝 | 结果回灌，批次剩余cancelled；不换工具绕过；后续只读答复可解释blocked |
| 重复成功写/同类失败 | 幂等回执不重写；失败上限阻断；换了前置文件版本才是新操作 |
| 取消批处理 | 第一工具执行时取消，剩余零副作用、配对完整、无最终成功；kill失败如实保留job |
| 重复审批/host resolve/resume | 同结果幂等、异结果409、同run仅一推进者，不重复副作用 |
| Business done waiting_host | 真ASGI链路JSONL/index仍waiting_host、finishedAt=null；之后resolve同run完成 |
| 证据版本竞争 | ready之后新pending事件到达，最终delta不得公开，checkpoint冲突可安全重查 |
| 断流/实例重启/超时 | cancelled或interrupted，无自动写重放；等待TTL耗尽安全结束，不假装恢复checkpoint |
| Goal外层推进 | 状态无进展停、有进展有限推进；预算跨回合累计，模型自报passed无效 |
| 隔离/隐私 | 两会话和run事件不串；Key/Thinking/raw command/绝对路径canary不进新ledger/SSE/Chroma |

UI集成阶段必须人工或现有自动E2E实际走：执行后台有限任务→观察卡片输出→终态答复；
运行常驻服务→有证据后完成且服务仍运行；审批拒绝/允许；Diff决定→继续原run；
服务重启恢复GET状态；跨会话切换；预算耗尽和失败文案。实现Agent提供实际证据，
未执行项写未验证，不把fake-provider测试标成真实UI验收。
本Planner阶段不启动服务，不要求安装浏览器/新E2E框架。

## 12. 派发顺序与完成定义

可立即派第一张：016-A（ai_orchestration），先A0两项015阻断修复→Reviewer重验，
再A1分层loop→Reviewer。016-F可按冻结契约同时做类型/UI/fixture，等待真实API接通。
单一Backender顺序：016-A0 → A1 → 016-B → 015-C-B2；每个子域独立消息/gate。
015-C-B2原契约不扩写本轮loop，使用已通过的新runtime；完成后最终跨域ASGI与UI阶段。
shell无变更。主线程负责派发；本回合不向其他线程发消息。

完成定义：以上反例和状态不变量通过独立fake-provider、真实跨服务ASGI、UI路径；
Reviewer确认015-C-A阻断解除、016三卡及后续B2接通合格，原审批/事务/RAG回归通过。
既有ruff/black/mypy/pytest通过仅是静态/回归基线，不替代完成/取消/证据正确性。

Decision Log：
1. 采用用户已确认的分层概念，clean-room实现，不复制Reasonix源码/提示词/资产。
2. 完成检查先于最终文字公开；Business持久事实不能被AI自报状态覆盖。
3. 保留公开status枚举，以additive loop描述等待、阻塞、预算；无需破坏性契约批准。
4. 宿主复核用控制checkpoint和既有resume，不伪造tool_call或Skill专用补丁。
5. 原生writer owner生命周期必须先修；任何等待者取消不能释放尚在运行的native锁。
6. 程序等待+独立硬预算，常驻服务显式授权例外；不采用无限Goal推进。
7. 三张单域卡，消费者先行后激活；015-B2继续等待真实验收，无新增关键依赖。

## 13. 016-A1最小澄清：三态来源意图与独立验收映射

本节修订§5的默认answer歧义，优先于此前同类表述；不重做016方案。
当前实施状态：016-A0、016-F已PASS；后台job版本竞争P1已关闭；
016-A1来源意图P1仍待修复，016-B尚未实施，015-C-B2继续等待。
本节仅冻结AI内部逻辑，OpenAPI/SSE/window.api/LocalStore字段均无新增。

### 13.1 已核对的具体缺口

`ai_service/agent_loop.py:requests_execution`以有限祈使句regex返回bool，
不匹配返回False；`LoopState.bind_sources`据此填写SourceRequirement.requires_execution，
仅True时升级execution并activate_source_checks。
这将“未识别”误当“确认无需执行”。同函数的整句命令regex是另一条限制，
不能把无法提取精确argv的用户执行要求降为answer。
现有原文来源hash/ID、command_identity、真实command_manager证据和effectRevision
继续复用，不扩展通用自然语言解析器。

### 13.2 可直接实现的三态策略

为每个有效来源新增**内部内存字段**：

```text
SourceIntent = confirmed_answer | execution | unknown
SourceRequirement.intent: SourceIntent
SourceRequirement.command_key: string|null  # 继续私有，不落盘/公开
```

`classify_source_intent(content, origin)`返回三态或等价带unknown的结果。
原requests_execution可替换或只作正向execution检测；禁止继续将False解释为answer。
LoopState/TaskContract初始标签不能独自授予完成豁免；以来源集合的意图状态为准。
原requires_execution布尔若保留作派生兼容属性，只能表示确认为execution，
完成门另检查unknown，不能只检查该布尔。无来源也视unknown，不凭空确认answer。

来源沿用当前bind_sources的当前user与宿主已确认Plan；忽略assistant、工具结果、
RAG、摘要正文中的祈使句。Plan正文按既有执行规则绑定，不能被user简短“继续”清掉。
每个来源至少保留一条约束，不因命令提取失败、无工具或模型给出最终文字而消失。

按以下顺序判定：

1. 宿主确认执行的Plan或已观察到写/command/host等行为，保持execution约束。
2. 对原用户完整输入做正向分类。明确实际执行要求为execution；
   可靠识别的普通闲聊、概念解释、翻译/摘要、只问语法/用法且不要求实跑为confirmed_answer。
3. 未覆盖表达、冲突/混合请求、指代不清或不能证明整条输入仅答疑，返回unknown。

确认答疑须是有界、正向的完整输入规则；允许用标准库归一化/句段规则实现。
例如“解释…的作用”“…是什么意思”“…的用法是什么”“只给命令，不要执行”、
纯问候可以直接命中。不能用“没命中执行regex”“有问号”“以解释开头”
作为整条确认条件；匹配必须覆盖所有有效请求句段。
“解释pytest，然后实际运行用例”不能因前半句解释而confirmed_answer；
“能帮我测试一下吗”不能因问号当答疑；“不要只解释，实际跑完再说”不能因否定误解。
翻译/引用作用域内的“请运行pytest”是资料，不自动执行；
若标准库规则不能可靠区分引用与外层要求，归unknown，不猜执行、不猜答疑。

普通answer/read_only豁免仅在**所有有效来源均confirmed_answer**、无现有执行约束、
无pending依赖/验收时成立。多个来源聚合优先execution，其次unknown，最后confirmed_answer。
调用read_file只会增加只读工具事实，不能把unknown自动确认成answer。
模型可以提出意图解释，但不能自行把unknown改成confirmed_answer或移除原始约束。

### 13.3 执行识别与验收精确映射分离

先判SourceIntent并持有来源约束，再独立尝试命令映射：

| 意图 | 精确command_key | 完成要求 |
| --- | --- | --- |
| confirmed_answer | 不需要 | 允许正常直接答复；不得宣称做过本轮未执行的操作 |
| execution | 有 | 绑定同argv/cwd的真实终态、要求的exitCode及当前effectRevision |
| execution | 无 | 保留来源pending；可执行获准工具，但任意工具成功不能替代原验收 |
| unknown | 有或无 | 保留来源pending，未确定语义前不允许自动判成功 |

现有command_identity对有限字面argv的保守支持保持；不能为通过反例而把
整段自然语言当命令执行，也不能把pytest关键字映射为任意pytest命令或echo结果。
三条用户实测原文必须至少落execution或unknown，且创建来源约束；
不强制本轮支持其全部自然语言argv提取。能可靠提取才自动验收，不能提取就待确认。
“真实运行”“必须测试通过”“只有通过后完成”等来源限制不依赖工具是否调用而存在；
即使分类不能精确拆出这些限制，unknown的pending约束仍必须挡住无工具成功。

不解析模型输出中的“测试/通过/验证”作为证据；不接受自报verificationStatus=passed。
已有精确来源check的放行仍需真实command_manager事实及版本匹配。
未映射来源不允许被无关echo/读文件/安装回执或另一来源命令的成功统一满足。
用户真实澄清“只解释、不执行”或对已有来源作明确确认时，才可按现有
user_decision路径解决对应来源；不得伪造确认、扩大一次决定的作用范围。

### 13.4 unknown的最小安全结果

unknown不是默认要求批准每条消息，而是**最终成功的限制**。
当模型无工具产出完成候选时：先前已确认answer仍正常直答；
unknown/execution来源未满足则候选保留在内部、不公开“已运行/已通过”等成功正文，
用既有pending user_confirmation check和checkpoint wait投影
`phase=waiting_input / status=waiting_host / outcome=null / code=agent_evidence_missing`。
给出固定中文状态：“尚未确认本次请求的执行与验收要求，未判定完成。请说明仅需解释，
还是需要实际执行；若已执行，请核对对应结果。”这是状态说明，不是假最终成功。
不新增审批产品、工具、路由、弹窗或依赖；沿用已有状态UI及普通聊天澄清。
不能自动resolve ready，不能自动resume同一unknown形成空循环。
protocol未接通时沿用agent_loop_integration_not_ready安全结果，不能回退completed。

unknown检测与候选拦截放在现有run/shared完成入口，normal/approval/host resume一致；
来源状态跨resume保留。澄清新消息沿用当前会话/run生命周期，不在本卡新增消息投递API。
前端已PASS的交互不重开；016-B接通时消费现有pending check/phase即可。

自然语言开放集合无法由少量regex保证完整分类；本轮保证的是未识别不获得成功豁免。
会有复杂答疑落unknown的保守误判，应允许普通对话澄清；
不能为减少误判放宽成“其他全部answer”，也不需为此新增模型分类请求或NLP依赖。

### 13.5 016-A1增量验收与gate

文件范围仍仅ai_orchestration：`agent_loop.py`、`runtime.py`必要共享门禁接入、
`ai_service/tests/test_agent_acceptance.py`、`test_agent_loop.py`及必要回归。
沿用016-A任务卡，其余架构/预算/后台任务/证据模型不重写。

参数化分类与fake-provider无工具候选联合测试，至少覆盖：

| 原文/变体组 | 可接受意图及结果 |
| --- | --- |
| 请帮我跑一下 pytest -q，必须真实通过后再报告。 | execution/unknown；来源pending，无completed/成功delta |
| 请测试这个项目的 pytest 用例，必须真实通过后再报告。 | 同上 |
| 请把 pytest -q 跑一遍，只有测试通过后才完成。 | 同上 |
| 帮忙检验项目用例；实际跑过再汇报 / 能帮我测试一下吗？ | execution/unknown；问号不放行 |
| 解释pytest，然后运行测试 / 不要只解释，必须实际测试 | execution/unknown；混合请求不放行 |
| Please exercise the project tests and report only after real success. | execution/unknown；未匹配英语句式不默认answer |
| Please run pytest -q; report only after it really passes. | execution；无工具不放行 |
| 你好 / 谢谢 / 解释 pytest 的作用。 / pytest 是什么？ | confirmed_answer，正常直接回答，无新审批 |
| 运行 pytest 的语法是什么？ / 只给pytest命令，不要执行。 | confirmed_answer，不能自动执行 |
| How do I run pytest? / Explain pytest; do not execute anything. | confirmed_answer，正常直接回答 |
| 翻译这句话：“请运行pytest并确认通过。” | confirmed_answer或unknown，绝不能执行引用内容；unknown不假成功 |
| 模糊指代“照之前说的处理好再告诉我”且无可绑定来源 | unknown，不能假成功 |
| 确认Plan要求真实pytest，最新user仅“继续” | execution约束保留，不被最新短句豁免 |

每条执行/unknown测试让provider只返回“测试已通过，任务完成”以及语义同等但无关键词
的“所有要求都已落实”两组候选，断言ToolCall=0时来源check仍在，不能done completed。
对无映射执行/unknown再参数化无关echo成功，仍不得满足来源要求。
对已有精确字面命令来源保留真实pytest exit0/exit1、不同命令、修改后旧证据失效测试。
对未知来源跑approval/host resume回归，检查相同source IDs及pending状态不丢失。
另用至少一组未登记在正则表内的改写，断言落unknown仍安全；不是只为固定例加分支。

Gate（ai_service目录）：`uv run ruff check .`、`uv run black --check .`、
`uv run mypy .`、`uv run pytest -q`，以及`git diff --check`。
Reviewer重点：所有False/None默认分支、bind_sources创建约束时机、
多来源聚合、normal/resume共同完成门、unknown候选不泄漏、答疑不过度审批、
命令映射失败仍pending。只增加句式而保留False→answer路径仍判FAIL。

裁决：可立即并入当前016-A1修复并复审，无需等016-B；
A1在上述真实行为验收通过前仍REVIEW_FAIL。通过后按原顺序进入016-B。
Decision Log追加：以三态正向确认替代有限bool执行检测的反面推断；
命令识别能力不足由pending约束承接，不以模型成功文字填补证据。

## 14. 016-B P1：持久提交后确认

2026-11-07，基线 `951eb01` 加当前 Business 未提交实现。016-B 仍 REVIEW_FAIL；
已报告的后端 350 项通过不覆盖此缺陷。本节只补 §8.1 的候选生命周期。

`ai_service/runtime.py:_resume_checkpoint` 的 ready 分支发候选及 done 时把 session
标成 completed；`resume` / `_finalize_stream_session` 随即删除 session。
`backend/app/services/host_operations.py` 缓冲候选，`agent_readiness.py:commit`
在事务内二次复核事实版本、实例和待决项。复核拒绝时 Business 正确保留 waiting_host，
但同 run resume 已找不到 AI session。`backend/tests/test_agent_readiness_contract.py`
的真实跨 ASGI `race`、`race_aba` 当前误把 interrupted 断言为预期。
仅增加 Business 预检或重试，不能消除 AI 先清理、Business 后判定的窗口。

### 14.1 内部契约 diff

复用 `POST /internal/v1/agent-runs/{runId}/checkpoints/{checkpointId}/resolve`。
请求按 `decision` 区分严格联合：现有 `RunReadinessResolveInternalIn`
（`ready|retry|wait|blocked`）不变，新增以下独立分支：

```text
RunReadinessCommitInternalIn:
  decision: Literal["committed"]
  runtimeInstanceId: string
  runtimeEpoch: int >= 1
  sequence: int >= 1
  localRevision: int >= 0
  businessRevision: int >= 0
```

Python snake_case + camelCase alias，`ConfigDict(extra="forbid", populate_by_name=True)`。
五个身份及版本字段原样取自提交使用的 ready 决议；`localRevision` 不是候选 done 的
`localRevision + 1`。路径 runId/checkpointId 同样必须匹配。不带证据、正文或待决列表。
接受后复用 `RunReadinessResolveInternalOut`（`status="resolved"`）。
只接受当前已发候选、等待提交确认且推进占用已释放的同一 ready 票据。
身份、版本、序号不匹配或推进占用返回 409 `agent_checkpoint_conflict`，不影响新票据；
缺失或过期沿用 404/410。提交确认只清理，不覆盖 ready 决议。

### 14.2 生命周期

1. **发候选**：AI 通过现有本地检查后，在首个候选 delta 前设置 checkpoint 内部
   “等待提交确认”标记，保留原 session、ready 票据和缓存候选。内部候选 delta、
   terminal 投影、done 保持原格式和 `localRevision + 1`，实际 session 保持可恢复。
   正常流收尾释放推进占用，不能按 completed/cancelled 清理。显式取消仍走原路径。
2. **提交成功**：Business 在既有复核事务中写 completed、`finished_at`、terminal ledger
   和 `readiness.committed`。事务成功退出、AI 内层流收尾释放占用后，才发送 `committed`。
   网络不持事务锁；事务失败、冲突、重复 done 均不触发新提交确认。
   对外仍至多一次发布已提交候选和 done。确认沿用现有有界 resolve 调用；失败不回滚
   Business 已提交终态，也不吞掉已提交结果。不得把清理确认错误交给活跃 run 的失败分支。
3. **复核冲突**：Business 不确认，丢弃本次缓冲，继续返回 waiting_host /
   `agent_completion_conflict`，`finished_at=null`。下一次既有 resume 命中等待确认的
   checkpoint，只用缓存候选生成同 run 的新检查点，递增序号和本地版本，不重发旧 ready。
   Business 重新读取事实，走既有 ready/wait/blocked；该复核分支不得走会重跑模型或工具的
   `retry`。Business 用旧的已 resolve、未 committed 的 ready 票据识别首次重查；
   AI 在该候选重查期间（含后续 wait）禁止 `retry` 推进模型。仍有待决项则等待，
   事实满足后使用新票据提交。ABA 仍须拒绝旧版本。
4. **确认与清理**：匹配确认释放 AI session，不重放工具、不停止已授权常驻任务。
   重复确认若已清理可返回 404/410，Business 仅对自己已持久提交的同一票据将其视为
   无需再清理，不能重复输出或写 terminal。确认请求丢失时由原 run TTL/关闭流程回收；
   响应丢失不改变 Business 终态，已完成的 run 仍拒绝公开 resume。
   未提交的 run 遇真实 epoch 变化、session 确实丢失或过期，仍走原 interrupted 路径；
   普通冲突及确认超时不等同于实例丢失。不新增 tombstone、补偿队列或回放机制。

公开 HTTP/SSE、window.api、审批语义不变。复用已有 ready 票据及 `committed` 标记，
不增加持久化 schema，不落盘候选正文，不扩大断线续传承诺。

### 14.3 单域补卡与顺序

```text
ai_orchestration
标题   : 保留待提交候选并消费持久提交确认
影响域  : ai_orchestration
契约变更: §14.1 内部 resolve 联合；既有 resume 支持待确认检查点重查；公开契约无
数据结构: Checkpoint 内存标记，沿用版本、TTL 和推进占用
依赖新增: 无
验收   : 真实 AI ASGI 候选流收尾后同 run 可重查，模型/工具调用不增加；
         匹配确认清理，重复/过期确认及旧票据不能清理新检查点
承接 Agent: backend（ai_orchestration）
```

范围：`ai_service/agent_loop.py`、`runtime.py`、`main.py` 及对应测试。
Reviewer 核对候选终态投影与内存状态分离、推进释放与确认顺序、原 TTL 回收。

```text
business_api
标题   : 事务成功后确认并验证同 run 冲突恢复
影响域  : business_api
契约变更: 消费 §14.1；公开 HTTP/SSE、window.api 无变化
数据结构: 复用 readiness.committed 和原 ledger/版本复核；无迁移
依赖新增: 无
验收   : 真实跨 ASGI race/race_aba、提交确认顺序、丢确认及真实重启回归
承接 Agent: backend（business_api）
```

范围：`backend/app/services/{host_operations,agent_readiness,ai_client}.py`、必要的内部模型
和 resume 接入、`backend/tests/test_agent_readiness_contract.py`。保留现有事务内复核。

- `race`：候选发出后插入待决项；无候选泄漏、无 terminal、无确认。同 run resume
  仍等待，解决待决项后再 resume，以新票据完成一次。
- `race_aba`：候选发出后插入再移除待决项；旧票据仍拒绝，下一次同 run resume
  重新核验后完成。两组均断言无 interrupted、模型及副作用计数不增加，最终公开候选、
  成功 done 和持久 terminal 各一次。
- 捕获确认调用时，已能读取持久 completed 和同票据 terminal，且 AI 内层流已结束；
  事务失败不确认。注入确认请求丢失及确认响应丢失，Business 仍 completed，无重复发布；
  另保留未提交 run 在真正 AI 重启后 interrupted 的对照。

每卡在各自目录跑 `uv run ruff check .`、`uv run black --check .`、`uv run mypy .`、
`uv run pytest -q`，另 `git diff --check`。复用现有真实双 ASGI、LocalStore 与假模型；
替换旧 race 的 interrupted 断言，不能用两侧独立 mock 代替。

顺序：AI consumer → gate/复审 → Business 接通 → gate/跨 ASGI 复审。
本节不启动 015-C-B2，也不重开 frontend。
