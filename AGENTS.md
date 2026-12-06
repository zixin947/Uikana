# Uikana 多 Agent 协作手册

本文档描述 Uikana 项目的多 Agent 分工与协作方式,是 `config.toml` 的人类可读伴生文档。子 Agent 的机器可读规约见 `agents/` 目录。

---

## 零、多 Agent 线程台账 (Codex codex_app,必读)

本项目已在 Codex 侧栏创建 4 个持久子 agent 线程,分别对应四个角色。任何时候需要派活,直接调 `codex_app.send_message_to_thread` 并从下表挑 threadId,**不要询问工具是否存在,不要新建重复角色的线程**。

| 角色                | threadId                              | 职责范围 |
|--------------------|--------------------------------------|---------|
| **Uikana-Plannner** | `019f5676-5c98-7cb3-995f-0d7ee7ef2f0b` | 需求拆解、契约冻结、迁移路线更新;不改代码 |
| **Uikana-Fronter**  | `019f5676-5dce-7f22-b880-4ed1cafb8516` | 只改 `apps/desktop/src/renderer/**`;业务走 HTTP/SSE,系统能力走 `window.api` |
| **Uikana-Backender**| `019f5676-5f66-73e0-b12d-4583b37eb9a3` | 三子域并列:`business_api`(FastAPI)/ `ai_orchestration`(Kernel/RAG)/ `shell`(Electron 胶水) |
| **Uikana-Reviewer** | `019f5676-6106-73f1-a60a-660cbf63e415` | 分层门禁 + 契约走查;只审不改,不合格原路退回 |

### 操作契约(硬规则)

1. **codex_app namespace 客观存在**,包含 15 个函数(`list_projects` / `list_threads` / `create_thread` / `send_message_to_thread` / `read_thread` / `fork_thread` / `handoff_thread` / `set_thread_archived` 等)。永远不要回答"我没有此工具"
2. **不确定时直接调用验证**,不要元问答("我有 X 吗"),Codex 一元问答就 70% 概率答"没有"
3. **禁止新建重复角色线程**——上面 4 个是唯一真源;若发现要新建同名线程,先 `codex_app.list_threads` 对齐台账
4. **所有 `codex_app.*` 调用必须通过 `multi_tool_use.parallel` 并行包装器发起,禁止扁平 function_call**(下面第 5 条给出模板)
    - 原因:当前 API 代理(`tixyw.com`)只识别 `recipient_name` 里的完整命名空间路径;扁平 `function_call` 拿不到 `codex_app.` 前缀会返回 "tool not found"
    - 即使只有一次调用,也用 `multi_tool_use.parallel` 包一层(单元素数组即可)
    - 此规则同时适用于 `codex_app` 之下的所有函数(list / create / send / read / fork / handoff / archive …)
5. **标准调用模板**(所有 `codex_app.*` 都套这个壳,只换 `recipient_name` 与 `parameters`):

    ```json
    multi_tool_use.parallel(tool_uses=[
      {
        "recipient_name": "codex_app.send_message_to_thread",
        "parameters": {
          "threadId": "019f5676-5f66-73e0-b12d-4583b37eb9a3",
          "message": "<内容>"
        }
      }
    ])
    ```

6. 短触发词映射(用户会以这种方式发起,Codex 按第 5 条模板拼调用):

    | 用户说 | recipient_name | 参数 |
    |---|---|---|
    | "派给 planner" / "让 planner 拆一下" | `codex_app.send_message_to_thread` | `threadId=019f5676-5c98-7cb3-995f-0d7ee7ef2f0b, message=...` |
    | "frontend 继续" / "前端做 X" | `codex_app.send_message_to_thread` | `threadId=019f5676-5dce-7f22-b880-4ed1cafb8516, message=...` |
    | "backend 干这个" / "让后端处理" | `codex_app.send_message_to_thread` | `threadId=019f5676-5f66-73e0-b12d-4583b37eb9a3, message=...` |
    | "让 reviewer 审" / "过一遍" | `codex_app.send_message_to_thread` | `threadId=019f5676-6106-73f1-a60a-660cbf63e415, message=...` |
    | "查进度" + 角色名 | `codex_app.read_thread` | `threadId=<对应角色的 id>` |
    | "归档" + 角色名 | `codex_app.set_thread_archived` | `threadId=<对应角色的 id>, archived=true` |

7. 派给 Backender 的任务必须在 message 首行显式声明子域(`business_api` / `ai_orchestration` / `shell`),不允许一条消息横跨多子域(planner 应拆卡)
8. 派 Reviewer 前,实现 Agent 必须先在自己线程里跑完对应的 gate 命令(见 `agents/reviewer.toml`),不合格不派

启动咒语见项目根 `.codex-bootstrap.md`。

---

## 一、当前架构

```mermaid
flowchart LR
  V["Vue Renderer · Pinia"] -->|HTTP / SSE| B["FastAPI · Business API"]
  V -->|window.api| E["Electron Main · 系统胶水"]
  B --> D["LocalStore · JSON / JSONL"]
  B -->|ACP · stdin / stdout| R["Kernel · Agent 内核"]
  R -->|模型转发 / 知识 MCP| B
  B --> M["已配置模型供应商"]
  B -->|内部 HTTP| K["AI Service · RAG 与 Chroma"]
```

| 层 | 主要职责 |
|---|---|
| Vue 渲染 | UI、会话状态、HTTP/SSE 消费和系统胶水调用 |
| Electron 胶水 | 窗口、文件选择、系统能力和本地服务管理 |
| 业务 API | HTTP/SSE、工作区授权、会话持久化、ACP 适配、本地模型转发 |
| Agent 内核与检索 | Kernel 运行模型、ACP 会话和工具。独立 Python 服务维护知识索引与检索 |

业务 API 使用原有 Keychain 或环境保存模型凭据。Python 检索服务只接受内部索引和查询请求。

---

## 二、Agent 分工一句话

- **planner** — 拆需求、冻结契约、维护"Electron IPC → Python 后端"迁移路线;只写任务卡与契约文档,不改代码。
- **frontend** — 只改 `apps/desktop/src/renderer/**`;业务请求走 HTTP/SSE,系统能力走 `window.api`。
- **backend** — 覆盖三个并列子域:
  - `business_api`(Python + FastAPI 业务入口)
  - `ai_orchestration`(Kernel 适配与独立 Python 检索服务,仅业务 API 可调)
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

2. **SSE 事件契约(前端 ↔ 业务 API)**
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
数据结构: LocalStore / JSON / JSONL schema 是否变更?是否需要数据恢复或压缩策略?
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
- LocalStore / JSON / JSONL schema 破坏性迁移(删字段、改类型、改主键、废弃旧数据)
- 升级 Electron / Vue / TypeScript / FastAPI 主版本
- 新增或替换关键依赖(状态管理、本地存储层、AI 框架等)

---

## 六、迁移路线

| 能力 | 当前入口 |
|---|---|
| 聊天、工具和协作 | `POST /api/v1/chat/stream` 将所有会话送入 Kernel ACP。未绑定工作区的会话使用隔离目录与只读权限 |
| 审批和追加指引 | 业务 API 转发到同一 ACP 回合。取消与流断开会清理本轮进程组 |
| 历史 | Business API 使用 `<data_dir>/store/v1` 的 JSON/JSONL。Kernel 原生记录放在同一数据目录下的独立子目录 |
| 设置与模型 | Business API 读取已保存的供应商配置。模型密钥由 Keychain 或环境管理 |
| 附件 | Electron 返回文件选择信息。Business API 存储文本和图片，ACP 使用原生 embedded resource 与 image 块 |
| 扩展和知识库 | Uikana 注册已启用的 MCP 与 Skill。Kernel 执行 MCP 与 Skill。Python 检索服务通过会话范围内的本地 MCP 返回资料 |
| 文件检查点 | 空闲会话通过原生控制端查看 Git Diff 和文件检查点。用户确认后应用回退 |
| 桌面发布 | macOS 打包从 `third_party/kernel/` 构建固定版本 CLI，缺少 Go 时使用校验过的官方发行包，应用资源附带许可证 |

025 移除旧 Python Agent Loop、模型框架及其运行路线。旧会话仍通过业务历史读取。已有工作区、全局扩展设置和知识索引继续使用原存储。旧运行记录与审批数据留在原位置，运行逻辑已切换到新内核。

跨层契约以生成的 OpenAPI、`window.api` 类型声明和 [Kernel 接入说明](docs/kernel-acp.md) 为准。JSON/JSONL 写入继续通过原子替换、锁和 journal 恢复。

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





## 九、多 Agent 线程台账 (Codex codex_app)

本项目已在 Codex 侧栏创建 4 个持久子 agent 线程,分别对应四个角色:

| 角色     | threadId                             | 触发原则                                       |
| -------- | ------------------------------------ | ---------------------------------------------- |
| planner  | 019f5675-01a6-7922-99c3-d163a62f0ff1 | 需求拆解、契约冻结、迁移路线更新               |
| frontend | 019f5674-ffbf-7ea0-9253-355f5b05f588 | 只改 src/renderer/**;业务走 HTTP/SSE           |
| backend  | 019f5675-00e5-7643-b8b6-2187e264b731 | 三子域:business_api / ai_orchestration / shell |
| reviewer | 019f5675-0292-7dc1-9495-7768d55348e3 | 分层门禁 + 契约走查                            |

**派活方式**:
- 有新任务卡时,直接调 `codex_app.send_message_to_thread`,threadId 从上表挑
- 需要查看进度调 `codex_app.read_thread`
- 需要归档已完成的线程调 `codex_app.set_thread_archived`
- **禁止**新建重复角色的线程,若发现有幻觉倾向,先 `codex_app.list_threads` 对齐台账

**触发咒语**(用户会以这种方式发起):"派给 planner"、"backend 继续"、"让 reviewer 审"——
Codex 一旦看到这些短语,直接调 `codex_app.send_message_to_thread`,不要问工具存不存在。
