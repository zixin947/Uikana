# 025 用 Kernel 内核替换自研 Agent Harness

## 背景

2026-12-05 实测：用户发送"在本机目录下创建一个agent.md文件"，run `da5445cb` 两步即失败。
- `ai_service/harness/intent.py` 的 `requests_execution` 只认句首的 运行/执行/修改/写入 等动词，"创建/新建/建立"判为 `unknown`。
- `unknown` 触发 `runtime.py` 的 `limited_to_read`，非只读工具一律 `tool_denied`。
- `agent_loop.py` 把任何 `denied` 记为 `agent_permission_blocked`，整轮终止，没有进入澄清等待。
- 测试用 MCP `Uikana Fixture`（`ai_service/tests/mcp_fixture_server.py`）在 `backend/.data` 中处于启用状态，被模型当作真实工具调用。

结论：自研 Harness（意图门控、验收、预算、审批叠加）与 Kernel 实际行为偏差大，用户决定不再仿写，直接使用 Kernel 内核。

## 决策（用户已确认）

- 直接嵌入 Kernel 官方二进制，锁定 `studio-v2.61.0`。上游已于 2026-11-12 停止维护；需要改内核时再 fork。
- Kernel 为 MIT 协议：随包附带其 LICENSE，在 `THIRD_PARTY_NOTICES` 中注明来源与版本。
- 业务 API（FastAPI）保留 Python；AI 层由 `kernel acp`（ACP v1，stdin/stdout NDJSON JSON-RPC 2.0）接管。
- 替换 AI 框架属于 AGENTS.md 第五节的破坏性变更，用户已同意。
- 审批默认采用 Kernel 的"日常操作自动执行"档；禁止规则与 Kernel 内置危险操作拦截保留；设置页仍可切回"每次询问"和 Plan 模式。

参考：[ACP 文档](https://github.com/uikana/kernel/blob/studio/docs/ACP.md) · [GUIDE](https://github.com/uikana/kernel/blob/studio/docs/GUIDE.zh-CN.md) · [Release v2.61.0](https://github.com/uikana/kernel/releases/tag/studio-v2.61.0)

## 任务卡

```
标题   : 用 kernel acp 替换 ai_service 自研 Harness
影响域  : business_api, shell, ai_orchestration（删除/瘦身）, frontend（事件映射与设置）
契约变更: OpenAPI：保留现有 /api/v1/chat/stream 与会话路由，前端尽量不改；
         审批/计划/工具事件改由 ACP session/update 与 session/request_permission 映射，列出 diff。
         SSE：沿用 message/delta/done/error/abort；新增事件类型须写入契约。
         window.api：如需二进制路径或 setup 入口，三处同步。
数据结构: 会话正文仍由 business_api 存 <data_dir>/store/v1；ACP sessionId 与 conversation_id 建映射。
         agent/runs、approvals、goals 等旧 Harness 数据不迁移、不双写，标记废弃。
依赖新增: kernel 二进制 v2.61.0（darwin-arm64/amd64，按平台打包进 Electron resources）。
         移除 langchain-core / langchain-openai（若 RAG 等剩余模块不再需要）。
验收   : 见下文"验收"
承接 Agent: Major（统筹 backend 三子域与 frontend）
```

## 分阶段

### 阶段 1 最小可用（必须先交付）
1. 二进制获取：脚本下载 v2.61.0 对应平台 tar.gz，校验 sha256，放入 `apps/desktop/resources/kernel/`；dev 模式同路径。
2. 模型配置：把 Uikana 模型设置（供应商、Base URL、模型名）写成 Kernel 配置（`kernel.toml` 或启动参数/环境变量）；API Key 仍从 Keychain/env 注入子进程环境，不落普通 JSON。
3. Business API 新增 ACP 客户端：按会话启动/复用 `kernel acp`，`initialize` → `session/new`（cwd=绑定工作区）→ `session/prompt`；stderr 单独收日志，不与 stdout 混流。
4. 事件映射：ACP 的消息块、工具调用、计划、用量 → 现有 SSE 事件；`session/cancel` 对接 abort；`session/request_permission` 对接现有审批 UI。
5. 停用并从用户数据中移除测试用 `Uikana Fixture` MCP；测试夹具只在测试数据目录注册。
6. 走通：发送"在本机目录下创建一个agent.md文件"，文件实际创建，界面显示工具步骤与完成回复，无"文件工具执行失败"提示。

### 阶段 2 功能对齐与清理
1. 逐项核对 021–024 功能在 Kernel 中的对应：MCP、Skills、Plan 模式、会话恢复/steer、子任务、团队模式、Goal 续轮、项目检查、回合快照。有对应的接 ACP；没有对应的列清单交用户决定砍或后补，不自行仿写。
2. MCP 服务配置改为通过 ACP `session/new` 的 `mcpServers` 传给 Kernel。
3. RAG 与上下文压缩：`rag_service.py` 包成本地 MCP 服务供 Kernel 调用；上下文压缩以 Kernel 自带机制为准，自研的停用。
4. 删除被替换的 ai_service 模块：`runtime.py`、`agent_loop.py`、`harness/`、`commands.py`、`file_tools.py`、`mcp_runtime.py`、`agent_prompt.py` 及对应测试与 business_api 中 agent_readiness / run_inputs 等旧逻辑。按迁移原则一次删干净，不留 shim。
5. 更新 AGENTS.md 第一、六节的架构图与迁移路线，记录 AI 层改为 Kernel。

## 验收
- 阶段 1 第 6 条的手动路径通过；另验证"帮我新建 abc.md 并写入 hello""运行 ls"两条。
- 默认档下普通读写和命令不弹审批；切到"每次询问"后会弹审批，拒绝后模型收到拒绝结果并继续回复，不整轮报错。
- 中途 abort 能停止 Kernel 回合，进程无残留。
- 重启应用后同一会话能继续对话（`session/load` 或 resume）。
- `./uikana restart` 全部健康；`npm run typecheck`、`npm run lint`、backend 与剩余 ai_service 的 pytest 通过。
- 回执注明：命中的验收项、契约 diff、删除的模块清单、Kernel 未覆盖功能清单。
