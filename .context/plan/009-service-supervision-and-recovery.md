# 009 服务托管与健康恢复

状态:PLAN_READY
日期:2026-07-16
范围:任务卡 1,仅 shell + frontend;不实现 007 任务卡 7/8/9/10

## Understanding Summary

- Uikana 必须从“用户手工启动 Python 服务”过渡为 Electron 启动即自动管理 Business API 与 AI Service。
- 当前 Electron main 不管理任何服务;开发链路由 `uikana` → `backend/devtools/dev_services.py` → `uvicorn` 启动,且现有脚本并发拉起 AI/Business,会出现 Business 先就绪、AI 稍后就绪的短暂不可用窗口。
- 正式目标是 DMG:不得要求用户安装或运行 `uv`、Python、npm、Terminal,也不得从临时目录运行漂移的 Python 权限主体。
- Electron shell 只负责进程树、健康探测、日志、打包资源和 `window.api`;业务逻辑仍在 FastAPI,AI 编排仍在独立 AI Service。
- Renderer 必须理解“启动中/已就绪/恢复中/降级/失败”,在服务未就绪时延迟业务请求并提供重启与日志入口。
- 现有 Business API 与 AI Service 健康端点足够完成 v1 托管,本卡不要求 business_api/ai_orchestration 改代码。
- Fronter 与 Backender 可在本契约冻结后并行;真实联调必须等 shell 三处 `window.api` 完成。

## 假设

- v1 仍是 macOS、本机单用户、仅监听 `127.0.0.1`。
- Business API 固定 `127.0.0.1:8000`,AI Service 固定 `127.0.0.1:8001`;动态端口作为后续增强,本卡不扩散所有 renderer base URL。
- Electron 使用 `app.requestSingleInstanceLock()` 阻止同一用户同时启动两个 Uikana GUI 实例。
- 开发态允许依赖仓库已锁定的 `uv`;正式 DMG 不允许。
- 当前健康契约保持兼容,不新增 aggregate health OpenAPI。
- 用户已确认本方案与进入实施,无需再次理解锁。

## 非功能需求

- 启动性能:AI Service 与 Business API 各自最多等待 30 秒;正常机器目标 10 秒内整体 ready。
- 可用性:Renderer 可以在 Business ready、AI 未 ready 时浏览历史和设置,但聊天发送、模型拉取、审批/命令动作必须禁用。
- 可靠性:异常退出自动重启最多 3 次/60 秒,退避 1/2/5 秒;失败后停止循环并交给用户手动重试。
- 安全:不杀死未知端口占用进程;只终止 Electron 自己创建且记录的进程组;服务只监听 loopback。
- 隐私:日志不得记录 API Key、环境变量全集、snapshot handle、文件正文或工作区文件正文。
- 维护:进程管理集中在单一 `ServiceSupervisor`;renderer 不直接 spawn/process/fs。
- 资源:日志每服务最多 3 个文件,单文件 5 MiB;健康轮询 ready 后每 5 秒一次,单次 1 秒超时。

## 显式非目标

- 不实现权限审计 UI、Terminal、Git、模型降级或 007 任务卡 7/8/9/10。
- 不把 Business API 与 AI Service 合并为一个业务进程。
- 不安装 LaunchDaemon/LaunchAgent,不要求管理员权限。
- 不新增公网监听、远程服务发现或多用户服务共享。
- 不在本卡迁移 8000/8001 到动态端口。
- 不让 Electron shell 解析聊天、模型或 LocalStore 业务数据。
- 不修改现有 SSE 事件契约。

## 当前实现摘要

- `apps/desktop/src/main/index.ts`:只创建窗口并注册文件/工作区 IPC,无 child process、健康探测或退出清理。
- `preload/index.ts` / `index.d.ts`:只暴露 `fileContext` 与 `workspace`。
- `backend/devtools/dev_services.py`:通过 `uv run uvicorn` 启动两个服务,当前先启动 AI 再启动 Business,但不等待 AI health 后再启动 Business。
- 根 `uikana`:先启动后端组并轮询 8000/8001,再启动 Electron;仍要求 python3/uv/npm/curl/lsof。
- `electron-builder.yml`:没有 `extraResources` sidecar;DMG 当前无法独立运行 Python 服务。
- Renderer 的 chat/settings/file-change/workspace store 直接访问固定 8000;网络错误仍提示“请确认 Python 后端已启动”。
- Business health:`GET /api/v1/system/health`;AI health:`GET /internal/v1/runtime/health`。

## 方案对比

### 方案 A:Electron 分别托管两个独立 sidecar（推荐）

- 开发态 spawn 仓库内 `uv run uvicorn`;正式包 spawn 两个签名 `onedir` standalone executable。
- AI ready 后再启动 Business;两个服务独立重启、独立日志、独立健康状态。
- 优点:保持现有架构边界,故障隔离清晰,开发与生产共用同一 supervisor 状态机。
- 代价:需要两份 sidecar 打包产物和签名验证。

### 方案 B:单一 Python helper 内同时运行两个 ASGI app

- Electron 只管理一个 helper,helper 内开 8000/8001。
- 优点:打包/退出管理表面简单。
- 缺点:AI 崩溃与业务 API 故障耦合,破坏独立服务边界,无法独立重启,未来 Terminal/Agent 进程隔离更差。
- 结论:不采用。

### 方案 C:安装用户级 LaunchAgent

- 系统登录后常驻服务,Electron 仅连接。
- 优点:GUI 退出后仍可运行。
- 缺点:安装/卸载、升级、签名、孤儿进程和版本协调复杂;不符合“切换/关闭窗口可继续,退出应用即停止”的当前产品边界。
- 结论:不在 P0 采用。

## 推荐架构

```text
Electron Main / ServiceSupervisor
  ├─ AI Service process group     127.0.0.1:8001
  ├─ Business API process group   127.0.0.1:8000
  ├─ health probes + restart state machine
  ├─ service logs
  └─ IPC snapshot/events
             │
             ▼
Preload window.api.services
             │
             ▼
Renderer service store / recovery UI
```

Renderer 仍只通过 HTTP/SSE 调 Business API。`window.api.services` 仅提供生命周期状态与系统动作,不代理业务请求。

## 开发态与 DMG 资源路径

### 开发态

- `app.getAppPath()` 位于 `apps/desktop`;supervisor 向上解析并校验仓库根必须同时存在 `backend/pyproject.toml` 与 `ai_service/pyproject.toml`。
- AI command:`uv run uvicorn main:app --host 127.0.0.1 --port 8001 --no-access-log`,cwd=`<repo>/ai_service`。
- Business command:`uv run uvicorn app.main:app --host 127.0.0.1 --port 8000`,cwd=`<repo>/backend`。
- Business env 必须显式传 `UIKANA_AI_SERVICE_URL=http://127.0.0.1:8001` 和 `UIKANA_DATA_DIR=<app.getPath('userData')>`。
- supervisor 不默认设置 `UIKANA_DISABLE_SANDBOX=1`;仅继承开发者明确设置的值。
- 新 canonical dev 路径是 `npm run dev`;根 `uikana` 可暂时保留。若其已启动合法服务,dev supervisor 可标记 `managed=false` 连接,但不得停止或重启该外部进程。

### DMG/正式包

- 禁止调用 `uv`、`python3`、npm、shell script 或 Terminal。
- 使用 build-only PyInstaller `onedir` 产出两个独立 sidecar;禁止 `onefile`,避免每次启动解压到随机临时目录形成漂移的权限主体。
- 推荐源目录:

```text
apps/desktop/build/services/
  specs/
    business-api.spec
    ai-service.spec
  entrypoints/
    business_api_entry.py
    ai_service_entry.py
  dist/darwin-arm64/
    business_api/uikana-business-api
    ai_service/uikana-ai-service
  dist/darwin-x64/
    business_api/uikana-business-api
    ai_service/uikana-ai-service
```

- electron-builder 通过 `extraResources` 安装到:

```text
Uikana.app/Contents/Resources/services/<arch>/business_api/
Uikana.app/Contents/Resources/services/<arch>/ai_service/
```

- runtime 使用 `process.resourcesPath` + `process.arch` 定位,不得从 app.asar、下载目录或 `/tmp` 执行。
- sidecar 与其原生库必须在 notarize 前使用同 Team ID 签名;构建 gate 使用 `codesign --verify --deep --strict` 和 `spctl --assess`。
- DMG 按 arm64/x64 分别构建;每个包只带同架构 sidecar。Universal 后续另卡。
- sidecar 入口只做 uvicorn 启动参数解析,不承载新业务逻辑。

依赖说明:
- 新增 `PyInstaller` 仅作为构建依赖,不进入运行时。必要性:macOS 不保证 Python,而 DMG 又禁止依赖 uv/Terminal;`onedir` 是当前最小的稳定、可签名 Python sidecar 方案。
- 实现前在独立 build requirements/lock 中固定确切版本;不得放进 backend/ai_service 运行依赖。

## ServiceSupervisor 状态机

### 服务与整体状态

```ts
type ServiceId = 'business_api' | 'ai_service'
type ServicePhase = 'stopped' | 'starting' | 'ready' | 'restarting' | 'failed'
type ServicesOverall = 'stopped' | 'starting' | 'ready' | 'recovering' | 'degraded' | 'failed'
```

整体映射:
- `starting`:首次启动,任一必要服务尚未 ready 且没有终态失败。
- `ready`:两服务均 ready。
- `recovering`:任一服务 restarting。
- `degraded`:Business ready,AI failed/stopped;历史/设置可用,AI 动作不可用。
- `failed`:Business failed,或启动链路无法继续。
- `stopped`:应用退出清理完成。

### 启动顺序

1. `app.requestSingleInstanceLock()`;失败则退出,不启动 sidecar。
2. 注册 IPC、创建 supervisor、生成递增 `generation`、准备日志。
3. 检查 8001。生产态端口被占用立即失败;开发态若 AI health 身份合法则 attach `managed=false`,否则失败。
4. spawn AI process group;轮询 AI health,连续 2 次成功才 `ready`。
5. AI ready 后检查/spawn Business;轮询 Business health,连续 2 次成功才 `ready`。
6. 每次状态变化广播完整 snapshot。Renderer 可先显示窗口,但必须等待 Business ready 才加载 HTTP 数据。

启动超时与探测:
- 每服务 30 秒;poll 500 ms;HTTP timeout 1 秒;两次成功间隔至少 200 ms。
- spawn 前检查 executable 存在且可执行;缺失直接 `service_binary_missing`。
- `start()`/`restart()` 使用单一 in-flight Promise;重复调用返回同一 generation snapshot,不重复 spawn。

### 运行监控与自动恢复

- ready 后每 5 秒探测一次;连续 3 次失败视为 unhealthy。
- 子进程 `exit` 优先于 health;记录 exit code/signal,立即更新状态。
- 异常退出/持续 unhealthy 自动重启对应服务,60 秒窗口最多 3 次,退避 1/2/5 秒。
- AI 重启时 Business 保持运行,overall=`recovering/degraded`;AI ready 后恢复 overall ready。
- Business 重启必须先确认 AI ready;否则等待 AI 恢复。
- 第 3 次失败后 phase=`failed`,停止自动循环;用户可手动重启。
- 应用退出或用户主动 stop 不触发自动重启。

### 退出与进程树

- macOS 使用独立 process group;Electron 只对自己 spawn 且 `managed=true` 的 PGID 发信号。
- `before-quit` 首次触发 `preventDefault`,设置 `isQuitting`,停止 health timer和自动重启。
- 先 SIGTERM Business,再 SIGTERM AI;各等待最多 5 秒;超时向对应进程组 SIGKILL。
- 清理完成后 `app.exit(0)`;重复 before-quit 不再阻塞。
- 关闭最后窗口但应用未退出时服务保持运行;Cmd+Q/应用退出才停止。

### 手动重启

- target:`all|business_api|ai_service`。
- `all`:停止 Business → AI,再启动 AI → Business。
- 单 AI:Business 保持,AI ready 后整体恢复。
- 单 Business:要求 AI ready。
- `managed=false` 外部服务返回 `service_external_not_managed`,不发送信号。

## 端口占用策略

- 永远不执行 `lsof | kill`、按端口误杀或接管未知进程。
- 生产态 8000/8001 任一被占用即 phase failed,code=`service_port_in_use`,显示端口与打开日志/重试入口。
- 开发态允许 attach:8000 必须返回精确 `{"status":"ok","service":"business_api"}`;8001 必须返回合法 runtime health 字段。attach 后 `managed=false`,Electron 不负责其退出与重启。
- 单实例锁减少同一 Uikana 自身的端口冲突;崩溃遗留且仍健康的开发服务可 attach,正式包不 attach。
- 动态端口需要改四个 renderer store 与 Business→AI URL discovery,另卡处理,不阻塞 P0。

## 健康 HTTP 契约

本卡复用现有端点,无 OpenAPI/SSE 变更。

Business:

```http
GET http://127.0.0.1:8000/api/v1/system/health
200 {"status":"ok","service":"business_api"}
```

AI internal:

```http
GET http://127.0.0.1:8001/internal/v1/runtime/health
200 {
  "runtimeInstanceId":"string",
  "runtimeEpoch":0,
  "startedAt":0,
  "activeRunIds":[],
  "activeJobIds":[]
}
```

- shell 只验证 HTTP 200、JSON 和身份必需字段,不把 active IDs 暴露给 renderer。
- connection refused/timeout/非 200/无效 JSON均视为 not ready;健康 payload 不写普通日志。
- 若未来需要版本协商,必须另拆 business_api/ai_orchestration 卡;本卡不横跨子域。

## window.api 冻结契约

三处必须同步:`src/main/services.ts`(或同域模块)、`src/preload/index.ts`、`src/preload/index.d.ts`。

IPC channels:
- invoke `services:get-status`
- invoke `services:restart`
- invoke `services:open-logs`
- event `services:status-changed`

```ts
export type ServiceId = 'business_api' | 'ai_service'
export type ServiceRestartTarget = 'all' | ServiceId
export type ServicePhase = 'stopped' | 'starting' | 'ready' | 'restarting' | 'failed'
export type ServicesOverall = 'stopped' | 'starting' | 'ready' | 'recovering' | 'degraded' | 'failed'

export type ServiceFailureCode =
  | 'service_binary_missing'
  | 'service_port_in_use'
  | 'service_spawn_failed'
  | 'service_health_timeout'
  | 'service_health_invalid'
  | 'service_process_exited'
  | 'service_shutdown_timeout'
  | 'service_external_not_managed'

export interface ManagedServiceStatus {
  id: ServiceId
  phase: ServicePhase
  managed: boolean
  port: number
  restartAttempt: number
  startedAt: number | null
  readyAt: number | null
  exitCode: number | null
  errorCode: ServiceFailureCode | null
  message: string | null
}

export interface ServiceSupervisorSnapshot {
  generation: number
  overall: ServicesOverall
  businessApi: ManagedServiceStatus
  aiService: ManagedServiceStatus
  updatedAt: number
}

export interface ServiceActionError {
  code: ServiceFailureCode | 'invalid_service_target'
  message: string
}

export interface ServiceActionOut {
  ok: boolean
  snapshot: ServiceSupervisorSnapshot
  error: ServiceActionError | null
}

export interface UikanaAPI {
  services: {
    getStatus(): Promise<ServiceSupervisorSnapshot>
    restart(target: ServiceRestartTarget): Promise<ServiceActionOut>
    openLogs(target: ServiceRestartTarget): Promise<ServiceActionOut>
    onStatusChanged(listener: (snapshot: ServiceSupervisorSnapshot) => void): () => void
  }
}
```

规则:
- preload 必须白名单包装,不得向 renderer 暴露原始 `ipcRenderer`、child process、日志路径或任意 channel。
- `onStatusChanged` 只能监听固定 channel,返回 unsubscribe 并移除原 listener wrapper。
- main 对 restart/openLogs target 做枚举校验;不接受路径、命令或端口输入。
- `openLogs` 只用 Finder 定位对应日志文件,不把日志正文传 renderer。

## Renderer 状态与交互

新增独立 `services` Pinia store,不塞入 chat/settings store:

```ts
interface ServicesUiState {
  snapshot: ServiceSupervisorSnapshot | null
  initialized: boolean
  actionPending: boolean
  actionError: string | null
}
```

派生状态:
- `businessReady`:Business phase ready。
- `aiReady`:AI phase ready。
- `canLoadBusinessData`:等于 businessReady。
- `canUseAi`:两服务均 ready。
- `showBlockingRecovery`:overall 为 failed,或 Business 未 ready 且超出初始短暂 loading。

启动行为:
1. App mount 先订阅 `onStatusChanged`,再 `getStatus`,避免订阅窗口丢事件。
2. Business 未 ready 时不调用 chat/settings/fileChanges/workspace HTTP;显示“本地服务启动中”。
3. Business 首次转 ready 后仅执行一次原有 `loadChatHistory/loadSettings/initializeChat`。
4. Business ready、AI starting/restarting 时允许浏览历史,顶部显示状态条,Composer/模型刷新/审批/命令按钮禁用。
5. failed 状态显示简体中文原因、“重新启动”和“打开日志”;确认 modal 不受普通菜单 outside-click 逻辑影响。
6. 组件 unmount 时 unsubscribe。

建议 UI 文件:
- `stores/services.ts`
- `components/ServiceStatusBanner.vue`
- `components/ServiceRecoveryView.vue`或在 `App.vue` 内使用无卡片全宽状态层。

## 消除裸 502 的分层错误映射

### Shell 层

- 负责进程与 health 的真实状态,不解析业务 HTTP 响应。
- 状态事件是“服务是否可用”的唯一 shell 真源。

### Business API 层

- 本卡不改业务代码;继续返回现有结构化错误 code,包括 `ai_service_unavailable`,`ai_service_timeout`,`ai_service_invalid_response`,`ai_service_error`。
- HTTP 502 可以保留为网关语义,但 renderer 禁止直接展示“502”或 Python/端口启动提示。
- 如果后续发现某业务路径仍返回无 code 的 502,必须另拆 `business_api` 卡统一错误体,不得塞进 shell 卡。

### Renderer 层

| 输入 | UI 状态/文案 |
|---|---|
| Business network error + shell starting | 本地服务正在启动,请求将在服务就绪后恢复 |
| Business network error + shell restarting | 本地服务正在恢复 |
| Business failed | 本地业务服务启动失败;显示重启/日志入口 |
| `ai_service_unavailable` | AI 编排服务暂不可用;刷新 supervisor status |
| `ai_service_timeout` | AI 编排服务响应超时,可稍后重试 |
| `ai_service_invalid_response`/`ai_service_error` | AI 编排服务返回异常;显示恢复入口 |
| unknown 502 | 服务请求失败,请稍后重试;不得显示裸状态码 |

- 删除“请确认 Python 后端已启动（http://127.0.0.1:8000）”等面向开发者的生产文案。
- 服务未 ready 的启动阶段不产生 chatHistoryError/settingsError 风暴;状态条替代重复错误。
- 服务恢复 ready 后不自动重发有副作用的 POST/PATCH;只重载幂等 GET。用户发送消息仍需主动重试。

## 日志策略

- 目录:`app.getPath('logs')/services/`。
- 文件:`business-api.log`,`ai-service.log`,`supervisor.log`;每个最多 5 MiB,保留 `.1/.2` 两个历史文件。
- stdout/stderr 带时间戳和 service 前缀;supervisor 记录 spawn/ready/exit/restart/stop,不记录完整 env 或 health payload。
- 启动前检查并轮转;运行中达到阈值时安全切换 stream。
- DMG 中 `openLogs` 使用 `shell.showItemInFolder`;不存在时先创建空文件。

## 任务卡:Backender / shell

以下内容可原样转发,首行必须保留。

```text
shell

标题   : Electron 托管 Business API 与 AI Service 并提供健康恢复胶水
影响域  : shell
契约变更: 新增 window.api.services.getStatus/restart/openLogs/onStatusChanged;新增 4 个固定 IPC channel;OpenAPI/SSE 不变
数据结构: 无 LocalStore 变更;仅 Electron 内存状态、进程句柄和 app logs
依赖新增: PyInstaller 仅构建时使用,onedir 模式;必要性是 DMG 不依赖系统 Python/uv,确切版本写独立 build lock
验收   : - AI 连续两次 health ready 后才启动 Business
         - start/restart 幂等,异常退出按 1/2/5 秒最多 3 次恢复
         - before-quit 先 TERM 后 KILL 整个 managed 进程组
         - 端口占用不误杀;开发合法服务 attach managed=false,生产直接结构化失败
         - preload 三处类型/实现完全一致,onStatusChanged 可 unsubscribe
         - DMG/unpacked 资源从 process.resourcesPath 启动签名 onedir sidecar,不调用 uv/python/npm/Terminal
         - 日志轮转、打开日志和敏感内容扫描通过
承接 Agent: backend(声明子域 shell)

文件范围:
- apps/desktop/src/main/index.ts
- apps/desktop/src/main/services.ts（新增）及 shell 单测
- apps/desktop/src/preload/index.ts
- apps/desktop/src/preload/index.d.ts
- apps/desktop/electron-builder.yml
- apps/desktop/package.json/必要 build scripts
- apps/desktop/build/services/**（spec/entrypoint/签名与资源清单）

自动 gate:
- cd apps/desktop && npm run lint
- cd apps/desktop && npm run typecheck:node
- cd apps/desktop && npm run build
- electron-builder --dir 后检查 Contents/Resources/services/<arch> 两个 executable
- codesign --verify --deep --strict <Uikana.app>
- rg -n "apiKey|snapshotHandle|beforeContent|afterContent" <service logs> 必须无命中

人工 E2E:
1. 仅运行 npm run dev,不预启 Python;观察 AI ready 后 Business ready。
2. 占用 8001 为非 Uikana 服务,确认不误杀且显示 service_port_in_use。
3. kill AI 子进程,确认自动重启,历史仍可浏览。
4. kill Business,确认等待 AI ready 后恢复。
5. 连续失败 3 次后停止循环,手动“重新启动”可新 generation。
6. Cmd+Q 后确认两个 managed 进程组退出。
7. unpacked/DMG 在无 uv、无项目仓库环境中启动并 ready。

回滚点:
- feature flag UIKANA_MANAGE_SERVICES=0 可临时禁用 supervisor,开发者继续使用现有 uikana 脚本。
- 回滚不得删除 sidecar 日志或误杀外部服务。

Reviewer 重点:
- shell 无业务逻辑/LocalStore/模型调用。
- spawn 参数数组无 shell:true,路径来自可信 app/repo root。
- 进程组、重复 start、before-quit 和 timer 清理无泄漏。
- production 不调用 uv/python/npm,不从 temp 执行 helper。
- preload 没有暴露任意 IPC/路径/命令。
- 签名 sidecar、extraResources、架构路径和 Clean-room 扫描。
```

## 任务卡:Fronter / frontend

以下内容可原样转发。

```text
标题   : Renderer 消费服务状态并提供启动/降级/恢复 UI
影响域  : frontend
契约变更: 消费冻结的 window.api.services;OpenAPI/SSE 不变
数据结构: 新增 services Pinia 内存 store;不得 localStorage 持久化进程状态
依赖新增: 无
验收   : - App 启动先订阅/getStatus,只有 Business ready 才发业务 GET
         - Business ready/AI 未 ready 时历史可浏览,Composer/模型/审批/命令禁用
         - starting/recovering/degraded/failed 状态有简体中文 UI
         - 手动重启与打开日志消费 ServiceActionOut,无裸 502/端口/Python 启动文案
         - ready 恢复只重载幂等 GET,不自动重放消息或修改请求
承接 Agent: frontend

文件范围:
- apps/desktop/src/renderer/src/App.vue
- apps/desktop/src/renderer/src/stores/services.ts（新增）
- apps/desktop/src/renderer/src/components/ServiceStatusBanner.vue（新增）
- apps/desktop/src/renderer/src/components/ServiceRecoveryView.vue（按需新增）
- apps/desktop/src/renderer/src/stores/chat.ts
- apps/desktop/src/renderer/src/stores/settings.ts
- apps/desktop/src/renderer/src/stores/fileChanges.ts
- apps/desktop/src/renderer/src/stores/workspaceFiles.ts
- ChatView/ChatComposer/SettingsPanel 中必要禁用与状态展示

自动 gate:
- cd apps/desktop && npm run lint
- cd apps/desktop && npm run typecheck:web
- services store 单测覆盖 generation、去重订阅、恢复 GET、会话切换

人工 E2E:
1. 冷启动看到“本地服务启动中”,无错误风暴。
2. Business ready、AI starting 时侧栏/历史可用,发送和模型刷新禁用。
3. AI 异常退出显示“正在恢复”,恢复 ready 后解除禁用。
4. Business failed 显示阻塞恢复视图,重启/打开日志可用。
5. 模拟 ai_service_unavailable/timeout/unknown 502,均无裸 502。
6. 服务恢复后不会自动重复发送上一条消息。

回滚点:
- 移除 services UI gate 后可恢复当前直接加载行为;不得改 HTTP/SSE 业务 schema。

Reviewer 重点:
- 只改 renderer,不 import Node/fs/child_process。
- 不把 run/process/服务状态写 localStorage。
- 订阅清理、重复 ready 事件和 load-once generation 正确。
- 按钮禁用、窄屏文案、错误状态不重叠。
- Clean-room 独立实现,不引用 Proma 源码/样式/文案。
```

## 并行与集成顺序

1. Planner 冻结本文档后,Backender/shell 与 Fronter 可立即并行。
2. Fronter 可先使用冻结 snapshot fixture 实现 store/UI;不得自行新增 IPC 字段。
3. Backender 先完成 `services.ts` 状态机和三处 preload 契约,再完成 sidecar packaging。
4. 必须等待点:真实 IPC 接线必须等 shell 的 preload/main gate 通过。
5. 集成 1:开发态 cold start,验证 AI → Business 顺序、App load gate 和无裸 502。
6. 集成 2:异常退出/端口占用/手动重启/退出清理。
7. 集成 3:unpacked app 在无 uv/npm/仓库环境启动 sidecar。
8. 两个实现 Agent 各自 gate 通过后再派 Reviewer;Reviewer 先审 shell 安全与进程树,再审 frontend 状态机,最后跑联合 E2E。

## Reviewer 总检查

- Electron 只管理进程/健康/日志,没有业务持久化或模型调用。
- AI ready 是 Business spawn 的硬前置,消除启动竞态。
- production sidecar 是 app bundle 内稳定、签名的 onedir executable,不是临时 Python。
- 未知端口进程绝不被终止。
- window.api main/preload/d.ts 三处完全一致,renderer 无任意 IPC 权限。
- 所有 502/网络错误均映射为用户可执行状态,不显示 Python/端口调试文案。
- 应用退出无孤儿进程;异常退出有上限退避,无 restart storm。
- 日志与状态 payload 不泄露 API Key、文件正文、snapshot handle、工作区绝对路径。
- 不包含任务卡 7/8/9/10 实现。

## Decision Log

1. 决定:Electron main 分别托管两个 sidecar。
   备选:单 helper 合并服务、LaunchAgent。
   理由:保持架构边界和独立故障恢复,同时满足 DMG 一键启动。

2. 决定:AI 必须 ready 后才 spawn Business。
   备选:并发启动后由 UI 忽略短暂错误。
   理由:Business lifespan 会立即访问 AI runtime;串行可直接消除已观测竞态。

3. 决定:DMG 使用签名 PyInstaller onedir sidecar。
   备选:系统 Python、uv、PyInstaller onefile。
   理由:系统 Python/uv 不可靠;onefile 临时解压导致权限主体和路径漂移。

4. 决定:P0 保留固定 8000/8001,生产冲突明确失败而不误杀。
   备选:本轮全链路动态端口。
   理由:动态端口需要扩散四个 renderer store和 Business→AI 配置,不属于消除启动竞态的最小改动。

5. 决定:复用现有两份健康 HTTP 契约,不新增 aggregate health。
   备选:修改 Business API 聚合 AI 状态。
   理由:shell 可直接探测两服务;避免 shell 卡横跨 business_api。

6. 决定:Business ready/AI failed 时产品降级可浏览,不全屏阻断。
   备选:任一服务失败即整应用不可用。
   理由:会话历史、设置和文件审查由 Business 提供,应保留可用能力。

7. 决定:自动恢复最多 3 次/60 秒,之后转人工。
   备选:无限自动重启。
   理由:避免 crash loop、日志爆量和无法操作的重启风暴。

## 后续非阻断项

- 动态 loopback 端口与 renderer base URL 注入。
- 健康响应增加 build/version 协商。
- Universal DMG sidecar 合并策略。
- business_api 若仍存在无结构化 code 的 502,另拆独立 business_api 错误统一卡。
