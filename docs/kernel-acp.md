# Uikana 内核接入与迁移

macOS 开发启动和打包从仓库的 `kernel/` 按需编译 `uikana-kernel`。在 `apps/desktop` 可运行 `npm run build:kernel` 单独构建。Go 缺失且需要重新编译时将显示安装提示。Electron 通过 `UIKANA_KERNEL_BINARY` 把程序路径传给业务 API。应用资源包含 MIT 许可与第三方声明。 [构建说明](../kernel/README.md)

## 会话和事件

| 入口 | 行为 |
| --- | --- |
| `POST /api/v1/chat/stream` | 所有会话经 ACP 发给 内核。已有原生会话使用 `session/resume`。首次使用时把已有可见历史作为 embedded resource。 |
| Agent run 列表与详情 | 返回原生回合状态、期间的审批和工具步骤。Goal 状态随回合保存。 |
| `POST /api/v1/agent-runs/{id}/approvals/{id}` | 响应当前 ACP 审批。Plan 在 `exit_plan_mode` 时请求确认，批准后沿同一流继续。 |
| `POST /api/v1/agent-runs/{id}/steer` | 追加指引，转发固定版本声明的 ACP steer 扩展。 |
| `POST /api/v1/agent-runs/{id}/goal/pause` | 使用原生 Goal 暂停。用户继续时通过 `resumeGoal` 入参与同一原生会话衔接。 |
| `GET /api/v1/conversations/{id}/kernel/files` | 原生 Git 改动、逐文件 Diff 及 内核 检查点列表。 |
| `POST /api/v1/conversations/{id}/kernel/rewind/{preview,decision}` | 在空闲原生会话预览代码回退，确认后提交同一份计划。未确认预览 90 秒过期。 |
| `POST /api/v1/conversations/{id}/kernel/compact` | 向空闲原生会话请求压缩，使用与该会话聊天相同的模型渠道。自动压缩由 内核 执行。 |

### 会话权限

`GET/PUT /api/v1/conversations/{id}/tool-settings` 沿用 `toolApprovalMode`。读回值为 `auto`（完全自动）或 `plan`（计划模式）。旧客户端提交的 `ask` 和 `yolo` 均按 `auto` 保存。已有存量值在读取时归一，无需迁移。运行中切换由业务 API 对当前 内核 会话调用 `session/set_mode`，成功后保存。确认计划后切回完全自动。

完全自动采用 内核 的最高执行档，显式询问规则沿用原生规则确认。未绑定工作区时依然使用原生只读执行档。当前会话授权使用 ACP 的 `allow_always`，并遵守禁止规则和沙箱。审批对象新增 `allowAlways`，为真时可提交 `decisionScope: "conversation"`。计划、原生单次敏感确认和 PowerShell 采用单次审批。旧的单次批准和拒绝请求继续可用。

ACP 扩展方法和 `_meta` 供应商键使用 `uikana.local` 命名空间。SSE 外层继续使用 `message`、`delta`、`done`、`error` 和 `abort`。工具、审批和终态以 内核 的事件为准。`kernel_plan` 提供原生计划，`kernel_goal` 提供目标状态，`kernel_usage` 提供上下文用量或回合 Token。`done.status` 可为 `completed` 或 `paused`。

## 025 契约变更

按 OpenAPI 的方法与路径组合统计，业务 API 从 114 个操作调整为 90 个。上表中的 steer、目标暂停、文件读取、回退预览与确认、压缩共增加 6 个操作。原聊天流、运行状态与取消、审批、会话历史、工作区、扩展管理和知识库索引路由继续使用其对应入口。

| 退役路径 | 操作 |
| --- | --- |
| `/api/v1/conversations/{id}/run-options` | GET、PUT、DELETE |
| `/api/v1/conversations/{id}/plans/active`、`/plans/{planId}/decision`、`/goal` | 计划读取、计划决定、目标读取 |
| `/api/v1/chat/goal/renew` | POST |
| `/api/v1/agent-runs/{id}/inputs`、`/resume/stream` | POST |
| `/api/v1/agent-operations/{id}`、`/api/v1/conversations/{id}/agent-operations` | GET |
| `/api/v1/conversations/{id}/command-jobs`、`/command-jobs/stream`、`/api/v1/command-jobs/{id}`、`/output`、`/kill`、`/rerun` | 命令任务列表、订阅、详情、输出、停止及重跑 |
| `/api/v1/agent-runs/{id}/file-changes` 与 `/{changeId}` | GET、PATCH |
| `/api/v1/conversations/{id}/turn-restores/preview` 与 `/{requestId}` | POST、GET、PUT |
| `/api/v1/conversations/{id}/context-compression-settings`、`/context-compressions`、`/context-compressions/{compressionId}`、`/context-compressions/active` | 旧压缩设置、历史、手动登记与激活 |

聊天请求新增 `resumeGoal` 和 `resetSession`。原 `goalText`、`planId`、`goalPlanning`、`goalPlannerModel` 及旧 Harness 运行选项与来源票据随旧入口退役。会话删除请求还原为单次删除，运行中的会话先停止回合。旧的回合恢复票据、命令作业、宿主操作、压缩任务和文件改动审批事件随对应路由退役。工具仍发送 `tool_call_started`、`tool_call_progress`、`tool_call_done`。命令记录保存真实命令与已知终态。外部模型的原始凭据留在 Business API。

内部 Python 服务只保留 RAG 路由。服务就绪检查为 `GET /internal/v1/rag/health`，检索为 `POST /internal/v1/rag/search`。`window.api` 接口继续用于系统胶水。

## 数据与权限

- 可见消息、工作区绑定、审批规则、扩展和知识库设置沿用 JSON/JSONL。原生会话映射和终态分别保存到 `store/v1/kernel/conversations/` 和 `store/v1/kernel/runs/`。
- 未绑定工作区的会话在隔离目录内以 内核 只读模式运行。绑定工作区的文件和命令工具继续使用工作区、macOS 和 内核 沙箱约束。命令沙箱网络关闭。
- 默认使用 内核 自动档，已保存的询问模式有效，历史 YOLO 设置按自动档执行。旧规则按可映射的工具类别收紧。旧 MCP 否决和询问规则无法映射时停用外部 MCP。
- Uikana 通过 ACP 注册已启用的 MCP，开回合前暂存已验证的 Skill。知识库 MCP 工具以回合授权访问现有 Chroma 索引。文本和图片分别使用 ACP embedded resource 和 image。
- 原生控制进程只监听临时回环端口。Business API 使用私有 token 文件，并校验恢复的工作区和会话。普通目录的文件检查点支持代码回退，逐文件 Git Diff 需要 Git 工作区。原生命令未追踪的副作用由回退预览提示。
- 目标、委派和压缩遵循 内核 运行机制。旧的跨项目团队调度、独立任务登记、逐项项目验收和宿主扩展安装事件已经退役。Uikana 的独立终端任务控制替换为原生命令执行记录。

## 本地数据升级

业务 API 在持有 LocalStore 写锁时执行一次升级。旧原生目录与登记记录先完整备份到 `<data_dir>/migration-backups/kernel-v1/`，再复制到 `<data_dir>/kernel/` 及 `store/v1/kernel/`。迁移保留会话 ID、原生记录、工作目录、历史消息、配置及检查点。旧错误码在新投影中归一。旧隔离工作目录兼容原路径，供已有原生会话续接。

备份和原生文件通过临时目录发布。会话映射、终态投影和完成标记由同一 LocalStore 事务提交。升级重试保留已有的新数据。需要回退时先停止使用新资料的应用，再从备份恢复旧版登记记录与原生目录。升级后新增的回合保存在新目录，回退前应单独保存。

## 验证入口

在 `backend` 运行 `uv run pytest -q tests/test_kernel_acp.py`，用源码构建的内核、实际 Business API 和本地模型夹具执行自动化回归。独立检索服务在 `ai_service` 运行 `uv run pytest -q`。桌面端执行 `npm run build` 和 `npm run test:browser`。
