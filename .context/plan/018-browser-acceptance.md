# 018 内置浏览器实现与验收

日期：2026-12-01。基线：`bab6cba`。本次未提交、推送或打包。

## 已交付

- Icon Rail 的「浏览器」已接入 Electron `WebContentsView`，提供多标签、地址栏、前进/后退、刷新/停止、真实页面标题与加载状态、错误重试、系统浏览器打开。
- 支持省略协议的域名输入、本机地址，以及标签新建/选择/关闭。每窗口最多 32 个标签；关闭标签显式释放 WebContents。
- 页面视图跟随实际 DOM 容器尺寸，按 Electron zoomFactor 转换并裁剪。窗口缩放或应用 Renderer 重载后，旧 epoch/sequence 的区域更新无效。
- 切换聊天/其他页面、设置、命令面板、窄窗口侧栏和可见菜单/浮层会隐藏原生网页。关闭后恢复当前标签。网页焦点下仍可使用应用快捷键。
- 设置中心的浏览器条目已替换成真实功能说明和入口，原 C 类占位移除；其余占位和既有业务调用保持原状。
- 网页运行在独立持久化 session，sandbox/contextIsolation 开启，Node/webview/应用 Preload 不注入。HTTP/HTTPS 之外的导航、重定向和弹窗被限制。应用保留端口 8000/8001 在网页 session 的网络层禁止访问（所有主机名，含子资源/WS）。

## 文件与契约

| 范围 | 文件 | 内容 |
| --- | --- | --- |
| 主进程 | `apps/desktop/src/main/browser.ts` | 标签、导航、IPC 来源校验、可见区域与生命周期 |
| 原生装配 | `apps/desktop/src/main/browserHost.ts`、`index.ts` | WebContentsView/session 创建、网络/权限边界、窗口注册 |
| Preload | `apps/desktop/src/preload/browserTypes.ts`、`index.ts`、`index.d.ts` | `window.api.browser.*` 类型与 `browser:*` 通道 |
| Renderer | `stores/browser.ts`、`components/browser/*`、`App.vue` | Pinia 快照、浏览器工作区、遮挡协调与入口 |
| 设置占位 | `SettingsPanel.vue`、`IntegrationPage.vue`、`integrationPages.ts` | 将 browser 从 C 类提升为真实宿主能力 |
| 验收 | `src/main/browser.test.mjs`、`browser.integration.ts`、`stores/browser.test.mjs`、`scripts/test-browser.mjs` | 单测和独立 Electron 验收 |

新增胶水契约已在 main/preload/type 三处同步。没有修改 HTTP/SSE、业务存储或 AI 编排契约，没有新增依赖。浏览器属于 shell 能力，业务仍走原 HTTP/SSE。

## 实际门禁

在 `apps/desktop` 执行：

| 命令 | 结果 |
| --- | --- |
| `npm run build` | 通过，内部完整执行 `npm run typecheck`（node/web 均通过），主进程/Preload/Renderer 构建通过 |
| `npm run lint` | 通过，ESLint 0 error / 0 warning |
| `node --experimental-strip-types --test src/renderer/src/stores/*.test.mjs src/main/*.test.mjs` | 49 passed / 0 failed；保留原 015/016 store 验收 |
| `UIKANA_BROWSER_TEST_OUTPUT=/tmp/uikana-browser-018 npm run test:browser` | 真实 Electron 11 项通过，输出 `BROWSER_E2E_PASS` 且同轮 evidence.complete=true |
| `git diff --check` | 通过 |

测试启动器不会把进程正常退出本身当作成功：还必须核对本轮 profile 对应的完整验收回执。

## 真实 Electron 验收范围

使用实际生产构建的 Renderer、实际 Preload、实际 BrowserHost/WebContentsView。本地 HTTP 页面实际执行 JavaScript；业务 API 和服务状态仅在测试 session 内替换为 fixture。所有配置和网站数据写入临时 profile。

1. 真实界面与桥接初始化，空标签不覆盖应用区域。
2. 本地 HTTP 页面/JavaScript 实际运行，远程页面无 `window.api`、`process`、`require`。
3. 网页请求受保护端口被网络层取消，独立 loopback HTTP 服务的接收次数为零。测试没有请求现有业务服务。
4. 页面链接、后退、前进使用真实 Chromium 历史。
5. 多标签切换与关闭；关闭的 WebContents 已销毁。
6. 设置、命令面板、网页焦点 Cmd/Ctrl+K、切换聊天均隐藏原生视图，关闭后恢复。
7. 760px 窗口下侧栏抽屉让位，1.25 倍缩放下 native bounds 与 DOM 区域一致。
8. 应用 Renderer 重载后保留原生标签和 WebContents 身份，重新同步可见区域。
9. 危险地址拒绝；页面到 file 的跳转被阻止；安全 target=_blank 进入受管标签。
10. 慢页面停止，HTTP 到 file 的重定向不能加载。
11. 主窗口销毁后全部网页 WebContents 退出。

真实关闭测试曾发现 closed 回调内访问已销毁 BrowserWindow.webContents 的错误；已修复并加入单测。导航用例会等待真实按钮就绪，不依赖主进程事件与 Renderer DOM 同步到达。

## 证据与边界

日志和截图位于 `/tmp/uikana-browser-018/`：`build.log`、`lint.log`、`tests.log`、`e2e.log`、`evidence.json`，以及 `01-browser-empty.png`、`02-browser-page-web-0.png`、`03-settings-over-browser.png`、`04-command-over-browser.png`、`05-browser-compact*.png`。

Electron 的主窗口 capturePage 不包含原生网页子层，因此分别保存主应用与网页视图截图，未拼接冒充单张原生截图。遮挡验收同时断言实际 native view 的可见性。

- 下载管理、设备权限和全应用重启后的标签恢复未纳入本次；权限/下载请求会提示使用系统浏览器，网页本身保持可用。
- 独立 session 使用持久分区；未执行第三方账户登录、支付或跨站 SSO 验收。未在 Windows/Linux 机器运行本轮 Electron 测试。
- 测试可见既有 CSP 拒绝内联字体提示；未改变原 CSP。npm 的旧镜像配置警告也保留，不影响门禁退出码。
- 用户论文及其脚本未修改。未调用模型服务、未读取或更改真实会话内容/知识索引。
- 主进程和 Preload 有新增内容，使用时需重启 Electron 加载本轮构建。

参考仅限交互行为；独立实现依据 [Electron WebContentsView 文档](https://www.electronjs.org/docs/latest/api/web-contents-view)、[WebContents 文档](https://www.electronjs.org/docs/latest/api/web-contents) 和 [安全指南](https://www.electronjs.org/docs/latest/tutorial/security)。没有搬运 Proma 源码或资产。
