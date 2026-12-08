# 027 桌面能力分批交付

主目录的 `main` 为开发基线，每批独立验收、提交和回传。桌面交互沿用 Uikana 的设计系统。验证用独立 Electron profile、数据目录、监听端口和临时工作区。

## 批次与契约

### 丙批补充契约

- 会话创建请求与会话响应新增可选或带默认值的 `mode`。缺省及历史会话保持 `agent`，纯对话保存为 `chat`。沿用会话、模型、历史、流式消息及停止接口，无 Electron IPC 和依赖变更。
- 纯对话没有项目归属。服务端根据持久会话决定执行模式，只从该会话提取历史。模型侧工具表为空，内核禁用工作区上下文、扩展和自定义命令。

| 批次 | 交付 | 涉及层 | 新增接口或数据 |
|---|---|---|---|
| A | 23 隐藏七类入口及各远程平台子入口。8 查看、搜索、恢复归档会话和项目 | Renderer | 在已有 `uikana.conversation-preferences.v1` 增加项目归档 ID。保留旧会话归档、置顶和收藏，恢复项目时按原有的会话级归档状态显示。保留项目及会话正文、目录绑定和运行状态。 |
| B | 1 系统、直连、手动代理与连接检查 | Renderer、Business API、Electron、内核、检索服务 | 增加网络设置与探测入口。业务外联请求、模型列表和流、检索外联、内核及扩展按同一代理选择。Electron 提供系统代理解析，子进程接收标准代理变量，程序管理的传输可按 URL 解析系统规则。内部本机服务始终直连。手动模式先支持 HTTP/HTTPS 代理。第三方可执行文件需支持代理变量或自己的代理协议。 |
| C | 2 独立的纯对话模式，使用同一模型配置和流式消息能力 | Renderer、Business API、内核 | 会话新增可选 `mode`，旧记录默认为 Agent。复用现有聊天 HTTP/SSE，服务端根据持久化模式进入内核的无工具运行路径，隔离 Chat 会话列表、工作目录、扩展、提示和历史。 |
| D | 3、E 可操作的内置终端，Agent 命令与命令任务的日志、停止、重跑 | Renderer、Business API、Electron、内核 | 用户的 PTY 与 Agent 的受控命令在同一面板分开标识。绑定已有授权工作目录，输出带序号并支持有界回放。复用内核 PTY，业务层记录任务生命周期，Electron 只暴露受限终端会话与输入、尺寸、关闭。 |
| E | 4 Todo、输入区引用和 Agent 创建更新；5 日程双向同步。先提醒事项，后日历，独立验证 | Renderer、Business API、Electron、内核 | 新增 Todo CRUD 和两类同步设置、映射、冲突状态。复用日程 API，EventKit 只同步明确选中的列表或日历。用已同步版本比较双方变化，保留无法自动合并的冲突。Agent 使用按会话授权的结构化操作。 |
| F | 7、B、C 子会话并行探索、嵌套委派、定向指引和续跑 | Renderer、Business API、内核 | 复用内核子会话能力，扩展父子关系、独立快照、结果显式引用、定向 steer 与 resume。子树共用父级预算和取消，权限只能继承或收窄。 |
| G | 9、11 供应商分流、三种账号登录、会话和模型用量 | Renderer、Business API、Electron、内核 | 新增渠道、路由规则、OAuth 会话与用量查询。提供商凭据保存在 Keychain 或环境变量。使用支持第三方客户端的 OAuth 注册或官方登录入口。用量按服务商回传和运行 ID 去重，显式区分缺失数据。 |
| H | 17、18、19、20、21 首次引导、快速任务、全局唤起、会话标签、Dock 角标和截图附件 | Renderer、Business API、Electron | 新增本机引导、快捷键、打开标签和已读状态。快速任务复用会话创建，截图经用户预览与选择后进入现有附件上传。用 IPC 注册、释放快捷键和读回实际状态。 |
| I | 22、A、D 任务自动工作树、跨项目团队合并、单独项目验收 | Renderer、Business API、Electron、内核 | 新增工作树和团队的项目授权记录、与项目主分支的变更比较、验收命令与结果、显式合并确认。用内核已有 Git 工作树能力，验收结果绑定被测版本，应用改动前核对基线与冲突。 |
| J | F Agent 安装 Uikana 扩展 | Renderer、Business API、内核 | 复用已有扩展安装器、审批和全局注册，新增运行内安装结果与权限回传。记录来源、目标版本与批准范围，直到实际注册才返回成功。 |

癸批沿用本轮授权的本机 MCP 和现有审批接口，新增 `install_uikana_skill`、`install_uikana_mcp`。Skill 接受当前工作区相对路径或公开 HTTPS 直链，先校验并固定包内容，审批展示来源、版本与 SHA-256。MCP 支持无凭据的 HTTP 配置，注册和连接测试是两个独立动作。需要可执行程序或密钥的 MCP 继续在设置中配置。批准仅对这次安装有效，计划、纯对话和只读模式停用安装。注册表落盘并读回后发送 `message/kernel_extension_installed` 刷新扩展列表，下次回合加载新增扩展。公开路由、IPC 和数据格式沿用现有契约。

## 依赖与系统权限

- A–C、F–J 暂沿用现有依赖。D 暂定锁定 `@xterm/xterm@6.0.0` 渲染终端与 `@xterm/addon-fit@0.11.0` 跟随面板尺寸。PTY 先复用内核已有的 `github.com/creack/pty v1.1.24` 和平台实现。 [终端版本](https://github.com/xtermjs/xterm.js/releases) · [Addon Fit](https://www.npmjs.com/package/@xterm/addon-fit)
- E 使用 macOS EventKit，复用系统框架并在构建中编译 Swift 桥接。提醒事项和日历分别向用户请求完整访问，双向同步需要读取并更新。测试只选测试列表和日历。 [EventKit 权限](https://developer.apple.com/documentation/technotes/tn3153-adopting-api-changes-for-eventkit-in-ios-macos-and-watchos)
- H 快捷键使用 Electron 原生注册，普通组合键先按实际注册结果处理，部分媒体键可能要求辅助功能。窗口或屏幕截取按系统要求提示屏幕录制，Dock 角标读取应用状态。 [快捷键](https://www.electronjs.org/docs/latest/api/global-shortcut) · [屏幕捕获](https://www.electronjs.org/docs/latest/api/desktop-capturer)
- G 在该批开工前逐家确认官方客户端注册、授权和模型 API 可用性。账号确认、设备码和用户授权由用户完成。

## 实施与验收

- OpenAPI、SSE 和 `window.api` 保持向后兼容。每个涉及接口的批次先列精确 diff。新增系统胶水同步 Main、Preload 和 `index.d.ts`。持久化采用原有 LocalStore 或相应 Renderer 用户偏好。
- 桌面以单用户本地工作为基线。列表和事件流按批读取，流、日志和子任务设置可追踪上限，网络探测用短超时。设置变更、并发操作和失败时保留已确认状态，用户授权以界面和实际运行结果为准。
- 每批跑桌面 typecheck、lint、单测、浏览器 E2E 与 Business API 全量 pytest。内核或检索变更补相应测试。真实 Electron 通过真实 Business API 和当前配置的 `deepseek-v4.1-flash` 验收并截图。系统能力要实际触发并核对原生状态。
- 每批回传提交 SHA、逐项实机证据、接口和依赖变更、待用户操作及未验证项。系统授权或账号缺失时，将该场景标为待验并继续独立工作。

## B 批代理契约

- 新增 `GET/PUT /api/v1/network/proxy`，类型为 `{ mode: system|direct|manual, address, bypass }`。保存到 `store/v1/network/proxy.json`，老数据默认系统模式。手动档填带端口的 HTTP(S) URL，直连例外用逗号分隔，回环地址始终直连。
- 新增 `POST /api/v1/network/proxy/check`，接收尚未保存的候选设置，以当前模型的模型列表端点做无凭据连接检查，返回 `{ reachable, proxied, status, elapsedMs }`。成功表示收到 HTTP 响应，状态码单独展示。
- Electron 给随应用启动的 Business API 提供带会话令牌的本机系统代理解析，内核的 HTTP 请求复用同一解析。单独启动服务时使用系统与进程代理配置。MCP HTTP/SSE 传输继续限制跨来源重定向。
- 模型转发、模型列表、Embedding、扩展探测和下载共用代理策略，Embedding 内部配置增加可选的 `proxyUrl`。非 HTTP 子进程使用代理环境变量，任意程序可否采用代理取决于它自身的网络库。
- 本批新增依赖为零。公开 SSE 和 `window.api` 保持原契约。新出站请求使用已保存设置，正在执行的子进程继续使用启动时的网络环境。

## 丁批终端契约

- `window.api.terminal` 新增 `start`、`read`、`write`、`resize`、`close`、`rerun`。传入会话标识，Electron 通过 Business API 读取已授权的工作目录。终端绑定窗口和工作目录，关闭时回收 PTY；输出按序号读取并设回放上限。
- Agent 命令记录继续消费已有步骤与 SSE，`AgentRunOut` 增加 `commandJobs`。新增单命令停止与实时后台命令日志，分别调用内核回合内的工具取消和后台任务控制；保留真实终态与退出状态。
- 重跑由用户显式确认，在仍然绑定原目录的独立用户终端执行，保留原 Agent 工具记录。依赖锁定为上述两个终端前端包，无用户数据迁移。

## 戊批待办与日程契约

- 新增 `GET/POST /api/v1/todos`、`PUT/DELETE /api/v1/todos/{id}`，存于 `store/v1/todos/items.json`。Agent 使用当前回合授权查询及新增、更新待办，计划模式不可写。输入框沿用文本引用草稿发送所选待办。
- Electron 的 `window.api.organizer.status/authorize/bind/sync` 接入 EventKit。提醒事项和日历分别授权，只同步用户选定的系统列表或日历。日程需指定应用分组，日期窗口为最近 30 天至未来 365 天。
- 桥接通过私有回环接口提交系统快照并回传写入结果。同步关联、冲突和批次记录在 `store/v1/organizer`。两端同时修改时提示冲突，保留两端数据。仅在两端版本仍匹配且系统项目仍位于绑定目标时传播应用侧删除。
- Swift 桥接使用系统 EventKit，不加第三方依赖。重复日程、系统列表迁移后的失配项保留原状。授权、选定专用列表或日历后才做系统写入验收。 [EventKit 权限](https://developer.apple.com/documentation/eventkit/ekauthorizationstatus)

## 己批子会话契约

- `GET/POST /api/v1/conversations/{id}/children` 列出与创建直接子会话。会话响应新增可选 `parentId`、`depth`、`readOnly`。子会话使用独立历史与内核会话，支持同一子会话追加、停止和重新打开。用户点击引用后，选定的结果进入父会话草稿。
- 子会话继承授权工作区和限制，创建时可再收紧为只读。工作区变化、祖先失效或权限收紧时重新校验。内核工具委派和持久会话共享深度上限 2。活动任务树最多 4 个回合，共用 48 次模型调用、15 分钟和父回合取消。
- 复用原聊天流与停止接口。新增 `POST /api/v1/conversations/{id}/children/{child_id}/steer` 校验父子和活动回合归属后转发。无 IPC 和依赖变更。

## 庚批模型渠道与用量

- `GET/POST /api/v1/models/channels` 与 `PUT/DELETE /api/v1/models/channels/{id}` 管理 Chat Completions 和无状态 Responses 渠道。`PUT /api/v1/models/routes` 分别给 Agent 和纯对话选渠道。没有规则时使用原模型配置。已开始的回合持有独立配置。默认密钥只复用于同一端点，独立渠道使用钥匙串或 `UIKANA_CHANNEL_*` 专用环境变量。
- `GET /api/v1/models/usage` 接受 1 至 31 天窗口和可选 `conversationId`。每次实际出站请求记录到每日 JSONL，归入固定渠道、会话和模型。供应商未返回用量时累加未报告次数。统计不读取正文或密钥。
- `GET /api/v1/models/accounts` 读取授权状态，`POST/DELETE /api/v1/models/accounts/{chatgpt|copilot}` 发起、取消或退出。ChatGPT 使用官方本地授权、PKCE、签名校验，订阅推理使用官方 Responses 端点。凭据进入钥匙串。`PyJWT[crypto]` 从现有锁文件中的版本提升为直接依赖，避免自行实现签名校验。 [ChatGPT 授权](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- GitHub 设备授权需要已登记且启用设备流的 OAuth 应用。`UIKANA_COPILOT_CLIENT_ID` 可配置，账号授权和 Copilot 订阅推理适配分别显示。xAI 支持 API Key 渠道，其账号 OAuth 需要官方合作伙伴权限。 [GitHub 授权](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps#device-flow) · [xAI OAuth](https://docs.grok.com/build/agents-window/security/oauth-applications)

## 辛批桌面快捷入口

- 新配置实例显示模型引导，可稍后处理或从快捷键设置重开。快速任务复用会话、历史和流接口。`POST /api/v1/conversations` 新增默认 true 的 `activate`，快速任务传 false 保留原活动会话，选择工作文件夹时使用已绑定的当前目录。
- `window.api.desktop` 新增 `state`、`saveShortcut`、`onQuickTask`、`countUnread`、`sources`、`capture`。全局快捷键注册并读回真实系统状态，默认关闭。任务结束、查看会话和标为已读会同步 Dock。会话标签页保留打开顺序和关闭状态。
- 截图先选来源并预览，用户确认后进入目标会话的图片附件草稿。截图只读且留在本机，随消息发送前可移除。采用 Electron 原生接口，外部窗口和屏幕遵循 macOS 屏幕录制权限。无新增依赖。 [快捷键](https://www.electronjs.org/docs/latest/api/global-shortcut) · [屏幕捕获](https://www.electronjs.org/docs/latest/api/desktop-capturer)

## 壬批项目工作树与验收

- `GET/POST /api/v1/project-teams` 管理任务和最多四个已授权的本地项目。启动时为每个项目基于本地 `main` 创建独立 Git 工作树和 Agent 会话，可并行发起任务。会话归属原项目，工作目录绑定到单独的检出目录。
- `/api/v1/project-teams/projects` 和 `/by-conversation/{id}` 提供项目选择及右侧面板关联。`/worktrees/{id}` 查看与当前本地 `main` 的改动，其 `/check` 运行用户填写的验收命令并记录实际退出码及提交 SHA，`/merge` 按已经验收的工作树提交复核，并要求该提交已包含项目当前的本地 `main`。合入只接受用户确认的快进更新。支持各项目独立合入，不跨仓库回滚已成功的提交。 [工作树](https://git-scm.com/docs/git-worktree) · [快进合并](https://git-scm.com/docs/git-merge)
- Git 面板支持由应用登记的链接工作树，外部未登记的工作树仍无法通过面板更改。终端沿用受控工作目录接口。验收命令使用内核原有系统沙箱，只写工作树与临时目录，禁止联网，沙箱不可用时退出。任务和验收存入新的项目 JSON 文件，无迁移和新增依赖。
- `POST /api/v1/project-teams/worktrees/{id}/update` 接收 `{ action: start|finish|abort, revision }`，把项目当前的本地 `main` 并入工作树。`/worktrees/{id}` 用 `behind`、`updating`、`conflicts` 返回落后提交数和冲突状态。更新前需提交改动，冲突保留在工作树中处理，完成后产生新版本并重新验收。放弃更新回到更新前的提交。项目自带合并程序时在终端处理。
- `DELETE /api/v1/project-teams/worktrees/{id}` 删除检出目录、原仓库中对应的工作树元数据和登记，会话记录保留。Agent 回合运行中拒绝删除。有未提交改动、未被任何本地分支包含的提交，或无法确认状态时返回 `worktree_discard_required`，用户再次确认后以 `?discard=true` 删除。创建中断的任务在列表中显示为失败，残留内容同样经确认后删除。
