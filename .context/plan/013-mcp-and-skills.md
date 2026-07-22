# 013 全局 MCP 与 Agent Skills 注册表

状态：破坏性契约已冻结，等待按波次实施

日期：2026-07-21

适用基线：`main@d552868` 之后的 013 未提交实现；LocalStore JSON/JSONL、独立 AI Service、现有 Agent 权限/审批/审计、MCP SDK Spike 已完成

## 1. Understanding Summary

1. MCP Servers 与 Skills 改为应用级全局注册表，不再归属于 workspace。
2. 所有全局 enabled 且 valid 的 Skills、所有 enabled 且 runtime 可用的 MCP，默认进入每一次 Agent/chat run。
3. workspace 只提供当前运行的文件路径、TCC/文件访问权限、stdio cwd 与命令 sandbox 边界，不拥有扩展配置。
4. 设置页无论当前选择哪个 workspace，都展示、编辑同一份全局 Skills/MCP 列表。
5. 会话可持久保存“临时关闭”负向例外；默认例外为空，即全部全局扩展启用。
6. 现有 workspace 级扩展数据均为测试数据，直接清空，不迁移、不双写、不保留兼容读取。
7. 新事实源固定为 `<data_dir>/store/v1/extensions/`；Business API 唯一持久化，AI Service 不读 Business Store，shell 无变更。

## 2. 已确认决策与假设

- 单用户、本机、loopback 服务。
- 全局注册表适用于所有会话与 workspace；不存在 workspace 私有 Skill/MCP。
- 全局 enabled 是 desired state；MCP runtime 是否 connected 是可重建状态。
- 会话例外仅是负向禁用列表，不复制扩展配置、不覆盖 transport/secret/Skill 内容。
- 会话分支是新会话，默认不继承临时禁用列表，恢复“全部全局启用”。
- 首版不增加单次消息级 MCP/Skill 开关，避免与会话例外形成第二状态源。
- 现有 `skillIds` 继续只表达“显式激活/高亮哪些全局 Skill”，不表达 allowlist，也不覆盖会话禁用。
- Skills 仍使用开放 `SKILL.md` 格式；MCP 仍支持 stdio 与 Streamable HTTP。
- 不做市场、OAuth、自动安装、legacy HTTP+SSE、云同步或多用户权限。

## 3. 当前实现与破坏性影响面

当前未提交实现存在以下 workspace 语义，全部必须移除：

- Public 路由：`/api/v1/workspaces/{workspaceId}/skills`、`.../skills/import`、`.../mcp-servers`。
- `SkillOut.workspaceId/sourceWorkspaceId`、`SkillImportIn/Out`。
- `McpServerOut.workspaceId`。
- `AgentExtensionsSnapshotInternalIn.workspaceId`。
- Skills/MCP index record、cursor、name/slug uniqueness、snapshot builder 按 workspace 过滤。
- `extensions.ts` 的 `workspaceId` active token、workspace 切换重新加载和 workspace response 防串逻辑。
- `ExtensionsPanel.vue` 的“当前工作区”“从其他工作区导入”和无 workspace 禁用状态。
- 旧事实路径：`store/v1/agent/skills/**`、`store/v1/agent/mcp/**`。

以下 workspace 语义必须保留，但只作为运行上下文：

- conversation 绑定的 workspace ID/path。
- stdio MCP 的 canonical cwd、sandbox、TCC 与 containment。
- 文件工具、Bash、RAG workspace 索引、权限规则中的 workspace scope。
- tool audit 的 workspaceId，用于说明调用发生在哪个工作区，不表示 MCP 所有权。

## 4. 方案比较

### 方案 A：全局注册表 + 会话负向例外（采用）

- 全局配置唯一；会话仅保存 disabled IDs。
- 优点：默认行为清晰、设置页一致、数据无复制、例外契约很小。
- 代价：运行 snapshot 必须按会话过滤；stdio 连接池需区分运行 workspace。

### 方案 B：全局注册表但不提供会话例外

- 最简单，但不满足用户已确认的临时关闭能力。
- 拒绝。

### 方案 C：全局模板复制到每个 workspace/会话

- 会产生多份配置、secret 与 revision，重新引入归属和同步问题。
- 拒绝。

## 5. 最终所有权与数据流

```mermaid
flowchart LR
  V["Vue Renderer"] -->|"Global OpenAPI + SSE"| B["Business API"]
  B --> E["LocalStore extensions/v1 + Keychain"]
  B --> C["Conversation disabled extension IDs"]
  B -->|"Filtered global snapshot"| A["AI Service"]
  A --> S["Skill Runtime"]
  A --> M["MCP Host"]
  W["Current workspace runtime context"] --> A
```

### 5.1 全局注册表

- Skills/MCP 的 CRUD、revision、name/slug uniqueness、secret 与 enabled 状态均为全局。
- 设置页启动后加载一次；workspace 切换不清空、不重新请求、不改变列表。
- 删除全局扩展后，任何新 run 都不可见；正在运行的不可变 snapshot 不受影响。

### 5.2 会话例外

- conversation metadata 保存 `disabled_skill_ids`、`disabled_mcp_server_ids` 与独立 `extension_overrides_revision`。
- 默认空列表；只允许引用当前存在的全局扩展。
- GET 时过滤已删除扩展的陈旧 ID；下一次 PUT 时压缩持久化列表。
- 例外不继承到新会话或 branch，不进入 workspace/folder 数据。

### 5.3 Run snapshot

1. Business 读取全局 enabled/valid 注册表。
2. 应用当前 conversation disabled IDs。
3. 校验请求 `skillIds` 仅引用剩余 enabled Skills，并标记 `explicitlySelected`。
4. 从 Keychain/env 解析 enabled MCP secrets；单 Server 失败只写 degradedReasons。
5. 构造不含 workspaceId 的 snapshot。
6. conversation workspace path 通过既有 Agent run 字段单独传给 AI；AI 组合两种输入。

## 6. 产品行为冻结

### 6.1 Skills

- 全局 Skill 名称唯一。
- 创建后默认 enabled；invalid Skill 不进入 snapshot。
- 删除“从其他工作区导入”入口和 import API。
- 编辑、验证、资源查看、revision 乐观锁保持。
- Chat Skill picker 显示全部全局 enabled/valid 且未被当前会话禁用的 Skills。

### 6.2 MCP

- 全局 Server slug 唯一。
- enabled 表示默认供所有会话使用；runtime failure 不自动改 enabled。
- HTTP MCP 可在无 workspace 会话中使用。
- stdio MCP 配置是全局的，但每次连接必须使用当前会话 workspace realpath 作为 cwd。
- 无 workspace 的会话排除 stdio MCP，发安全 `mcp_workspace_required` degraded；不影响 Skill、HTTP MCP 和普通聊天。
- 同一全局 stdio Server 在不同 workspace 的连接必须隔离，连接键至少包含 `serverId + workspaceRuntimeId + configRevision`。

### 6.3 设置页

- 不显示“当前工作区”或 workspace 私有语义。
- Skills/MCP 列表在任意 workspace 完全一致。
- stdio test/restart 可选择“使用当前工作区作为测试上下文”；无当前 workspace 时禁用 stdio test并说明原因。
- HTTP test/restart 不要求 workspace。

## 7. OpenAPI 路由 diff

### 7.1 Skills

删除：

```text
GET  /api/v1/workspaces/{workspaceId}/skills
POST /api/v1/workspaces/{workspaceId}/skills
POST /api/v1/workspaces/{workspaceId}/skills/import
```

新增/替换：

```text
GET  /api/v1/skills?cursor=&limit=50&enabled=
POST /api/v1/skills
GET  /api/v1/skills/{skillId}
PATCH /api/v1/skills/{skillId}
DELETE /api/v1/skills/{skillId}
POST /api/v1/skills/{skillId}/validate
GET  /api/v1/skills/{skillId}/resources
GET  /api/v1/skills/{skillId}/resources/{relativePath}
```

- 不保留 workspace 路由 alias 或 301/compat shim；旧路由返回 404。
- list cursor 不再编码 workspaceId，仅编码稳定 `updatedAt + id + filter`。

### 7.2 MCP

删除：

```text
GET  /api/v1/workspaces/{workspaceId}/mcp-servers
POST /api/v1/workspaces/{workspaceId}/mcp-servers
```

新增/替换：

```text
GET  /api/v1/mcp-servers?cursor=&limit=50
POST /api/v1/mcp-servers
GET  /api/v1/mcp-servers/{serverId}
PATCH /api/v1/mcp-servers/{serverId}
DELETE /api/v1/mcp-servers/{serverId}
POST /api/v1/mcp-servers/{serverId}/test
POST /api/v1/mcp-servers/{serverId}/restart
GET  /api/v1/mcp-servers/{serverId}/capabilities
```

`test/restart` 请求增加可选运行上下文：

```text
McpRuntimeContextIn
  workspace_id: str | None = Field(default=None, alias="workspaceId")
```

`capabilities` 增加可选 query `workspaceId`。

- stdio：workspaceId 必填并由 Business 解析 realpath。
- HTTP：workspaceId 可省略；即使提供也不是所有权字段。

### 7.3 Conversation extension overrides

```text
GET /api/v1/conversations/{conversationId}/extension-overrides
PUT /api/v1/conversations/{conversationId}/extension-overrides
```

```text
ConversationExtensionOverridesIn
  disabled_skill_ids: list[str] = Field(alias="disabledSkillIds", max_length=50)
  disabled_mcp_server_ids: list[str] = Field(alias="disabledMcpServerIds", max_length=20)
  expected_revision: int = Field(alias="expectedRevision", ge=1)

ConversationExtensionOverridesOut
  conversation_id: str = Field(alias="conversationId")
  disabled_skill_ids: list[str] = Field(alias="disabledSkillIds")
  disabled_mcp_server_ids: list[str] = Field(alias="disabledMcpServerIds")
  revision: int
  updated_at: int = Field(alias="updatedAt")
```

- PUT 为完整替换；409 `extension_overrides_revision_conflict`。
- 写请求必须 await 成功后才发送下一条消息，避免双源竞态。
- `POST /chat/stream` 不新增 disabled IDs 副本。

## 8. Pydantic schema diff

所有模型继续：

```python
model_config = ConfigDict(extra="forbid", populate_by_name=True)
```

### 8.1 Skill

`SkillOut` 删除：

```text
workspace_id / workspaceId
source_workspace_id / sourceWorkspaceId
source="workspace_import"
```

最终：

```text
SkillOut
  id: str
  revision: int
  name: str
  description: str
  license: str | None
  compatibility: str | None
  metadata: dict[str, str]
  allowed_tools: list[str] alias allowedTools
  enabled: bool
  version: str | None
  content_sha256: str alias contentSha256
  validation_status, validation_errors
  resource_count, total_bytes
  created_at, updated_at
```

- 删除 `SkillImportIn/SkillImportOut`。
- `SkillUpdateIn.expectedRevision` 保持必填。
- name uniqueness 改为全局。

### 8.2 MCP

`McpServerOut` 删除 `workspace_id/workspaceId`；其余字段保持。

- slug uniqueness 改为全局。
- Keychain account 继续以 serverId + secretNameHash 标识，不含 workspace。

### 8.3 Chat

- `skillIds` 保持 `list[str]`，只标记显式激活。
- 若 skillId 已被当前会话禁用，返回 400 `skill_disabled_for_conversation`，不临时覆盖例外。
- MCP 不在 chat body 传 server IDs；Business 唯一构造过滤后的 snapshot。

## 9. AI extensions snapshot diff

旧 schema 直接废弃：

```text
AgentExtensionsSnapshotInternalIn.workspaceId
```

新 strict schema：

```python
class AgentExtensionsSnapshotInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[2] = Field(default=2, alias="schemaVersion")
    registry_revision: int = Field(alias="registryRevision", ge=1)
    snapshot_sha256: str = Field(alias="snapshotSha256")
    skills: list[SkillRuntimeInternalIn] = Field(repr=False)
    mcp_servers: list[McpServerRuntimeInternalIn] = Field(
        alias="mcpServers",
        repr=False,
    )
    degraded_reasons: list[ExtensionDegradedReasonInternalIn] = Field(
        default_factory=list,
        alias="degradedReasons",
    )
```

- snapshot hash 包含 registryRevision、过滤后 Skill/MCP IDs + revisions/hashes、显式 Skill IDs；不包含 workspace path 或 secret value。
- AI 不从 snapshot 推断 workspace；使用既有 Agent run workspaceId/workspacePath。
- 全局 registry 与会话例外变化后，新 run 获得新 snapshot；运行中 snapshot 不热替换。

### 9.1 分阶段 strict consumer 顺序

不得让 producer 先发送 schema v2 给旧 `extra="forbid"` AI。

1. Business G1 先停止真实 chat payload 的 `extensions` 注入，同时完成全局控制面与 v2 builder。
2. AI G3 实现 optional schema v2 strict consumer，旧无 extensions chat 继续。
3. Business G4 才激活 v2 snapshot，跑真实 Business→AI contract test。

- 不支持 v1/v2 双读，不用 `extra="ignore"`，不保留 workspace snapshot compat。

## 10. MCP 管理运行上下文

`McpServerRuntimeInternalIn` 保持全局配置，不含 workspaceId/path。

```python
class McpServerManagementInternalIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    server: McpServerRuntimeInternalIn = Field(repr=False)
    workspace_id: str | None = Field(default=None, alias="workspaceId")
    workspace_path: str | None = Field(
        default=None,
        alias="workspacePath",
        repr=False,
    )
```

- stdio 要求 workspaceId/path 同时存在；Business 从已有 workspace 事实解析 canonical realpath。
- HTTP 两字段均为 null；AI 使用全局 connection key。
- stdio AI connection key：`serverId + workspaceId + configRevision`。
- HTTP connection key：`serverId + configRevision`。
- probe/restart/capabilities query 发送 wrapper；connection DELETE 仅按 connection key/serverId 清理。
- workspacePath 不进入 config hash、snapshot hash、日志、SSE、响应或审计。

## 11. LocalStore schema 与破坏性 reset

新目录：

```text
<data_dir>/store/v1/extensions/
  manifest.json
  journal/
    pending/<operationId>.json
    archive/
  skills/
    index.json
    events.jsonl
    content/<skillId>/SKILL.md
    content/<skillId>/references/...
    content/<skillId>/assets/...
    content/<skillId>/scripts/...
  mcp/
    servers/index.json
    servers/events.jsonl
    runtime/index.json
    runtime/events.jsonl
```

### 11.1 manifest

```json
{
  "schemaVersion": 1,
  "registryRevision": 1,
  "createdAt": 0,
  "updatedAt": 0
}
```

- registryRevision 在任何 Skill/MCP desired state 变化后增加。
- runtime status 更新不增加 registryRevision。

### 11.2 indexes

- Skill record 不含 workspaceId/sourceWorkspaceId。
- MCP record 不含 workspaceId。
- cursor 不含 workspace scope。
- events 不记录 instructions、resource content、secret、完整 command/url query 或 MCP args/result。

### 11.3 Conversation metadata

```text
disabled_skill_ids: list[str] = []
disabled_mcp_server_ids: list[str] = []
extension_overrides_revision: int = 1
extension_overrides_updated_at: int
```

- 旧 conversation 缺字段按空列表/revision 1解释，不批量重写历史。

### 11.4 Legacy test data reset

明确删除：

```text
<data_dir>/store/v1/agent/skills/
<data_dir>/store/v1/agent/mcp/
```

- 不将旧 index/content/runtime/events 导入新目录。
- 不双写、不创建旧路由、不保留兼容读取。
- Business G1 在新 manifest 首次初始化的同一 store lock/journal 内执行一次 destructive reset：先根据旧 MCP index 枚举并删除旧 Keychain secret，再将上述两个精确目录原子改名到 pending-trash，提交新空 registry 后删除 trash。
- cleanup 失败则新 registry 初始化失败并返回 503 `extensions_reset_failed`，不得出现半新半旧状态。
- reset journal 恢复只完成“继续删除或恢复空 registry”，绝不恢复旧扩展内容。
- 测试和 Reviewer 必须使用隔离 data_dir 注入 legacy fixtures 验证清空。

### 11.5 原子性

- 复用 asyncio/fcntl lock、同目录临时文件、fsync、`os.replace` 与 journal。
- Skill content + index、MCP secret + index、conversation overrides 各自原子。
- 新 registry 是唯一事实源；AI runtime/status index 均可重建。

## 12. Frontend/Pinia diff

### 12.1 `extensions.ts`

删除：

- `workspaceId` state/token。
- `activateWorkspace()` 与 workspace change cancellation。
- Skill/MCP response 的 workspaceId 校验。
- `sourceWorkspaceId`、import types/actions。
- `/workspaces/{workspaceId}/...` URL 构造。

新增/保留：

- `activateGlobalRegistry(businessReady)`；只按 services readiness 与 generation 防旧响应。
- 全局 `/skills`、`/mcp-servers` CRUD。
- 独立 conversation override state：activeConversationId、disabled IDs、revision、loading/saving/error。
- workspace 切换不重新加载全局列表。
- conversation 切换只加载 override；失败时显示未知状态，不擅自假设空列表。

### 12.2 设置页

- 删除“当前工作区”和“从其他工作区导入”。
- 未绑定 workspace 时仍可创建/编辑 Skill、HTTP MCP、全局配置。
- stdio test/restart 需要当前 workspace runtime context；UI 将 current workspaceId 放入 `McpRuntimeContextIn`，不显示为所有权。
- 同一全局列表在任意 workspace 截图应一致。

### 12.3 Chat

- ChatComposer 扩展菜单默认所有全局 enabled 扩展开启。
- 用户关闭扩展时先 PUT conversation override，成功后更新 chip；失败不改变本地有效状态。
- 不把 disabled IDs 放进 chat request/localStorage。
- 关闭 MCP/Skill 不修改全局 enabled。
- 新会话/branch 默认空 override。

## 13. AI Runtime diff

- Skill catalog 不再按 workspaceId 分区；直接消费过滤后的 v2 snapshot。
- HTTP MCP 全局复用 connection；stdio MCP 按当前 run workspace 隔离连接。
- run 没有 workspace 时：Skill 和 HTTP MCP 正常；stdio MCP产生安全 degraded reason。
- tool audit 仍记录调用发生时的 workspaceId；这只是执行上下文。
- MCP permission tool name、ask/auto/yolo、destructive二次确认、secret/result脱敏保持。
- AI 不读 `<data_dir>/store/v1/extensions`，不保存 registry 副本。

## 14. 错误与降级

| HTTP/code | 语义 |
|---|---|
| 404 old workspace extension routes | 已删除，无兼容 shim |
| 400 `skill_disabled_for_conversation` | 显式 skillId 被当前会话关闭 |
| 400 `extension_override_invalid` | override 含不存在或类型错误 ID |
| 409 `extension_overrides_revision_conflict` | 多页面并发修改 |
| 409 `mcp_workspace_required` | stdio test/run 无 workspace runtime context |
| 503 `extensions_reset_failed` | legacy destructive reset 未完成 |
| 503 `mcp_runtime_unavailable` | 单 MCP runtime 不可用；聊天内降级 |

- 单 Skill/MCP 失败不阻断普通聊天和其他扩展。
- snapshot 整体构建失败：发送 safe degraded message，继续无扩展聊天，不裸 422/502。
- conversation override GET 失败时前端不得自动提交空列表覆盖服务端。

## 15. 实施顺序与暂停点

由于持久 Backender 线程一次只能承接一个子域，backend 实际串行；Fronter 可并行做契约驱动改造。

### Wave 1

- G1 `business_api`：停止旧 extensions 注入；实现 destructive reset、全局 LocalStore/OpenAPI/override/v2 builder。
- F1 `frontend`：全局 Pinia/设置页契约改造，API 未就绪时保持集成未就绪。

暂停点：G1 Reviewer 必须证明普通 workspace chat 不发送旧/新 extensions，因此无新增 422。

### Wave 2

- G2 `ai_orchestration`：实现 global v2 snapshot strict consumer、全局 Skill/HTTP MCP 与 per-workspace stdio runtime。
- Reviewer PASS。
- G3 `business_api`：激活 v2 snapshot、管理 runtime context、真实 Business→AI contract tests。
- Reviewer PASS。

### Wave 3

- F2 `frontend`：接通真实 global endpoints、conversation overrides 与 stdio runtime context。
- Reviewer 跨域/E2E。

## 16. 正式任务卡

### 013-G1 Global Extensions Control Plane

标题   : 破坏性重置 workspace 扩展并建立全局 Skills/MCP 控制面
影响域  : business_api
契约变更: 实现第 7、8、11 节；停止真实 chat payload 注入 extensions，暂不发送 v2
数据结构: 新建 `<data_dir>/store/v1/extensions/**`；删除 legacy `agent/skills`、`agent/mcp`；conversation 增加负向 override
依赖新增: 无；复用现有 YAML parser、LocalStore、Keychain
验收   :
- 旧 workspace 路由 404；全局 CRUD/list/cursor/name/slug uniqueness 正确
- SkillOut/McpServerOut 无 workspaceId；删除 import schema与路由
- legacy fixture 内容与 Keychain secret 被 destructive reset，未迁移到新 registry
- GET/PUT conversation overrides、revision conflict、陈旧 ID 过滤通过
- v2 `build_snapshot` 默认包含全部 global enabled/valid，按 conversation disabled IDs过滤
- 本卡结束时真实 chat payload 不含 extensions，旧 AI strict schema不出现422
- gate：`cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q`
- Reviewer：唯一事实源、reset journal、无双写/compat、无 secret、普通 chat 无 422
承接 Agent: backend（首行 `business_api`）

### 013-F1 Global Extensions UI Contract

标题   : 将 Extensions Pinia 与设置页改为全局注册表语义
影响域  : frontend
契约变更: 消费第 7、8、12 节；后端未就绪显示集成未就绪，不使用 mock
数据结构: 删除 workspace token/localStorage；新增 conversation override 内存状态
依赖新增: 无
验收   :
- 任意 workspace 展示同一列表；workspace 切换不重载 global registry
- 删除 workspace 文案、import UI/sourceWorkspaceId/workspaceId types
- 全局 CRUD 与设置状态完整；stdio test 明确使用当前 workspace作为运行上下文
- conversation toggle 生成 PUT override，但 API 未就绪时不假成功
- gate：`cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit`
- Reviewer：仅 renderer范围、无 workspace所有权残留、无 disabled IDs localStorage/chat副本
承接 Agent: frontend

### 013-G2 Global Extensions AI Consumer

标题   : 实现 schema v2 全局扩展 consumer 与 workspace-independent runtime
影响域  : ai_orchestration
契约变更: 实现第 9、10、13 节 strict internal schema；公开 OpenAPI不变
数据结构: 仅 run/connection内存；AI 不读 Business Store
依赖新增: 无新增；复用已锁 MCP SDK
验收   :
- `extensions=None` 兼容 G1 quiesce；v2 snapshot strict 接受，含 workspaceId的旧 snapshot严格拒绝
- Skills/HTTP MCP 不依赖 workspace；stdio 使用 run workspace canonical cwd
- stdio connection key隔离不同 workspace；无 workspace safe degraded
- global registry revision变化替换新 run，不热改已有 run
- secret/path/result不进日志/SSE/audit；权限语义不变
- gate：`cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q`
- gate：`cd apps/desktop && npm run build:services && npm run build:unpack`
- Reviewer：strict v2、无Business Store读取、stdio隔离、HTTP全局复用、无路径泄漏
承接 Agent: backend（首行 `ai_orchestration`）

### 013-G3 Global Snapshot Activation

标题   : 激活全局 v2 snapshot 与 MCP runtime context 并完成跨域契约测试
影响域  : business_api
契约变更: 真实 chat internal payload开始发送第9节v2 snapshot；MCP管理使用第10节wrapper
数据结构: 无新增；使用G1 registry与conversation overrides
依赖新增: 无
验收   :
- 每个新 run默认注入全部 global enabled/valid扩展，并准确应用conversation disabled IDs
- 显式 skillIds只标记激活，不能绕过disabled例外
- strict真实AI consumer接受v2且无422；不使用宽松Fake client
- stdio probe/test按public workspace runtime context解析realpath；HTTP无需workspace
- snapshot/management payload不进入公共SSE、日志、LocalStore或错误
- snapshot构建/AI不可用时降级普通聊天，不裸502
- gate：`cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q`
- contract gate：启动真实测试态AI，覆盖无workspace、workspace A/B、disabled overrides、stdio/HTTP MCP
- Reviewer：producer/consumer字段一致、默认全启用、负向例外、路径单一真源、无secret
承接 Agent: backend（首行 `business_api`）

### 013-F2 Global Extensions Integration

标题   : 接通全局扩展、会话临时关闭和统一设置体验
影响域  : frontend
契约变更: 不新增；严格消费G1/G3已PASS接口
数据结构: 页面刷新从global GET与conversation override GET重建
依赖新增: 无
验收   :
- workspace切换前后Skills/MCP列表、revision、enabled状态完全一致
- 会话关闭单个扩展后仅该会话失效；全局enabled不变；刷新恢复
- 新会话/branch默认全部启用
- stdio无workspace时正确提示，HTTP/Skills仍可用
- 写失败/409不改变本地有效状态，不自动重放
- gate：`cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit`
- Reviewer：状态单一真源、并发冲突、无workspace字段、无双源竞态
承接 Agent: frontend

## 17. 可直接派发消息

### 给 Uikana-Fronter

```text
标题   : 013-F1 将 MCP/Skills 前端改为全局注册表
影响域  : frontend
契约变更: 按 .context/plan/013-mcp-and-skills.md 第7、8、12节，移除workspace路由/字段/import UI；新增conversation extension overrides
数据结构: Pinia删除workspaceId token，新增global registry与conversation disabled IDs内存状态；禁止localStorage持久化业务状态
依赖新增: 无
验收   :
- 任意workspace显示同一Skills/MCP列表，切换workspace不重载全局列表
- 删除workspaceId/sourceWorkspaceId/import类型和文案
- stdio test仅把当前workspace作为运行上下文，不显示为所有权
- conversation关闭扩展必须await PUT成功；API未就绪不使用假数据
- cd apps/desktop && npm run lint && npm run typecheck && npm run test:unit
承接 Agent: frontend

当前先完成契约驱动UI与store；真实接通等待013-G3 Reviewer PASS。写入范围严格为apps/desktop/src/renderer/**。
```

### 给 Uikana-Backender：第一张

```text
business_api

标题   : 013-G1 破坏性重置workspace扩展并建立全局控制面
影响域  : business_api
契约变更: 删除/workspaces/{workspaceId}/skills、skills/import、/workspaces/{workspaceId}/mcp-servers；新增全局/skills、/mcp-servers和conversation extension-overrides；SkillOut/McpServerOut删除workspaceId
数据结构: 新建 `<data_dir>/store/v1/extensions`；原子删除 legacy `agent/skills` 与 `agent/mcp`，不迁移、不双写、不兼容读取
依赖新增: 无
验收   :
- 全局CRUD/cursor/唯一性、conversation override revision、legacy reset/Keychain清理通过
- build_snapshot按全局enabled/valid和conversation disabled IDs过滤
- 本卡不得向真实AI chat payload发送extensions，现有chat无新增422
- cd backend && uv run ruff check . && uv run black --check . && uv run mypy app && uv run pytest -q
承接 Agent: backend（business_api）

完成后先交Reviewer；PASS后再派013-G2 ai_orchestration，不得一条消息横跨子域。
```

### 给 Uikana-Backender：第二张（G1 PASS 后）

```text
ai_orchestration

标题   : 013-G2 实现全局extensions schema v2 consumer
影响域  : ai_orchestration
契约变更: AgentExtensionsSnapshotInternalIn删除workspaceId，增加schemaVersion=2、registryRevision；MCP management workspaceId/path仅为optional runtime context
数据结构: 仅run/connection内存，AI不读Business Store
依赖新增: 无
验收   :
- extensions=None正常；v2 strict通过；旧含workspaceId snapshot拒绝
- Skills/HTTP MCP全局可用，stdio按run workspace隔离cwd；无workspace安全降级
- cd ai_service && uv run ruff check . && uv run black --check . && uv run mypy . && uv run pytest -q
- cd apps/desktop && npm run build:services && npm run build:unpack
承接 Agent: backend（ai_orchestration）

完成后交Reviewer；PASS后再派013-G3 business_api激活卡。
```

## 18. 自动化与真实 E2E

### 18.1 Backend

- legacy workspace Skills/MCP fixtures 被删除，new registry为空。
- old routes 404；global routes OpenAPI无 workspaceId。
- global name/slug冲突、cursor、revision、secret补偿事务。
- conversation override default/PUT/409/stale IDs/new conversation/branch reset。
- snapshot默认全量、disabled过滤、explicit skill校验、degraded reasons。
- real strict AI v2 consumer contract，无422。

### 18.2 AI

- v2 strict schema、旧workspace field拒绝、None quiesce。
- Skills与HTTP MCP无workspace运行。
- stdio server在workspace A/B使用不同cwd与connection key。
- 无workspace时仅stdio degraded。
- ask/auto/yolo、destructive确认、secret/result/path脱敏回归。

### 18.3 Frontend

- global API URLs/types无workspaceId/sourceWorkspaceId/import。
- workspace快速切换不触发global reload或旧响应覆盖。
- conversation toggle await/409/失败/刷新恢复。
- Settings无workspace时仍可管理global Skill/HTTP MCP。

### 18.4 E2E

1. 在workspace A创建全局Skill和HTTP/stdio MCP。
2. 切换workspace B，列表与配置完全相同。
3. A/B聊天默认均可使用全部扩展；stdio cwd分别为A/B realpath。
4. 会话A关闭一个Skill/MCP，只影响该会话；会话B仍启用。
5. 刷新与完整重启后global registry、overrides、MCP状态恢复。
6. 新会话与branch默认全启用。
7. 无workspace会话可用Skill/HTTP MCP，stdio提示需要workspace。
8. 日志/SSE/OpenAPI/LocalStore无secret、绝对路径和旧workspace所有权字段。

## 19. Reviewer 重点

- 旧路径、旧路由、旧schema、旧Pinia workspace token是否完全移除。
- legacy数据是否只删除，绝无迁移/双写/compat shim。
- global registry与conversation override是否是唯一两层状态，chat body没有第三份disabled副本。
- AI snapshot是否无workspaceId，workspace只通过run/runtime context进入。
- stdio连接是否按workspace隔离，HTTP是否可全局复用。
- 删除/禁用扩展、Keychain secret和runtime cleanup是否一致。
- `extra="forbid"` producer/consumer更新顺序是否避免422。
- Reviewer只审不改；每张实现卡先完成自身gate。

## 20. 破坏性变更清单

- 删除三条workspace级collection/import路由。
- SkillOut/McpServerOut删除workspaceId；Skill删除sourceWorkspaceId/import语义。
- LocalStore根从`agent/skills|mcp`改为`extensions/skills|mcp`并清空旧数据。
- Global name/slug uniqueness替代workspace内唯一。
- Snapshot schema升级为v2并删除workspaceId，不兼容v1。
- Frontend store/settings删除workspace ownership与workspace切换加载。
- 新增conversation负向override；新会话/branch默认空。
- MCP management workspaceId仅为stdio runtime context，不是CRUD归属。

## 21. Decision Log

| 日期 | 决策 | 理由 |
|---|---|---|
| 2026-07-21 | Skills/MCP使用全局注册表 | 用户明确要求任意workspace共享同一配置 |
| 2026-07-21 | 默认全部enabled扩展进入每个run | 简化心智模型，global enabled是唯一默认 |
| 2026-07-21 | 会话例外使用持久负向disabled IDs | 满足临时关闭且不复制配置 |
| 2026-07-21 | 不增加单次消息override | 避免第三状态源与发送竞态 |
| 2026-07-21 | branch不继承临时例外 | 新会话恢复global默认，符合“临时”语义 |
| 2026-07-21 | 旧workspace数据直接reset | 用户确认均为测试数据，不迁移/双写/兼容 |
| 2026-07-21 | workspace只保留stdio运行边界 | 文件/cwd安全需要，但不构成扩展所有权 |
| 2026-07-21 | 先quiesce producer，再升级strict consumer，最后激活v2 | 防止extra=forbid导致全局422 |

## 22. 完成定义

- G1、F1、G2、G3、F2各自gate与Reviewer PASS。
- OpenAPI/schema/frontend全仓无MCP/Skill workspace ownership残留。
- legacy测试数据和旧Keychain secret被原子删除，新registry为空起步。
- 默认全局注入、conversation disabled例外、无workspace stdio降级E2E通过。
- Business/AI完整重启后registry/overrides恢复，runtime状态不假connected。
- 无PostgreSQL回流、无secret/绝对路径泄漏、无Proma代码/资产污染。
- shell无需修改。
