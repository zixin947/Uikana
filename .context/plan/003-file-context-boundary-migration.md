# 003 file-context:select 职责边界迁移任务卡

## 理解摘要

- 本轮迁移对象是 `file-context:select`，目标是把 Electron shell 限定为文件选择器与元数据返回。
- 当前 Electron Main 会读取正文并返回 `{ name, size, content }`，这让 shell 承担了文件正文读取和业务上下文构造职责。
- 新契约要求 `window.api.fileContext.selectTextFile()` 只返回 `{ path, name, size }`，不返回 `content`。
- 文件正文上传、校验、持久化与模型上下文拼接改由 Python `business_api` 管辖。
- 前端只保存附件元数据和 `attachmentIds`，聊天 SSE 请求体新增 `attachmentIds` / 后端字段 `attachment_ids`。
- UI 当前只展示 `name/size`，因此视觉层不需要新增展示能力。
- 不修改 AGENTS.md 的最终迁移状态，等实现与 reviewer 完成后再更新。

## 已确认决策

- 保留 `file-context:select` 作为系统文件选择胶水，但主进程不得读取或返回正文。
- 新增后端 attachments API 作为文件正文进入业务系统的唯一入口。
- 新增 `attachments` 表，区别于聊天历史中的 `message_attachments`：`attachments` 是可被 chat SSE 引用的上传文件快照，`message_attachments` 是消息历史展示快照。
- `POST /api/v1/chat/stream` SSE 事件语义不变，只扩展请求体 `attachmentIds`。
- 文本附件正文必须由后端完整保存；前端不再把正文拼进 prompt。

## 任务卡 A

```text
标题   : 调整 file-context:select 为仅返回文件元数据的 Electron 胶水
影响域  : shell
契约变更: window.api 变更；fileContext.selectTextFile 返回值由 { name, size, content } 改为 { path, name, size }；OpenAPI/SSE 无 shell 侧变更
数据结构: 无 DB schema 变更；不需要 alembic revision
依赖新增: 无
验收   : - curl / httpx 断言(business_api / ai_orchestration)：
           1. 不适用，shell 只负责 Electron 胶水
         - 前端手动操作路径(frontend)：
           1. 点击添加上下文文件后，系统文件选择器正常弹出
           2. 返回结果不包含 content，UI 仍能展示 name/size
           3. 取消选择返回 null，不报错
         - 单测 / pytest 用例(所有域)：
           1. preload 类型中 TextFileAttachment/SelectedTextFile 不再包含 content
           2. Electron Main 的 file-context:select 不调用 readFile，不读取正文
           3. main/preload/index.ts/preload/index.d.ts 三处同步通过 typecheck
承接 Agent: backend(声明子域: shell)
```

## 任务卡 B

```text
标题   : 新增 attachments API 并让聊天流引用 attachment_ids
影响域  : business_api
契约变更: OpenAPI 新增 /api/v1/attachments 上传/读取/删除路由；POST /api/v1/chat/stream 请求体新增 attachmentIds；SSE 事件类型与 payload 语义不变；window.api 无 business_api 侧变更
数据结构: 新增 attachments 表，需要 alembic revision add_attachments_table
依赖新增: 无新增关键依赖；沿用 FastAPI、SQLAlchemy async、asyncpg、Alembic、PostgreSQL
验收   : - curl / httpx 断言(business_api / ai_orchestration)：
           1. POST /api/v1/attachments 上传 { path, name, size } 后，后端读取并保存 UTF-8 正文，返回 { id, name, size, createdAt }
           2. 不支持的扩展、空文件、超过 100 KB、非 UTF-8 文件返回稳定 JSON 错误，错误提示为简体中文
           3. GET /api/v1/attachments/{attachmentId} 返回元数据与 content；DELETE 后再次读取返回 404
           4. POST /api/v1/chat/stream 携带 attachmentIds 时，后端读取对应附件正文并拼入发送给 ai_service 的消息上下文
           5. attachmentIds 包含不存在或已删除 id 时，SSE 返回 error 事件，事件类型仍为 error，payload 为 JSON
         - 前端手动操作路径(frontend)：
           1. 不适用，business_api 只冻结后端能力，前端由任务卡 C 消费
         - 单测 / pytest 用例(所有域)：
           1. Alembic add_attachments_table 可升级到 head
           2. attachments service 覆盖上传、读取、删除、校验失败、路径越权拦截
           3. chat stream 覆盖 attachmentIds 正常拼接、缺失 id 错误事件、SSE 事件序列不变
承接 Agent: backend(声明子域: business_api)
```

## 任务卡 C

```text
标题   : 前端改为上传文件元数据并用 attachmentIds 调用聊天 SSE
影响域  : frontend
契约变更: 消费新的 window.api fileContext 元数据契约与 attachments OpenAPI；POST /api/v1/chat/stream 请求体新增 attachmentIds；SSE 事件解析无变更
数据结构: 无前端 DB schema；前端消息附件状态从 { name, size, content } 改为 { id, name, size }
依赖新增: 无
验收   : - curl / httpx 断言(business_api / ai_orchestration)：
           1. 不适用，前端只消费冻结契约
         - 前端手动操作路径(frontend)：
           1. 选择上下文文件后，前端调用 window.api.fileContext.selectTextFile 获取 { path, name, size }
           2. 前端随后调用 POST /api/v1/attachments 上传元数据，保存返回的 attachment id
           3. UI 继续只展示附件 name/size，不展示 path/content
           4. 发送消息时，POST /api/v1/chat/stream 请求体包含 attachmentIds，不再把文件 content 拼进 messages[].content
           5. 刷新后历史消息仍展示附件 name/size；历史保存使用 message_attachments 或后端返回的消息附件快照，不依赖前端持有正文
         - 单测 / pytest 用例(所有域)：
           1. chat store/mock 覆盖选择文件、上传附件、发送 attachmentIds、上传失败提示
           2. renderer typecheck 证明 TextFileAttachment 不再要求 content
           3. 搜索确认 renderer 不再读取 attachment.content 拼 prompt
承接 Agent: frontend
```

## 契约冻结

### window.api diff

变更 `apps/desktop/src/preload/index.d.ts` 的单一真源：

```text
Before:
interface TextFileAttachment {
  name: string
  size: number
  content: string
}

fileContext.selectTextFile(): Promise<TextFileAttachment | null>
```

```text
After:
interface SelectedTextFile {
  path: string
  name: string
  size: number
}

fileContext.selectTextFile(): Promise<SelectedTextFile | null>
```

同步要求：

```text
apps/desktop/src/main/fileContext.ts: 不再 readFile，不返回 content
apps/desktop/src/preload/index.ts: 保持通道名 file-context:select，但注释改为只选择文件并返回元数据
apps/desktop/src/preload/index.d.ts: 类型同步为 SelectedTextFile
```

### OpenAPI diff

新增上传附件：

```text
POST /api/v1/attachments

Request AttachmentCreateIn:
{
  "path": string,
  "name": string,
  "size": number
}

Response AttachmentOut:
{
  "id": string,
  "name": string,
  "size": number,
  "createdAt": number
}
```

新增读取附件：

```text
GET /api/v1/attachments/{attachmentId}

Response AttachmentDetailOut:
{
  "id": string,
  "name": string,
  "size": number,
  "content": string,
  "createdAt": number
}
```

新增删除附件：

```text
DELETE /api/v1/attachments/{attachmentId}

Response DeleteOut:
{
  "ok": true
}
```

扩展聊天流请求体：

```text
POST /api/v1/chat/stream

Before ChatStreamIn:
{
  "messages": ChatMessageIn[]
}

After ChatStreamIn:
{
  "messages": ChatMessageIn[],
  "attachmentIds"?: string[]
}
```

约束：

```text
attachmentIds 使用 Pydantic alias attachment_ids <-> attachmentIds
attachmentIds 为空或缺省时行为与当前完全一致
attachmentIds 非空时，business_api 根据 attachments 表读取正文，并在转发 ai_service 前追加到用户上下文
SSE event 类型与 payload JSON 语义不变：message / delta / done / error / abort
```

### DB schema diff

新增表：`attachments`

```text
id uuid primary key
original_path text not null
name text not null
size integer not null check(size > 0 and size <= 102400)
content text not null
content_sha256 text not null
created_at timestamptz not null
deleted_at timestamptz null
```

建议索引：

```text
index ix_attachments_created_at(created_at)
index ix_attachments_deleted_at(deleted_at)
unique(content_sha256, original_path) 可选；若采用，重复上传同一路径同内容可复用记录
```

Alembic：

```text
revision 名: add_attachments_table
建议路径: backend/alembic/versions/<timestamp>_add_attachments_table.py
模型建议: backend/app/models/attachments.py 或并入 backend/app/models/chat_history.py 后由 models/__init__.py 导出
路由建议: backend/app/api/attachments.py
schema 建议: backend/app/schemas/attachments.py
service 建议: backend/app/services/attachments.py
```

### SSE diff

```text
事件类型无变更。
事件 payload 仍为 JSON，禁止裸字符串。
新增 attachmentIds 只影响 POST /api/v1/chat/stream 的请求体和后端构造模型上下文的方式。
```

## Agent 责任边界

### Backender / shell

- 只改 `apps/desktop/src/main/**`、`apps/desktop/src/preload/**`。
- `file-context:select` 继续打开原生文件选择器并校验扩展、文件大小、是否文件。
- 不读取正文，不返回 `content`。
- 三处同步：main、preload/index.ts、preload/index.d.ts。
- 不改 renderer，不改 Python business_api。

### Backender / business_api

- 只改 `backend/**`。
- 新增 attachments OpenAPI、schema、service、repository/model、Alembic revision。
- 后端根据 `path` 读取正文并做 UTF-8、大小、扩展、安全校验。
- 扩展 `ChatStreamIn` 支持 `attachmentIds`，并在转发 ai_service 前拼接附件正文。
- 不改变 SSE 事件类型和已有聊天流成功/错误语义。
- 不改 Electron 或 renderer。

### Fronter

- 只改 `apps/desktop/src/renderer/**`。
- 消费新的 `SelectedTextFile { path, name, size }`。
- 选择文件后调用 `POST /api/v1/attachments`，保存返回的 `id/name/size`。
- 发送聊天流时传 `attachmentIds`，不再将 `attachment.content` 拼入 `messages[].content`。
- UI 仍只展示 `name/size`，不展示 path/content。

### Reviewer

- 分别审 shell、business_api、frontend，确认没有越权。
- 重点确认 shell 不再读取正文，renderer 不再持有正文，business_api 是唯一读取/保存正文的层。
- 确认 `message_attachments` 与新增 `attachments` 的职责不混淆。
- 确认 `POST /api/v1/chat/stream` 的 SSE 事件语义没有变化。

## 非功能要求

- 性能：单个附件限制 100 KB，和现有文件上下文限制保持一致。
- 安全：`path` 只来自 Electron 文件选择器；后端仍必须防御空路径、目录、超大文件、非 UTF-8、NUL 字节、不支持扩展。
- 隐私：前端不展示也不持久化本地绝对路径；如需保存 path，仅限业务 API 内部使用。
- 可靠性：附件上传失败时不得发送聊天请求，前端展示简体中文错误。
- 维护：新增 `attachments` 表是模型上下文输入来源，`message_attachments` 是聊天历史快照，二者命名与注释必须说明区别。

## 破坏性变更评估

- `window.api.fileContext.selectTextFile` 返回值移除 `content` 是契约变更，但属于 AGENTS.md 已列出的 file-context 迁移目标。
- 新增 `attachments` 表为非破坏性 DB 迁移。
- 不修改现有 SSE 事件语义。
- 不升级主版本依赖，不新增关键框架依赖。

## Reviewer 重点检查项

- `apps/desktop/src/main/fileContext.ts` 是否已移除 `readFile` 和 `content` 返回。
- `apps/desktop/src/preload/index.d.ts` 是否将返回类型冻结为 `{ path, name, size }`。
- renderer 是否不再出现 `attachment.content` 拼 prompt 的逻辑。
- `/api/v1/attachments` 是否完整校验并返回稳定 JSON 错误。
- `ChatStreamIn` 是否使用 `attachmentIds` camelCase 对外契约，Python 内部可用 `attachment_ids`。
- `attachmentIds` 缺省时 `/api/v1/chat/stream` 行为完全兼容。
- Alembic revision 名称与表结构是否符合 `add_attachments_table`。
- AGENTS.md 最终迁移状态是否未被提前修改。
