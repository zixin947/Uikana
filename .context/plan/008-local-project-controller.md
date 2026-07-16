# 008 本地项目统一控制器

## 理解摘要

- 在仓库根目录提供一个简单入口，统一控制 Business API、AI Service 与 Electron 开发端。
- 命令行支持 `start`、`stop`、`restart`、`status`、`logs` 和 `toggle`。
- macOS 用户可双击 `Uikana.command`：项目完整运行时停止，否则清理残留后启动。
- PID 与日志只保存在仓库本地 `.uikana/`，不进入 Git，也不成为业务事实源。
- 只管理由本控制器启动的进程组；端口被未知进程占用时明确报错，不按端口盲目杀进程。
- 本功能仅用于当前本地开发环境，不替代未来 DMG 中 Electron 的正式服务托管。

## 假设与非功能要求

- 单机只运行一套 Uikana 开发实例。
- 启动应在 30 秒内完成健康检查；失败时清理本次新启动的进程。
- 停止时先发送 `TERM`，最多等待 8 秒，再对本项目进程组发送 `KILL`。
- Backend 继续复用 `uv run uikana-dev-services`，Electron 继续复用 `npm run dev`。
- 日志每次启动重新创建，避免本地日志无限增长。
- 不设置登录自启，不修改 macOS TCC、签名、公证或 DMG 配置。

## 方案比较

1. **根目录 zsh 控制器 + 双击 `.command`（采用）**：依赖最少，符合 macOS 开发环境，容易直接排障。
2. Python 进程管理器：跨平台和测试能力更强，但会增加新的运行入口和维护面。
3. npm/Makefile 拼接：实现短，但难以可靠管理 Uvicorn、Electron 及其子进程树。

## 最终设计

- `./uikana <command>` 是唯一控制器。
- 每个顶层服务通过独立 POSIX session/process group 启动，PID 文件保存进程组 ID。
- Backend 组包含 `uikana-dev-services`、Business API 与 AI Service；Desktop 组包含 electron-vite、Electron 与 helper。
- `start` 先确认端口未被未知进程占用，启动 Backend 并等待 8000/8001，再启动 Electron 并等待 5173。
- `stop` 按 Desktop → Backend 顺序关闭整个进程组。
- `status` 同时报告进程与 HTTP 健康状态；`logs` 查看本次启动日志。
- `Uikana.command` 调用 `toggle`，结束后展示状态并等待用户按回车关闭窗口。

## 决策日志

- 决定使用进程组而非递归查找子 PID：避免父进程退出后 Uvicorn/Electron 子进程变成孤儿。
- 决定未知端口占用时拒绝启动：避免误杀其他开发项目。
- 决定 PID/日志写入 `.uikana/`：与业务 JSON/JSONL Store 完全分离。
- 决定保留现有 Backend 与 Electron 启动命令：不制造第三套服务实现。
