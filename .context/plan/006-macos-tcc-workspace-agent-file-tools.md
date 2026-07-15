# 006 macOS TCC 工作区 Agent 文件编辑方案

## Understanding Summary

- 目标是让 Uikana Agent 能直接读取、创建和编辑用户选择的工作区文件，包括 `~/Documents`、`~/Desktop` 等受 macOS TCC 保护的目录。
- 现有基础已具备：Electron 原生目录选择、business_api 保存 workspace 并创建 workspace folder、AI Service 的 `CommandManager` + `sandbox-exec`、ask / auto / yolo 权限决策、审批 API 与前端审批弹窗。
- 本轮不实现代码，只冻结方案、契约、任务卡和验收矩阵，并落盘到 `.context/plan/`。
- 不允许声称或实现绕过 TCC / SIP；不使用私有 API、注入、TCC 数据库篡改或不透明提权。
- 继续保持本地 `<data_dir>/store/v1` JSON / JSONL 架构，不引回 PostgreSQL / SQLAlchemy / Alembic，不迁移旧数据、不双写。
- Proma / Reasonix 的关键启发是：它们以当前登录用户身份运行本地工具；TCC 仍生效；直接文件工具与 Bash 是两条不同执行边界。
- “用户选中工作区”和“模型获得文件编辑工具”是两条链路：前者只建立产品内 workspace 绑定，后者还必须由实际执行工具的进程通过 macOS 权限、路径安全、审批策略和运行时预检。

## 假设

- 首版仍只支持 macOS 单用户本机环境，业务 API 与 AI Service 监听回环地址。
- 当前开发态通常是 Electron dev server、Python business_api、Python ai_service 分别由终端启动，TCC 归属可能落到 Terminal / iTerm / Python / Electron，而不是一个稳定的 Uikana bundle。
- 正式包目标是不启用 `com.apple.security.app-sandbox`，延续 Proma / Reasonix 思路；如果未来启用 App Sandbox，必须另行设计 security-scoped bookmark。
- 直接文件工具只处理文本文件；二进制、大文件、权限位、扩展属性、owner/group、ACL 不在首版直接工具范围。
- Bash 继续走 `sandbox-exec` 工作区写根限制；直接 file tools 在 AI Service/helper 进程内做 realpath、symlink、文本和大小校验。

## 非功能要求

- 性能：单文件读取/编辑默认限制 1 MiB；超过限制返回结构化错误，避免把大文件塞进模型上下文。
- 规模：单会话本地工作区，单用户；不支持远程主机、多用户共享权限或云端执行。
- 安全隐私：只允许访问已绑定 workspace realpath 内的路径；API Key 仍 Keychain/env；工具审计写本地 JSONL，不上传。
- 可靠性：每次工具执行前做 workspace 存在性、realpath containment、TCC 可访问性检查；失败给出可恢复错误。
- 维护：复用现有 `ToolPermissionRule`、approval、SSE `message.kind`、LocalStore；不新增数据库或重型依赖。

## 非目标

- 不绕过 TCC / SIP。
- 不启用或迁移到 macOS App Sandbox。
- 不做远程 SSH workspace。
- 不做手动终端/PTY 面板。
- 不做二进制补丁、批量删除工具、权限位编辑工具。
- 不把业务状态写入用户工作区。
- 不把旧数据迁移到新结构，不做兼容双轨。

## 风险

- TCC 归属在开发态不稳定：Electron 选择目录成功，不代表独立 Python AI Service 一定能读写该目录。
- `sandbox-exec` 是 macOS 现代系统上的非公开/弱保障能力；现有方案已要求探测失败即禁用 Bash，不能把它描述成 TCC 替代品。
- 子进程权限可能与直接文件工具不一致：file tool 可以访问，Bash 子进程可能被 TCC 或 sandbox 拒绝。
- 用户移动/重命名目录会让已保存 path 失效；必须明确 `missing` 状态和重新选择流程。
- 符号链接可能逃逸工作区；所有工具必须以目标 realpath 判断 containment。

## 方案对比

### 方案 A：纯当前进程开发版

- TCC 归属：Electron 目录选择由 Electron 进程触发；business_api / ai_service 由终端启动时，实际文件工具归属可能是 Python 或启动它的 Terminal / iTerm。
- App Sandbox / entitlements：不启用 `com.apple.security.app-sandbox`；无需 security-scoped bookmark。
- 原生目录选择：复用 `window.api.workspace.selectDirectory()`；选择后 business_api 保存 canonical realpath 并创建 workspace folder。
- 路径持久化：仅保存 canonical realpath、workspaceId、folderId 和 access status；不保存 security-scoped bookmark。
- `sandbox-exec` 边界：Bash 继续由 `CommandManager` 包裹，cwd 必须在 workspace 内，写根只允许 workspace 与 runtime temp。
- 直接 file tools 边界：AI Service 进程内新增 `read_file` / `write_file` / `edit_file`，只允许 workspace realpath 内文本文件。
- 优点：最小改动、可快速验证 Proma / Reasonix 式能力。
- 缺点：Documents/Desktop 的 TCC 授权需要用户给开发进程或终端 Full Disk Access，体验和归属不稳定。
- 适用：开发版、内部测试、快速落地。

### 方案 B：签名/公证的稳定本地 helper（推荐生产目标）

- TCC 归属：正式签名 Uikana.app 或随包稳定 helper 作为受信任执行主体；用户授权后不随 dev 路径、临时 Python 解释器或 Terminal 变化而漂移。
- App Sandbox / entitlements：首版仍不启用 `com.apple.security.app-sandbox`；使用 hardened runtime、稳定 bundle id、签名和公证；不声明绕过 TCC。
- 原生目录选择：仍由 Electron app 发起 NSOpenPanel；用户选择作为产品 workspace trust 的入口。
- 路径持久化：非沙箱模式保存 canonical realpath 即可；security-scoped bookmark 只在未来启用 App Sandbox 且由同一 sandboxed app/helper 消费 bookmark 时才适用。
- `sandbox-exec` 边界：Bash 仍在 helper/AI runtime 内通过 `sandbox-exec` 限工作区写根；TCC 仍由 macOS 决定。
- 直接 file tools 边界：helper/AI runtime 执行 `read_file` / `write_file` / `edit_file`；所有路径和审计规则与方案 A 相同。
- 优点：TCC 授权主体稳定，适合正式发布和用户 Documents/Desktop。
- 缺点：需要签名、公证、helper 启动/健康检查、打包验收；首版任务更多。
- 适用：正式包、对 Documents/Desktop 做可承诺支持。

### 方案 C：最小用户授权模式（Full Disk Access 提示 + 当前 AI Service）

- TCC 归属：不新增 helper；明确要求用户在系统设置给 Uikana.app 或开发态 Terminal/Python 授予 Full Disk Access。
- App Sandbox / entitlements：不启用 App Sandbox；不使用 security-scoped bookmark。
- 原生目录选择：仍要求用户选择 workspace，用于产品内绑定和 folder 创建。
- 路径持久化：保存 canonical realpath 和 access status。
- `sandbox-exec` 边界：同方案 A。
- 直接 file tools 边界：同方案 A。
- 优点：实现最小，适合作为故障恢复路径。
- 缺点：权限过大，用户理解成本高；不宜作为默认推荐。
- 适用：开发态临时恢复、企业内控环境、TCC 反复失权时的用户自选方案。

## 推荐

采用“方案 A 作为开发落地 + 方案 B 作为正式包目标”的同一接口设计。先在 AI Service 内实现直接文件工具、路径安全、TCC 预检、审批与审计；生产发布前把执行主体稳定到签名/公证的 Uikana.app/helper。这样前端、business_api、SSE 和权限契约不需要随着 helper 引入再次改造。

## 冻结架构与数据流

### 工作区打开与侧栏 folder

1. 用户在 ChatHeader 点击选择工作区。
2. Electron shell 调用原生目录选择器，返回 `{ path, name }`；取消时不改变状态。
3. frontend 调 `PUT /api/v1/conversations/{conversationId}/workspace`。
4. business_api canonicalize realpath，保存 workspace，自动创建或复用 `folder_ws_<workspaceId>`，将当前会话移动到该 workspace folder。
5. frontend 合并 `WorkspaceOut.folderId` 到侧栏，当前会话所在 workspace folder 自动可见。
6. business_api 触发或允许用户触发 workspace access preflight，确认实际 Agent runtime/helper 能否读写该路径。

### 两条链路必须接通

- 链路 1：用户选择工作区 → Electron shell 原生目录选择 → frontend → business_api 保存 workspace/folder。
- 链路 2：模型调用工具 → AI Service/helper 执行 file tools 或 Bash → macOS TCC / sandbox / path policy 允许 → business_api 记录审计和状态。

链路 1 成功只说明产品知道用户意图；链路 2 成功才说明 Agent 进程有实际文件编辑能力。两者通过 `workspacePath + workspaceId + accessStatus + preflight` 接通。

### 工具分层

- `read_file`：直接文件工具；读取 workspace 内文本文件，默认最大 1 MiB；read-only，默认允许但审计。
- `write_file`：直接文件工具；创建或覆盖 workspace 内文本文件；原子写；写前 realpath parent containment；需要权限策略。
- `edit_file`：直接文件工具；基于 exact oldText/newText 或小范围 patch；要求匹配次数明确；原子写；需要权限策略。
- `bash`：命令工具；继续使用 `CommandManager` + `sandbox-exec`，所有 Bash 视为 writer；不使用脆弱 shell 字符串解析来证明安全。
- `bash_output` / `wait`：read-only。
- `kill_shell`：writer，按现有规则审批。

### ask / auto / YOLO

- `ask`：`read_file` 默认 allow；`write_file`、`edit_file`、`bash`、`kill_shell` 默认 ask；用户规则 deny/ask/allow 优先。
- `auto`：`read_file` allow；`write_file` / `edit_file` 对 workspace 内普通文本文件 allow；命中敏感路径、secret 文件、受保护内置 ask 规则、Bash writer 时 ask；用户规则优先。
- `yolo`：普通 file tools 与 Bash fallback allow，但不绕过 builtin deny、path containment、TCC、sandbox、workspace missing 或敏感二次确认。
- 优先级：builtin deny > user deny > builtin ask > user ask > user allow > read-only allow > mode fallback。
- YOLO 仍必须拒绝：workspace 外路径、symlink escape、绝对系统路径、Uikana `data_dir`、`.git/hooks`、`.ssh`、`.gnupg`、二进制或超限文件、TCC 拒绝、sandbox 不可用的 Bash。
- YOLO 仍必须再次确认：写入 `.env*`、`*.pem`、`*.key`、`id_rsa*`、凭据/secret 命名文件、覆盖超过阈值的大文本、涉及 package 发布/远端推送的 Bash。

### TCC 与恢复流程

- TCC 拒绝：工具捕获 `PermissionError`、`EPERM`、`EACCES` 或 stderr 中 `Operation not permitted`，返回 `workspace_tcc_permission_denied`，包含 `workspacePath`、`runtimeOwner`、`recoveryHint`。
- 授权过期/重置：preflight 从 `ok` 变 `denied`，business_api 更新 access status；前端展示“重新选择工作区或在系统设置授予访问权限”。
- 目录移动：business_api `get_workspace` 或 preflight 检测目录不存在，标记 `missing`，禁止工具运行，要求重新选择。
- 符号链接逃逸：工具对目标文件、父目录和最终 realpath 做 containment；逃逸返回 `path_escape_denied`。
- 子进程权限不一致：直接 file tool preflight 成功但 Bash 失败时，返回 `workspace_subprocess_permission_mismatch`，提示给 AI Service/helper 或开发态 Terminal/Python 授权。
- sandbox 不可用：沿用 `sandbox_unavailable`，Bash 禁用；直接 file tools 可继续，但必须标注 Bash 不可用。

### 开发态授权

- 用户先通过 Uikana Electron 目录选择器选择 workspace，完成产品绑定。
- 如果 workspace 位于 Documents/Desktop 且 AI Service 读写失败，开发态提示用户在系统设置中给实际启动主体授权：Terminal/iTerm、Python 解释器、Electron 或完整磁盘访问。
- 开发态每次启动后可做 preflight；不承诺 TCC 归属稳定。

### 正式包授权

- 使用稳定 `appId`、签名、公证和 hardened runtime。
- 不启用 `com.apple.security.app-sandbox`。
- 若引入 helper，helper 必须随包签名、公证，并由 Uikana 管理生命周期；前端只看到 Uikana 的权限状态，不接触 helper 细节。
- 用户通过原生目录选择授权意图；若 TCC 仍拒绝，提示用户为 Uikana/helper 授权 Documents/Desktop 或 Full Disk Access。

### 审计日志

- business_api LocalStore 新增本地 JSONL 审计：工具名、runId、conversationId、workspaceId、relativePath、decision、mode、status、errorCode、时间戳。
- 不记录完整文件内容；可记录 sha256、字节数和 diff 摘要。
- 审计写 `<data_dir>/store/v1/agent/tool-audit.jsonl`，走现有原子/JSONL 修复机制。

## 契约 Diff

### OpenAPI（必须）

- 新增 `POST /api/v1/conversations/{conversationId}/workspace/check-access`
  - 作用：由 business_api 请求 AI Service/helper 对当前 workspace 做 preflight。
  - Response `WorkspaceAccessOut`：
    - `conversation_id: str = Field(alias="conversationId")`
    - `workspace_id: str | None = Field(alias="workspaceId")`
    - `workspace_path: str | None = Field(alias="workspacePath")`
    - `access_status: "unknown" | "ok" | "missing" | "denied" | "partial" = Field(alias="accessStatus")`
    - `runtime_owner: str | None = Field(alias="runtimeOwner")`
    - `checked_at: int = Field(alias="checkedAt")`
    - `error_code: str | None = Field(alias="errorCode")`
    - `message: str | None`
- 修改 `WorkspaceOut` 增加同样的 `accessStatus`、`runtimeOwner`、`accessCheckedAt`、`accessErrorCode`。
- 不新增前端直接文件编辑 HTTP API；file tools 只由 Agent runtime 内部调用。

### Internal AI API（必须）

- 新增 `POST /internal/v1/workspace/preflight`
  - Request：`workspacePath`、`workspacePlatform`、`checks: ["read", "write", "bash"]`。
  - Response：`accessStatus`、`runtimeOwner`、`readOk`、`writeOk`、`bashOk`、`errorCode`、`message`。
- `POST /internal/v1/chat/stream` 工具 schema 增加 `read_file`、`write_file`、`edit_file`。

### SSE（必须）

- 顶层事件仍保持 `message` / `delta` / `done` / `error` / `abort`。
- 复用 `tool_call_started` / `tool_call_done`，新增 toolName：`read_file`、`write_file`、`edit_file`。
- 可新增 `message.kind = "workspace_access_status"`，用于 chat stream 中即时提示 TCC / missing / partial 状态。

### window.api（必须）

- 现有 `workspace.selectDirectory()` 保持。
- 可延后新增 `workspace.openPrivacySettings()`，用于打开系统隐私设置；不是首版硬依赖。
- 不新增业务持久化 IPC。

### LocalStore schema（必须）

- `workspaces/index.json` 增加：
  - `access_status`
  - `access_error_code`
  - `access_checked_at`
  - `runtime_owner`
- 新增 `agent/tool-audit.jsonl`。
- `agent/tool-permission-rules.json` 复用现有结构，新增 toolName 值：`read_file`、`write_file`、`edit_file`。

### Electron build / signing（必须用于正式包，可延后于开发版）

- `electron-builder.yml`：正式发布前改为稳定 `appId`，启用签名/公证配置；`notarize` 不能长期保持 false。
- entitlements：继续不加入 `com.apple.security.app-sandbox`；保留 JIT 所需 Electron entitlements。
- Info.plist：保留 Documents/Downloads 说明，补充 Desktop 访问说明。
- helper：若引入，必须稳定 bundle id、签名、公证，并在验收中验证 TCC 归属。

## 任务卡：shell

```text
标题   : 稳定工作区选择与 macOS TCC 提示胶水
影响域  : shell
契约变更: window.api 保持 workspace.selectDirectory；可延后新增 workspace.openPrivacySettings；OpenAPI/SSE 不变
数据结构: 无 LocalStore 变更
依赖新增: 无
验收   : - 文件范围: apps/desktop/src/main/workspace.ts、apps/desktop/src/preload/index.ts、apps/desktop/src/preload/index.d.ts、apps/desktop/electron-builder.yml、apps/desktop/build/entitlements.mac.plist
         - 测试: cd apps/desktop && npm run typecheck:node && npm run lint
         - 人工验收: 选择 ~/Documents、~/Desktop、~/code 均返回 path/name；取消选择不改变前端状态；正式包无 app sandbox entitlement
         - 依赖顺序: 可与 frontend 并行；正式签名/公证配置在生产 E2E 前完成
         - 回滚点: 保留现有 workspace.selectDirectory 行为，移除新增 privacy settings 按钮不影响业务
承接 Agent: backend(声明子域: shell)
```

## 任务卡：ai_orchestration

```text
标题   : 增加 Agent 直接文件工具、TCC 预检与路径安全
影响域  : ai_orchestration
契约变更: internal AI API 新增 workspace/preflight；工具 schema 新增 read_file/write_file/edit_file；SSE 顶层事件不变
数据结构: 无业务 store 写入；工具结果由 business_api 审计落盘
依赖新增: 无
验收   : - 文件范围: ai_service/runtime.py、ai_service/commands.py、ai_service/permissions.py、ai_service/schemas.py、ai_service/main.py、ai_service/tests/**
         - 测试: cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q
         - 人工验收: read/write/edit 只能访问 workspace 内文本文件；symlink escape 被拒；Documents/Desktop 权限拒绝返回 workspace_tcc_permission_denied；Bash sandbox 不可用时只禁 Bash
         - 依赖顺序: 先于 business_api preflight 代理和 frontend 状态展示
         - 回滚点: 从 TOOL_SCHEMAS 移除 file tools，保留现有 Bash 工具
承接 Agent: backend(声明子域: ai_orchestration)
```

## 任务卡：business_api

```text
标题   : 持久化 workspace access 状态与工具审计
影响域  : business_api
契约变更: OpenAPI 新增 workspace/check-access；WorkspaceOut 增加 accessStatus/runtimeOwner/accessCheckedAt/accessErrorCode；SSE 顶层事件不变
数据结构: LocalStore workspaces/index.json 增加 access 字段；新增 agent/tool-audit.jsonl
依赖新增: 无
验收   : - 文件范围: backend/app/api/agent_runtime.py、backend/app/services/agent_runtime.py、backend/app/schemas/agent_runtime.py、backend/app/store.py、backend/tests/**
         - 测试: cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q
         - 人工验收: check-access 可记录 ok/denied/missing/partial；AI Service 不可用时返回结构化错误；LocalStore 重启后 access 状态和 audit 保留
         - 依赖顺序: 依赖 ai_orchestration preflight；frontend 可按 schema mock 并行
         - 回滚点: 移除 check-access 路由与 access 字段，workspace 保存/文件夹功能不受影响
承接 Agent: backend(声明子域: business_api)
```

## 任务卡：frontend

```text
标题   : 展示工作区访问状态、文件工具审批与 TCC 恢复提示
影响域  : frontend
契约变更: 消费 WorkspaceOut access 字段和 workspace/check-access；SSE 新 toolName 仅用于展示；window.api 可选 openPrivacySettings
数据结构: localStorage 不新增业务数据
依赖新增: 无
验收   : - 文件范围: apps/desktop/src/renderer/src/stores/chat.ts、apps/desktop/src/renderer/src/components/chat/ChatHeader.vue、审批弹窗相关组件、错误文案位置
         - 测试: cd apps/desktop && npm run typecheck:web && npm run lint
         - 人工验收: 选择 workspace 后可看到 ok/denied/missing/partial；审批弹窗显示 read_file/write_file/edit_file 的相对路径、模式和风险；TCC 拒绝给出简体中文恢复路径
         - 依赖顺序: 可先用 mock 字段开发，最终依赖 business_api OpenAPI
         - 回滚点: 隐藏 access 状态 UI，不影响现有聊天、Bash、审批
承接 Agent: frontend
```

## E2E 验收矩阵：开发版

| 场景 | 期望 |
|---|---|
| 选择 `~/code/demo` | workspace folder 创建；preflight ok；read/write/edit 和 Bash 均在 workspace 内成功 |
| 选择 `~/Documents/uikana-demo` | 若 Python/Terminal 无 TCC，preflight denied；授权后 ok |
| 选择 `~/Desktop/uikana-demo` | 同 Documents；错误文案明确不是 Uikana 绕过失败，而是 macOS 权限拒绝 |
| 取消目录选择 | active workspace、folder、access status 不改变 |
| 拒绝权限 | `workspace_tcc_permission_denied`；前端给出重选目录或授权 Terminal/Python/Electron 的指引 |
| 应用重启 | LocalStore 恢复 workspace、folder、access status；可重新 check-access |
| AI Service 重启 | 运行中 run/job interrupted；workspace access 可重新预检 |
| ask | write/edit/bash 弹审批；read_file 默认允许并审计 |
| auto | 普通 workspace 文本 write/edit 允许；敏感文件和 Bash ask |
| yolo | 普通工具允许；builtin deny、TCC、symlink escape 仍拒绝 |
| symlink 指向 workspace 外 | read/write/edit 返回 `path_escape_denied` |
| Bash 写 workspace 文件 | sandbox + TCC 均允许时成功；否则结构化失败 |
| 直接 file edit | 原子写成功；审计 JSONL 记录工具名、路径、sha256/字节数和状态 |

## E2E 验收矩阵：正式包

| 场景 | 期望 |
|---|---|
| 签名/公证 Uikana.app 首次选择 `~/code/demo` | workspace folder 创建；preflight ok |
| 签名/公证 Uikana.app 首次选择 `~/Documents/uikana-demo` | macOS 弹授权或用户显式授权后 ok；拒绝时 denied |
| 签名/公证 Uikana.app 首次选择 `~/Desktop/uikana-demo` | 同 Documents；TCC 归属显示为稳定 Uikana/helper |
| 取消目录选择 | 不改变状态 |
| 用户在系统设置撤销权限 | 下一次 preflight 变 denied；工具禁用并给恢复提示 |
| Uikana.app 重启 | TCC 授权主体稳定；LocalStore 恢复状态；可重新预检 |
| helper 重启 | run/job interrupted；新 helper health 正常后 file tools 可继续新 run |
| ask/auto/yolo | 与开发版策略一致；YOLO 不绕过 deny/TCC/sandbox |
| symlink escape | helper 与 AI Service 均拒绝 |
| Bash | 仍受 `sandbox-exec` 工作区写根限制；sandbox 不可用时 Bash 禁用 |
| 直接文件编辑 | helper/AI runtime 进程内完成；审计落 `<data_dir>/store/v1/agent/tool-audit.jsonl` |

## Decision Log

- 决策：不声称绕过 TCC，所有 Documents/Desktop 能力都以用户授权和实际执行进程预检为准。理由：符合 macOS 安全模型和参考项目事实。
- 决策：推荐“开发态当前进程 + 正式包稳定 helper/签名主体”的同一接口路线。理由：既能复用现有实现，也能给正式包稳定 TCC 归属。
- 决策：direct file tools 与 Bash 分层。理由：文件编辑不需要 shell 字符串，能做更强路径和文本校验；Bash 保持现有 sandbox 边界。
- 决策：不启用 App Sandbox。理由：Proma / Reasonix 基线均未启用；Uikana 需要本地进程和 Bash 工具；security-scoped bookmark 不是非沙箱场景的万能持久授权。
- 决策：工具审计写本地 JSONL。理由：保持 LocalStore 架构，不引入数据库或远程日志。

## 需要用户确认的破坏性/安全选择

- 是否接受正式包发布前必须配置稳定 appId、签名和公证，不能继续以 `com.electron.app` / `notarize: false` 宣称正式支持 Documents/Desktop。
- 是否接受首版 direct file tools 只支持文本文件和 1 MiB 默认上限。
- 是否接受 `auto` 模式自动允许普通 workspace 文本写入/编辑，而敏感文件和 Bash 仍 ask。
- 是否接受 YOLO 仍不能绕过 builtin deny、TCC、sandbox、symlink containment 和敏感文件二次确认。
- 是否要在正式包第一版就引入稳定 helper，还是先以 AI Service 进程实现并把 helper 作为发布 gate。
