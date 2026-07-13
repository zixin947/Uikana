# Uikana 多 Agent 协作手册

本文档描述 Uikana 项目的多 Agent 分工与协作方式,是 `config.toml` 的人类可读伴生文档。子 Agent 的机器可读规约见 `agents/` 目录。

---

## 一、目标架构

```mermaid
flowchart LR
  V["Vue 3 Renderer<br/>(Pinia + SFC)"] -->|HTTP + SSE| B["Python 业务 API<br/>(FastAPI)"]
  V -->|window.api<br/>仅胶水| E["Electron Main<br/>(Node,窗口/文件/系统)"]
  B -->|内部 HTTP| A["AI 编排服务<br/>(LangGraph / LangChain)"]
  A --> M["模型:DeepSeek / OpenAI / …"]
  B --> D["PostgreSQL<br/>(+ pgvector 预留)"]
```

四层职责边界:

| 层 | 归属 Agent 子域 | 只做 | 绝不碰 |
|---|---|---|---|
| Vue 渲染 | frontend | UI、状态、HTTP/SSE 消费、胶水调用 | 模型 SDK、fs、ipcRenderer |
| Electron 胶水 | backend / shell | 窗口、文件选择、托盘、外链、原生对话框 | 业务逻辑、持久化、AI 调用 |
| 业务 API | backend / business_api | 业务逻辑、鉴权、DB、会话历史、转发 AI | 直接 import langchain / openai |
| AI 编排 | backend / ai_orchestration | Graph、工具、Prompt、模型调用、流式 | 业务 DB、对前端暴露 |

---

## 二、Agent 分工一句话

- **planner** — 拆需求、冻结契约、维护"Electron IPC → Python 后端"迁移路线;只写任务卡与契约文档,不改代码。
- **frontend** — 只改 `apps/desktop/src/renderer/**`;业务请求走 HTTP/SSE,系统能力走 `window.api`。
- **backend** — 覆盖三个并列子域:
  - `business_api`(Python + FastAPI 业务入口)
  - `ai_orchestration`(独立 LangGraph 服务,仅业务 API 可调)
  - `shell`(Electron Main + Preload 胶水)
  - 接到任务时**必须显式声明**工作在哪个子域,遵循该子域规约。
- **reviewer** — 按子域分层跑 typecheck / lint / test,走查契约一致性;只审不改,不合格原路退回。

---

## 三、契约中心

跨 Agent 的一切协作都靠三份契约:

1. **前后端契约(前端 ↔ 业务 API)**
   - 单一真源:Python 业务 API 自动生成的 OpenAPI schema
   - 消费方式:前端从 `/openapi.json` 拉取,或 planner 在 `docs/openapi.json` 落盘
   - 命名:路由 `/api/v1/<resource>/<action>`,请求/响应 Pydantic 模型分为 `XxxIn` / `XxxOut`

2. **SSE 事件契约(前端 ↔ 业务 API,业务 API ↔ AI 编排)**
   - 事件类型固定:`message` / `delta` / `done` / `error` / `abort`
   - payload 为 JSON,禁止裸字符串
   - abort 由客户端主动触发,服务端收到即停止流

3. **胶水契约(前端 ↔ Electron)**
   - 单一真源:`apps/desktop/src/preload/index.d.ts` 的 `UikanaAPI` 接口
   - 命名:通道 `namespace:action`(如 `window:minimize`),前端调用 `window.api.<domain>.<method>()`
   - 每次胶水新增/修改必须同步 `main/*.ts`、`preload/index.ts`、`preload/index.d.ts` 三处

契约变更**只能由 planner 触发**,任务卡里必须明确列出契约 diff。

---

## 四、任务卡格式

planner 派发任务时必须使用此格式:

```
标题   : <一句话概括>
影响域  : [frontend | business_api | ai_orchestration | shell] 中的一到多个
契约变更: OpenAPI / SSE / window.api 是否变更?列出 diff
数据结构: DB schema 是否变更?是否需要 alembic revision?
依赖新增: 有则列出名称、版本、理由
验收   : - curl / httpx 断言(business_api / ai_orchestration)
         - 前端手动操作路径(frontend)
         - 单测 / pytest 用例(所有域)
承接 Agent: frontend | backend(声明子域)
```

frontend / backend 完成后必须在回复里显式说明:
- 命中的验收项
- 是否修改契约,是否已同步三处
- reviewer 需重点看的位置

---

## 五、协作流水线

```mermaid
flowchart LR
  U[用户需求] --> P[planner:拆解 + 冻结契约]
  P --> F[frontend]
  P --> B[backend:business_api / ai_orchestration / shell]
  F --> R[reviewer]
  B --> R
  R -->|通过| Done[交付]
  R -->|不通过| P
```

### 并行策略

- 只要 planner 已冻结契约,frontend 与 backend 可完全并行推进
- backend 内部三个子域也可并行(不同 Agent 或同一 Agent 分批执行),但共享数据结构变更必须先由 planner 定稿

### 破坏性变更

以下操作必须由 planner 显式发起,并向用户征得同意:

- 修改现有 HTTP 路由 / SSE 事件语义
- DB schema 破坏性迁移(删列、改类型、改主键)
- 升级 Electron / Vue / TypeScript / FastAPI 主版本
- 新增或替换关键依赖(状态管理、ORM、AI 框架等)

---

## 六、迁移路线:从当前 IPC 过渡到最终形态

当前仓库(`apps/desktop`)里存在若干"临时"业务 IPC 通道,它们是短期出成果的过渡壳,长期必须迁到 Python 业务 API:

| 现有 IPC 通道 | 现状 | 目标 | 迁移动作 |
|---|---|---|---|
| `llm:chat-stream` + `:delta` / `:done` / `:error` / `:abort` | Electron Main 直接调 OpenAI 兼容 API | 业务 API `POST /api/v1/chat/stream`(SSE)→ 内部转发 AI 编排 | 前端换 fetch+ReadableStream 消费 SSE;删主进程 llm.ts 业务逻辑,仅保留胶水 |
| `chat:load` / `chat:save` | 读写 `<userData>/chat-data.json` | 业务 API `GET/POST /api/v1/conversations` + `/messages` | 数据迁移脚本一次性搬运到 Postgres;删 `chatPersistence.ts` |
| `settings:load` / `settings:save` | 读写 `<userData>/settings.json` | 业务 API `GET/PUT /api/v1/settings`(服务端存);前端仅缓存非敏感 UI 偏好在 localStorage | apiKey 等敏感项一律迁到 Postgres;前端不再持有 |
| `file-context:select` | 原生文件选择器 + 读文本 | 保留在 shell,但仅返回文件元数据,内容上传由前端走 HTTP 到业务 API | 已迁移(2026-07-13):主进程仅返回 `{ path, name, size }`;正文由前端上传到业务 API,聊天通过 `attachmentIds` 引用 |

### 迁移原则

1. **一次迁一个通道**,每次迁移一张任务卡,由 planner 决策顺序
2. 迁移完成后 **立即删除** 旧 IPC 通道及对应主进程业务代码,不留兼容 shim
3. 前端旧调用点由 frontend Agent 一次性切换,禁止两套并存
4. 数据搬运脚本一次性运行后归档(不进主代码),迁移完成后 `<userData>/chat-data.json`、`<userData>/settings.json` 可保留只读快照供回滚

推荐迁移顺序:`settings` → `chat` → `llm:chat-stream` → `file-context`。理由:设置数据结构最简单,先跑通 Postgres + Alembic + FastAPI 全链路;聊天历史次之;流式聊天最复杂放在最后;文件选择胶水本身保留,只调整语义。

---

## 七、Agent 边界与越权处理

| Agent | 允许写 | 只读 | 越权处理 |
|---|---|---|---|
| planner | `.context/plan/`、`docs/`、任务卡文件 | 全部代码 | 直接改代码 = 越权,由 reviewer 打回 |
| frontend | `apps/desktop/src/renderer/**` | `preload/index.d.ts`、`docs/openapi.json` | 改 `src/main/**` 或 Python 代码 = 越权 |
| backend | `apps/desktop/src/main/**`、`apps/desktop/src/preload/**`、`backend/**`、`ai_service/**` | `apps/desktop/src/renderer/**` | 改渲染层 = 越权 |
| reviewer | 无(纯审查) | 全部 | 直接改代码 = 越权 |

越权判定权在 reviewer。发现越权 → 撤销该 Agent 本次改动 → planner 重新派发。

---

## 八、语言与文案

- 代码注释、UI 文案、错误提示、日志:**简体中文**
- 变量/函数/类型名:英文,遵循各语言常规
- 提交信息:中英不限,但需完整描述影响域
- Agent 之间的消息、任务卡、任务卡回执:中文
