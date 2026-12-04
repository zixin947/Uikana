# 019 窗口顶部验收记录

日期：2026-12-02。在既有 017 界面与未提交的 018 浏览器改动上增量实施；未提交、推送或打包。

## 已完成

- macOS 主窗口采用 `hiddenInset`，保留原生红黄绿按钮，位置为 `{x:16,y:16}`。工作台内容延伸到窗口顶部，移除独立浅色原生标题栏。
- 原生窗口背景跟随应用深色、浅色及系统主题；新增 `window:get-chrome-state`、`window:set-theme`、`window:chrome-state-changed`，在 Main、Preload、类型声明三处同步，带可信顶层 Renderer 来源校验。
- 左侧交通灯区预留 44px，Icon Rail 折叠按钮与项目操作行排在其下。侧栏隐藏时，中间顶栏继续避让交通灯。
- 会话、文件、浏览器与文件预览标签栏统一 44px 尺度；聊天操作改为保留标题提示与无障碍名称的紧凑图标，文件主标签改为低对比圆角选中态。
- 窗口空白栏头使用 drag；按钮、标签、输入框、菜单、可调整分隔条使用 no-drag。模态面板开启时禁用底层拖拽区。
- 右侧文件栏折叠入口固定在顶栏位置，不再落到整栏中间。
- 018 的 WebContentsView 仍按照真实 DOM 坐标和 zoomFactor 同步，没有增加标题栏固定偏移。

## 门禁

在 `apps/desktop` 执行：

| 命令 | 结果 |
| --- | --- |
| `npm run build` | 通过，含 `typecheck:node`、`typecheck:web` 及三端构建 |
| `npm run lint` | 通过，ESLint 0 error / 0 warning |
| `node --experimental-strip-types --test src/renderer/src/stores/*.test.mjs src/main/*.test.mjs` | 53 passed / 0 failed |
| `UIKANA_BROWSER_TEST_OUTPUT=/tmp/uikana-window-019 npm run test:browser` | 15 项真实 Electron 验收通过，complete=true |
| `git diff --check` | 通过 |

真实 Electron 用例使用生产窗口选项和 WindowChromeController；新增验证内容为原生交通灯位置、内容顶边与窗口顶边一致、44px 栏头对齐、CSS drag/no-drag、深/浅/系统主题同步、左右侧栏折叠后的顶部避让与点击恢复。原 018 的全部 11 项导航、隔离、遮挡、缩放、重载及销毁验收保留。

## 实机核对

确认没有运行中的 Agent run/job 后，已正常退出并重启开发窗口及其托管服务，沿用 `backend/.data` 和 Renderer 5180 端口。Renderer、Business API 和 AI Service 均返回 HTTP 200。

使用 CUA 查看实际开发窗口，截图中原生交通灯直接位于深色工作台上，顶部无浅色条带。执行了顶部空白拖拽、顶栏模型设置按钮点击和 Escape 关闭，应用操作正常。最后刷新 Renderer，确认右侧折叠入口已位于顶部。

程序化截图位于 `/tmp/uikana-window-019/`：

- `00-window-chrome-dark.png`
- `00-window-chrome-light.png`
- `00-window-chrome-collapsed.png`
- 浏览器与弹窗截图沿用 018 的编号。

`capturePage` 不包含原生交通灯/网页子层；交通灯的自动化断言来自原生 API，实机完整外观来自本线程 CUA 截图，未合成伪装。日志为同目录的 `build.log`、`lint.log`、`tests.log`、`e2e.log`、`evidence.json`。

## 范围与剩余边界

没有修改业务 HTTP/SSE、Python 服务、模型配置、会话内容或用户文档；无新依赖。实际 UI 核对只进行了窗口和面板操作，没有发起模型调用或文件写入。

全屏状态广播与清理有单测；未逐项测试跨显示器 DPI、macOS Spaces 动画或 Windows/Linux 实机标题栏。既有 npm 配置和 CSP 字体提示保留。
