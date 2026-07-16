# 010 权限规则 UI 与工具审计历史

状态:PLAN_READY
日期:2026-07-16
来源:007 任务卡 7
范围:`frontend` + `business_api`;`ai_orchestration`、`shell` 不改

## Understanding Summary

- 为单用户本机 Uikana 提供可解释的 `ask / auto / yolo` 模式说明、持久规则管理和工具审计历史。
- 复用现有权限规则 GET/POST/DELETE 与审批模式接口,仅补齐 Renderer UI 和审计查询 OpenAPI。
- 明确区分四种概念:仅本次审批、会话规则、工作区规则、规则创建来源(`user / approval`)。
- 工具审计继续以 `<data_dir>/store/v1/agent/tool-audit.jsonl` 为事实源,新增索引只用于筛选和游标分页,可从 JSONL 重建。
- 审计查询仅返回非敏感元数据;正文、工具 args、Bash 命令、绝对路径、snapshot handle、API Key 不进入新增响应或审计日志。
- 009 服务托管契约继续生效:Business API 未 ready 时显示“集成未就绪”;写请求失败不自动重放。
- Proma 只允许作为黑盒功能和视觉验收参考;实现保持 Uikana Vue 3/Pinia/FastAPI/LocalStore 原生技术栈。

用户已明确确认任务卡 7 开始实施,本理解锁视为完成,无需再次询问。

## 假设与非功能要求

- 单用户、loopback、本地数据不上传;不存在多人 ACL 或远程审计中心。
- 常规规模为 10,000+ 审计事实;默认每页 50 条,最大 100 条,禁止无上限响应。
- 列表稳定按 `(createdAt DESC, id DESC)` 排序;相同过滤条件下游标不得跳项或重复。
- 首次正常加载目标小于 300 ms(10,000 条级别、索引健康、开发机本地 SSD);索引重建可慢于此目标但必须有明确状态。
- LocalStore 写入继续使用 `asyncio.Lock + fcntl + journal + fsync + os.replace`;不新增依赖。
- 审计和规则错误为简体中文;Python 字段 snake_case,通过 `Field(alias=...)` 输出 camelCase。
- 维护归属:规则与审计事实归 `business_api`;Renderer 只持有当前页面缓存与筛选条件,不写 localStorage。

## 显式非目标

- 不修改 AI 权限决策算法、内置 deny/ask 规则、sandbox、TCC 或 workspace containment。
- 不新增 `ai_orchestration` 任务卡;本轮不承诺逐次显示“具体命中了哪条规则”。精确命中 provenance 需要内部 AI 事件扩展,另卡评估。
- 不做规则 PATCH、批量删除、导入导出、规则排序或复杂策略 DSL。
- 不提供审计正文、命令、args、绝对路径、文件快照或工作区内容预览。
- 不做云同步、遥测、数据库、全文搜索或无限滚动预取。

## 当前实现证据

- 规则路由已存在:
  - `GET/POST /api/v1/conversations/{conversationId}/tool-permission-rules`
  - `DELETE /api/v1/tool-permission-rules/{ruleId}`
- `ToolPermissionRuleCreateIn/Out` 已有 `scope`、`toolName`、`subject`、`matchType`、`decision`、`createdFrom`。
- approval 选择 `conversation/workspace` 时由 Business API 创建 `createdFrom=approval` 的 allow 规则;`once` 不创建规则。
- `tool-audit.jsonl` 已记录 `started/done` 事实以及 run/conversation/workspace、工具、相对路径、模式、状态、错误码、字节数和摘要。
- Renderer 仅在 ChatComposer/ChatView 展示模式与审批弹窗,没有规则管理或审计查询 store。
- 009 已提供 `services` store;Business ready、AI degraded 时历史类 GET 仍可使用。

## 方案比较

### 方案 A:单一审计列表 + 可重建派生索引（推荐）

- 新增一个全局审计集合路由,用可选 `conversationId` 等过滤器限定范围。
- 响应列表项包含详情抽屉所需的全部安全字段,不再增加 detail 路由。
- JSONL 是事实源;轻量 JSON 索引保存安全投影和源校验信息。
- 优点:契约最小、10,000+ 条分页可控、前后端易并行、没有正文读取通道。
- 代价:索引包含审计元数据副本,必须实现可验证重建。

### 方案 B:list summary + 独立 detail endpoint

- list 只给摘要,点击后 `GET /tool-audit-events/{id}`。
- 优点:列表响应更小。
- 缺点:v1 没有可安全增加到详情的正文/args;多一次请求和更多 404/加载状态没有产品收益。
- 结论:YAGNI,不采用。

### 方案 C:每次查询直接扫描 JSONL

- 不建索引,按请求读取并筛选全部事实。
- 优点:实现最少。
- 缺点:每次分页都 O(n),10,000+ 条后延迟和事件循环阻塞风险不可控。
- 结论:仅作为索引重建输入,不作为正常查询路径。

## 权限语义冻结

### 模式说明

UI 文案必须与现有决策器一致:

- `询问(ask)`:只读工具可按内置策略直接执行;写文件、Bash 等未命中显式规则的操作需要询问。
- `自动(auto)`:普通工作区文本写入可自动执行;Bash 和敏感操作仍按内置 ask 或显式规则处理。
- `YOLO(yolo)`:放宽未命中规则的普通操作审批,但仍不能绕过 builtin deny、builtin ask/敏感二次确认、用户 deny、macOS TCC/SIP、sandbox、工作区 containment 或路径校验。

优先级展示为说明文本,不由前端重新计算:内置拒绝与安全边界 → 用户 deny → 内置 ask/敏感确认 → 用户 ask/allow → 模式默认值。Renderer 不声称自己能解释某次调用的精确命中规则。

### 授权术语

| UI 名称 | 持久化 | 规则 scope | createdFrom | 精确定义 |
|---|---|---|---|---|
| 仅本次 | 否 | 无 | 无 | approval 的 `decisionScope=once`;只对当前 pending approval 生效,不得写规则表 |
| 此会话 | 是 | `conversation` | `approval` 或 `user` | 只对指定 conversation 生效 |
| 此工作区 | 是 | `workspace` | `approval` 或 `user` | 对同一 workspaceId 下会话生效 |
| 审批生成 | 是 | conversation/workspace | `approval` | 用户在审批时选择持久范围产生 |
| 手动创建 | 是 | conversation/workspace | `user` | 用户在权限设置页显式创建 |

“仅本次”只出现在审批决策与审计时间线,绝不作为虚拟规则插入规则列表。拒绝一次也不创建持久 deny 规则;持久 deny 必须由用户手动创建。

## OpenAPI 冻结

### 规则 API 判定

保留既有三条路由,不新增 PATCH、批量 DELETE 或有效规则解释接口:

```text
GET    /api/v1/conversations/{conversationId}/tool-permission-rules
POST   /api/v1/conversations/{conversationId}/tool-permission-rules
DELETE /api/v1/tool-permission-rules/{ruleId}
```

增量约束:

- POST 对同一有效规则键 `(scope, owner, toolName, subject, matchType, decision)` 去重;重复返回 `409 tool_permission_rule_exists`,不得静默新增重复项。
- 编辑操作不提供:前端只允许删除后重新创建,且必须由用户分别确认,不能把两次写请求包装成自动补偿事务。
- `ToolPermissionRuleOut` 的新增 UI 安全投影使用 `workspaceId`;不得把 `workspacePath` 渲染、缓存或复制到审计面板。实现若保留旧字段兼容现有调用,该字段必须在本卡最终 OpenAPI 中删除。
- `createdFrom` 只读;POST 永远生成 `user`,审批链路生成 `approval`。

最终 `ToolPermissionRuleOut`:

```python
class ToolPermissionRuleOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: UUID
    conversation_id: str | None = Field(alias="conversationId")
    workspace_id: str | None = Field(alias="workspaceId")
    scope: Literal["conversation", "workspace"]
    tool_name: str = Field(alias="toolName")
    subject: str
    match_type: Literal["literal", "glob"] = Field(alias="matchType")
    decision: Literal["allow", "ask", "deny"]
    created_from: Literal["user", "approval"] = Field(alias="createdFrom")
    created_at: int = Field(alias="createdAt")
    updated_at: int = Field(alias="updatedAt")
```

说明:`subject` 是用户显式创建/确认的规则定义本体;它不得复制到工具审计 JSONL、审计响应或服务日志。Bash 规则的 subject 可能是命令模式,因此 HTTP access/application logging 必须禁记 request/response body。

### 新增审计列表

```http
GET /api/v1/tool-audit-events
```

Query:

| 参数 | 类型/默认 | 语义 |
|---|---|---|
| `conversationId` | `str?` | 精确匹配;提供时必须是存在且未删除的会话 |
| `toolName` | `str?` | 精确匹配,trim 后 1..64 |
| `relativePath` | `str?` | 工作区相对路径前缀;`x` 匹配 `x` 与 `x/...`;拒绝绝对路径和 `..` |
| `status` | enum? | `started/succeeded/failed/denied/approved/expired` |
| `mode` | enum? | `ask/auto/yolo` |
| `createdFrom` | `int?` | epoch ms,含边界 |
| `createdTo` | `int?` | epoch ms,含边界;必须 `>= createdFrom` |
| `cursor` | `str?` | 上一页返回的不透明 base64url 游标 |
| `limit` | `int=50` | 1..100 |

不新增 detail 路由。`ToolAuditEventOut` 已包含详情抽屉所需全部安全字段:

```python
ToolAuditRecordType = Literal["tool_execution", "approval_decision"]
ToolAuditEventName = Literal["started", "done", "approval_resolved"]
ToolAuditStatus = Literal[
    "started", "succeeded", "failed", "denied", "approved", "expired"
]

class ToolAuditEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    id: str
    record_type: ToolAuditRecordType = Field(alias="recordType")
    event: ToolAuditEventName
    run_id: UUID | None = Field(alias="runId")
    conversation_id: str | None = Field(alias="conversationId")
    workspace_id: str | None = Field(alias="workspaceId")
    approval_id: UUID | None = Field(alias="approvalId")
    relative_path: str | None = Field(alias="relativePath")
    tool_name: str = Field(alias="toolName")
    decision: Literal["allow", "ask", "deny"] | None
    decision_scope: Literal["once", "conversation", "workspace"] | None = Field(
        alias="decisionScope"
    )
    mode: Literal["ask", "auto", "yolo"]
    status: ToolAuditStatus
    error_code: str | None = Field(alias="errorCode")
    byte_count: int | None = Field(alias="byteCount")
    content_sha256: str | None = Field(alias="contentSha256")
    created_at: int = Field(alias="createdAt")

class ToolAuditEventsOut(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    items: list[ToolAuditEventOut]
    next_cursor: str | None = Field(alias="nextCursor")
```

`approval_decision` 事实由 Business API 在审批解决时写入:

- approved + once/conversation/workspace → `status=approved`, `decision=allow`,保留 `decisionScope`。
- denied → `status=denied`, `decision=deny`,保留用户选择或默认 `once`。
- expired → `status=expired`, `decision=deny`,`decisionScope=once`。
- 不写 `subject`、args、reason 或命令。文件工具可从已校验 subject 仅投影安全 `relativePath`;Bash 一律为 null。

### 排序与游标

- 排序固定 `(created_at DESC, id DESC)`。
- cursor 为 base64url JSON:`{v:1,createdAt,id,filterHash}`;`filterHash` 是规范化过滤器(不含 cursor/limit)的 SHA-256。
- cursor 过滤器不匹配、解码失败、版本不支持或锚点不存在均返回 `400 invalid_tool_audit_cursor`。
- 新事件在翻页期间写入时只出现在重新从第一页加载的结果中;旧游标继续以锚点向后读取,不重复已返回项。

### 错误契约

| HTTP | code | 场景/恢复 |
|---|---|---|
| 400 | `invalid_tool_audit_filter` | 时间范围、路径、toolName 或 limit 语义无效;修正筛选 |
| 400 | `invalid_tool_audit_cursor` | cursor 损坏或与筛选不匹配;清空 cursor 重载第一页 |
| 400 | `workspace_required` | 创建 workspace rule 但会话未绑定工作区 |
| 404 | `conversation_not_found` | 会话不存在;返回会话列表 |
| 404 | `tool_permission_rule_not_found` | 删除对象已不存在;刷新规则列表 |
| 409 | `tool_permission_rule_exists` | POST 重复;刷新规则列表,不自动重试 |
| 503 | `tool_audit_unavailable` | JSONL/索引恢复失败;保留筛选并允许手动重试 |
| 503 | `local_store_unavailable` | 规则写入不可用;保留表单,不得自动重放 |

FastAPI 基础类型校验仍可返回 422;上表 400 用于通过 Pydantic 后的语义校验。错误 body 继续使用 `{code,message,detail}`。

### SSE 与 window.api

- SSE:无变更。
- `window.api`:无变更。
- AI internal API:无变更。

## LocalStore schema 与恢复

### 目录

```text
<data_dir>/store/v1/agent/
  tool-audit.jsonl                         # 当前活跃审计事实源
  tool-audit-index.json                    # 可重建安全投影索引
  tool-audit-archive/
    <firstCreatedAt>-<lastCreatedAt>.jsonl.gz
```

### JSONL v2 事实

现有 `started/done` 行按缺省 `record_type=tool_execution` 读取;新写入必须显式写 `schema_version=2` 与 `record_type`。新增 approval 行使用 `event=approval_resolved`。字段使用 snake_case:

```json
{
  "schema_version": 2,
  "id": "<稳定幂等键>",
  "record_type": "tool_execution|approval_decision",
  "event": "started|done|approval_resolved",
  "run_id": "uuid|null",
  "conversation_id": "string|null",
  "workspace_id": "string|null",
  "approval_id": "uuid|null",
  "relative_path": "workspace/relative/path|null",
  "tool_name": "read_file",
  "decision": "allow|ask|deny|null",
  "decision_scope": "once|conversation|workspace|null",
  "mode": "ask|auto|yolo",
  "status": "started|succeeded|failed|denied|approved|expired",
  "error_code": "string|null",
  "byte_count": 123,
  "content_sha256": "hex|null",
  "created_at": 1780000000000
}
```

幂等键:

- tool execution:`<runId>:<toolCallId>:<event>`(沿用当前语义)。
- approval:`approval:<approvalId>:<terminalStatus>`。
- 同 id 重放不追加;去重查询必须走 index,不得每次扫描全 JSONL。

### 派生索引

```json
{
  "schemaVersion": 1,
  "source": {
    "activeSize": 0,
    "activeSha256": "hex",
    "archiveNames": [],
    "eventCount": 0,
    "lastIndexedId": null
  },
  "updatedAt": 1780000000000,
  "items": [
    {
      "id": "...",
      "recordType": "tool_execution",
      "event": "done",
      "runId": "...",
      "conversationId": "...",
      "workspaceId": "...",
      "approvalId": null,
      "relativePath": "src/main.ts",
      "toolName": "edit_file",
      "decision": "allow",
      "decisionScope": null,
      "mode": "auto",
      "status": "succeeded",
      "errorCode": null,
      "byteCount": 120,
      "contentSha256": "...",
      "createdAt": 1780000000000
    }
  ]
}
```

索引只包含公共安全投影,绝不含正文、args、subject/命令、绝对路径、approval reason、snapshot handle 或 API Key。

### 原子写与恢复

1. 新审计事实和索引更新必须在同一个 `LocalStore.transaction()` 中进入 journal 后提交。
2. 启动时先执行现有 JSONL 尾行/损坏修复;坏行保存到 `repair/*.bad.jsonl`。
3. 校验 active size/hash、archiveNames、eventCount;不匹配、索引缺失、JSON 无效或重复 id 时从 active + archive 全量重建。
4. 重建写临时 JSON、fsync、`os.replace`;失败保留事实源并让查询返回 `503 tool_audit_unavailable`。
5. 规则写入继续使用 LocalStore transaction;duplicate 检查与 append/write 必须在同一锁内。
6. 故障注入覆盖“事实已 journal、索引未替换”“索引损坏”“JSONL 尾行截断”“重复事件重放”。

### 归档与压缩

- active 达到 25 MiB 或 50,000 行时,在 store transaction 下原子轮转。
- 使用 Python 标准库 `gzip`,先生成 `.tmp`,fsync 后 replace 为 `<first>-<last>.jsonl.gz`;不新增依赖。
- 索引继续覆盖 active + archive 的全部安全事件;查询正常不解压 archive。
- v1 不自动删除归档;磁盘保留策略另卡。索引可从所有 `.jsonl.gz` + active 重建。

## UI 信息架构

入口复用现有 SettingsPanel,增加顶部 tabs:`模型设置` / `权限与审计`;不新建页面路由。

### 权限与审计页

1. **当前模式**:三段式 `询问 / 自动 / YOLO`,复用现有 tool-settings 写接口;显示准确边界说明。
2. **授权范围说明**:静态解释“仅本次不会保存”“此会话”“此工作区”;不把 once 渲染成规则行。
3. **规则列表**:按“此会话/此工作区”分组;每项显示工具、subject、literal/glob、allow/ask/deny、手动创建/审批生成、创建时间和删除按钮。
4. **创建规则**:scope、工具、subject、匹配方式、决策;workspace 未绑定时禁用工作区 scope 并解释原因。
5. **删除规则**:确认弹窗后 DELETE;取消不改变状态;409/503 保留用户输入或当前列表。
6. **审计历史**:筛选会话、工具、相对路径、状态、模式、时间;默认当前会话,支持“全部会话”。
7. **审计详情**:点击列表项在同一面板展开详情抽屉,只使用当前 `ToolAuditEventOut`,不二次请求。

审计行显示:时间、工具、相对路径(若有)、模式、状态、decisionScope(审批事件)、errorCode 的简体中文映射。`contentSha256` 只作为“内容摘要”按需复制,不作为文件内容入口。

### 状态与恢复

- Business `starting/recovering/failed`:面板显示“集成未就绪”,禁用规则/审计请求;不得展示假数据。
- Business ready + AI degraded:规则和审计可读写;提示“新规则将在 AI 服务恢复后的后续运行中生效”。
- GET 失败:保留上次成功页并显示错误 + 手动重试;切换筛选使用 generation 丢弃旧响应。
- POST/DELETE/PUT 模式失败:不乐观提交,不自动重放;保留表单并提供“重试”。
- 409 duplicate:刷新规则 GET,定位已有规则并提示“相同规则已存在”。
- 页面关闭或会话切换必须 abort/忽略旧请求,不得串入其他会话。

## 并行任务卡

### Backender

以下内容可原样转发,首行必须保留。

```text
business_api

标题   : 补齐权限规则安全投影与可分页工具审计查询
影响域  : business_api
契约变更: 新增 GET /api/v1/tool-audit-events;ToolPermissionRuleOut 以 workspaceId 替代 workspacePath;POST 重复规则返回 409
数据结构: tool-audit.jsonl 升级为兼容读取的 v2 事实;新增可重建 tool-audit-index.json 和 gzip archive;无数据库
依赖新增: 无;压缩使用 Python 标准库 gzip
验收   : - list 默认/组合筛选/cursor/稳定排序/limit 通过 httpx 测试
         - approval once/conversation/workspace 写安全 approval_decision 审计,once 不创建规则
         - duplicate POST 原子返回 409,DELETE 404 保持
         - 索引缺失/损坏/JSONL 截断/重复重放/事务中断均可恢复
         - 响应和审计无正文、args、命令、绝对路径、snapshot handle、API Key
承接 Agent: backend(声明子域 business_api)

文件范围:
- backend/app/api/agent_runtime.py
- backend/app/schemas/agent_runtime.py
- backend/app/services/agent_runtime.py
- backend/app/store.py（仅审计 index/归档 helper）
- backend/tests/test_agent_runtime.py
- backend/tests/test_tool_audit.py（新增）
- backend/tests/test_store.py（恢复/故障注入）

自动 gate:
- ruff check backend
- black --check backend
- mypy backend
- pytest backend -q
- rg -n 'beforeContent|afterContent|snapshotHandle|apiKey|workspace_path|command|args' <审计 fixture/响应快照> 不得命中敏感 payload

人工 E2E:
1. ask 审批分别选择仅本次/此会话/此工作区,核对 once 不进入规则列表。
2. 执行 read_file、edit_file、被拒 Bash,按过滤器分页查询。
3. 重启 Business API 后审计和规则恢复。
4. 截断 JSONL 尾行并删除索引,重启后坏行进入 repair、有效历史可查。
5. 重复创建同一规则返回 409,原记录不重复。

回滚点:
- 移除 audit 路由/索引构建入口可回到现有只写 JSONL;不得删除现有 JSONL。
- 规则 workspaceId 投影若需回滚,仅回滚 public schema,不得回写绝对路径到审计。

Reviewer 重点:
- 仅 backend/**,未 import langchain/openai,AI internal/SSE 未变。
- Pydantic snake_case + alias + extra=forbid/populate_by_name。
- cursor 与过滤器绑定、排序稳定、limit 有上限。
- JSONL 是事实源,索引可重建且事务/锁/压缩无双主。
- approval 审计幂等,once 不生成持久规则。
- OpenAPI/日志无审计敏感内容或绝对路径。
- Clean-room 独立实现,无 Proma 标识/代码/样式/资产。
```

### Fronter

以下内容可原样转发。

```text
标题   : 实现权限规则与工具审计设置 UI
影响域  : frontend
契约变更: 消费冻结的规则 CRUD、tool-settings 与 GET /api/v1/tool-audit-events;SSE/window.api 不变
数据结构: 新增 permissionAudit Pinia setup store,仅内存 cache/filter/cursor;禁止 localStorage
依赖新增: 无
验收   : - ask/auto/yolo 文案和安全边界准确
         - once/会话/工作区及 user/approval 来源可区分,once 不出现在规则列表
         - 规则创建/确认删除/409 刷新/503 手动重试完整
         - 审计按会话/工具/相对路径/状态/模式/时间过滤并增量加载
         - 列表项直接驱动详情抽屉,无 detail API、无假数据
         - 009 Business/AI gating、切换 generation 和写请求不重放通过
承接 Agent: frontend

文件范围:
- apps/desktop/src/renderer/src/components/settings/SettingsPanel.vue
- apps/desktop/src/renderer/src/components/settings/PermissionAuditPanel.vue（新增）
- apps/desktop/src/renderer/src/components/settings/PermissionRuleList.vue（按需新增）
- apps/desktop/src/renderer/src/components/settings/ToolAuditList.vue（按需新增）
- apps/desktop/src/renderer/src/stores/permissionAudit.ts（新增）
- apps/desktop/src/renderer/src/stores/chat.ts（仅复用/同步 tool settings 的最小接线）
- apps/desktop/src/renderer/src/stores/services.ts（只读消费,原则上不改）

自动 gate:
- cd apps/desktop && npm run lint
- cd apps/desktop && npm run typecheck:web
- node --test 新增的 permissionAudit store 纯逻辑测试

人工 E2E:
1. 打开设置 → 权限与审计,切换三模式并核对边界文案。
2. 创建会话 allow、工作区 deny,显示“手动创建”;审批生成规则显示“审批生成”。
3. 仅本次审批后刷新,规则列表无虚假 once,审计存在审批决策。
4. 组合筛选并加载下一页;切换会话时旧响应不串入。
5. Business starting/failed 显示“集成未就绪”;AI degraded 时历史仍可查看。
6. 模拟 409/503,确认写请求不自动重放且输入未丢失。

回滚点:
- 隐藏“权限与审计”tab 即可回到现有审批弹窗和模式控件;不得改变既有 chat SSE。

Reviewer 重点:
- 只改 renderer/**,无 Node/fs/ipcRenderer,不新增依赖。
- 不持久化规则、审计、cursor 或服务状态到 localStorage。
- YOLO 不承诺绕过 builtin deny、TCC/SIP、sandbox、containment 或敏感二次确认。
- 无绝对路径、命令、args、API Key 展示;错误状态不泄露响应 detail。
- GET 可手动重试,POST/PUT/DELETE 绝不自动重放。
- “集成未就绪”无假数据;窄屏、键盘焦点和确认弹窗可用。
- Clean-room 独立实现,不读取/复用 Proma 源码、CSS、文案或资产。
```

## 执行顺序与暂停点

1. Planner 冻结本文档后,Backender/business_api 与 Fronter 可立即并行。
2. Fronter 只可按本文类型写静态 TS contract/空状态;API 未就绪时必须显示“集成未就绪”,不得 mock 假数据进入产品路径。
3. Backender 先完成 schema + audit query + duplicate 409,再完成 index/recovery/rotation。
4. 必须等待点 A:前端真实规则列表接线等待 Backender OpenAPI schema 测试通过。
5. 必须等待点 B:审计分页联调等待 Backender cursor/filter fixture 固定。
6. 联调顺序:规则 GET/POST/DELETE → approval scope → audit 第一页 → 组合筛选/分页 → 009 gating → 重启恢复。
7. 双方各自 gate 全绿后派 Reviewer;不在实现中临时扩展 PATCH/detail/effective-rules。

## Reviewer 联合验收

- OpenAPI 与 TS 类型逐字段一致;没有 `workspacePath` 进入新增 UI/审计。
- once 只存在于审批/审计,会话与工作区规则持久化且来源准确。
- YOLO 文案与当前决策器一致,安全边界不被弱化。
- 10,000+ 事实下 limit/cursor 有界,查询不把整个 JSONL 响应给前端。
- JSONL 损坏修复、索引重建、gzip archive 后重启均可查询。
- 审计事实和 index 不含正文、args、命令、绝对路径、snapshot handle、API Key。
- Business 不可用时无请求风暴;任何写请求失败都不自动重放。
- `ai_service/**`、`main/preload/**` 未被修改。
- AGPL 污染扫描无 Proma 标识、高相似实现、依赖和资产残留。

## Decision Log

1. **采用单一 audit list,不建 detail 路由。**列表项已能安全承载详情;独立 detail 没有增量价值。
2. **JSONL 继续作为审计事实源,index 仅为可重建投影。**兼顾恢复可靠性与 10,000+ 条筛选性能。
3. **once 不成为规则。**它只写 approval 决策审计;conversation/workspace 才生成持久规则。
4. **规则 v1 不增加 PATCH、批量删除、解释接口。**现有 CRUD 足够;避免前后端发明复杂编辑事务。
5. **approval 决策进入 audit 时间线。**Business API 已掌握审批终态和范围,无需修改 AI internal 契约。
6. **不显示每次工具调用精确命中规则。**当前 AI 事件没有稳定 provenance;本轮用模式说明、规则 scope/origin 和审批范围实现可解释性,不复制策略判断到 Business/Renderer。
7. **索引健康时分页只读 index。**JSONL 扫描只用于启动/显式恢复,避免每次请求 O(n)。
8. **归档只压缩不自动删除。**审计保留周期尚未形成产品政策,本轮不做不可逆清理。
9. **保持 Clean-room。**Proma 仅用于黑盒验收,实现 Agent 不得打开或引用其源码和资产。

## 后续非阻断项

- 精确 `matchedRuleId / permissionSource` provenance 需要单独冻结 AI internal SSE,不属于本卡。
- 审计导出、保留期限、归档删除策略和全文检索另行规划。
- 多 workspace 全局规则、规则优先级拖动和策略模拟器不在 v1。
