# 018 内置浏览器

用户通过前端协调会话授权接入真实浏览器。基线为 bab6cba。实现范围覆盖 Electron main/preload 和 Vue renderer，沿用现有四层架构。浏览器属于系统宿主能力。

## 用户可见行为

- Icon Rail 浏览器入口打开独立工作区，提供多标签、地址栏、前进/后退、刷新/停止、新建/关闭/切换标签、真实标题、加载状态和错误重试。
- HTTP/HTTPS 页面由 WebContentsView 实际加载。空标签提供地址输入入口。域名可省略协议，本机地址使用 HTTP，普通域名补全 HTTPS。
- 使用独立持久化 Chromium 会话保存网站登录状态。应用会话正文和模型密钥继续由原业务服务负责。
- 切换页面、打开设置、命令面板、侧栏抽屉、审批或浮层时，网页视图让位。关闭浮层后按照当前 DOM 可视区域恢复。
- 运行事实驱动加载指示，无估算百分比。外部打开通过系统默认浏览器。

## 胶水契约

规范类型放在 preload/browserTypes.ts，并由 preload/index.d.ts 的 UikanaAPI.browser 引用。index.ts 实现全部包装。

| 通道 | 参数 | 结果 |
| --- | --- | --- |
| browser:get-state | 无 | BrowserSnapshot |
| browser:create-tab | 可选 url | BrowserActionOut |
| browser:select-tab / close-tab | tabId | BrowserActionOut |
| browser:navigate | tabId, url | BrowserActionOut |
| browser:back / forward / reload / stop / open-external | tabId | BrowserActionOut |
| browser:set-surface | epoch, sequence, visible, bounds | BrowserActionOut |
| browser:state-changed | 主进程推送 | BrowserSnapshot |
| browser:shortcut | 主进程推送 | 应用快捷键或地址栏聚焦 |

Snapshot 含主进程单调 revision、renderer epoch、标签元数据和 activeTabId。surface 更新带 epoch 和单调 sequence，旧 renderer 或迟到布局更新不能重新显示原生页面。Main 始终校验调用者为绑定应用窗口的顶层 Renderer。每个窗口拥有独立标签集合。

## 宿主边界

远程页面启用 sandbox/contextIsolation，关闭 Node、webview 与 preload 注入。导航、重定向、弹出标签及外部打开共同校验 http/https。拒绝 URL 内嵌用户名密码。设备权限及下载等未提供相应产品入口的能力以提示反馈，保留当前网页。独立网页 session 阻止所有指向应用保留端口 8000/8001 的请求（包含不同域名、IP 别名、子资源及 WebSocket），保护现有本地业务接口。标签上限为 32，防止网页弹窗耗尽进程资源。

Renderer 发送浏览区域坐标，Main 结合 zoomFactor 转换为 DIP 并裁剪到内容区域。窗口 resize、应用 Renderer 主文档导航、进程异常及关闭使可见区域失效。标签关闭与窗口关闭显式清理 WebContents，保留无关服务生命周期。

遮挡协调以 activePage、设置/搜索/侧栏状态及真实可见 modal/popover 共同计算。网页获得焦点时，必要的应用快捷键转交主 Renderer。网页侧无法调用 window.api。

## 验收

- 主进程单测覆盖 URL/重定向、IPC sender、标签生命周期、旧 epoch/sequence、bounds 裁剪、错误/停止及清理。
- Pinia 测试覆盖状态版本、订阅清理、迟到响应与未接宿主状态。
- 真实 Electron 使用临时 profile 与本地 HTTP fixture 验证页面 JS、导航历史、跨标签、显示/隐藏、重载和销毁，检查远程页面无 Node/window.api。
- 实际 Renderer 入口验证设置/命令面板/切页时原生视图让位。
- npm run typecheck、npm run lint、前端/主进程测试、npm run build、git diff --check。

参考为 Proma 的用户可见标签和导航行为。实现依据 Electron 官方 WebContentsView/WebContents 文档与本地 39.8.10 类型定义独立编写。
