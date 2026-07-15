# 005 本地 JSON / JSONL 存储迁移任务卡

## 理解摘要

- 本轮目标是彻底移除 PostgreSQL、SQLAlchemy、Alembic，将 Uikana 业务持久化改为本机 JSON / JSONL。
- 旧 PostgreSQL 数据直接放弃，不写迁移脚本、不双写、不保留兼容 shim。
- Renderer 仍通过 HTTP / SSE 调用 business_api，业务持久化不回退到 Electron IPC。
- AI Service 仍不直接读写业务数据；agent runtime 元数据由 business_api 维护并代理给前端。
- API Key 继续走现有 Keychain / env 安全边界，不允许明文写入普通 JSON / JSONL。
- 工作区打开或切换时，business_api 自动创建或复用对应会话文件夹，默认名称为工作区名称。
- 这是用户已授权并确认的破坏性架构变更，覆盖旧文档中 PostgreSQL 作为目标持久化的描述。

## 假设

- 单用户、本机桌面应用，业务 API 仅通过回环地址访问。
- 默认数据目录继续使用 `UIKANA_DATA_DIR`，未设置时为 `~/Library/Application Support/Uikana`。
- 第一版工作区能力仍以 macOS 为主，接口保留跨平台字段但不承诺 Linux / Windows 执行能力。
- 当前未提交的会话文件夹、分支、附件、agent runtime 契约需要保留对外 API 形态，只替换底层持久化。
- 旧 PostgreSQL 数据、旧 Alembic migration、旧 Docker volume 均不作为迁移输入。

## 已确认决策

- 用户已确认：彻底移除 PostgreSQL、SQLAlchemy、Alembic。
- 用户已确认：不迁移旧数据。
- 用户已确认：业务数据写应用 `data_dir`，不写工作区。
- 用户已确认：工作区自动创建同名会话文件夹，稳定 ID 基于 `realpath` hash。
- 设置中的 API Key 继续由 Keychain / env 管理，普通 JSON 只保存非敏感模型配置。
- 工作区目录只作为用户项目目录，不承载 Uikana 业务状态文件。
- 不新增 SQLite、DuckDB、TinyDB 等替代数据库依赖。

## 推荐方案

business_api 内置本地文件存储层，使用 JSON 保存索引和当前态，使用 JSONL 保存追加型记录与大输出流。`index.json` 是元数据查询真源；`messages.jsonl` 和 command job output JSONL 是追加型内容真源；agent event JSONL 用于审计、恢复和压缩，不作为双主。

应用数据根目录与工作区目录职责边界：

- `<data_dir>`：Uikana 业务状态、设置、附件正文快照、agent runtime 元数据、command job 输出。
- 用户工作区目录：用户代码和项目文件；business_api 只保存 canonical `realpath` 字符串，不向该目录写业务索引。
- Electron shell：只负责目录选择等系统胶水，不参与业务持久化。

## 存储目录树

```text
<data_dir>/
  settings.json
  store/v1/
    store.lock
    manifest.json
    desktop-state.json
    workspaces/
      index.json
    folders/
      index.json
    conversations/
      index.json
      <conversationId>/
        messages.jsonl
        context-dividers.json
    attachments/
      index.json
      content/
        <aa>/
          <attachmentId>.txt
    agent/
      runs/
        index.json
        events.jsonl
      approvals/
        index.json
        events.jsonl
      command-jobs/
        index.json
        output/
          <jobId>.jsonl
      tool-permission-rules.json
    repair/
    archive/
```

文件职责：

- `settings.json`：沿用现有非敏感模型配置；不保存 API Key。
- `store.lock`：business_api 文件存储全局互斥锁。
- `manifest.json`：`schemaVersion`、创建时间、最后压缩时间、存储实现标记。
- `desktop-state.json`：`activeConversationId`、最近工作区等桌面状态。
- `workspaces/index.json`：`workspaceId`、canonical `workspacePath`、显示名、状态、时间戳。
- `folders/index.json`：手动文件夹和工作区自动文件夹当前态。
- `conversations/index.json`：会话元数据、排序字段、folder/workspace 归属、分支 lineage、工具审批模式。
- `messages.jsonl`：单会话消息追加记录，保存完整消息内容和历史展示附件快照。
- `context-dividers.json`：单会话上下文清除分隔线 messageId 列表。
- `attachments/index.json`：上传附件元数据、sha256、软删状态。
- `attachments/content/**`：附件正文快照，文件名只使用生成 ID，避免路径穿越。
- `agent/**/index.json`：agent run、approval、command job 当前态。
- `agent/**/events.jsonl`：agent 状态事件审计与恢复辅助日志。
- `command-jobs/output/*.jsonl`：后台任务输出增量记录，由 business_api 维护 1 MiB 持久环形缓冲。
- `repair/`：损坏 JSONL 行、截断尾行、恢复报告。
- `archive/`：压缩前的归档快照。

## 工作区与自动文件夹规则

- canonical path：business_api 对用户选择路径执行 `expanduser`、`realpath`，并在每次执行命令前重新校验目录仍存在。
- `workspaceId = "ws_" + sha256(realpath)[:16]`。
- 同一路径稳定复用同一 workspaceId；同名不同路径产生不同 workspaceId。
- 工作区目录重命名或移动后，旧记录标记为 `missing`，不自动猜测新路径；用户重新选择新路径时生成新的 workspaceId。
- 自动文件夹 ID：`folder_ws_<workspaceId>`。
- 自动文件夹默认名称取工作区 basename；创建后用户若重命名，不再被自动 basename 覆盖。
- 触发时机：`PUT /api/v1/conversations/{conversationId}/workspace` 成功保存 workspace 时，business_api 在同一文件锁事务中创建或复用工作区文件夹，并把当前会话绑定到该 folder。
- 幂等语义：重复绑定同一 workspace 不重复创建文件夹；失败整体不落半状态。
- fork 新会话继承源会话 `workspaceId`、`workspacePath`、`folderId` 和当前审批模式；不继承后台任务和临时审批授权。

## 写入、一致性与恢复

- JSON 原子写：写同目录临时文件，flush/fsync，`os.replace`，尽量 fsync 父目录。
- JSONL 追加：在文件锁内写单行 JSON 加换行，flush/fsync。
- 并发控制：business_api 进程内使用 `asyncio.Lock`，进程间使用 macOS 标准库 `fcntl.flock(<store>/store.lock)`。
- 崩溃恢复：启动时校验 `manifest.json` 和各 index；发现 JSONL 半行或坏行时移入 `repair/*.bad.jsonl`，保留有效记录继续恢复。
- 压缩策略：按 JSONL 大小或事件条数阈值重写 index / JSONL，原文件进入 `archive/`；删除记录默认软删，压缩时硬清理。
- command job 输出唯一持久真源在 business_api JSONL；AI Service 可有运行时缓冲，但不可作为持久双主。
- AI Service / Business API 任一重启后，business_api reconciliation 将失效 `running` / `waiting_approval` / job `running` 标为 `interrupted`。

## 附件与隐私边界

- 上传附件正文复制到 `<data_dir>/store/v1/attachments/content/**`，不保留用户本机绝对 `original_path`。
- 前端提供的路径只用于 business_api 读取一次；目标落盘路径只由 attachment ID 生成，不拼接用户文件名。
- 元数据保存 `id`、`conversationId`、`name`、`size`、`mimeType`、`contentSha256`、`createdAt`、`deletedAt`。
- 保留现有文本类型、UTF-8、大小校验；路径穿越通过生成文件名和固定根目录规避。

## 契约 Diff

### OpenAPI

不因存储替换删除现有业务路由。conversations、folders、attachments、agent runtime、chat stream 路由继续由 business_api 对前端提供。

`FolderOut` 增加：

```text
kind: "manual" | "workspace"
workspace_id: str | None = Field(alias="workspaceId")
workspace_path: str | None = Field(alias="workspacePath")
```

`ConversationOut` 增加：

```text
workspace_id: str | None = Field(alias="workspaceId")
workspace_path: str | None = Field(alias="workspacePath")
```

`WorkspaceOut` 增加：

```text
workspace_id: str = Field(alias="workspaceId")
workspace_name: str = Field(alias="workspaceName")
folder_id: str = Field(alias="folderId")
missing: bool = False
```

`PUT /api/v1/conversations/{conversationId}/workspace`：

- 请求仍使用 `workspacePath`、`workspacePlatform`。
- 响应必须包含自动创建或复用后的 `folderId`。
- 事务语义从 DB transaction 改为文件锁内原子批处理。

`POST /api/v1/conversations`：

- 继续支持 `folderId`。
- 若前端处于已选 workspace folder，新建会话由前端传入该 `folderId`。

`DELETE /api/v1/conversations/{conversationId}?confirmTerminateJobs=true`：

- 保留现有语义；底层改为文件锁内先终止运行 job，再软删会话和相关元数据。
- 任一 job 终止失败则整体不删除。

所有 Pydantic 模型继续遵循 Python `snake_case` 属性、`Field(alias="camelCase")`、`ConfigDict(extra="forbid", populate_by_name=True)`。

### SSE

- 顶层事件不变：`message`、`delta`、`done`、`error`、`abort`。
- payload 仍为 JSON。
- 工具事件仍通过 `message.kind` 表达。
- 存储替换不改变 chat SSE 或 agent resume stream 的对外事件语义。

### window.api

- 不新增方法。
- `window.api.workspace.selectDirectory(): Promise<{ path: string; name?: string } | null>` 保持只返回目录元数据。
- `window.api.fileContext.selectTextFile()` 保持既有职责。
- 禁止新增业务持久化 IPC。

## 删除项

- Python 依赖：`alembic`、`asyncpg`、`sqlalchemy`、`greenlet`。
- Python dev 依赖：`aiosqlite`。
- 配置：`database_url`、`UIKANA_DATABASE_URL`、migrate 命令。
- 运行链路：`run_migrations_or_fail()`、SQLAlchemy `AsyncSession` dependency、engine dispose、legacy PostgreSQL import。
- 文件/目录：`backend/app/db.py`、`backend/app/migrations.py`、`backend/app/models/**` ORM 表、`backend/alembic/**`、`backend/alembic.ini`。
- Docker：PostgreSQL compose service、volume、healthcheck。
- 测试夹具：DB session fixture、Alembic upgrade/downgrade 测试。
- 文档：PostgreSQL / SQLAlchemy / Alembic 作为目标持久化的描述。

## 分域任务卡 1

```text
标题   : business_api 切换到本地 JSON/JSONL 存储层
影响域  : business_api
契约变更: OpenAPI 增加 FolderOut/ConversationOut/WorkspaceOut 的 workspace 字段；SSE/window.api 不变
数据结构: 删除 DB schema / Alembic；新增 <data_dir>/store/v1 JSON/JSONL schema
依赖新增: 无；删除 SQLAlchemy/Alembic/PostgreSQL 相关依赖
验收   : - GET /api/v1/conversations、attachments、agent runtime 路由在空 store 下可用
         - temp data_dir 下重启后会话/消息/附件/agent 元数据仍可读取
         - rg "sqlalchemy|alembic|asyncpg|postgres|database_url|DATABASE_URL" backend 无运行链路残留
         - backend ruff、black、mypy、pytest 通过
承接 Agent: backend(声明子域: business_api)
```

## 分域任务卡 2

```text
标题   : business_api 实现工作区自动会话文件夹
影响域  : business_api
契约变更: PUT /api/v1/conversations/{id}/workspace 返回 workspaceId/workspaceName/folderId/missing；ConversationOut/FolderOut 带 workspace 字段
数据结构: workspaces/index.json、folders/index.json、conversations/index.json 维护 workspace 归属
依赖新增: 无
验收   : - 首次绑定 workspace 自动创建 folder_ws_<workspaceId>
         - 再次绑定同一路径不重复创建
         - 同名不同路径产生不同 workspaceId/folderId
         - 路径失效标记 missing，不删除历史会话
         - fork 会话继承源会话 workspace 与 folder
承接 Agent: backend(声明子域: business_api)
```

## 分域任务卡 3

```text
标题   : ai_orchestration 保持无业务持久化并适配 JSON 化运行态
影响域  : ai_orchestration
契约变更: internal AI API 不变；SSE 工具事件不变
数据结构: 无业务数据落盘；运行中内存态仍可存在，重启后由 business_api 标记 interrupted
依赖新增: 无
验收   : - AI Service 无 business store 读取
         - runtime health / command events 仍可被 business_api 同步
         - uv run pytest -q 通过 ai_service 现有 runtime / permissions 测试
承接 Agent: backend(声明子域: ai_orchestration)
```

## 分域任务卡 4

```text
标题   : shell 保持工作区选择胶水并移除持久化误用风险
影响域  : shell
契约变更: window.api 不变
数据结构: 无
依赖新增: 无
验收   : - workspace:select-directory 仍只返回 { path, name }
         - main/preload/index.d.ts 三处签名一致
         - shell 不写业务 JSON/JSONL
承接 Agent: backend(声明子域: shell)
```

## 分域任务卡 5

```text
标题   : frontend 消费 workspace folder 契约并保持 HTTP/SSE
影响域  : frontend
契约变更: 消费新增 workspaceId/workspacePath/folderId 字段；不新增 window.api
数据结构: localStorage 只保留 UI 偏好
依赖新增: 无
验收   : - 选择/切换工作区后侧栏出现对应文件夹
         - 当前会话进入该文件夹，fork 继承文件夹
         - 新建会话仍通过 HTTP 创建，不经 Electron IPC 持久化
         - npm run typecheck 与 npm run lint 通过
承接 Agent: frontend
```

## 执行顺序

1. business_api：先实现本地 store 基础设施，删除 DB/Alembic 启动链路和依赖。
2. business_api：接入 conversations、messages、folders、attachments、settings、agent runtime 服务。
3. business_api：实现 workspace 自动文件夹与 OpenAPI 字段变更，生成最新 OpenAPI。
4. frontend：在契约冻结后消费新增 workspace/folder 字段，保持 HTTP/SSE。
5. ai_orchestration：确认无业务 store 读取，配合 runtime interrupted reconciliation。
6. shell：确认 workspace 选择胶水不变且不承担持久化。
7. 全域 gate 通过后交 reviewer 做残留扫描和契约走查。

## 验收门禁

business_api：

```text
cd backend && uv run ruff check .
cd backend && uv run black --check .
cd backend && uv run mypy app
cd backend && uv run pytest -q
```

ai_orchestration：

```text
cd ai_service && uv run ruff check .
cd ai_service && uv run black --check .
cd ai_service && uv run mypy .
cd ai_service && uv run pytest -q
```

frontend：

```text
cd apps/desktop && npm run typecheck
cd apps/desktop && npm run lint
```

残留扫描：

```text
rg -n "postgres|postgresql|asyncpg|sqlalchemy|alembic|DATABASE_URL|database_url|create_async_engine|AsyncSession" backend config.toml AGENTS.md .context docs
rg -n "run_migrations_or_fail|legacy_chat_data|import_legacy|chat-data.json" backend
```

允许在历史计划文档中出现 PostgreSQL 旧背景，但运行链路、当前配置、README 和新计划不得把 PostgreSQL 描述为仍需组件。

## Reviewer 重点

- PostgreSQL、SQLAlchemy、Alembic 是否从运行链路、依赖、配置、Docker/启动脚本、测试和当前文档中完整删除。
- `business_api` 是否为业务持久化唯一 owner；renderer 不直接写文件，Electron shell 不写业务数据，AI Service 不读业务 store。
- API Key 是否仍只走 Keychain / env，不进入普通 JSON / JSONL。
- 工作区 `realpath`、同名目录、路径失效、自动文件夹幂等是否有测试覆盖。
- JSON 原子写、文件锁、JSONL 损坏修复、崩溃恢复、压缩归档是否有单测或集成测试。
- 附件落盘是否不保留绝对原路径，是否有路径穿越防护。
- OpenAPI Pydantic 字段是否保持 snake_case + camelCase alias 约定。

## 非目标

- 不迁移旧 PostgreSQL 数据。
- 不保留 DB 兼容 shim。
- 不新增替代数据库依赖。
- 不支持多人、远程主机、公网访问。
- 不把业务数据写进用户工作区。
- 不改变聊天 SSE 顶层事件语义。
- 不做手动 PTY / 终端面板。

## Decision Log

- 决策：放弃 PostgreSQL 数据，直接启用空 JSON / JSONL store。理由：用户明确授权破坏性替换，避免双写和迁移复杂度。
- 决策：业务状态全部放在应用 `data_dir`，工作区只保存用户项目文件。理由：隐私边界和清理边界更清楚。
- 决策：workspace folder 使用 `realpath` hash 稳定 ID。理由：同名目录可区分，目录名称变化不会影响已保存 ID 的推导规则。
- 决策：OpenAPI 路由尽量保持不变，只增补 workspace/folder 字段。理由：降低 frontend 与 backend 并行成本。
- 决策：API Key 继续 Keychain / env。理由：普通 JSON / JSONL 不满足敏感信息存储边界。
- 决策：不引入 SQLite 或第三方本地数据库。理由：用户目标是 JSON / JSONL，且不新增持久化依赖更容易审计。
