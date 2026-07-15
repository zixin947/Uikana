# Reasonix 式 Agent 命令运行时

## 任务卡

标题    : Reasonix 式 AI 命令执行、审批与后台任务
影响域   : frontend, business_api, ai_orchestration, shell
契约变更 : 新增 workspace、tool settings、approval、command jobs API；SSE 顶层事件保持 message/delta/done/error/abort，工具事件使用 message.kind；window.api 新增 workspace.selectDirectory
数据结构 : conversations 増加工作区和审批模式；新增 agent_runs、agent_run_approvals、command_jobs、tool_permission_rules、ai_runtime_state；Alembic revision 为 20260714_0007_add_agent_tool_runtime
依赖新增 : 无
承接 Agent: backend(business_api -> ai_orchestration -> shell)，frontend（契约冻结后并行）

## 已冻结决策

- AI Service 内置 Agent loop、Bash 工具、审批暂停/恢复、前后台进程和运行态任务；不直接读写数据库。
- Business API 是持久状态唯一写入方，保存会话工作区、审批模式、权限规则、Agent run 和任务记录。
- 每个会话绑定 canonical realpath 工作区；Fork 继承工作区与审批模式，不继承任务和会话临时授权。
- 第一版仅支持 macOS、单用户和回环地址；不做手动 PTY、远程执行、多用户或任务重启恢复。
- 前台命令超时 30 秒；每会话最多 3 个后台任务；每任务最多持久化 1 MiB 环形输出。
- 工具权限 UI 为“询问 / 自动 / YOLO”。权限优先级为 deny > ask > allow > readOnly allow > mode fallback；YOLO 不绕过 deny、ask 或沙箱。
- macOS 必须先探测 /usr/bin/sandbox-exec 并跑只读 smoke command；探测失败即禁用 Bash，返回 sandbox_unavailable，不允许无沙箱降级。
- sandbox profile 允许读工作区，写工作区 realpath 与系统临时目录，禁止写其他普通路径；第一版不承诺网络隔离。
- 命令使用独立 process group；终止时先 SIGTERM，5 秒后 SIGKILL。
- waiting approval 内存状态 TTL 为 1800 秒；AI Service 重启、TTL 过期或事件补偿失败后只能标记 interrupted。

## OpenAPI

- GET/PUT /api/v1/conversations/{conversationId}/workspace
- GET/PUT /api/v1/conversations/{conversationId}/tool-settings
- GET/POST /api/v1/conversations/{conversationId}/tool-permission-rules
- DELETE /api/v1/tool-permission-rules/{ruleId}
- GET /api/v1/agent-runs/{runId}
- POST /api/v1/agent-runs/{runId}/approvals/{approvalId}
- POST /api/v1/agent-runs/{runId}/resume/stream
- GET /api/v1/conversations/{conversationId}/command-jobs
- GET /api/v1/command-jobs/{jobId}
- GET /api/v1/command-jobs/{jobId}/output?cursor=<offset>
- POST /api/v1/command-jobs/{jobId}/kill
- DELETE /api/v1/conversations/{conversationId}?confirmTerminateJobs=true

POST /api/v1/chat/stream 不接受 toolApprovalMode 副本；conversations.tool_approval_mode 是唯一来源。前端必须 await tool-settings PUT 成功后才能发送消息。

存在运行任务时，普通 DELETE 返回 409 conversation_has_running_jobs。确认删除先终止全部任务，任一终止失败则不删除并返回 command_job_kill_failed。

所有 Pydantic 模型使用 snake_case Python 属性、Field(alias="camelCase")、ConfigDict(extra="forbid", populate_by_name=True)。

## SSE 与状态机

顶层事件保持 message、delta、done、error、abort。message.kind 支持 assistant_start、tool_call_started、tool_call_progress、tool_call_done、approval_requested、approval_resolved、command_job_started、command_job_output、command_job_status、run_status。

审批时发送 approval_requested，随后 done(status="waiting_approval") 并关闭流。审批成功后通过 resume/stream 继续，避免 SSE 长时间等待人工操作。

Agent run：running -> waiting_approval -> running -> completed/failed/cancelled；运行时丢失时转 interrupted。

Command job：running -> succeeded/failed/killed；运行时丢失时转 interrupted。

## Runtime 与输出同步

- AI Service 启动生成 runtimeInstanceId、runtimeEpoch 和 startedAt，并提供 /internal/v1/runtime/health。
- Business API 维护 15 秒 lease，在启动、调用 AI 前和查询 run/job 前 reconciliation；AI runtime 不认识的活动记录标 interrupted。
- AI Service 提供 /internal/v1/command-jobs/events/stream?since=<cursor>；Business API 独立同步循环持续落库后台输出和状态。
- AI Service 仅保留断线补发短缓冲；1 MiB 持久环形缓冲只由 Business API DB 维护。
- GET job output 始终读 DB；AI Service 不可用时仍返回已持久化输出，并先按 lease 修正 stale 状态。

## DB 变更

conversations：workspace_path、workspace_platform、tool_approval_mode。

agent_runs：run 身份、会话/触发消息、状态、工作区快照、模式、模型、runtime instance/epoch、错误与 interrupted 原因、时间戳。

agent_run_approvals：run、工具、subject、args、pending/approved/denied/expired、once/conversation/workspace scope 和时间戳。

command_jobs：run/会话、命令、cwd、进程组、状态、退出码、后台标记、DB 环形输出及 offset、runtime instance/epoch、interrupted 原因和时间戳。

tool_permission_rules：conversation/workspace scope、tool、完整 command literal/glob subject、allow/ask/deny 和来源。

ai_runtime_state：单例 runtime instance、epoch、seen_at 和时间戳。

## 权限能力边界

- v1 所有 bash 调用均视为 writer；不以字符串猜测复合 shell 命令的读写性质。
- 用户规则只匹配完整命令 literal/glob；不做 segment 级拆分。
- 内置 deny 至少覆盖 sudo/su、根目录 rm -rf、shutdown/reboot、launchctl/security、ssh/scp、远端 rsync、curl|sh/wget|sh。
- 内置 ask 至少覆盖 rm/mv/cp、git push/reset/clean、npm install、pip install。
- bash_output 与 wait 为 readOnly；kill_shell 为 writer。

## 实施顺序

1. business_api：migration、Pydantic/OpenAPI、runtime reconciliation、DB output cursor 和删除会话 409 契约。
2. 与第 1 步并行：frontend 按冻结契约实现 UI/store；暂不改变进程。
3. ai_orchestration：runtime identity/health、job event stream、Bash、权限、审批恢复和进程管理。
4. shell：workspace directory picker，main/preload/d.ts 三处同步。
5. frontend 完成 SSE 工具事件、审批卡、任务输出和终止联调。
6. 断线、AI/Business API 重启、审批 TTL、运行任务删除、输出截断集成测试。
7. 各域 gate 后交 reviewer。

## 验收

- workspace 选择与 Fork 继承正确，路径保存为 realpath。
- 询问/自动/YOLO 持久化；deny/ask 与 sandbox 在 YOLO 下仍生效。
- 前台超时、后台并发上限、1 MiB 输出、增量 cursor、wait/kill 均有测试。
- AI Service 或 Business API 任一重启后，活动 run/job 不会永久显示 running。
- sandbox-exec 探测失败时 Bash 被禁用且不降级。
- npm run typecheck && npm run lint 通过。
- backend 与 ai_service 的 ruff、black、mypy、pytest 通过。
- alembic upgrade head、downgrade -1、再次 upgrade head 通过。

## 非目标

- 手动终端/PTY。
- Linux/Windows 首版执行支持。
- 远程主机、公网执行、多人工作区。
- durable Agent checkpoint 或后台任务重启恢复。
- AI 层读写业务数据库或向前端返回 API key。

## Decision Log

- 采用 AI Service 工具运行时 + Business API 持久化代理，而非 Business API 直接执行或新增独立 Runner 服务。
- 工具状态放 message.kind，保持现有 SSE 顶层事件契约。
- 审批关闭当前 SSE，并通过 resume/stream 恢复。
- 不新增 psutil、LangGraph 或 shell parser 依赖；首版使用标准库、完整命令规则和 macOS sandbox-exec。
- sandbox-exec 不可用时禁用 Bash，不提供无沙箱降级。
