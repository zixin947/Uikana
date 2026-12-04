# 020 前端体验验收

日期：2026-12-02。范围为 renderer 模块一、二、三，保留 017 / 018 / 019 工作树。未提交、推送或打包。

## 已交付

| 原有体验 | 本轮体验 | 实现与边界 |
| --- | --- | --- |
| 仅输入开头的 `/` Skill 选择 | 光标位置的 `@` 文件/目录、`/` Skill、`#` MCP 工具联想 | 原工作区搜索、Skill 列表和 MCP capabilities；上下键、Enter、Esc、IME 保护；引用可移除 |
| 全局单份草稿与单附件 | 按会话保存文字、引用、多个原生文本附件和文本快照 | 原生选择迟到结果仍绑定原会话；预算拒绝恢复；换工作区清理旧路径引用；删除会话清理草稿 |
| 外部粘贴/拖拽缺少反馈 | 多文本文件/文件夹导入、图片本地预览、读取与超限提示 | 文本单文件 100KB、总计 256KB、20 文件；文件夹深度/条目有界；图片尚无上传契约，明确阻止静默漏发 |
| 工具过程分散、历史命令占用消息流 | 按 run 收拢执行步骤，完成后默认折叠 | 仅显示实际服务端时间/步数；文件步骤跳转改动，命令跳转终端；Thinking 记录可展开 |
| 审批依赖鼠标、普通消息中展示附件内部格式 | 审批焦点圈定、原有二次确认保持；文本附件折叠卡片 | Tab/Enter 使用真实决定接口，默认聚焦拒绝；未改变权限与 Agent Loop 语义 |
| 消息导航浮层占用较宽区域 | 左侧细刻度、轮次摘要、平滑定位与顶部/底部入口 | 长列表按可用高度抽样；尊重减少动态效果偏好；流式更新不强制拉走用户阅读位置 |
| 默认写入一条 Demo 欢迎消息 | 空会话欢迎页与工作区/快捷输入入口 | 新建会话不再伪造助手历史；既有历史保留 |
| 代码块只有复制、媒体无法放大 | 代码折行、图片/Mermaid 放大与缩放 | 保留 Markdown HTML 禁用与 Mermaid strict；浅色高亮补齐 |
| Diff 为前后两段文本 | 行号、增删高亮、统计、定位与原有单项/批量接受拒绝撤销 | 保留 revision/SHA 冲突检查；大差异有界整段降级，不伪造精确最小差异 |
| 文件树无上下文菜单、切会话展开状态丢失 | 右键路径复制/引用/新建/重命名/刷新/删除与目录记忆 | 使用既有 CRUD；菜单键盘可操作；切入文件改动主动刷新记录 |
| 预览只能引用整文件 | 可引用代码选区；图片解码错误可见；PDF/Office 加载态更细 | 原有代码高亮、行号、图片缩放/原图、PDF 翻页、Office 幻灯片及固定并排继续复用 |
| 终端没有查找 | 输出搜索、高亮、前后定位 | 原有复制日志、后台角标、停止与安全重跑保留；底栏在有限高度内保持可见 |

## 实际门禁

均在 `apps/desktop` 执行：

| 命令 | 结果 |
| --- | --- |
| `npm run build` | 通过，包含 node/web typecheck 与生产打包构建 |
| `npm run lint -- --max-warnings=0` | 0 error / 0 warning |
| `node --experimental-strip-types --test src/renderer/src/stores/*.test.mjs src/main/*.test.mjs` | 62 passed / 0 failed；新增 9 项；原 015/016 真实 store 场景保持通过 |
| `npm run test:browser` | 15 项真实 Electron / WebContentsView 验收通过 |
| `node src/renderer/qa/run-experience.mjs` | 10 组真实生产 Renderer + Preload 窗口验收通过 |
| `git diff --check` | 通过 |

新增窗口验收覆盖：欢迎页、@ / / / # 键盘联想、草稿切换恢复、IME/长输入、文本与图片粘贴、真实请求 payload、文件菜单与展开记忆、Diff 冲突与接受/撤销、终端搜索、代码折行/Mermaid 放大、真实 SSE 审批与键盘拒绝、900px 浅色布局。

原生窗口测试需顺序执行：并行运行曾出现 macOS 截图表面争用；最终顺序运行两套均通过。审批键盘测试发送完整 keyDown/char/keyUp，验证了真实按钮默认行为。

## 证据

- `/tmp/uikana-experience-020/evidence.json`：`complete: true`，10 项；同目录含 `01-context-suggestions.png`、`02-file-context-menu.png`、`03-line-diff.png`、`04-terminal-search.png`、`05-mermaid-lightbox.png`、`06-approval-keyboard.png`、`06-light-compact.png`。
- `/tmp/uikana-browser-020/evidence.json`：`complete: true`，15 项。
- `/tmp/uikana-020-unit.log`、`/tmp/uikana-020-build.log`。
- 已通过原生 CUA 刷新实际 Uikana 开发窗口，确认新输入区、细消息标尺、Thinking 折叠、工作区文件栏和暗色一体化顶栏正常显示。刷新前 AI health 无 active run/job，8000/8001/5180 均返回 200。

## 验证边界

- 图片目前只在当前窗口内预览，不能发送给模型；不保存到重启后的草稿。完整二进制上传需后续 shell/business/模型多模态契约。此限制已同步主线程并在界面明确显示。
- 外部文本快照通过现有消息正文传递；UI 折叠为附件卡片，未新增后端 schema。原生路径附件继续走 attachmentIds。
- 工作区文件夹内部拖拽是真实路径引用；外部文件夹通过浏览器 FileSystemEntry 有界读取文本。自动化验证使用隔离数据，未使用真实用户文件做写入/删除或真实系统拖放。
- UI 验收中的 HTTP、模型和审批响应为专用 fixture；不代表真实付费供应商或真实后端写入验收。实际开发窗口只刷新和观察，未发模型请求。
- 保留既有 npm 镜像配置提示、Node 模块类型提示及内联字体 CSP 提示；它们不属于 ESLint warning，也未通过放宽安全策略消除。
- 本轮没有改 Python、Main、Preload 契约，没有新增依赖；当前 git 中的这些路径差异属于保留的 018/019。
