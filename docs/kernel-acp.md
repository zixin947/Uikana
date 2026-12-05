# Kernel ACP 第一阶段

macOS 桌面端启动 Business API 时传入 `UIKANA_KERNEL_BINARY`。开发环境先在 `apps/desktop` 执行 `npm run setup:kernel`。安装脚本锁定官方 `studio-v2.61.0`，分别校验 arm64 和 x64 压缩包的 SHA-256。打包资源包含可执行文件、MIT 许可证和第三方声明。 [官方发行](https://github.com/uikana/kernel/releases/tag/studio-v2.61.0)

## 路由和事件

| 入口 | 第一阶段行为 |
| --- | --- |
| `POST /api/v1/chat/stream` | 配置了 Kernel 且会话绑定工作区时，使用 `initialize`、`session/new` 或 `session/resume`、`session/prompt`。未绑定工作区的聊天继续使用旧入口。 |
| `GET /api/v1/agent-runs/{runId}` | 返回 Kernel 运行或本地终态记录。 |
| `POST /api/v1/agent-runs/{runId}/cancel` | 向原会话发送 `session/cancel`，回收本轮进程组。断开 SSE 也会回收进程组。 |
| `POST /api/v1/agent-runs/{runId}/approvals/{approvalId}` | 将允许本次和拒绝本次映射为 ACP 选项。原 SSE 流在决定后继续。 |
| 内部模型转发 | 按当前 Uikana 模型设置转发到已配置的 OpenAI 兼容地址。Kernel 的临时凭据只可访问本轮的回环转发入口。供应商 API Key 由 Business API 从原 Keychain 或环境读取。 |

SSE 继续使用 `message`、`delta`、`done`、`error` 和 `abort`。工具和审批复用 `tool_call_started`、`tool_call_done`、`approval_requested` 等消息类型。`kernel_plan` 携带原生计划条目。`kernel_usage` 携带原生上下文用量或回合 Token 统计。Kernel 报告回合完成后才发送 `done`。 `window.api` 接口无变更。 [ACP 文档](https://github.com/uikana/kernel/blob/studio-v2.61.0/docs/ACP.md)

## 会话和权限

- Uikana 会话消息继续写入现有业务存储。`store/v1/kernel/conversations/` 保存会话映射。`store/v1/kernel/runs/` 保存终态。Kernel 自己的续接状态在数据目录下独立保存。
- 新会话默认自动。历史会话保留已保存的询问选项。Kernel 回合的权限上限为自动，已有 YOLO 请求也受此上限约束。已保存的拒绝和询问规则按工具类别收紧。旧允许规则暂不转换为 Kernel 权限豁免。
- 原生 Plan 从只读规划开始，退出规划需单独审批。文件写入限于绑定工作区及内核临时目录。文件读取仍受 Kernel 原生规则与系统权限约束，Uikana 数据目录额外禁止读取。命令沙箱的网络关闭。工作区中的独立 Kernel、Claude 或 MCP 配置需要等扩展接入后使用。
- 第一阶段的待接项包括 RAG、压缩操作、MCP、Skills、附件、计划确认执行、长期目标、团队调度、Diff 审核和回合回退。旧 Harness 数据与模块保留至第二阶段。已有 Uikana 聊天历史可继续查看，首次进入 Kernel 会话时另起内核上下文。

## 本机复核

在 `backend` 执行 `uv run pytest -q tests/test_kernel_acp.py`。此测试使用真实 Kernel、真实业务 API 和仅回环可达的模型夹具，验证文件实际落盘、工作区写入边界、自动执行、审批拒绝、旧拒绝规则、取消清理与业务服务重启后的会话续接。
