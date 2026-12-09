# 029 交接清单：项目记忆、中途提问、引用、纯对话附件、内置浏览器下载

状态日期：2026-12-09。第一节与纯对话前端已通过全量检查并分组提交。不要提交论文相关的 `.doc`、`.docx`、`.pdf` 和 `build_thesis_proposal.py`。

## 一、已完成（有自动化测试）

### 1. 项目记忆
- 内核：`memory.project_dir` / `memory.global_dir` 配置项；`Options.StoreFor` 把记忆放到宿主指定目录，`remember` / `forget` 在宿主放置时按只读工具处理，仍受 Ask 规则约束。
- 业务 API：`GET /api/v1/project-memory/{project_id}`，`PUT` / `DELETE /api/v1/project-memory/{project_id}/{scope}/{name}`（`ungrouped` 表示未分组）。目录为 `<data_dir>/memory/projects/<folder_id>` 与 `<data_dir>/memory/global`，锁与内核一致（`memory/.locks`）。
- 前端：侧栏项目菜单“项目记忆” → `ProjectMemoryDialog.vue`；聊天中 remember / forget 审批卡显示记忆内容。
- 测试：`test_project_memory_is_shared_inside_the_project`、`store_placement_test.go`。
- 本次收尾修复：项目 ID 校验放宽为 `^[A-Za-z0-9_-]{1,120}$`，工作区项目（`folder_ws_<id>`）不再 404。

### 2. Agent 中途提问
- 内核：ACP 厂商方法 `_uikana.local/session/ask`（`ask_questions.go`）；跳过提问按正常完成结束本轮。
- 业务 API：`ChatStreamIn.askUser`；SSE 新事件 `question_requested` / `question_resolved`；`POST /api/v1/agent-runs/{run_id}/questions/{question_id}`（答案为空表示跳过）；30 分钟超时。
- 前端：`QuestionCard.vue`（多题标签、单选/多选、其他、键盘操作）；侧栏待处理计数包含提问。
- 测试：`test_agent_question_resumes_the_same_turn`、`test_native_ask_tool_only_for_attended_turns`、`test_question_answers_follow_the_card`、`agentQuestions.test.mjs`。

### 3. 选中文字引用
- 在带 `data-quote-source` 的区域选中文字，浮出“为 Agent 引用”（`SelectionQuote.vue`，挂在 `ChatView.vue`）。已标记：工作区预览代码与 Markdown、固定快照、聊天消息正文与 Agent 中间文本。
- 草稿新增 `quotes`，输入框显示引用卡片；发送时写在正文前：`<quoted_file path="…">` / `<quoted_context label="…" source="message">`。已发送消息解析后显示为引用块。
- 测试：`quotedSelection.test.mjs`。

### 4. 输入框引用其他会话
- 入口：输入 `&` 搜索会话；从侧栏把会话拖进输入框；会话右键菜单“在输入框引用”。草稿新增 `conversations`（每条最多 5 个）。
- 发送时正文最前写 `<referenced_conversation id="…" title="…" />`；业务 API（`conversation_references.py`）据此附上该会话最近的可见历史（单个 4 万字、合计 12 万字），已删除的会话略过。已发送消息显示可点击的会话标签。
- 测试：`test_referenced_conversation_history_reaches_the_model`。

### 5. 纯对话带图片和附件：后端与内核
- 业务 API：纯对话不再拒绝 `attachmentIds` 和图片；从已保存消息取 `imageAttachmentIds`。技能、笔记库、目标推进仍拒绝。
- 内核：纯对话接受 `image` 块；控制器新增 `AttachmentRoot`，只读取本会话 `.uikana-kernel/attachments/` 下的图片，不按路径引用其他文件。
- 测试：`test_chat_mode_sends_images_and_text_attachments`。

## 二、待做

### A. 纯对话前端（已完成）
- `components/ChatModePage.vue` 增加附件及引用入口。
  - 改用 `ComposerInput`。给它加 `plain` 属性：只保留 `&` 触发，忽略工作区文件拖入。
  - 加附件按钮：文本文件调用 `chat.selectContextFile()`，图片调用 `composerInput.selectImages()`。
  - 显示 `draft.attachments` 卡片。
  - `canSend` 计入附件、图片、引用和会话引用。
  - 挂载 `<SelectionQuote />`。
- `stores/chat.ts` 的 `sendDraft`（约 1999 行）：
  - 去掉纯对话的提前分支，走通用路径。
  - 纯对话下不处理 `/compact`，`references` 置空，忽略 `tools`。

### B. 内置浏览器下载文件（未开始）
- 现状：`apps/desktop/src/main/browserHost.ts:25` 在 `will-download` 里直接 `preventDefault()`，并提示“暂未提供下载管理”。
- 参考应用为 AGPL：不打开、不引用它的源码，只观察实际运行时的行为（下载提示、保存位置、进度、完成后的打开/在 Finder 中显示），从头实现。
- 默认保存到系统“下载”文件夹，重名时自动改名，不覆盖已有文件；下载中可取消；只处理内置浏览器会话发起的下载。
- 若新增 `window.api`，必须同步 `main/*.ts`、`preload/index.ts`、`preload/index.d.ts` 三处。

### C. 契约文档（已完成）
- [029 契约文档](../../docs/029-memory-questions-quotes.md) 记录以下变更：
  - OpenAPI：新增项目记忆三个路由、提问回答路由、`ChatStreamIn.askUser`。
  - SSE：新增 `question_requested` / `question_resolved` 两个事件。
  - 消息正文标记：`referenced_conversation`、`quoted_file`、`quoted_context`。
  - 内核配置：新增 `[memory]` 段。
- `window.api` 目前未改。

### D. 全量检查（已通过）
- 后端：`uv run pytest` 274 项，Ruff、Black 和 mypy 通过。
- 前端：`npm run lint -- --max-warnings 0`、`npm test` 84 项、`npm run build` 通过，改动文件通过 Prettier 检查。
- 内核：`go vet ./... && go test ./...` 通过。
- 内核测试需要的环境：
  - 改 Go 代码后先在 `apps/desktop` 执行 `npm run -s build:kernel`。
  - 后端真实内核测试要设 `UIKANA_KERNEL_BINARY=$PWD/../apps/desktop/resources/kernel/darwin-arm64/uikana-kernel`。
- 很多内核文件原本就有 gofmt 差异，只格式化本次改动的文件。

### E. 真实窗口、真实模型验收（逐项）
1. 项目记忆：在项目会话里让 Agent 记住一条事实 → 同项目新会话能召回 → 在侧栏“项目记忆”中编辑、删除。工作区项目也要验。
2. 中途提问：让 Agent 先问再做 → 卡片作答、跳过、Esc 键各验一次。
3. 选中文字引用：在预览和聊天消息中选中文字 → 点“为 Agent 引用” → 发送后显示引用块，模型能读到。
4. 会话引用：`&` 选择、侧栏拖入、右键菜单三种入口 → 模型回答能用到被引用会话的内容 → 点击消息里的会话标签能跳转。
5. 纯对话：在 A 完成后发图片和文本附件，模型能识别。
6. 内置浏览器下载：在 B 完成后验证。

## 三、已知限制
- “未分组”会话的记忆可被 Agent 使用，但界面没有入口。
- 纯对话里，较早轮次的图片不会在后续轮次重发，与 Agent 模式一致。
- 会话引用只附最近的可见历史，超长时截掉较早的部分。
