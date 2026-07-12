# 002 聊天历史 PostgreSQL 迁移任务卡

## 理解摘要

- 本轮迁移对象是 `chat:load` / `chat:save` 本地 JSON 持久化通道。
- 目标是让聊天历史由 Python business_api 管辖，并落到 Docker Compose PostgreSQL。
- 当前前端已经通过 HTTP/SSE 调用 `/api/v1/chat/stream` 生成回复；本轮不改变现有聊天 SSE 语义。
- 当前历史数据来自 Electron `<userData>/chat-data.json`，结构为 conversations、messages、activeConversationId。
- 旧 `chat-data.json` 在后端服务启动流程中幂等自动导入；导入成功后保留原文件，不删除、不改名。
- 文本附件必须完整保存到 PostgreSQL，不再只依赖 Electron 本地 JSON。
- 迁移完成后删除 `chat:load` / `chat:save`、`chatPersistence.ts` 和 preload 类型中的聊天持久化胶水。

## 已确认决策

- 单用户桌面端，不引入用户表或多租户鉴权。
- 使用 Docker Compose PostgreSQL 作为开发期数据库。
- DB 采用规范化结构：`conversations`、`messages`、`message_attachments`、`desktop_state`。
- 前端聊天历史读写改用 HTTP 直连 business_api。
- Electron 只保留系统胶水；聊天历史持久化业务从 shell 移除。
- 不改变 `POST /api/v1/chat/stream` SSE 事件语义。
- 旧 JSON 导入必须幂等，重复启动不得重复插入或覆盖用户在 DB 中的新改动。

## 任务卡 A

```text
标题   : 将聊天历史持久化迁移到 business_api + PostgreSQL
影响域  : business_api | shell
契约变更: OpenAPI 新增 conversations/messages/desktop-state 路由；SSE 无变更；window.api 删除 chat.load/chat.save
数据结构: 新增 conversations/messages/message_attachments/desktop_state 四张表，需要 alembic revision
依赖新增: sqlalchemy>=2,<3、asyncpg、alembic、Docker Compose PostgreSQL(postgres:16 或更新稳定 16.x)；理由：满足 config.toml 的 PostgreSQL + asyncpg + Alembic 持久化目标
验收   : - curl / httpx 断言(business_api)：
           1. 首次启动且存在旧 chat-data.json 时，自动导入 conversations/messages/attachments/activeConversationId
           2. 重复启动后导入幂等，记录数量不重复，DB 中启动后新增/修改的数据不被旧 JSON 覆盖
           3. GET /api/v1/conversations 返回会话列表与 activeConversationId
           4. POST/PATCH/DELETE /api/v1/conversations 可创建、重命名、删除会话
           5. GET /api/v1/conversations/{conversationId}/messages 返回该会话消息与完整文本附件
           6. POST/PATCH/DELETE /api/v1/conversations/{conversationId}/messages 可新增、更新、删除消息
           7. PUT /api/v1/desktop-state 可保存 activeConversationId
         - 前端手动操作路径(frontend)：
           1. 旧 chat-data.json 存在时启动后端与桌面端，历史会话可见
           2. 新建、重命名、删除、切换会话后刷新桌面端，状态保持
           3. 发送带文本附件的消息后刷新桌面端，附件 name/size/content 完整保留
         - 单测 / pytest 用例(所有域)：
           1. Alembic migration 可升级到 head
           2. legacy importer 对空文件、损坏 JSON、重复导入、附件导入都有覆盖
           3. repository/service 层覆盖 conversation/message/attachment/desktop_state CRUD
           4. shell 删除 chat:load/chat:save 注册后 typecheck 通过
承接 Agent: backend(声明子域: business_api / shell)
```

## 任务卡 B

```text
标题   : 前端聊天历史读写从 Electron IPC 切换到 business_api HTTP
影响域  : frontend
契约变更: OpenAPI 消费新增 conversations/messages/desktop-state 路由；SSE 无变更；window.api 不新增
数据结构: 无前端 DB schema；沿用后端返回的 ConversationOut/MessageOut/AttachmentOut/desktop state
依赖新增: 无
验收   : - curl / httpx 断言(business_api / ai_orchestration)：
           1. 不适用，前端只消费 business_api 已冻结契约
         - 前端手动操作路径(frontend)：
           1. 应用启动时不再调用 window.api.chat.load，而是 GET /api/v1/conversations 并按会话拉取 messages
           2. 新建、切换、重命名、删除会话均通过 HTTP 保存，刷新后仍保持
           3. 新增、编辑、删除、重试消息均通过 HTTP 保存，刷新后仍保持
           4. 带文本附件消息发送后，刷新仍可看到完整附件快照
           5. 现有 /api/v1/chat/stream 流式生成体验不变，事件解析仍支持 message/delta/done/error/abort
         - 单测 / pytest 用例(所有域)：
           1. chat store 对 load/persist HTTP 失败显示简体中文错误，不再依赖 window.api.chat
           2. renderer typecheck 证明 UikanaAPI 中不再需要 chat.load/chat.save
           3. 新增 HTTP client 或 store mock 覆盖 conversations/messages/desktop-state 调用
承接 Agent: frontend
```

## 契约冻结

### OpenAPI diff

新增会话列表与桌面状态读取：

```text
GET /api/v1/conversations

Response ConversationsOut:
{
  "conversations": ConversationOut[],
  "activeConversationId": string | null
}
```

新增会话创建：

```text
POST /api/v1/conversations

Request ConversationCreateIn:
{
  "id"?: string,
  "title": string,
  "createdAt"?: number,
  "updatedAt"?: number
}

Response ConversationOut:
{
  "id": string,
  "title": string,
  "createdAt": number,
  "updatedAt": number
}
```

新增会话更新与删除：

```text
PATCH /api/v1/conversations/{conversationId}

Request ConversationUpdateIn:
{
  "title"?: string,
  "updatedAt"?: number
}

Response ConversationOut
```

```text
DELETE /api/v1/conversations/{conversationId}

Response DeleteOut:
{
  "ok": true
}
```

新增桌面状态更新：

```text
PUT /api/v1/desktop-state

Request DesktopStateIn:
{
  "activeConversationId": string | null
}

Response DesktopStateOut:
{
  "activeConversationId": string | null
}
```

新增消息读取：

```text
GET /api/v1/conversations/{conversationId}/messages

Response MessagesOut:
{
  "messages": MessageOut[]
}
```

新增消息创建：

```text
POST /api/v1/conversations/{conversationId}/messages

Request MessageCreateIn:
{
  "id"?: string,
  "role": "system" | "user" | "assistant",
  "content": string,
  "createdAt"?: number,
  "attachments"?: AttachmentIn[]
}

AttachmentIn:
{
  "name": string,
  "size": number,
  "content": string
}

Response MessageOut:
{
  "id": string,
  "role": "system" | "user" | "assistant",
  "content": string,
  "createdAt": number,
  "attachments"?: AttachmentOut[]
}
```

新增消息更新与删除：

```text
PATCH /api/v1/conversations/{conversationId}/messages/{messageId}

Request MessageUpdateIn:
{
  "content"?: string,
  "attachments"?: AttachmentIn[]
}

Response MessageOut
```

```text
DELETE /api/v1/conversations/{conversationId}/messages/{messageId}

Response DeleteOut:
{
  "ok": true
}
```

新增会话消息截断，用于“编辑已发送用户消息后重发”和“删除最后一条助手回复后重试”：

```text
POST /api/v1/conversations/{conversationId}/messages/truncate

Request MessagesTruncateIn:
{
  "fromMessageId": string,
  "includeFrom": boolean
}

Response MessagesOut
```

保留不变：

```text
POST /api/v1/chat/stream
SSE: message -> delta* -> done | error | abort
payload 继续使用 JSON，禁止裸字符串。
```

### window.api diff

删除：

```text
UikanaAPI.chat.load(): Promise<PersistedChatData>
UikanaAPI.chat.save(chatData: PersistedChatData): Promise<PersistedChatData>
IPC channel: chat:load
IPC channel: chat:save
apps/desktop/src/main/chatPersistence.ts
```

保留：

```text
window.api.fileContext.selectTextFile()
window.api.llm.* 暂按其独立迁移任务处理；本卡不扩大 llm:chat-stream 范围。
```

### SSE diff

```text
无变更。
```

### DB schema diff

新增 `conversations`：

```text
id text primary key
title text not null
created_at timestamptz not null
updated_at timestamptz not null
```

新增 `messages`：

```text
id text primary key
conversation_id text not null references conversations(id) on delete cascade
role text not null check(role in ('system', 'user', 'assistant'))
content text not null
created_at timestamptz not null
updated_at timestamptz not null
sort_order integer not null
unique(conversation_id, sort_order)
index(conversation_id, sort_order)
```

新增 `message_attachments`：

```text
id uuid primary key
message_id text not null references messages(id) on delete cascade
name text not null
size integer not null check(size >= 0)
content text not null
sort_order integer not null
created_at timestamptz not null
unique(message_id, sort_order)
index(message_id, sort_order)
```

新增 `desktop_state`：

```text
id smallint primary key check(id = 1)
active_conversation_id text null references conversations(id) on delete set null
legacy_chat_data_imported_at timestamptz null
legacy_chat_data_import_hash text null
created_at timestamptz not null
updated_at timestamptz not null
```

迁移方向：

```text
alembic revision: create_chat_history_tables
首次启动流程: await run_migrations_or_fail -> await import_legacy_chat_data_once -> app ready
legacy 文件路径: AppConfig.data_dir / "chat-data.json"
导入成功后: 写入 desktop_state.legacy_chat_data_imported_at 与 legacy_chat_data_import_hash，保留原文件
重复启动: 若 hash 已导入则跳过；若 DB 已有聊天数据且 hash 未变，不得用旧文件覆盖 DB
损坏 JSON: 记录简体中文 warning，跳过导入，不阻塞空库启动
```

## 非功能要求

- 性能：单用户本地库，列表读取按 `updated_at desc` 排序；消息按 `sort_order asc` 返回。
- 规模：默认按桌面单用户设计，至少能承载数百会话、数万消息；本轮不做分页，若 reviewer 发现明显卡顿再由 planner 开分页任务卡。
- 安全：聊天内容与文本附件属于用户数据，只由 business_api 访问 DB；Electron Main 不再读写聊天历史。
- 可靠性：写入失败时前端必须保留当前内存态并展示错误，不静默丢失用户输入。
- 维护：后端 repository/service/routers 分层，避免在 FastAPI 路由里直接写 SQL 细节。

## Reviewer 重点检查项

- 是否只迁移 `chat:load` / `chat:save`，没有顺手改动 settings、file-context 或 SSE 语义。
- `chatPersistence.ts`、`chat:load`、`chat:save`、preload 类型和 renderer 调用点是否全部删除，不留兼容 shim。
- OpenAPI 请求/响应字段是否使用 `createdAt`、`updatedAt`、`activeConversationId`、`fromMessageId` 等前端友好的 camelCase。
- Alembic 是否为主路径；不得用 `create_all` 作为正式建表方式。
- Docker Compose PostgreSQL、`DATABASE_URL`、backend README/启动脚本是否能让开发者一键启动数据库与服务。
- 旧 JSON 导入是否幂等，是否保留原文件，是否完整保存附件 `name`、`size`、`content`。
- 前端是否仍禁止 `ipcRenderer`、`fs`、`path`、`node:*`，聊天历史必须走 HTTP。
- 所有用户可见错误、日志与注释是否保持简体中文。

## 破坏性变更评估

- 删除 `chat:load` / `chat:save` 属于既定迁移路线中的业务 IPC 退役，用户已确认。
- 新增 DB schema 为非破坏性迁移。
- 不升级 Electron/Vue/TypeScript/FastAPI 主版本。
- 新增 SQLAlchemy/asyncpg/Alembic/PostgreSQL 属于 config.toml 已约定的后端持久化依赖。
