# 011 Terminal 任务面板

状态:PLAN_READY
日期:2026-07-16
基线:`main@a52bf9e`
来源:007 任务卡 9
范围:`frontend` + `business_api` + `ai_orchestration`;`shell` 无代码变更

## Understanding Summary

- 本卡只完成 Agent command-job 的独立任务面板、实时输出、停止、历史恢复和安全重新运行。
- 初次命令仍只由现有 Agent/Bash 工具启动;不新增任意命令输入、交互式 shell 或 PTY。
- AI Service 拥有进程和进程组;Business API 是持久任务与输出唯一事实源;Renderer 只消费 HTTP/SSE。
- 重新运行始终创建新 job,不复活旧 PID、不改变原记录;缺少现有安全重放数据时 `canRerun=false`。
- 实时输出走 AI internal stream → Business 持久化 → Business public SSE;Electron 不代理业务输出。
- 继续服从 009 服务门禁、010 权限审计、TCC、sandbox 和 workspace/cwd containment。
- Git UI 与模型能力/失败降级继续后置。

用户已确认任务卡 9 与上述边界,Understanding Lock 完成。

## 假设与非功能要求

- 单用户、本机 loopback、macOS;数据不上传。
- 每会话最多 3 个后台任务;前台命令默认 30 秒超时。
- Business 每 job 最多持久化 1 MiB 输出;超限丢最早内容并标记 truncated。
- 正常输出到 UI 目标延迟小于 500 ms;慢消费者不得阻塞进程读取或持久化。
- 刷新、切换会话和 Business 重启后历史可恢复;AI/应用重启后的 running job 变为 interrupted。
- 不新增关键依赖;简体中文 UI、错误、日志和注释。

## 非目标

- 不做手动命令输入、stdin、PTY、终端模拟器或 ANSI 全量仿真。
- 不做 Git status/stage/commit(任务卡 8)。
- 不做模型 capability、重试或降级(任务卡 10)。
- 不自动恢复进程,不在应用重启后自动重跑。
- 不做远程主机、容器、Windows/Linux 或多人任务。
- 不新增 Terminal IPC、xterm.js、node-pty、数据库或消息队列。

## 当前能力与缺口

### 已有

- AI `CommandManager`:Bash、前后台任务、输出事件、3-job 限额、process group、TERM→KILL。
- workspace/cwd realpath containment 与 sandbox-exec;Documents/Desktop 受 TCC 约束。
- AI internal command-job event stream 与 kill API。
- Business 后台 syncer、LocalStore job index、每 job 输出 JSONL、1 MiB 环形保留。
- Business list/detail/output cursor/kill API 与 runtime reconciliation。
- Renderer ChatView 有简易任务块、刷新输出和终止按钮。
- 009 已托管 Business/AI sidecar并暴露服务状态。

### 缺口

- 没有独立面板、任务选择、耗时、复制、自动跟随和历史浏览体验。
- 聊天 SSE 关闭后没有独立实时订阅,只能手动 GET。
- 缺少重新运行 public/internal 契约。
- 缺少 `canRerun` 与不可重跑原因;Renderer 会自行猜测。
- 现有 job UI 混在消息区,且没有断线/切会话对账状态机。

## 既有契约冲突决定

1. 004 的“不做任务重启恢复”继续有效:本卡是用户显式重新运行并创建新 job,不是恢复旧进程。
2. 004 的 DB 描述已由 005 LocalStore 架构替代;不引回 PostgreSQL/SQLAlchemy/Alembic。
3. 007 任务卡 9 未冻结 restart;本文补齐,实现 Agent 不得自创。
4. 009:Business ready 才读任务;AI ready 才允许 stop/rerun。AI degraded 时历史仍可读。
5. 010:命令正文不得进入 tool-audit;Terminal 数据不复制到审计或服务日志。
6. Business LocalStore 是持久输出唯一事实源;AI 内存仅为运行和传输缓冲。

无其它冲突。

## 方案

### A.Business public SSE + GET cursor 补偿（采用）

- AI 事件先由 Business 落盘,再广播给 Renderer。
- Renderer 用 public SSE 实时更新;断线后用现有 GET detail/output 对账。
- 满足四层边界,Renderer 或聊天流断开不会丢持久输出。

### B.纯轮询（不采用为主链路）

- 实现简单,但多任务空请求多、实时性较差。
- 仅作为 public SSE 断线后的临时 fallback。

### C.Electron/window.api 转发（禁止）

- 会把命令业务和持久状态回流 shell,破坏 Business 唯一入口。

## 最终数据流

```text
Agent bash tool
  -> AI CommandManager
  -> internal command-job SSE
  -> Business CommandJobEventSyncer
  -> LocalStore job index + bounded output JSONL
  -> Business public command-job SSE
  -> Renderer terminalJobs store / Terminal panel

Renderer stop/rerun
  -> Business HTTP
  -> AI internal kill/rerun
  -> 同一事件与持久化链路
```

Business 必须先提交 LocalStore 事务再广播。事件缺失时前端只向 Business GET 对账。

## 产品语义

### 启动与输出

- 初次 job 沿用 Agent `bash` 工具;本卡不增加手动 start route。
- 前台/后台 job 都进入历史;后台跨聊天轮次存活。
- v1 继续展示合并后的 stdout/stderr 输出,不扩展流分离和 PTY。
- 面板实时追加输出;截断时以 GET 返回的保留区替换本地缓存。

### 状态机

```text
running -> succeeded | failed | killed | interrupted
```

- succeeded:`exitCode=0`。
- failed:非零退出、timeout 或运行错误。
- killed:用户 stop 或 Agent kill 成功。
- interrupted:runtime/应用重启或 reconciliation 找不到任务;不自动恢复。
- 终态不可回到 running;rerun 创建新 id。

### Stop

- 复用 `POST /api/v1/command-jobs/{jobId}/kill`。
- running:AI 终止自有进程组;成功后持久化 killed。
- 已终态:幂等返回当前记录 200。
- AI 不可用:503,不得伪造 killed;后续 reconciliation 可转 interrupted。
- 写请求 pending 时禁用重复点击;失败不自动重放。

### Rerun

- 新增 `POST /api/v1/command-jobs/{jobId}/rerun`。
- Renderer 只提交 `requestId` 与 `confirmed`;不得回传 command/cwd。
- Business 仅使用原 job 已有的私有 command/cwd/workspace/run 记录,不新增 replay template 字段。
- 原记录缺任一必要私有字段、字段失效或版本不支持时 `canRerun=false`。
- 旧 job 不变;新 job 写 `rerunFromJobId`,一律后台运行。
- 相同 requestId 幂等返回同一新 job;不同请求生成不同新 job。
- rerun 重新读取当前 workspace、规则和模式,再次执行 deny/ask/sandbox/TCC/cwd 校验。
- ask/敏感操作必须确认;builtin/user deny 即使 confirmed/YOLO 也拒绝。
- running job 不可 rerun。

## OpenAPI 冻结

Pydantic 统一 snake_case + `Field(alias='camelCase')` + `ConfigDict(extra='forbid', populate_by_name=True)`。

### 保留

```text
GET  /api/v1/conversations/{conversationId}/command-jobs
GET  /api/v1/command-jobs/{jobId}
GET  /api/v1/command-jobs/{jobId}/output?cursor=<offset>
POST /api/v1/command-jobs/{jobId}/kill
```

- list 继续返回当前会话全部 job,按 `updatedAt DESC,id ASC`;不在本卡增加分页。
- output 正文只由 output endpoint/SSE 返回,不进入 list。

### 新增

```text
GET  /api/v1/conversations/{conversationId}/command-jobs/stream?cursor=<eventCursor>
POST /api/v1/command-jobs/{jobId}/rerun
```

### Additive fields

现有 `CommandJobOut` 保持兼容并增加:

```python
display_command: str = Field(alias="displayCommand")
cwd_relative: str | None = Field(alias="cwdRelative")
duration_ms: int | None = Field(alias="durationMs")
can_stop: bool = Field(alias="canStop")
can_rerun: bool = Field(alias="canRerun")
rerun_block_reason: str | None = Field(alias="rerunBlockReason")
rerun_from_job_id: str | None = Field(alias="rerunFromJobId")
```

- `displayCommand` 为现有 command 的安全展示投影;Renderer 新面板不得显示 process/runtime 内部字段。
- `cwdRelative` 优先展示;不存在时显示“工作区根目录”,不显示绝对路径。
- `canRerun` 由 Business 计算;前端不得推导。

```python
class CommandJobRerunIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    request_id: UUID = Field(alias="requestId")
    confirmed: bool = False
```

成功返回 201 `CommandJobOut`。

### Public SSE

顶层沿用 `message/error`;心跳用 SSE comment。

```json
{
  "kind": "command_jobs_snapshot",
  "conversationId": "conv",
  "jobs": [],
  "eventCursor": 100,
  "reset": true
}
```

```json
{
  "kind": "command_job_started|command_job_output|command_job_status",
  "conversationId": "conv",
  "jobId": "job",
  "eventCursor": 101,
  "job": null,
  "output": "",
  "outputCursor": 20,
  "truncated": false
}
```

- cursor=0 或早于 retainedStart:先发 snapshot(`reset=true`)。
- 有效 cursor:重放该会话遗漏事件后进入实时等待。
- started/status 携带完整 `job`;output 携带增量 output/cursor/truncated。
- 15 秒 heartbeat comment。
- 每订阅 queue 最大 256 事件;溢出发 `error code=command_job_stream_overflow` 后关闭。
- 前端溢出/断线后 GET list + running job output 对账再重连。
- eventCursor 不进 localStorage;刷新/切会话从 0 重建。

### Errors

| HTTP | code | 处理 |
|---|---|---|
| 400 | `invalid_output_cursor` | 从当前保留区重读 |
| 400 | `invalid_command_job_rerun_request` | 修正请求,不自动重放 |
| 403 | `command_job_rerun_denied` | deny,不得绕过 |
| 403 | `workspace_tcc_permission_denied` | 引导恢复权限 |
| 404 | `command_job_not_found` | 刷新列表 |
| 409 | `command_job_running` | running 不可 rerun |
| 409 | `command_job_not_rerunnable` | 私有数据缺失/失效 |
| 409 | `command_job_confirmation_required` | 用户确认后同 requestId 再提交 |
| 409 | `command_job_workspace_changed` | workspace/cwd 已变 |
| 409 | `command_job_limit_reached` | 等待或停止活动任务 |
| 503 | `ai_service_unavailable` | 历史可读,操作禁用 |
| 503 | `sandbox_unavailable` | 禁止无沙箱执行 |
| 503 | `command_job_stream_unavailable` | fallback GET |

所有写请求禁止自动重放。

## Internal AI diff

保留 internal events stream 与 kill;新增:

```text
POST /internal/v1/command-jobs/rerun
```

```python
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
```

- raw command/workspace 仅在 internal loopback 请求存在,不得进入 public SSE、tool-audit或日志。
- AI 重新跑当前 permission decision、realpath containment、sandbox/TCC 与 3-job 限额。
- 新 job 事件携带 `requestId/rerunFromJobId`;运行时内 requestId 幂等。

## 安全与可靠性

- workspace 使用当前 conversation 绑定 realpath;cwd 每次执行前重新解析并限制在 workspace。
- symlink 逃逸拒绝;Documents/Desktop TCC 失败给结构化恢复提示。
- Renderer 不提交 command/cwd,消除 UI 拼接和注入入口。
- AI 继续用固定 executable 参数数组,禁止 Python `shell=True`;command 本身仍受 policy+sandbox约束。
- builtin/user deny、builtin ask和敏感二次确认在 YOLO 下仍有效。
- API Key、完整环境、raw command 不写 public SSE/tool-audit/服务日志。
- AI 只终止自己记录的 PGID,TERM 5 秒后 KILL并 wait;不杀未知进程。
- Business 广播慢订阅不反压持久化;overflow由GET恢复。

## LocalStore

沿用现有目录,只做 additive 字段;旧数据不迁移,缺字段即 `canRerun=false`。

```text
<data_dir>/store/v1/agent/command-jobs/
  index.json
  output/<sha256(jobId)>.jsonl
  events.jsonl
```

### index additive fields

```json
{
  "display_command": "npm test",
  "cwd_relative": ".",
  "rerun_from_job_id": null,
  "rerun_request_id": null,
  "can_rerun": true,
  "rerun_block_reason": null
}
```

- 现有私有 command/cwd/run/workspace 字段继续是唯一重放来源;不新增 replay template。
- 缺任一字段的旧 job 不补数据、不猜测,`can_rerun=false`。
- rerun requestId 与新 job 关联,在同一 LocalStore transaction 内去重。

### output

- 继续使用现有 JSONL output chunks 与 1 MiB 环形截断;本卡不改 cursor 单位。
- append output + update index 在同一 LocalStore journal transaction。
- 1 MiB 环形截断即压缩/控制策略;不增加 gzip/归档和永久双写。

### delivery events

- `events.jsonl` 仅保存安全 public payload和Business eventCursor,不是任务事实源。
- 最大 10,000 事件或4 MiB;丢最早事件并更新retainedStart,不归档。
- 损坏/缺失时从job index生成snapshot基线;output由GET cursor恢复。
- 复用LocalStore asyncio/fcntl/journal/repair;不新增索引或依赖。

## Renderer 信息架构

- ChatHeader 增加 lucide Terminal 按钮和running计数。
- 桌面为ChatView底部可折叠dock:左任务列表,右输出;窄屏为全宽drawer。
- 显示displayCommand、cwdRelative、状态、exitCode、耗时、更新时间和截断提示。
- 支持自动跟随开关、复制保留输出、跳到底部。
- stop仅running;rerun仅canRerun。确认弹窗说明“创建新任务,原任务不变”。
- 不可重跑显示rerunBlockReason,无隐藏入口。
- 打开面板GET list/output后连接SSE;切会话abort旧连接并从cursor=0重建。
- SSE断线按1/2/5/10秒重连;断线期间每2秒仅轮询running jobs,恢复后停止。
- Business unavailable显示“集成未就绪”;AI degraded时历史可读、stop/rerun禁用。

## 分域边界

| 域 | 负责 | 不负责 |
|---|---|---|
| frontend | 面板、Pinia、HTTP/SSE、断线对账、确认/错误UI | 进程、fs、命令解析、持久化 |
| business_api | public API/SSE、LocalStore、rerun编排、reconciliation | 执行命令、import langchain/openai |
| ai_orchestration | 进程、输出、policy/sandbox/TCC、kill/rerun | 读业务store、直接服务Renderer |
| shell | 复用009 sidecar托管与状态 | command job、输出代理、Terminal IPC |

## 任务卡 A

```text
ai_orchestration

标题   : 为现有 command-job 链路补齐安全 rerun
影响域  : ai_orchestration
契约变更: 新增 POST /internal/v1/command-jobs/rerun;事件增加 requestId/rerunFromJobId
数据结构: 无业务存储;仅运行时 requestId 幂等映射
依赖新增: 无
验收   : - rerun重新执行当前权限、workspace/cwd、TCC、sandbox和3-job限制
         - deny不可绕过,ask需confirmed,新job id且旧job不变
         - PGID stop/shutdown无僵尸;internal payload不写日志
承接 Agent: backend(声明子域 ai_orchestration)

文件范围: ai_service/commands.py、runtime.py、main.py、schemas.py及对应tests
Gate: ruff check ai_service; black --check ai_service; mypy ai_service; pytest ai_service -q
E2E:普通/deny/ask/YOLO敏感、TCC拒绝、cwd逃逸、并发上限、重复requestId
回滚点:移除internal rerun,保留原Agent启动/kill
Reviewer:AI不读store;无shell=True;安全边界和进程清理未弱化;Clean-room
```

## 任务卡 B

```text
business_api

标题   : 提供 command-job 实时SSE与rerun持久编排
影响域  : business_api
契约变更: 新增public stream/rerun;CommandJobOut additive安全展示与canRerun字段
数据结构: command-job index additive字段+bounded events.jsonl;旧数据不迁移
依赖新增: 无
验收   : - AI事件先落盘再广播,SSE replay/reset/overflow后GET恢复
         - rerun只读现有私有字段,requestId幂等,缺字段canRerun=false
         - 1MiB截断、重启interrupted、AI不可用历史可读
         - public SSE/log/audit无raw command、绝对路径、API Key
承接 Agent: backend(声明子域 business_api)

文件范围: backend/app/api/agent_runtime.py、schemas/agent_runtime.py、services/agent_runtime.py、services/ai_client.py、store.py及tests
Gate: ruff check backend; black --check backend; mypy backend; pytest backend -q
E2E:长任务断聊继续、SSE断线恢复、stop、rerun、缺字段、Business/AI重启
回滚点:关闭stream/rerun路由,保留现有GET/kill和输出事实
Reviewer:Business不执行命令;持久化先于广播;LocalStore恢复;敏感字段边界;Clean-room
```

## 任务卡 C

```text
标题   : 实现Terminal任务面板与实时恢复交互
影响域  : frontend
契约变更: 消费011 list/detail/output/stream/kill/rerun;SSE顶层/window.api不变
数据结构: terminalJobs Pinia setup store仅内存;禁止localStorage
依赖新增: 无
验收   : - 任务列表、实时输出、状态/exitCode/耗时/cwd/截断/复制
         - SSE断线/刷新/切会话GET重建无重复
         - stop/rerun确认与服务门禁正确,写请求不自动重放
         - canRerun=false明确展示原因,不回传command/cwd
承接 Agent: frontend

文件范围: renderer stores/terminalJobs.ts、components/terminal/**、ChatHeader.vue、ChatView.vue及最小chat store移交
Gate: cd apps/desktop && npm run lint; npm run typecheck:web; terminalJobs纯逻辑测试
E2E:长任务、切会话、断SSE、stop、rerun、不可重跑、AI degraded、窄屏
回滚点:隐藏Terminal入口并恢复现有简易任务块
Reviewer:仅renderer;无Node/IPC/新依赖;无localStorage;无请求风暴;Clean-room
```

shell不派实现卡:009能力足够;最终只做打包回归,禁止新增Terminal IPC。

## 顺序与并行

1. 契约冻结后A/B/C可并行写类型、fixture和单测。
2. B真实internal接线等待A的rerun/event fixture通过。
3. C真实HTTP/SSE联调等待B的OpenAPI/SSE fixture通过;此前显示“集成未就绪”,不用假数据。
4. 联调:Agent启动→持久输出→public SSE→stop→rerun→断线对账→runtime重启interrupted。
5. 各域gate全绿后Reviewer做联合与009打包态E2E。
6. 本卡PASS后才进入任务卡8;任务卡10继续后置。

## 验收矩阵

- 自动:AI rerun/policy/process;Business SSE/LocalStore/reconcile;Frontend去重/generation/gating。
- 真实:长任务、快速输出、1MiB截断、切会话、刷新、断线、stop、rerun、缺私有字段。
- 权限:~/code、Documents/Desktop允许与拒绝、cwd移动、symlink逃逸、sandbox unavailable。
- 恢复:Business重启继续同步;AI/Uikana重启后旧running→interrupted。
- 打包:`npm run build:unpack`,无仓库/uv/npm环境运行;Cmd+Q无孤儿;日志无敏感字段。
- Clean-room:Proma只作黑盒视觉/行为参考,禁止读、复制源码/CSS/文案/资产。

## 风险与失败处置

| 风险 | 处置 |
|---|---|
| 慢UI反压 | 256事件queue;overflow关闭后GET对账 |
| internal/public重复 | AI cursor与Business eventCursor分离;job+cursor去重 |
| rerun绕过权限 | 当前规则重新判定;ask确认;deny不可绕过 |
| 旧job字段不全 | canRerun=false,不迁移、不猜测 |
| AI重启假running | runtime reconciliation转interrupted |
| 退出孤儿 | CommandManager.close+PGID TERM/KILL+打包检查 |
| events损坏 | repair后snapshot+GET恢复,失败503不伪造 |

## 完成定义

- 三张任务卡gate和Reviewer联合E2E PASS。
- 实时输出无需手动刷新;断线/刷新/切会话能从Business恢复。
- stop清理自有进程组;rerun创建新job且重新执行安全边界。
- 缺安全重放数据明确不可重跑;没有隐式命令存储扩展。
- AI/应用重启后running稳定转interrupted,不自动恢复。
- 无PTY、手动命令输入、Git、模型降级、Terminal IPC或新关键依赖。

## Decision Log

1. 采用Business public SSE + GET补偿,不采用Electron转发。
2. rerun创建新job,不是恢复进程;旧job不可变。
3. 初次启动仍只来自Agent,不新增手动命令能力。
4. 仅复用现有私有job字段;不新增replay template,缺字段canRerun=false。
5. Business是持久输出唯一事实源;AI只保留运行态缓冲。
6. list/output现有契约保持兼容,本卡只做additive字段与路由。
7. shell零代码,复用009。
8. Proma仅黑盒参考,保持Clean-room。

## 破坏性变更

无。LocalStore与OpenAPI均为additive;旧job不迁移,缺字段直接`canRerun=false`。
