# 007 Proma 功能对标与 Clean-room 核心体验补全

## Understanding Summary

- 本阶段目标是让 Uikana 对标 Proma 的核心 Agent 产品体验,优先补齐“本地完整可用、无 502、审批可恢复、文件修改可审查/撤销”的闭环。
- 对标范围覆盖 Agent 编辑、文件/工作区、Terminal、Git、可靠性、权限管理、模型上下文、产品体验八大域。
- Proma 源码已在本机确认存在,commit 为 `6f365619af79b2a0829e7d5f07492fb12b23fec4`,LICENSE 为 `AGPL-3.0`。
- 用户已在 2026-07-15 正式确认许可证路线:Proma 仅可作为视觉效果、交互流程、功能逻辑和验收行为参考;Uikana 不触发 AGPL-3.0。
- Uikana 当前架构是 Vue/Pinia renderer + HTTP/SSE business_api + 独立 AI Service + JSON/JSONL LocalStore,不能直接照搬 Proma 的 React/Electron 主进程业务结构。
- 本阶段不进入 DMG 打包/签名发布,先完成能力、可靠性、契约和验收收敛。
- 本计划只冻结方案与任务卡,不修改业务代码,不派实现 Agent。

## 假设

- Uikana 继续保持本地单用户、本机回环访问、JSON/JSONL LocalStore,不引回 PostgreSQL/SQLAlchemy/Alembic。
- 唯一执行路线是 clean-room 独立实现;不得直接复制、改写、翻译或移植 Proma 的源码、组件、样式文件、测试、文案、图片/字体/图标/动画资产。
- 当前 Uikana main 基线为 `cfdfa4d6a15ef252e6d4a9b123882c91c4b23b70`,并叠加已实现的 LocalStore、workspace folder、Agent runtime、read/write/edit、Bash、ask/auto/yolo、TCC preflight 和基础审批 UI。
- P0 可以新增必要 OpenAPI/SSE/LocalStore 契约,但不做大规模技术栈替换。
- Proma 同路径对照只用于需求、黑盒行为、视觉效果和验收描述,不是代码复制授权。

## 非功能要求

- 性能:文件树和搜索默认分页/限深,大文件预览与 diff 必须设置行数/字节上限;Terminal 输出继续遵守环形缓冲策略。
- 规模:单工作区常见 1-10 万文件、单会话数百消息、单次 Agent 修改 1-30 个文件。
- 安全隐私:所有工作区文件访问仅限用户已绑定 realpath 工作区;符号链接逃逸必须拒绝;API Key 仍 Keychain/env;审计数据仅写本地 LocalStore。
- 可靠性:Business API/AI Service 断线、重启、SSE 中断、审批过期必须有可恢复或明确 interrupted 状态。
- 维护:每个模块必须记录 Proma 参考证据与 Uikana 独立实现来源;跨域契约由 planner 冻结,实现按 renderer/shell/business_api/ai_orchestration 分域。

## 非目标

- 不在 007 内做 DMG 打包、签名、公证、自动更新。
- 不直接复制 Proma 品牌、商标、Logo、字体、图片、声音、动画资源。
- 不复制、改写、翻译或移植 Proma 源码、组件、样式、测试、文案或资产。
- 不把业务持久化退回 Electron IPC。
- 不引入 React/Tailwind/Radix/Jotai 作为 Uikana 主 UI 技术栈。
- 不引入仅为复制 Proma 实现而新增的技术栈依赖。
- 不做远程主机、多用户权限、云同步或公网执行。

## A. Proma 取证清单

| 项 | 结论 |
|---|---|
| 源码位置 | `/Users/Zhuanz/code case/code case/llm agent/Proma` |
| commit | `6f365619af79b2a0829e7d5f07492fb12b23fec4` |
| LICENSE | `GNU AGPL-3.0` |
| 技术栈 | Electron 39 + React 18 + Vite + Tailwind + Radix + Jotai + TipTap + Sonner + lucide-react |
| Diff 证据 | `apps/electron/src/renderer/components/diff/DiffView.tsx`, `DiffTabContent.tsx`, `TurnFileChangesSummary.tsx` |
| 文件/@文件证据 | `components/file-browser/FileBrowser.tsx`, `file-mention-suggestion.tsx` |
| Git diff 证据 | `apps/electron/src/main/lib/git-diff-service.ts` |
| Agent 状态证据 | `components/agent/*`, `renderer/atoms/agent-atoms.ts` |
| 资产 | Proma 品牌图标、模型 Logo、主题/声音等不得复制;仅可记录黑盒视觉验收目标 |

Clean-room 结论:
- 唯一路线为“行为视觉参考 + Uikana 独立实现”,不再保留任何 Proma 源码级使用路径作为当前可选执行路线。
- Proma 证据只能用于需求拆解、功能命名、截图/操作路径、黑盒行为、视觉验收描述;任务卡不得指示实现 Agent 打开、复制或逐行改写 Proma 代码。
- 必要算法也必须依据公开规范、通用工程知识或 Uikana 自主设计实现,不得从 Proma 代码翻译、改写或移植。
- 第三方依赖如 diff/编辑器库只能因 Uikana 自身需求引入,并需独立许可证与体积审计;禁止引入仅为复制 Proma 实现而新增的技术栈依赖。

## Provenance 规则

- Planner 文档可以引用 Proma 的功能名、用户可见操作路径、截图检查点、黑盒行为和验收目标。
- Planner/实现任务卡不得包含 Proma 可复制代码片段、组件结构逐行说明、CSS/样式 token、测试代码、文案逐句翻译或资产路径复制指令。
- 实现 Agent 不应把 Proma 源码作为实现输入;如需了解目标效果,由 Planner 提供黑盒行为描述或截图级验收点。
- Reviewer 必须做 AGPL 污染扫描:高相似代码、Proma 标识、AGPL/Proma 许可证残留、Proma 资产、Proma 文案、React/Tailwind/Radix/Jotai 等仅为复制 Proma 而引入的依赖。
- 验收目标仍是达到 Proma 同等功能和视觉效果,但实现来源必须独立且符合 Uikana 原生技术栈。

## B. Proma → Uikana 功能对标矩阵

| 域 | Proma 证据 | Uikana 现状 | 缺口 | 实现来源 | 目标域 | 风险 |
|---|---|---|---|---|---|---|
| Agent Diff 审批 | `DiffView.tsx`, `TurnFileChangesSummary.tsx` | 已有 read/write/edit 工具和基础活动展示 | 缺修改前后快照、逐文件接受/拒绝、一键接受/撤销、失败重试 | 行为视觉参考 + Uikana 独立实现 | frontend, business_api, ai_orchestration | 文件快照一致性、撤销误删 |
| 多文件步骤状态 | `agent-atoms.ts`, `AgentMessages.tsx` | SSE 工具事件和审批弹窗 | 缺统一步骤时间线、重试入口、多文件汇总 | 行为视觉参考 + Uikana 独立实现 | frontend, ai_orchestration | SSE 事件过多导致状态分叉 |
| 文件树/预览 | `FileBrowser.tsx`, `DiffTabContent.tsx` | Electron 目录选择 + workspace 保存 | 缺真实文件树、预览/编辑、外部变化刷新 | 行为视觉参考 + Uikana 独立实现 | business_api, frontend | 大仓扫描性能、TCC/权限错误 |
| @文件/@目录 | `file-mention-suggestion.tsx` | 附件和聊天输入基础能力 | 缺 workspace 文件搜索和 mention 注入 | 行为视觉参考 + Uikana 独立实现 | business_api, frontend | 搜索延迟、路径泄露 |
| Terminal/命令 | Proma Agent 工具活动和 CLI 集成 | AI Service CommandManager、后台任务、输出 API | 缺统一终端面板、历史复制、重启、交互式 PTY | 行为视觉参考 + Uikana 独立实现 | ai_orchestration, frontend | PTY 安全和流控 |
| Git 工作流 | `git-diff-service.ts` | 暂无完整 Git UI/API | 缺 status/diff/stage/commit/branch/conflict | 黑盒行为参考;Git 算法依据公开 CLI 规范和 Uikana 自主设计 | business_api, frontend | Git 命令破坏性、冲突展示 |
| Agent 可靠性 | `agent-session-manager`, `agent-service`, `agent-atoms.ts` | runtime epoch、审批、任务输出已有基础 | 缺一键启动、健康恢复、8000/8001 竞态治理、断线续传入口 | 行为目标参考 + Uikana 独立实现 | shell, business_api, frontend | 进程托管边界 |
| 权限管理 | `PermissionModeSelector`, `PermissionBanner`, permission service | ask/auto/yolo 和后端规则基础 | 缺规则 UI、临时/永久授权管理、审计历史 | 行为视觉参考 + Uikana 独立实现 | business_api, frontend | YOLO 边界表达不清 |
| 模型/上下文 | Model/Context UI 相关组件 | 基础 settings、模型列表、上下文控制 | 缺能力标签、token 展示、失败降级、长会话压缩 | 行为视觉参考 + Uikana 独立实现 | business_api, ai_orchestration, frontend | provider 差异 |
| 产品体验 | Search/shortcuts/settings/notifications 组件 | 基础侧栏、设置、聊天页 | 缺完整空/加载/错误、快捷键、通知、会话搜索/归档 | 行为视觉参考 + Uikana 独立实现 | frontend, shell | UI 面积膨胀 |

## C. P0 / P1 / P2 排期

### P0: 本地完整可用与可恢复闭环

1. 服务可靠性:一键启动/健康检查/错误恢复入口,消除 business_api `8000` 与 ai_service `8001` 竞态导致的 502。
2. Agent 文件修改审查:保存修改前后快照,提供逐文件 diff、接受、拒绝、撤销、一键接受/拒绝。
3. 文件工作区基础:真实文件树、文件预览、workspace 搜索、@文件/@目录,支持外部变化刷新。
4. 审批恢复:断线、刷新、AI Service 重启后的审批状态可恢复或明确 interrupted;重复审批幂等。
5. 权限与审计基础:规则列表、临时/永久授权、工具审计历史可见。
6. 命令基础体验:后台任务统一面板、实时输出、停止、重启、cwd、退出码、耗时、复制。

### P1: Git 与完整工作流

1. Git status/diff/stage/unstage/commit/branch 基础 UI 和 API。
2. Agent 修改与 Git diff 联动:从 Agent 改动面板跳到 Git diff,提交前可复查。
3. 文件操作完善:新建、重命名、删除、拖拽添加上下文,删除确认。
4. 模型与上下文:多供应商能力标签、token/上下文窗口展示、失败降级/重试。
5. 会话搜索、归档、重命名批量体验和快捷键。

### P2: 高阶体验与发布前准备

1. 交互式 PTY、终端输入、复杂任务恢复。
2. 长会话自动压缩/总结,更细粒度文件裁剪策略。
3. 通知中心、全局快捷键、完整设置页打磨。
4. 进入 DMG/签名/公证阶段前的 release gate。

## D. 架构边界

| 层 | 负责 | 不负责 |
|---|---|---|
| renderer | Vue UI、Pinia 状态、HTTP/SSE 消费、Diff/File/Git/Terminal/Permission 页面 | fs/git 直接访问、模型 SDK、业务持久化 |
| shell | 原生目录选择、文件外部打开/Finder reveal、服务进程托管、窗口/系统胶水 | LocalStore、Git 业务、AI 工具执行 |
| business_api | OpenAPI、LocalStore、workspace 元数据、文件树/搜索/预览、Git API、权限规则、审计、Agent file-change ledger | import langchain/openai、直接模型调用 |
| ai_orchestration | Agent loop、read/write/edit、Bash/命令任务、工具事件、文件修改快照上报、TCC preflight | 读取业务 store、直接对前端暴露 |

Proma 不能直接搬的部分:
- React/Tailwind/Radix/Jotai 组件不能直接进入 Vue/Pinia renderer。
- Electron main 中承载业务的服务不能搬到 Uikana shell;Uikana 业务必须走 business_api。
- Proma SDK/CLI 进程模型不能绕过 Uikana 的 business_api → ai_service 内部 HTTP 边界。
- Proma 源码、组件、样式、测试、文案、品牌资产和第三方资源均不可复制、改写、翻译或移植。

## E. 契约 Diff

### OpenAPI:必须改

1. Workspace 文件 API
   - `GET /api/v1/conversations/{conversation_id}/workspace/tree`
     - query:`path?: str`, `depth?: int`, `includeHidden?: bool`
     - out:`WorkspaceTreeOut { root, entries: WorkspaceEntryOut[], truncated }`
   - `GET /api/v1/conversations/{conversation_id}/workspace/search`
     - query:`q: str`, `kind?: "file"|"directory"|"all"`, `limit?: int`
     - out:`WorkspaceSearchOut { items: WorkspaceEntryOut[] }`
   - `GET /api/v1/conversations/{conversation_id}/workspace/files/preview`
     - query:`path: str`
     - out:`WorkspaceFilePreviewOut { path, name, kind, size, encoding?, content?, binary, truncated, updatedAt }`
   - `POST /api/v1/conversations/{conversation_id}/workspace/files`
     - in:`WorkspaceFileCreateIn { path, kind, content?, overwrite?: bool }`
   - `PATCH /api/v1/conversations/{conversation_id}/workspace/files`
     - in:`WorkspaceFileUpdateIn { path, newPath?, content?, expectedSha256? }`
   - `DELETE /api/v1/conversations/{conversation_id}/workspace/files`
     - query:`path: str`, `confirm: bool`

2. Agent 文件修改审查
   - `GET /api/v1/conversations/{conversation_id}/agent-runs`
     - query:`hasFileChanges?: bool`, `limit: 1..100 = 50`, `cursor?: str`
     - out:`ConversationAgentRunsOut`;用于刷新/重启后发现 conversation 所属历史 run,不返回 workspacePath、快照或正文
   - `GET /api/v1/agent-runs/{run_id}/file-changes`
     - query:`status?: "pending"|"accepted"|"rejected"|"reverted"`, `limit: 1..200 = 100`, `cursor?: str`
     - out:`AgentFileChangesOut { runId, items: AgentFileChangeOut[], nextCursor?, summary }`;列表不返回正文
   - `GET /api/v1/agent-runs/{run_id}/file-changes/{change_id}`
     - out:`AgentFileChangeDetailOut`;仅此接口按需返回完整 UTF-8 before/after 正文
   - `PATCH /api/v1/agent-runs/{run_id}/file-changes/{change_id}`
     - in:`AgentFileChangeDecisionIn { decision, expectedSha256, idempotencyKey }`
     - out:`AgentFileChangeOut`
   - `PATCH /api/v1/agent-runs/{run_id}/file-changes`
     - in:`AgentFileChangesBulkDecisionIn { decision, items: [{ changeId, expectedSha256, idempotencyKey }] }`
     - out:`AgentFileChangesBulkDecisionOut`;批量为逐项原子、跨项非原子,允许部分失败

3. Git API
   - `GET /api/v1/conversations/{conversation_id}/workspace/git/status`
   - `GET /api/v1/conversations/{conversation_id}/workspace/git/diff?path=...`
   - `POST /api/v1/conversations/{conversation_id}/workspace/git/stage`
   - `POST /api/v1/conversations/{conversation_id}/workspace/git/unstage`
   - `POST /api/v1/conversations/{conversation_id}/workspace/git/commit`
   - `GET /api/v1/conversations/{conversation_id}/workspace/git/branches`

4. Service health
   - `GET /api/v1/system/health`
     - out:`SystemHealthOut { businessApi, aiService, localStore, activeWorkspace?, recoverableActions[] }`

### OpenAPI:可延后

- PTY session API:`/api/v1/terminal/sessions/*`
- 长会话压缩 API:`/api/v1/conversations/{id}/context/compact`
- 全局快捷键配置 API。

### SSE:必须改

保持顶层事件名 `message` / `delta` / `done` / `error` / `abort`,新增 `message.kind`:

- internal-only:`_file_change_prepare` / `_file_change_commit` / `_file_change_abort`;只在 AI Service → business_api 内部 SSE 出现,绝不转发 renderer。
- `file_change_detected`:business_api 已完成快照和 ledger 原子落盘后产生,只含相对路径与状态元数据。
- `file_change_snapshot`:只含 before/after sha256、大小、可用性、binary/truncated 元数据,不含正文、snapshot handle 或存储路径。
- `file_change_decision_required`:需要用户接受/拒绝,包含 `expectedSha256 = after.sha256`。
- `tool_step_started` / `tool_step_succeeded` / `tool_step_failed`:统一步骤状态。
- `command_job_updated`:后台任务状态、退出码、耗时、输出 cursor。
- `service_recovery_required`:AI Service 或审批状态不可恢复时提示前端刷新/重试。

### window.api:必须改

- 保留 `workspace.selectDirectory()`.
- 新增 `workspace.revealInFinder(path: string)` 用于文件树和 Git 面板定位文件。
- 新增 `workspace.openExternal(path: string)` 用系统默认应用打开文件。
- 不新增 renderer 直接读写文件的 API。

### LocalStore:必须改

新增目录冻结:

```text
<data_dir>/store/v1/
  agent/
    file-changes/
      index.json
      <runId>.jsonl
      snapshots/
        <changeId>/
          before.txt
          after.txt
      decisions/
        <decisionId>.json
    tool-audit.jsonl
  workspace/
    file-index/
      <workspaceId>.json
    git-cache/
      <workspaceId>.json
```

字段冻结:
- `agent/file-changes/<runId>.jsonl` 是文件变更事件唯一事实源;`index.json` 是可重建的当前状态索引。
- 正文快照只写 `snapshots/<changeId>/before.txt|after.txt`;索引与 JSONL 仅写相对 snapshot path,不写正文或绝对路径。
- `AgentFileChange` 精确 schema、事件 schema、事务与恢复规则见下节“任务卡 3/4/5 冻结契约”。
- `ToolAuditEntry`: `id`, `conversationId`, `runId`, `toolName`, `argsRedacted`, `decision`, `mode`, `ruleId?`, `createdAt`, `resultStatus`。
- `WorkspaceFileIndex`: `workspaceId`, `rootRealpath`, `entries`, `builtAt`, `truncated`, `error?`。

### 任务卡 3/4/5 冻结契约

#### 1. 能力边界与默认状态

- `read_file` 只产生现有工具步骤事件,不生成 `changeId`、文件变更 ledger 或正文快照;其公开工具事件必须移除读取正文。
- `write_file`、`edit_file` 每次成功调用各生成一个 UUIDv4 `changeId`;同一 `toolCallId` 只能对应一个 `changeId`。
- Agent 工具仍直接原子写入工作区;business_api 完成 after 快照落盘后,该变更公开状态默认为 `pending`。
- `pending` 表示“after 已在当前文件系统生效,等待用户确认”,不是预写入草稿。
- 同一路径连续修改按 `sequence` 形成栈;只有当前文件 sha256 等于该 change 的 `afterSha256` 且没有更新的可操作 change 时,`actionable=true`。
- `accepted`:仅允许 `pending → accepted`;不写文件,表示用户认可当前 after 内容。
- `rejected`:仅允许 `pending → rejected`;恢复 before 内容;若 before 不存在则删除 Agent 新建的文件。它用于拒绝尚未接受的修改。
- `reverted`:仅允许 `accepted → reverted`;恢复 before 内容;若 before 不存在则删除文件。它用于撤销已接受的修改。
- `rejected` 与 `reverted` 的物理恢复动作相同,但合法前置状态、产品语义和审计事件不同;二者不可互换。

#### 2. AI Service 捕获字段与快照 handle

AI Service 对 `write_file` / `edit_file` 使用两阶段捕获:

1. 写入前生成 `changeId`,捕获 before,建立临时 snapshot handle,发 internal `_file_change_prepare`;收到 business_api 持久化 ACK 后才允许写文件。
2. 写入成功后捕获 after,建立临时 snapshot handle,发 internal `_file_change_commit`;收到 ACK 后才发 `tool_step_succeeded` / `tool_call_done`。
3. 写入失败发 internal `_file_change_abort`;business_api 记录 aborted 事件并清理 prepared 索引,不产生公共 file-change 事件。

每个 private 事件的公共关联字段固定为:

```json
{
  "schemaVersion": 1,
  "eventId": "<runId>:<changeId>:prepare|commit|abort",
  "runId": "uuid",
  "conversationId": "uuid",
  "changeId": "uuid",
  "toolCallId": "string",
  "toolName": "write_file|edit_file",
  "relativePath": "src/example.ts",
  "sequence": 1,
  "capturedAt": 0
}
```

`sequence` 是 run 内 mutation tool 的单调递增序号,从 1 开始;同一 `toolCallId/changeId` 重试必须复用原 sequence,不得重新编号或生成第二个 change。

`_file_change_prepare` 额外携带:

```json
{
  "before": {
    "exists": true,
    "sha256": "64位小写十六进制或null",
    "size": 123,
    "encoding": "utf-8",
    "binary": false,
    "truncated": false,
    "snapshotHandle": "opaque"
  },
  "plannedAfterSha256": "64位小写十六进制",
  "plannedAfterSize": 145
}
```

`plannedAfterSha256/plannedAfterSize` 由 AI Service 在写入前根据待写完整 UTF-8 内容计算。`_file_change_commit` 额外携带同结构 `after`;after 必须 `exists=true`,且 sha256/size 必须等于 planned 值。`_file_change_abort` 额外携带 `errorCode`、`message`。所有路径必须是工作区内规范化相对路径,禁止绝对路径、`.`、`..`、NUL 和 symlink 逃逸。

v1 快照规则:
- 文件工具只允许完整 UTF-8 文本,每个 before/after 最大 `1_048_576` bytes;快照 `binary=false`、`truncated=false`。
- 超限、二进制或无法完整读取时,工具必须在写入前失败,不得产生可执行的 file change。
- 正文不内联到 internal/public SSE。AI Service 将正文写入权限 `0600` 的临时 spool,handle 为至少 256-bit 随机、URL-safe、不可推导值。
- business_api 使用 `GET /internal/v1/file-change-snapshots/{handle}` 拉取正文,校验 `runId/changeId/phase/sha256/size`,持久化后调用 `POST /internal/v1/file-change-snapshots/{handle}/ack`。
- internal GET 返回 `FileChangeSnapshotInternalOut { runId, changeId, phase, sha256, size, encoding, binary, truncated, content }`;仅 `phase=before|after`,模型同样使用 snake_case + camelCase alias、extra forbid。
- ACK body:`{ runId, changeId, phase: "before"|"after", persistedSha256 }`;ACK 幂等。prepare ACK 超时则禁止写入;commit ACK 超时则 run 失败并由 business_api prepared recovery 接管。
- GET 在 ACK 前可幂等重试;未知 handle 返回 404 `snapshot_handle_not_found`,过期返回 410 `snapshot_handle_expired`,绑定字段不一致返回 409 `snapshot_handle_mismatch`。
- handle 默认 TTL 120 秒,ACK 后立即删除正文并保留不含正文的 ACK tombstone 至 TTL 结束,保证重复 ACK 返回 200;handle、spool 路径和正文不得写日志、tool-audit、public SSE 或 public OpenAPI。

#### 3. business_api ingest 与 public SSE 分界

business_api 收到 private 事件时必须同步完成以下动作后才继续向 renderer 转发流:

- `_file_change_prepare`:拉取 before,校验元数据和正文 hash,在一个 LocalStore transaction 中写 before snapshot、`prepared` JSONL 事件和 prepared 索引,然后 ACK;不产生公共 SSE。
- `_file_change_commit`:拉取 after,校验后在一个 LocalStore transaction 中写 after snapshot、`committed` JSONL 事件和 `status=pending` 索引,然后 ACK;仅事务成功后生成三个公共事件。
- `_file_change_abort`:追加 `aborted` JSONL,从当前索引移除 prepared 记录,不产生公共 file-change 事件。
- 任一校验/持久化失败:不得 ACK,不得转发伪成功;run 标记 failed/interrupted,公开 `service_recovery_required { code: "file_change_persistence_failed" }`。

business_api 必须从所有公开工具事件中剥离:
- `workspacePath`、绝对路径、snapshot handle、spool/snapshot 存储路径。
- `beforeContent`、`afterContent`、`content`、`oldText`、`newText` 及任何完整文件正文。
- `write_file/edit_file` 的公开 `args` 只保留 `path` 对应的 `relativePath`;公开 result 只保留 `ok/code/size/sha256/replacements`。

公共 SSE payload 精确为:

```json
{
  "kind": "file_change_detected",
  "eventId": "<runId>:<changeId>:detected:1",
  "runId": "uuid",
  "conversationId": "uuid",
  "changeId": "uuid",
  "toolCallId": "string",
  "toolName": "write_file|edit_file",
  "relativePath": "src/example.ts",
  "sequence": 1,
  "status": "pending",
  "revision": 1,
  "createdAt": 0
}
```

```json
{
  "kind": "file_change_snapshot",
  "eventId": "<runId>:<changeId>:snapshot:1",
  "runId": "uuid",
  "changeId": "uuid",
  "before": { "exists": true, "sha256": "...", "size": 123, "binary": false, "truncated": false, "contentAvailable": true },
  "after": { "exists": true, "sha256": "...", "size": 145, "binary": false, "truncated": false, "contentAvailable": true },
  "diffAvailable": true,
  "revision": 1
}
```

```json
{
  "kind": "file_change_decision_required",
  "eventId": "<runId>:<changeId>:decision-required:1",
  "runId": "uuid",
  "changeId": "uuid",
  "allowedDecisions": ["accepted", "rejected"],
  "expectedSha256": "after sha256",
  "revision": 1
}
```

顺序固定:`tool_call_started → tool_step_started → [private prepare/ACK → write → private commit/ACK] → file_change_detected → file_change_snapshot → file_change_decision_required → tool_step_succeeded → tool_call_done`。失败顺序固定:`tool_call_started → tool_step_started → private abort(如已 prepare) → tool_step_failed → tool_call_done`。

#### 4. LocalStore 精确 schema 与恢复

`agent/file-changes/index.json`:

```json
{
  "schema_version": 1,
  "updated_at": 0,
  "items": [{
    "id": "change uuid",
    "run_id": "run uuid",
    "conversation_id": "conversation uuid",
    "workspace_id": "workspace id",
    "tool_call_id": "string",
    "tool_name": "write_file|edit_file",
    "relative_path": "src/example.ts",
    "sequence": 1,
    "previous_change_id": null,
    "planned_after_sha256": "...",
    "planned_after_size": 145,
    "ingest_state": "prepared|complete|recovery_required",
    "status": "pending|accepted|rejected|reverted|null",
    "revision": 1,
    "before": { "exists": true, "sha256": "...", "size": 123, "encoding": "utf-8", "binary": false, "truncated": false, "snapshot_path": "agent/file-changes/snapshots/<changeId>/before.txt" },
    "after": { "exists": true, "sha256": "...", "size": 145, "encoding": "utf-8", "binary": false, "truncated": false, "snapshot_path": "agent/file-changes/snapshots/<changeId>/after.txt" },
    "created_at": 0,
    "updated_at": 0,
    "decided_at": null,
    "decision_id": null,
    "error_code": null
  }]
}
```

- before 不存在时:`exists=false`,其余 hash/path 为 `null`,size 为 `0`;after 在 complete 状态必须存在。
- prepared 状态固定 `after=null,status=null,revision=0`;commit/recovered_commit 后固定 `ingest_state=complete,status=pending,revision=1`。
- `index.json` 不保存正文。`<runId>.jsonl` 文件名使用规范化 UUID;非 UUID 外部值必须先经 `LocalStore.opaque_component`。
- JSONL 公共字段:`schema_version,event_id,event,change_id,run_id,conversation_id,workspace_id,tool_call_id,relative_path,revision,at`。
- event 枚举:`prepared`,`committed`,`aborted`,`recovered_commit`,`decision_applied`,`decision_recovered`。`prepared/committed/recovered_commit` 附带对应 snapshot metadata/path;`decision_applied` 附带 decision/idempotency_key/expected_sha256/resulting_sha256。
- `event_id` 和 `change_id + phase/revision` 唯一;重复 private SSE 只校验并返回已有 ACK,不得重复追加或覆盖不同内容。
- prepare/commit 的 snapshot、JSONL、index 必须放在同一 `LocalStore.transaction()` 中,使用现有 `.transactions` journal、fsync、`os.replace` 和启动恢复。
- reject/revert 涉及工作区文件与 LocalStore 两个文件系统边界,必须先写 `decisions/<decisionId>.json` 恢复日志,再用目标目录临时文件 + fsync + `os.replace` 或受控删除恢复 before,最后原子追加 decision JSONL/更新 index 并删除恢复日志。
- `decisions/<decisionId>.json` 精确字段:`schema_version,decision_id,idempotency_key,run_id,change_id,workspace_id,relative_path,decision,expected_sha256,target_exists,target_sha256,target_size,state("prepared"|"file_applied"),created_at,updated_at`;不得写绝对路径或正文。
- decision recovery:当前仍等于 expected after 时重试恢复;当前等于 target before/缺失目标时补写 `decision_recovered` 并完成状态;两者均不匹配时返回/保留 `file_change_recovery_required`,不得覆盖。
- 启动恢复先 replay JSONL 重建 index,再处理 prepared 与 decision journal。prepared 且当前文件等于 before 时追加 aborted;当前文件 sha256/size 等于 `planned_after_sha256/planned_after_size` 时捕获为 after 并追加 `recovered_commit`;两者均不匹配说明存在外部修改,标记 `ingest_state=recovery_required`,禁止接受/拒绝并暴露系统恢复错误。
- orphan snapshot 只可在确认不被任何有效 JSONL/index/decision journal 引用后归档清理,不得启动时直接删除。

#### 5. Public OpenAPI 精确模型

所有 Pydantic 类型使用 Python `snake_case` 属性 + `Field(alias="camelCase")`,并统一 `ConfigDict(extra="forbid", populate_by_name=True)`。

`AgentFileSnapshotMetaOut`:
- `exists: bool`, `sha256: str | None`, `size: int`, `encoding: "utf-8" | None`, `binary: bool`, `truncated: bool`, `content_available -> contentAvailable: bool`。

`AgentFileChangeOut`:
- `id`, `run_id -> runId`, `conversation_id -> conversationId`, `tool_call_id -> toolCallId`, `tool_name -> toolName`, `relative_path -> relativePath`, `sequence`, `previous_change_id -> previousChangeId`, `status`, `revision`, `actionable`, `blocked_by_change_id -> blockedByChangeId`, `before`, `after`, `created_at -> createdAt`, `updated_at -> updatedAt`, `decided_at -> decidedAt`。

`AgentFileChangeDetailOut` 在 `AgentFileChangeOut` 基础增加:
- `before_content -> beforeContent: str | None`, `after_content -> afterContent: str | None`, `diff_available -> diffAvailable: bool`。
- 仅 run 所属 conversation 可读取;响应加 `Cache-Control: no-store`;不得返回绝对路径、snapshot path 或 handle。

`AgentFileChangesOut`:
- `run_id -> runId`, `items`, `next_cursor -> nextCursor`, `summary { pending, accepted, rejected, reverted, total }`。

`AgentFileChangeDecisionIn`:
- `decision: Literal["accepted","rejected","reverted"]`
- `expected_sha256 -> expectedSha256: str`;必填,为调用时当前文件预期 sha256,正常等于该 change 的 `after.sha256`
- `idempotency_key -> idempotencyKey: str`;必填,1-128 字符,同 key 同 body 重试返回原结果

`AgentFileChangesBulkDecisionIn`:
- `decision`
- `items: list[AgentFileChangeBulkItemIn]`,1-100 项且 changeId 不重复
- item:`change_id -> changeId`, `expected_sha256 -> expectedSha256`, `idempotency_key -> idempotencyKey`

`AgentFileChangesBulkDecisionOut`:
- `run_id -> runId`, `decision`, `atomic=false`, `results [{ changeId, ok, change?, error? }]`, `summary { requested, succeeded, failed }`。
- 每项独立执行单项原子语义;部分失败整体 HTTP 200。请求结构整体无效才返回 422。

状态与 hash 规则:
- 所有 decision 先 realpath/symlink containment,再计算当前文件 sha256;当前文件不存在或 hash 不等于 `expectedSha256` 返回 409,绝不覆盖外部修改。
- accepted 要求 `status=pending`、`expectedSha256=after.sha256`、`actionable=true`;只更新 ledger。
- rejected 要求 `status=pending`;reverted 要求 `status=accepted`;二者恢复前均要求当前 sha256 等于 after sha256。
- 同一 idempotencyKey + 同一请求返回首次结果;同 key 不同 body 返回冲突。终态使用新 key 重复转换返回非法状态转换。

错误冻结:

公开错误沿用 business_api 统一 JSON:`{ "code": "...", "message": "简体中文", "details": { ... } | null }`;details 只能含 changeId、relativePath、expected/current sha256、blockedByChangeId 等非正文信息。

| HTTP | code | 语义 |
|---|---|---|
| 404 | `agent_run_not_found` | run 不存在 |
| 404 | `file_change_not_found` | change 不存在或不属于 run |
| 409 | `file_change_conflict` | 当前文件缺失或 sha256 与 expected 不符 |
| 409 | `file_change_not_actionable` | 同路径存在更新的 change 阻塞当前项 |
| 409 | `invalid_file_change_transition` | decision 与当前状态不匹配 |
| 409 | `idempotency_conflict` | 同 key 对应不同请求 |
| 409 | `file_change_snapshot_unavailable` | 完整 before/after 快照缺失或校验失败 |
| 422 | `invalid_file_change_decision` | decision/body/sha256 格式无效 |
| 422 | `invalid_relative_path` | ledger 路径不是安全相对路径 |
| 500 | `file_change_apply_failed` | 恢复写入失败且已按 journal 回滚/保留恢复点 |
| 503 | `file_change_recovery_required` | prepared/decision journal 无法自动恢复 |

#### 6. Frontend Diff、断线与去重

- 列表和 SSE 只保存 metadata;用户展开某个 diff 时才调用 detail GET 获取 before/after 完整正文。
- v1 不新增 preview endpoint。有效 write/edit change 均为完整 UTF-8 且每侧 ≤1 MiB;detail GET 直接返回全文。
- before 不存在时显示“新建文件”;若 API 返回 `binary=true`、`truncated=true` 或 `contentAvailable=false`,不得构造误导性局部 diff,显示元数据和不可审查原因,禁用 reject/revert。
- Pinia 以 `changeId` 为主键,仅接受更高 `revision`;相同 `eventId` 或同 revision 重复事件直接忽略。
- SSE 断线、页面刷新、会话切换回来后,必须 GET list 重建状态;SSE 是实时提示,不是唯一事实源。pending 项展开时再 GET detail。
- PATCH 成功以响应中的完整 `AgentFileChangeOut` 覆盖本地项;409 后重新 GET 单项/detail,不做 optimistic 文件状态覆盖。
- 本次不把 @文件/@目录引用加入 chat HTTP;卡 2/6 已 Reviewer PASS 的文件树与 UI 保持不变,@引用发送契约继续作为后续任务卡。

#### 7. Clean-room 与敏感内容边界

- 任务卡 3/4/5 只依据本冻结契约和 Uikana 现有代码实现,实现 Agent 不得打开 Proma 源码作为实现输入。
- snapshot 正文不得进入 `agent/tool-audit.jsonl`、普通日志、错误详情、SSE、遥测或测试 golden;测试使用自造无敏感 fixture。
- tool-audit 仅记录 `relative_path`、toolName、size/sha256、decision/status/errorCode;`args.content/oldText/newText` 必须脱敏删除。
- 绝对 workspace path 只存在 business_api/AI Service 内部运行上下文,不得写 file-change ledger、公开 API 或 renderer 状态;所有公开路径均为 `relativePath`。
- API Key 与本链路无关,不得从 settings 注入 snapshot、日志、fixture 或响应。

#### 8. Conversation 范围 Agent Run Discovery

结论:新增 conversation 作用域只读列表是任务卡 5 的必要补卡,不是可接受的非阻断限制。若无该契约,应用完全刷新/重启后无法从 Business API 唯一事实源发现纯文件工具历史 run,因此不满足既有“GET list 重建 pending”验收。

不采用的方案:
- 不把 runId 持久化到 renderer localStorage/IndexedDB;这会产生第二事实源和过期 run 引用。
- 不把 run metadata 塞入 `MessageOut/MessagesOut`;run 生命周期不等于消息生命周期,纯工具/失败/恢复 run 也不应复制到历史消息。
- 不在 `ConversationOut` 返回无界 `runIds`;会使会话列表响应持续膨胀且无法分页。

冻结路由:

`GET /api/v1/conversations/{conversation_id}/agent-runs`

query:
- `has_file_changes -> hasFileChanges: bool | None = None`;传 `true` 时只返回至少一个 complete file change 或 `recovery_required` 记录的 run。
- `limit: int = 50`,范围 `1..100`。
- `cursor: str | None`;opaque base64url cursor,绑定 `conversationId + hasFileChanges + createdAt + id`。cursor 与当前 conversation/filter 不匹配返回 400。

稳定排序与分页:
- 固定按 `created_at DESC, id DESC` 排序;不使用会随状态更新变化的 `updated_at` 作为分页键。
- cursor 为上一页最后一项 `(createdAt,id)` 的 exclusive boundary;新 run 只会出现在重新请求第一页时。
- Business API 在同一 LocalStore transaction 中读取 `agent/runs/index.json` 与 `agent/file-changes/index.json`,只 join `conversation_id` 完全相等的记录。

Pydantic 冻结,全部使用 Python snake_case + `Field(alias="camelCase")` + `ConfigDict(extra="forbid", populate_by_name=True)`:

`ConversationAgentRunOut`:
- `id: UUID`
- `conversation_id -> conversationId: str`
- `trigger_message_id -> triggerMessageId: str | None`
- `status: RunStatus`
- `has_file_changes -> hasFileChanges: bool`
- `file_change_summary -> fileChangeSummary: AgentFileChangeSummaryOut`
- `file_change_recovery_required -> fileChangeRecoveryRequired: bool`
- `created_at -> createdAt: int`
- `updated_at -> updatedAt: int`
- `finished_at -> finishedAt: int | None`

`ConversationAgentRunsOut`:
- `conversation_id -> conversationId: str`
- `items: list[ConversationAgentRunOut]`
- `next_cursor -> nextCursor: str | None`

数据最小化:
- 明确不返回 `workspacePath/workspaceId`、`workspacePlatform`、`toolApprovalMode`、model、runtime instance/epoch、failure/interrupted reason、审批参数、命令、snapshot handle/path、before/after 正文。
- `fileChangeSummary` 只统计 `ingest_state=complete` 的 `pending/accepted/rejected/reverted`;`fileChangeRecoveryRequired=true` 表示该 run 至少有一个 recovery_required 记录。
- `hasFileChanges = summary.total > 0 OR fileChangeRecoveryRequired`。

错误冻结:

| HTTP | code | 语义 |
|---|---|---|
| 404 | `conversation_not_found` | conversation 不存在 |
| 400 | `invalid_agent_run_cursor` | cursor 无法解码或与 conversation/filter 不匹配 |
| 422 | FastAPI validation | limit 或 query 类型无效 |

Frontend 重建算法:

1. conversation 完成基础加载后请求 `GET /api/v1/conversations/{id}/agent-runs?hasFileChanges=true&limit=100`。
2. 按 `nextCursor` 拉完所有页;每次会话加载持有 generation token,切换会话后丢弃旧请求结果。
3. 对 `fileChangeSummary.total > 0` 的 run 调现有 `GET /api/v1/agent-runs/{runId}/file-changes`;并发上限 4,以 `runId/changeId/revision` 合并。
4. `fileChangeRecoveryRequired=true` 时显示现有恢复错误入口,不得伪造 pending 项。
5. discovery 与 file-change GET 完成后,再合并期间收到的 SSE;同 `eventId` 或非更高 revision 继续忽略。
6. 刷新、重启、SSE 断线恢复、会话切换回来均执行同一算法;runId 只保存在当前 Pinia 内存,不得写 localStorage/IndexedDB。

### Electron build/签名:007 不改,作为 release gate

- 007 不进入 DMG。
- 后续发布阶段再冻结 hardened runtime、entitlements、helper 签名、公证、TCC 归属和自动更新。

## F. 最小任务卡

### 任务卡 1

标题   : 服务托管与健康恢复入口
影响域  : shell
契约变更: window.api 新增服务状态订阅/打开日志入口;OpenAPI 仅消费 `GET /api/v1/system/health`
数据结构: 无
依赖新增: 无
验收   : - 启动 Uikana 后 business_api/ai_service 未就绪时 UI 不出现裸 502
         - 停止 ai_service 后可见恢复入口和错误原因
         - 重启后健康状态恢复
         - shell 单测覆盖进程启动、退出、端口占用
承接 Agent: backend(声明子域 shell)
文件范围: `apps/desktop/src/main/**`, `apps/desktop/src/preload/**`
人工 E2E: 普通启动、端口占用、ai_service 退出、重新启动
回滚点: 保留原手动启动路径;禁用自动托管开关
Reviewer 重点: shell 不写业务数据、不解析模型响应、不越权改 renderer

### 任务卡 2

标题   : Workspace 文件树、搜索、预览与基础文件操作 API
影响域  : business_api
契约变更: 新增 workspace tree/search/preview/create/update/delete OpenAPI
数据结构: LocalStore 可新增 workspace file-index cache;不保存文件正文到业务 store,除 Agent change 快照外
依赖新增: 无
验收   : - pytest 覆盖 realpath containment、符号链接逃逸、隐藏文件、取消/缺失 workspace
         - 大目录限深/分页不会阻塞事件循环
         - 删除必须 confirm
承接 Agent: backend(声明子域 business_api)
文件范围: `backend/app/api/**`, `backend/app/services/**`, `backend/app/schemas/**`, `backend/app/store.py`, `backend/tests/**`
人工 E2E: `~/code`、`~/Documents` 已授权目录可列树、搜索、预览;未授权返回中文错误
回滚点: 前端隐藏文件浏览器入口;OpenAPI 保留但返回 disabled
Reviewer 重点: API 不读取 AI store,路径穿越和 symlink 拒绝

### 任务卡 3

标题   : Agent 文件修改快照与工具步骤事件
影响域  : ai_orchestration
契约变更: 实现 internal `_file_change_prepare/_commit/_abort`;新增 snapshot handle GET/ACK internal API;严格遵守“任务卡 3/4/5 冻结契约”
数据结构: 仅维护权限 0600、TTL 120 秒的 AI runtime 临时 snapshot spool;不读写 business LocalStore
依赖新增: 无
验收   : - pytest 覆盖 write/edit before/after sha256、plannedAfterSha256/size、UTF-8、创建文件 before.exists=false
         - prepare 未 ACK 时文件绝不写入;commit ACK 后才 tool_step_succeeded
         - handle 不可推导、越权 run/change/phase 拒绝、ACK/重复 GET 幂等、TTL 清理
         - read_file 不生成 changeId/快照;二进制与 >1 MiB 在写入前失败
         - TCC 拒绝、目录移动、symlink 逃逸均有结构化错误且无快照正文泄漏
承接 Agent: backend(声明子域 ai_orchestration)
文件范围: `ai_service/runtime.py`, `ai_service/file_tools.py`, `ai_service/main.py`, `ai_service/schemas.py`,新增 AI runtime snapshot spool 模块,`ai_service/tests/**`
人工 E2E: Agent 连续修改同一路径两次,得到稳定 sequence/changeId,断开 commit ACK 后 run 失败且文件可由 business_api recovery 识别
回滚点: feature flag 禁用 file-change review 时恢复现有 write/edit;不得保留一半 ACK 协议
Reviewer 重点: AI Service 不读 business store;private SSE 无正文;spool/handle 不进日志;Clean-room 污染扫描

### 任务卡 4

标题   : Agent File Change Ledger 与接受/拒绝/撤销 API
影响域  : business_api
契约变更: 新增 list/detail/single PATCH/bulk PATCH OpenAPI;消费并剥离 private file-change SSE;调用 AI snapshot GET/ACK
数据结构: 新增冻结的 `index.json`、`<runId>.jsonl`、snapshots、decision recovery journal;JSONL 为唯一事实源
依赖新增: 无
验收   : - OpenAPI/Pydantic 字段严格 snake_case + camelCase alias + extra forbid
         - pytest 覆盖 prepare/commit/abort、重复 private event、快照 hash/size 不符、私有字段剥离
         - accepted 不写文件;rejected 仅 pending;reverted 仅 accepted;新建文件恢复为删除
         - expectedSha256、同路径 change 栈、idempotencyKey 与全部冻结错误码
         - 单项事务恢复、批量部分失败、prepared/decision journal 启动恢复和 JSONL 重建 index
         - public SSE/tool-audit/日志均不含正文、handle、绝对路径
承接 Agent: backend(声明子域 business_api)
文件范围: `backend/app/api/agent_runtime.py`, `backend/app/services/agent_runtime.py`, `backend/app/services/ai_client.py`, `backend/app/schemas/agent_runtime.py`, `backend/app/store.py`, `backend/tests/**`
人工 E2E: 修改已有文件后 reject;新建文件后 reject 删除;accept 后 revert;外部编辑后 decision 返回 409 且不覆盖
回滚点: 保留 ledger/detail 只读能力并禁用 PATCH;不得删除已持久化快照
Reviewer 重点: JSONL 唯一事实源、prepared recovery、跨文件系统 decision journal、公开字段剥离、Clean-room 与敏感正文审计

### 任务卡 5

标题   : Diff 审批、步骤时间线与多文件汇总 UI
影响域  : frontend
契约变更: 消费冻结的 metadata SSE、list/detail/single PATCH/bulk PATCH;不得读取 snapshot handle/path
数据结构: Pinia 以 changeId 为键保存 metadata/revision/detail loading/error;正文仅按需内存缓存,会话切换时清理
依赖新增: 默认无;若需 diff 库必须另起依赖审计,且不能为了复制 Proma 实现而引入
验收   : - `npm run typecheck:web`
         - `npm run lint`
         - 多文件修改显示汇总;展开时才 GET detail;新建文件、已有文件 before/after diff 正确
         - pending 显示接受/拒绝,accepted 显示撤销,rejected/reverted 只读;blocked change 禁用并说明原因
         - 一键操作消费批量逐项结果,局部失败不覆盖成功项
         - eventId/revision 去重;SSE 断线、刷新、切换会话后 GET list 重建 pending 状态
         - 409 后重新 GET,不做 optimistic 文件内容覆盖
         - binary/truncated/contentUnavailable 显示安全占位并禁用误导性 diff/恢复动作
承接 Agent: frontend
文件范围: `apps/desktop/src/renderer/src/stores/chat.ts`, `views/ChatView.vue`,新增 Uikana 原生 Diff/步骤组件及对应 frontend tests
人工 E2E: 新建工作区 → Agent 改 2 文件 → 展开按需取正文 → reject 一个 → accept 一个 → revert 已接受项 → 断线刷新重载
回滚点: 隐藏 Diff 面板,保留原聊天流
Reviewer 重点: 无 renderer fs/绝对路径/handle;正文不落 localStorage;重复 SSE 不重复卡片;Clean-room 高相似/文案/样式扫描

### 任务卡 4C:Conversation Agent Run Discovery 补卡

标题   : 按 conversation 分页发现含文件变更的历史 Agent Run
影响域  : business_api
契约变更: 新增 `GET /api/v1/conversations/{conversationId}/agent-runs`;响应使用 `ConversationAgentRunOut/ConversationAgentRunsOut` 冻结字段
数据结构: 无 schema 变更;只读 join 现有 `agent/runs/index.json` 与 `agent/file-changes/index.json`
依赖新增: 无
验收   : - pytest 覆盖 conversation 隔离、`hasFileChanges=true/false/omit`、summary 与 recoveryRequired 计算
         - `createdAt DESC,id DESC` cursor 分页无重复/遗漏;cursor 绑定 conversation/filter
         - 404/400/422 错误契约
         - OpenAPI 响应无 workspacePath/model/runtime/正文/handle/命令等非必要字段
         - LocalStore 重启后 discovery 结果一致
承接 Agent: backend(声明子域 business_api)
文件范围: `backend/app/api/agent_runtime.py`, `backend/app/schemas/agent_runtime.py`, `backend/app/services/agent_runtime.py`, `backend/tests/**`
人工 E2E: 同一 conversation 创建纯 write/edit run,重启 Business API 后仍可从 discovery 获得 runId 和 fileChangeSummary
回滚点: 删除新增只读路由与对应模型/服务方法;不涉及 store 数据迁移
Reviewer 重点: conversation 所有权过滤、cursor 稳定性、响应数据最小化、Clean-room

### 任务卡 5A:刷新后 File Change Run 重建补卡

标题   : 使用 conversation run discovery 重建 task 5 文件变更状态
影响域  : frontend
契约变更: 消费 `GET /api/v1/conversations/{conversationId}/agent-runs?hasFileChanges=true`
数据结构: Pinia 仅增加 discovery loading/error/generation 内存状态;禁止 localStorage/IndexedDB 持久化 runId
依赖新增: 无
验收   : - `npm run typecheck:web`
         - `npm run lint`
         - 完全刷新/应用重启后可发现纯文件工具历史 run 并 GET file-change list
         - cursor 全量分页、file-change 请求并发上限 4、会话切换丢弃旧 generation
         - discovery/SSE 重复 run/change 不重复卡片,revision 规则不变
         - recoveryRequired 显示恢复入口;接口失败不清除已由当前 SSE 获得的有效内存状态
承接 Agent: frontend
文件范围: `apps/desktop/src/renderer/src/stores/chat.ts` 及 task 5 已有 Diff/状态组件测试
人工 E2E: 纯文件工具 run → 完全退出并重开应用 → 选择原会话 → 自动恢复 pending Diff;切换会话期间旧响应不串入
回滚点: 移除 discovery 调用,保留 task 5 当前 SSE/内存行为
Reviewer 重点: 不持久化 runId、无跨会话污染、分页终止与请求并发、Clean-room

### 任务卡 6

标题   : 文件浏览器、预览与 @文件/@目录
影响域  : frontend
契约变更: 消费 workspace 文件 OpenAPI 与 window.api reveal/openExternal
数据结构: Pinia 增加 workspaceTree/search/preview cache
依赖新增: 默认无;禁止引入 React/Tailwind/Radix/Jotai 等仅为复制 Proma 结构的依赖
验收   : - `npm run typecheck:web`
         - `npm run lint`
         - 文件树可展开/刷新/搜索,@文件插入聊天上下文
         - 二进制/超大文件显示安全占位
承接 Agent: frontend
文件范围: `apps/desktop/src/renderer/**`
人工 E2E: `~/code` 搜索文件并 @ 引用;`~/Documents` 授权目录预览文本
回滚点: 关闭文件侧栏入口
Reviewer 重点: 不泄露绝对路径到模型,除非用户显式引用

### 任务卡 7

标题   : 权限规则 UI 与工具审计历史
影响域  : frontend
契约变更: 消费现有/新增 permission rules 与 tool audit OpenAPI
数据结构: 无本地持久化;仅 UI cache
依赖新增: 无
验收   : - ask/auto/yolo 三模式规则显示一致
         - 临时/永久授权可区分
         - 审计历史可按工具、路径、会话筛选
承接 Agent: frontend
文件范围: `apps/desktop/src/renderer/**`
人工 E2E: 拒绝危险命令、允许 read_file、永久允许某路径后再次执行不弹窗
回滚点: 保留原审批弹窗
Reviewer 重点: YOLO 边界文案准确,不承诺绕过 TCC/SIP

### 任务卡 8

标题   : Git status/diff/stage/commit API
影响域  : business_api
契约变更: 新增 workspace git OpenAPI
数据结构: 可新增 `workspace/git-cache/<workspaceId>.json`;不作为唯一事实源
依赖新增: 无;使用系统 `git` CLI
验收   : - pytest 覆盖非 git 目录、嵌套 git repo、文件名空格、冲突状态
         - stage/unstage/commit 有路径 containment 和中文错误
承接 Agent: backend(声明子域 business_api)
文件范围: `backend/app/api/**`, `backend/app/services/**`, `backend/tests/**`
人工 E2E: 修改文件 → status → diff → stage → commit
回滚点: Git 面板隐藏写操作,仅保留 status/diff
Reviewer 重点: Git 命令参数不经 shell 拼接,提交信息校验

### 任务卡 9

标题   : Terminal 任务面板与命令历史体验
影响域  : frontend
契约变更: 消费 command jobs list/detail/output/kill/restart 契约;如 restart 缺失则由 planner 另冻
数据结构: Pinia 增加 terminalJobs 视图状态
依赖新增: 无
验收   : - 实时输出、停止、重启、复制历史、显示 cwd/退出码/耗时
         - 后台任务跨聊天轮次仍可查看
承接 Agent: frontend
文件范围: `apps/desktop/src/renderer/**`
人工 E2E: 运行长命令 → 切换会话 → 返回查看输出 → 停止/重启
回滚点: 保留现有活动列表
Reviewer 重点: 输出区域虚拟化/截断,不阻塞渲染

### 任务卡 10

标题   : 模型能力、上下文与失败降级契约
影响域  : business_api
契约变更: 扩展 settings/models OpenAPI,返回 provider/model capability/token/contextWindow/retryPolicy
数据结构: settings JSON 增加非敏感 provider capability cache;API Key 仍 Keychain/env
依赖新增: 无
验收   : - pytest 覆盖 apiKey 不返回前端
         - 模型列表失败时返回可恢复错误和上次缓存
承接 Agent: backend(声明子域 business_api)
文件范围: `backend/app/api/**`, `backend/app/services/settings.py`, `backend/tests/**`
人工 E2E: 模型拉取失败显示降级入口,聊天不崩溃
回滚点: 恢复现有 settings 响应
Reviewer 重点: 敏感信息不落 JSON/JSONL

## G. 真实验收场景

1. Proma 同路径对照:在同一测试工作区分别观察 Proma 与 Uikana 的文件树、@文件、Agent 修改、Diff 审批、Git diff 展示差异。
2. 新建工作区:选择 `~/code/uikana-e2e` 后左侧出现 workspace folder,健康检查为可用。
3. @文件:搜索并引用 `README.md`,发送给 Agent,聊天请求只携带明确引用上下文。
4. 多文件编辑:Agent 修改 2-3 个文件,前端显示步骤时间线和多文件汇总。
5. Diff 审批:逐文件接受/拒绝,一键接受,撤销已接受修改。
6. Terminal:运行长命令,查看实时输出、停止、重启、复制历史。
7. Git commit:查看 status/diff,stage 修改,commit,确认 Agent 修改与 Git diff 一致。
8. 断线/重启恢复:断开 SSE、重启 ai_service、重启 business_api 后 pending approval/file change/job 状态可恢复或明确 interrupted。
9. 权限:ask/auto/yolo 下分别执行 read_file、write_file、危险 bash,确认拒绝/询问/允许边界。
10. TCC/路径:覆盖 `~/Documents`、`~/Desktop`、普通 `~/code`、取消选择、权限拒绝、目录移动、符号链接逃逸。

## H. 自动化 Gate

- frontend:`cd apps/desktop && npm run lint && npm run typecheck:web`
- business_api:`cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q`
- ai_orchestration:`cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q`
- shell:`cd apps/desktop && npm run lint && npm run typecheck:node`
- 残留扫描:`rg -n "postgres|postgresql|sqlalchemy|alembic|asyncpg|DATABASE_URL|database_url" AGENTS.md config.toml agents backend ai_service apps docs .context`
- AGPL 污染扫描:`rg -n "Proma|AGPL|@pierre/diffs|radix|jotai|tailwind|claude-agent-sdk|com.proma|proma" apps backend ai_service package.json pnpm-lock.yaml bun.lockb`
- 高相似风险扫描:Reviewer 对新增 diff/file-browser/git/permission/terminal 代码做抽样比对,确认无 Proma 代码结构、文案、样式 token、测试用例或资产移植。

## I. 不在 007 内的范围与 DMG Release Gate

不在 007 内:
- DMG 打包、签名、公证、自动更新。
- 复制、改写、翻译或移植 Proma 源码、组件、样式、测试、文案、品牌资产或未审计第三方素材。
- 远程工作区、多用户权限、云同步。
- 将 Uikana 改造成 React/Tailwind/Jotai。
- 自动长会话压缩的完整生产策略,仅可做契约预留。

进入 DMG 阶段前 release gate:
- P0 全部通过 reviewer PASS。
- 无裸 502;本地服务托管和恢复入口稳定。
- 文件修改可审查、接受、拒绝、撤销,且崩溃恢复通过。
- ask/auto/yolo 权限和 YOLO 硬拒绝边界通过 E2E。
- AGPL 污染扫描 PASS,无 Proma 源码/样式/文案/资产/依赖残留。
- TCC 开发态与正式包权限归属方案另文冻结。

## J. Decision Log

1. 决定:默认不直接复制 Proma 代码。
   备选:直接搬 React 组件或主进程服务。
   理由:Proma 为 AGPL-3.0 且技术栈/架构不同;未确认授权前直接复制风险过高。

1a. 决定:用户在 2026-07-15 正式确认 Uikana 不触发 AGPL-3.0,Proma 仅可作为视觉效果、交互流程、功能逻辑和验收行为参考。
    已排除备选:触发 AGPL-3.0 的 Proma 源码级使用路线。
    理由:用户明确要求 clean-room 独立实现,禁止直接复制、改写、翻译或移植 Proma 源码、组件、样式、测试、文案和资产。

2. 决定:P0 优先做可靠性、Diff 审批、文件树/@文件、权限审计、命令基础面板。
   备选:先做 DMG 或完整 Git/PTY。
   理由:用户明确要求先完成功能与可靠性收敛,不立刻打包。

3. 决定:文件树/Git API 归 business_api,Agent 工具执行归 ai_orchestration,shell 只做原生胶水。
   备选:全部放 Electron main。
   理由:符合 Uikana 现有 HTTP/SSE + LocalStore 分层,避免业务 IPC 回潮。

4. 决定:SSE 顶层事件名保持不变,通过 `message.kind` 扩展工具、文件变更、恢复状态。
   备选:新增多个 SSE event type。
   理由:保持现有前端消费模型和 AGENTS 契约。

5. 决定:Diff 接受/拒绝由 business_api 持久化 ledger 并执行文件决策。
   备选:前端直接写文件或 AI Service 自行持久化。
   理由:前端不碰 fs,AI Service 不读业务 store,business_api 是业务状态唯一 owner。

6. 决定:快照正文使用 AI Service 临时 handle + business_api internal GET/ACK,不内联 internal/public SSE。
   备选:正文直接放 internal SSE,或 AI Service 反向写 business_api。
   理由:保持调用方向、避免大正文进入流/日志,并用 prepare ACK 保证写入前 before 已持久化。

7. 决定:Agent 写入成功后默认 `pending`,接受是确认当前 after,拒绝恢复未接受修改,撤销只针对已接受修改。
   备选:先 staging、接受后才写入工作区。
   理由:兼容现有 write/edit 即时写入行为,同时用 expectedSha256 和 recovery journal 防止覆盖外部修改。

8. 决定:`<runId>.jsonl` 为 file-change 唯一事实源,`index.json` 为可重建索引;批量 decision 逐项原子、跨项非原子。
   备选:index 作为唯一事实源或跨多文件承诺全局原子。
   理由:符合 LocalStore journal/replay 能力,并诚实处理工作区多文件无法天然同事务的问题。

9. 决定:通过 `GET /api/v1/conversations/{conversationId}/agent-runs` 发现历史 run,不把 runId 写 renderer 持久化或消息历史。
   备选:localStorage runId、MessageOut 增加 run metadata、ConversationOut 返回无界 runIds。
   理由:conversation 范围分页列表复用现有 run/file-change 索引,保持 Business API 唯一事实源和响应最小化。

## 需要用户确认的事项

- 是否允许新增第三方 diff/编辑器依赖;若允许,需单独做依赖许可证与体积审计。
- 交互式 PTY 是否必须提前到 P0;当前建议放 P2,先完成命令任务面板。
- Git commit 是否允许 Agent 自动触发;当前建议仅用户手动确认提交。

## 下一批任务卡 3/4/5 执行顺序

已完成基线:
- 任务卡 2/6 已 Reviewer PASS;其文件树、搜索、预览和 UI 作为现成基础。
- 任务卡 3 与 4B 已 Reviewer PASS;任务卡 5 主体已实现,当前只缺 run discovery 最终联调。
- `@文件/@目录` 进入 chat HTTP 的请求契约仍属后续任务,本批不得顺带实现或扩展 chat body。

当前唯一派发顺序:

1. 先派任务卡 4C 给 backend/business_api,完成 OpenAPI、稳定分页和数据最小化 gate。
2. 4C gate 通过并提供实际 OpenAPI 后,再派任务卡 5A 给 frontend;frontend 不得提前自造持久化 fallback。
3. 5A 完成后执行“完全退出/重开应用 → 原会话 → pending Diff 恢复”联调,随后派 Reviewer。
4. 本补卡不需要 ai_orchestration 或 shell 改动。

原 3/4/5 实施顺序（历史记录,已执行）:

1. **任务卡 4A,必须先完成:**business_api 先落 Pydantic/OpenAPI 模型、private/public event schema、字段剥离器、LocalStore 路径与 JSONL/index 读写骨架。此阶段可用自造 private SSE fixture,暂不要求真实 AI handle。
2. **任务卡 3 与任务卡 5 可并行:**
   - ai_orchestration 可完整实现 snapshot spool、GET/ACK、prepare/commit/abort 和单域测试;在 card 4 ingest 可用前暂停真实 E2E。
   - frontend 可按冻结 JSON fixture 完成 Pinia、列表/详情/decision 状态机和 Diff UI;真实 HTTP/SSE 接线以前端生成类型/实际 OpenAPI 落盘为门禁。
3. **任务卡 4B 并行推进:**business_api 实现 handle 拉取/ACK、原子 ingest、public SSE 生成、decision journal、恢复和全部 API 服务逻辑。
4. **集成暂停点 1:**先联调任务卡 3 + 4,证明 prepare ACK 前不写、commit 后 ledger pending、private 字段不出 backend;未通过不得接入 frontend 真流。
5. **集成暂停点 2:**任务卡 5 接真实 API/SSE,完成断线 GET 重载、单项/批量 decision、409 冲突和正文按需加载。
6. 三卡各自 gate 通过后再派 Reviewer;Reviewer 先审 3/4 的安全与恢复,再审 5 的状态/UI 与 Clean-room。
