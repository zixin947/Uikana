# Agent Thinking 输出接入

## 理解摘要

- Uikana 需要接近 Reasonix 的 Thinking 体验。
- 模型返回的 `reasoning_content` / `reasoning_details` 应在生成过程中流式显示。
- Thinking 必须与最终回答分离，避免污染复制内容和下一轮模型上下文。
- 前端需要显示可折叠的 Thinking 区域。
- 不支持 Thinking 的模型继续正常工作，不显示空面板。
- Thinking 需要随助手消息保存到本地历史。

## 假设

- Thinking 默认在助手回复为空时展开，回复出现后可折叠。
- 事件沿用现有 SSE `message` 外层，使用 `kind=thinking_delta`，避免新增顶层事件类型。
- 本地旧消息没有 Thinking 字段时按空值兼容，不做数据迁移。

## 决策记录

1. 采用消息事件而不是把 Thinking 拼入 `delta`。
   - 原因：保持最终回答、复制、重试和模型上下文边界清晰。
2. 在 OpenAI-compatible 网关统一提取 `reasoning_content` 和 `reasoning_details`。
   - 原因：不同第三方网关字段命名不一致，避免前端适配供应商。
3. Thinking 作为可选消息字段写入 JSON/JSONL。
   - 原因：重开工作区后仍可查看历史，旧数据无需迁移。

## 验收

- Provider reasoning 字段能转成 `thinking_delta`。
- Agent 与普通聊天路径都能转发 Thinking 事件。
- 前端可流式显示并折叠 Thinking。
- 消息历史能保存和恢复 Thinking。
- 没有 Thinking 的模型不产生空面板。
