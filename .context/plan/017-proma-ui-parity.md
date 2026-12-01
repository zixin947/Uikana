# 017 前端工作台改造

## 授权与范围

2026-12-01 用户通过前端协调会话授权 Major 完成架构分析及前端改造，明确由 Major 直接执行。实现范围为 `apps/desktop/src/renderer/**`，本计划和验收记录保存在 `.context/plan/`。起点为 `951eb01` 的当前工作树。015/016 未提交的 Python 和契约改动另有工作范围。

参考版本为本机 Proma `86d9dfb5`。参考输入是公开截图、用户可见行为、页面清单和组件职责。代码依据 Uikana 既有实现与通用 Vue/CSS 模式独立编写。UI 采用 Uikana 名称、Lucide 图标、系统字体和自行设计的语义变量。

## 第一阶段结论与实际截图校准

2026-12-01 用户补充的实际界面截图为最终视觉依据。图中为深灰黑工作台，依次排列常驻窄图标栏、项目与会话侧栏、主对话区、右文件面板。旧仓库说明图的浅色方案由本段校准替代。

默认采用深色主题，支持浅色与跟随系统。最左图标栏始终保留，顶部提供项目侧栏折叠，中部连接任务、日程、文档、知识库、历史、扩展和浏览器，底部放服务状态、设置与账户。第二栏顶部为新建任务和搜索，中部按项目分组并提供本地项目标识及新任务按钮，底部为归档入口。

顶部会话标签改为可选界面偏好，默认隐藏。用户消息右对齐并使用高对比气泡，助手正文直接排版。执行耗时和步骤仅来自既有 Agent Loop 实际状态。Composer 左侧为少量工具图标，模型与发送在右侧。右面板提供文件/文件改动及项目文件/会话文件两级切换，文件拖入输入框沿用原工作区引用动作。

Uikana 已有 29 个 Vue 组件、16 个 TypeScript 文件、10 份 store 测试、2 份样式。Pinia 中 chat 是会话与流式主状态，services 管理服务状态，settings 管理模型设置，workspaceFiles 管理工作区读写与预览，fileChanges 管理文件决定，terminalJobs 管理命令任务，permissionAudit 管理规则和审计，rag 管理知识库，extensions 和 toolSettingsRequests 管理扩展和安装请求，contextCompression/agentLoop 为严格协议归一化。以上业务逻辑继续作为真实数据来源。

现有布局实测覆盖 14 组视口。主要缺陷包括窄窗文件树遮挡操作、设置层级过低、新建目录表单被隐藏、上下文菜单越界、输入区工具换成多行、空会话输入区离底、终端占高、预览断点突变、Diff 容器过窄、图片原图比例错误、设置导航折行。对应改造全部纳入验收。

## 能力映射

| 页面或能力 | 类别 | Uikana 接线或新 UI |
| --- | --- | --- |
| 会话新建、切换、改名、删除、目录组织 | A | chat store 现有 actions，保留运行中删除确认 |
| Chat 与 Agent 对话 | A/C | 当前聊天运行入口完整接线。独立纯 Chat 无工具后端模式尚无契约，模式选择明确显示接入状态 |
| 计划、目标、停止、审批、恢复、上下文压缩 | A | 015/016 chat 与 agentLoop 状态，保留证据门与迟到响应保护 |
| 文件树、搜索、引用、预览、编辑、新建和删除 | A | workspaceFiles 现有 API 和版本校验 |
| Thinking、工具活动、文件 Diff、接受/拒绝/撤销 | A | ChatMessage、CommandActivityCard、FileChangeReview 原动作 |
| Terminal 任务列表、输出、停止、重启 | A | terminalJobs 原 HTTP/SSE；交互式 PTY 输入列入 C |
| 模型、RAG、权限审计、MCP/Skills、更新 | A | settings/rag/permissionAudit/extensions 与既有 updater 胶水 |
| 主题、导航、会话标签、局部搜索、快捷键、布局宽度 | B | 新 UI 偏好 store，localStorage 仅 UI 偏好 |
| 输入区溢出菜单、文件拖入引用、预览标签、分隔条 | B | 原动作的新增交互入口，拖放带类型及上下文校验 |
| 多文件并排预览 | B | 显示层维护打开项，复用现有只读预览 API，编辑只作用于活动文件 |
| 机器人及远程连接 | C | 飞书、钉钉、Slack、微信配置页，状态与表单明确待接入 |
| Obsidian/Vault、浏览器、日历与自动化 | C | 完整导航、页头、分类、空态、配置表单和本地交互，提交入口说明缺少服务 |
| 提示词管理、代理、存储迁移、语音、视觉转发 | C | 对应设置页结构及状态，敏感值不落本地存储 |
| 账户订阅、开放 API、用量明细、外部渠道 | C | 对应页面与空列表，后台未接入时不生成虚假账户/金额/日志 |
| Git、交互式终端、系统级快捷键 | C | 页面/入口说明服务边界，保持现有任务终端可用 |

C 类页面按最新指令一并交付完整视觉结构、表单/列表、空态和反馈。表单草稿限内存，进入页面可操作选项、切换标签、查看配置说明。需要后端的保存/连接操作显示“待接入后端”，结果不混入 A 类真实数据。

## 自主实现结构

- `stores/interface.ts` 管理主题、应用视图、侧栏/工作区/终端尺寸、设置页选择等 UI 偏好。初始化和注销由 App 负责。
- `lib/interfacePreferences.ts` 管理偏好解析、尺寸约束和快捷键匹配等纯函数。
- `components/layout/ResizeHandle.vue` 提供指针捕获、取消清理、方向键和复位。
- `components/layout/SessionTabs.vue` 消费真实会话，通过原 action 切换，不维护第二份会话正文。
- `components/layout/CommandPalette.vue` 提供本地会话及命令搜索，搜索范围如实展示。
- `components/settings/AppearancePanel.vue`、`ShortcutPanel.vue` 处理已就绪前端功能。
- `components/integrations/IntegrationPage.vue` 与页面定义描述 C 类页面，页面自己的草稿状态与真实业务隔离。
- 现有视图与 Store 各自保留职责，业务 HTTP/SSE、审批和文件决定沿用原路径。

## 分批里程碑与门禁

每批运行 `npm run typecheck:web`、`npm run lint` 和 `node --experimental-strip-types --test src/renderer/src/stores/*.test.mjs`。新增纯逻辑用真实输入输出断言。最后执行 build 与隔离浏览器验收。测试失败先修复再进入后续批次。

| 批次 | 文件范围 | 交付行为 | 依赖与验收 |
| --- | --- | --- | --- |
| M1 | App、assets、interface store、ResizeHandle | 语义主题、稳定全高布局、响应式侧栏壳、浅深色切换、尺寸记忆 | 基础门禁，空会话输入区贴底、窄窗和服务恢复 |
| M2 | AppSidebar、SessionTabs、CommandPalette | 搜索、工作区/会话层级、会话标签、紧凑栏、应用导航 | M1，改名/创建可达，切会话保留既有中止规则 |
| M3 | ChatView、chat 组件 | 简洁消息排版、状态/工具折叠、容器内 Diff、自适应 Composer、可靠浮层 | M1/M2，原权限和压缩入口可用，IME 与发送/停止回归 |
| M4 | workspace/terminal 组件与 UI 状态 | 文件引用拖放、预览标签/并排、分隔条、正确图片比例、终端高度 | M3，窄窗返回/关闭可达，跨工作区引用失效 |
| M5 | settings/rag/扩展/审计、IntegrationPage、快捷键 | 设置中心左导航、所有 A 页接线、B 页可用、C 页完整结构和状态 | M1/M2，敏感字段不写 UI 偏好，焦点及 Escape 回归 |
| M6 | 新增纯逻辑测试、必要缺陷修复 | 全量门禁、构建、真实 Renderer 交互和截图 | M1–M5，记录原生 OS、真实模型等验证边界 |

## 契约与数据

本轮使用既有业务接口和 window.api 方法。新 UI 事件限 Renderer 内部。主题、尺寸和可选标签栏等偏好使用 v2 本地键，带默认值和有界解析，坏数据恢复默认。会话与文件内容不复制到持久 UI 偏好。后端能力欠缺用 C 类页面承接，后续新增 HTTP 契约另立任务。

多标签是导航视图，切换仍通过 chat 原 action。已有流终止、审批、文件决定、恢复票据、版本检查和 SSE 归一化行为为回归重点。现有测试的安全断言保持其含义。

## 验收记录

- M1–M6 及用户实际截图校准已完成。
- 类型检查、Lint、19 项前端测试、构建和 diff 检查通过。
- 具体界面路径与验证边界见 [017 验收记录](017-ui-acceptance.md)。
