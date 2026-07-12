# 001 Settings / Models / Chat Stream 迁移任务卡

标题    : 将模型配置、模型列表与流式聊天迁到 Python 后端
影响域   : [frontend, business_api, ai_orchestration]
契约变更 :
  - OpenAPI 新增 `GET /api/v1/settings`
  - OpenAPI 新增 `PUT /api/v1/settings`
  - OpenAPI 新增 `POST /api/v1/models/list`
  - OpenAPI 新增 `POST /api/v1/chat/stream`
  - SSE 事件序列: `message` -> `delta*` -> `done | error | abort`
  - window.api 本轮不新增。旧 settings / llm IPC 迁移验证完成前暂保留。
数据结构 :
  - 本轮不引入 PostgreSQL schema。
  - 非敏感设置暂存 macOS Application Support JSON。
  - API Key 通过 macOS Keychain 保存,不返回前端。
依赖新增 :
  - `langchain-openai`: AI 编排层使用 ChatOpenAI 适配 OpenAI-compatible 服务。
  - `langchain-core`: 类型与消息结构。
验收    :
  - `GET /api/v1/settings` 不返回明文 API Key,只返回 `hasApiKey`。
  - `PUT /api/v1/settings` 可保存 Base URL / model / temperature / availableModels。
  - `POST /api/v1/models/list` 使用后端保存或请求传入的 Key 获取模型列表。
  - `POST /api/v1/chat/stream` 返回 JSON payload 的 SSE。
  - 前端 Settings 不再调用 `window.api.settings` / `window.api.llm.listModels`。
  - 前端 Chat 不再调用 `window.api.llm.chatStream` 发起模型请求。
承接 Agent: backend(business_api + ai_orchestration), frontend

## 决策记录

- 第一版不直接引入 PostgreSQL,避免在 Demo 迁移中同时引入数据库运维复杂度。
- API Key 不落项目文件、不进 Git;macOS 优先走 Keychain,符合桌面 App 的本地安全预期。
- AI 编排代码独立放在 `ai_service/`,业务 API 只调用 AI 层封装,不在路由里直接写 LangChain。
- 旧 IPC 本轮先保留,等 HTTP/SSE 链路验证完成后再按迁移原则删除。
