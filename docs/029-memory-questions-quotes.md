# 029 项目记忆、中途提问与消息引用契约

## HTTP 与 OpenAPI

| 接口 | 输入 | 响应 |
| --- | --- | --- |
| `GET /api/v1/project-memory/{project_id}` | 项目 ID，`ungrouped` 表示未分组 | `200 MemoryFactsOut`，`facts` 包含项目及通用记忆 |
| `PUT /api/v1/project-memory/{project_id}/{scope}/{name}` | `scope` 为 `project` 或 `global`，正文为 `MemoryFactUpdateIn` | `200 MemoryFactOut`，修改已有记忆 |
| `DELETE /api/v1/project-memory/{project_id}/{scope}/{name}` | 与修改使用同一记忆标识 | `204`，从活跃索引移除并归档记忆 |
| `POST /api/v1/agent-runs/{run_id}/questions/{question_id}` | `QuestionReplyIn`，见下文 | `200 AgentQuestionOut`，在原回合继续或跳过 |
| `POST /api/v1/chat/stream` | `ChatStreamIn` 增加可选布尔字段 `askUser`，默认 `false` | 已有 SSE 流，按条件传递提问事件 |

`MemoryFactOut` 包含 `name`、`scope`、`title`、`description`、`type`、`body`、`updatedAt`。更新提交 `description` 和 `body`，长度上限分别为 500 和 20,000 字符。不同会话共用所属项目的记忆，`global` 记忆对所有项目生效。正式项目 ID 需对应存在的项目，工作区生成的 `folder_ws_…` ID 同样有效。

作答提交 `{"answers":[{"questionId":"…","selected":["选项原文"],"other":""}]}`。URL 使用整组提问的 UUID，`answers[].questionId` 使用组内题目的 ID。每组和每题最多分别包含八道题、八个选项。单选题最多提交一个已列选项或一段自定义答案，多选可同时提交。提交 `{"answers":[]}` 表示跳过。未知问题返回 `404`，已处理或已过期返回 `409`，答复和题目不匹配返回 `422`。

`AgentRunOut.questions` 是当前回合的提问列表，默认空数组。纯对话可使用已上传的 `attachmentIds` 和消息中的 `imageAttachmentIds`。纯对话输入框将 `/compact` 作为正文，并继续使用无工具的内核会话。

## SSE 提问消息

提问仍通过 `event: message` 传输。JSON 数据由 `AgentQuestionOut` 字段加上 `role: "assistant"`、`runtimeOwner: "kernel"` 和 `kind` 组成。

| `kind` | 时机 | `status` |
| --- | --- | --- |
| `question_requested` | 内核暂停原回合并等待用户 | `pending` |
| `question_resolved` | 业务 API 把回答或跳过结果交回同一个内核回合 | `answered`、`skipped` 或 `expired` |

两条消息使用同一个提问 `id`、`runId` 和 `conversationId`。字段 `questions` 包含题目的 `id`、`header`、`question`、`options`、`multiSelect`。解决后可读取 `answers` 与 `resolvedAt`。主 Agent 界面通过 `askUser` 启用提问。纯对话、子会话和定时任务无法停下来等待该卡片。单次提问等待上限是 30 分钟，内核回合同时受调用超时及取消控制。跳过后内核结束当前回合，用户可以发下一条消息。

## 消息正文标记

客户端把标记存到用户正文开头。先放会话引用，再放选中文字的引用，最后接用户输入。各标记后留两个换行。

```text
<referenced_conversation id="conversation-id" title="发布讨论" />

<quoted_file path="docs/example.md">
文件中选中的内容
</quoted_file>

<quoted_context label="Agent 回复" source="message">
消息中选中的内容
</quoted_context>

比较引用里的说明。
```

属性值转义 `&`、`<`、`>` 和双引号，引用正文中的同名标签用全角左尖括号保留为文本。前端按标记渲染引用块或可跳转的会话标签。文件标记记录相对路径与被选中的文本。单条选中文字最多 20,000 字符，每条草稿最多附十条选中文字和五个会话引用。

业务 API 按会话 ID 读取最近可见的用户和助手消息，使用会话当前标题。被删除的会话和当前会话直接略过。单个引用保留约 40,000 字符，整轮引用合计约 120,000 字符，优先保留最近消息。历史和被选文本作为本轮资料传入。

## 内核记忆配置和附件

```toml
[memory]
proactive = "auto"
project_dir = "/path/to/data/memory/projects/folder_ws_example"
global_dir = "/path/to/data/memory/global"
```

业务 API 生成该段，按已绑定项目或 `ungrouped` 解析 `project_dir`。记忆以带元数据的 Markdown 存储。内核和业务 API 写入时使用 `<data_dir>/memory/.locks` 下按目录规范路径计算的锁。项目记忆仍受会话权限规则控制。

纯对话把当前轮图片以 ACP `image` 内容块交给内核。持久化的图片限定在该会话的 `.uikana-kernel/attachments/`，文本附件通过现有附件记录传递。较早轮次的图片不会自动重发。既有会话和 LocalStore 数据无需迁移。这部分沿用现有 `window.api`。

## 内置浏览器下载

Electron 主进程只接收受管网页发起的下载。文件先写入系统下载目录中的独立临时目录，完成后使用独占发布。同名文件依次追加 ` (1)`、` (2)` 等序号，已有文件保持原样。取消或失败后清理临时文件。

`BrowserSnapshot` 增加 `downloads`。`browser:get-state` 与 `browser:state-changed` 使用同一结构。每条记录包含 `id`、`name`、`status`、`revealOnly`、`receivedBytes`、`totalBytes`，绝对路径保存在主进程。状态包括 `downloading`、`saving`、`completed`、`cancelled`、`failed`。总字节数未知时为 `0`。下载条目跟随当前窗口，已保存的文件留在系统下载目录。

主进程按最终文件名的扩展名和执行权限判定 `revealOnly`，并在打开前重新检查磁盘文件。受限下载在面板仅提供系统文件管理器定位。主进程也允许定位已记录路径上的实际应用或安装包目录。

| `window.api.browser` 调用 | IPC | 行为 |
| --- | --- | --- |
| `cancelDownload(id)` | `browser:cancel-download` | 取消进行中的下载 |
| `openDownload(id)` | `browser:open-download` | 用系统默认应用打开允许直接打开的已完成文件，受限文件返回中文提示 |
| `showDownload(id)` | `browser:show-download` | 在系统文件管理器中选中已完成的文件 |

三种操作沿用 `BrowserActionOut`。主进程校验可信的应用窗口和下载 ID。
