# 019 窗口顶部与栏头统一

根据用户提供的 Proma 和 Uikana 实机截图独立调整：macOS 标题栏融入深灰工作台，保留原生交通灯；左侧交通灯上沿区域为 44px，折叠按钮和项目操作行排在其下。中间会话、右侧文件及浏览器标签栏统一采用 44px 高度、紧凑图标与轻分割线。仅参考视觉和交互，不搬运 Proma 源码或资产。

## 决策与边界

- macOS 使用 `hiddenInset` 和 `{x:16,y:16}` 原生交通灯，窗口背景跟随应用深/浅/系统主题。其他平台保留原生窗口控制。
- 左侧交通灯预留区与空白栏头可拖动；按钮、输入、标签、菜单、可调整分隔条明确 `no-drag`。原生窗口圆角负责外轮廓，工作区左上角使用轻圆角接入侧栏。
- 项目侧栏隐藏时，中间顶栏额外避让交通灯；全屏状态通知 Renderer 去除非必要顶部留白。
- `window.api.windowChrome` 提供 `getState`、`setTheme` 和 `onStateChanged`，只允许可信主窗口顶层 Renderer。Main、Preload、类型声明同步。Preload 额外公开只读 platform 字段供首次布局使用。
- 不改变业务 HTTP/SSE、权限、会话持久化、原 015/016 行为；018 浏览器继续以实际 DOM 区域计算 native bounds，不手工叠加标题栏偏移。

## 验收

`npm run build`（含完整 typecheck）、`npm run lint`、现有 Renderer/Main 测试、`npm run test:browser` 和 `git diff --check`。真实 Electron fixture 使用生产窗口选项与主题控制，验证交通灯位置、内容顶边、深浅主题、顶栏高度、交互 no-drag、侧栏折叠避让和浏览器区域无偏移，保留所有 018 导航/遮挡/清理用例。

参考文档：[Electron 自定义标题栏](https://www.electronjs.org/docs/latest/tutorial/custom-title-bar)、[窗口交互](https://www.electronjs.org/docs/latest/tutorial/custom-window-interactions)、[主题同步](https://www.electronjs.org/docs/latest/tutorial/dark-mode)。
