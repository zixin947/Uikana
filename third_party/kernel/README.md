# Kernel CLI 源码

- 上游为 [uikana-maintainers/uikana-kernel](https://github.com/uikana/kernel)。
- 固定标签为 [`studio-v2.61.0`](https://github.com/uikana/kernel/releases/tag/studio-v2.61.0)，提交为 [`cd20bb50be3b1eac5fad0648373a158c35767ae4`](https://github.com/uikana/kernel/commit/cd20bb50be3b1eac5fad0648373a158c35767ae4)。
- [MIT LICENSE](LICENSE) 来自同一提交。

目录包含 `cmd/kernel`、`internal` 下由 CLI 依赖的 Go 源码和运行时资源，以及原始 `go.mod`、`go.sum`。通过 `go list -deps` 得到上游 CLI 发布目标的编译输入。CLI 的内置帮助依赖上游 `docs/embed.go` 引用的 Markdown 语料，这些文件放在 `internal/tools/productdocs/content`，`productdocs` 的导入路径随之调整。

Uikana 在 ACP 恢复时把当前转录上的会话授权加载到新的控制器，改动位于 [service.go](internal/frontend/acp/service.go)。使用缺少此补丁的官方备用二进制时，跨进程恢复可能会再次询问这类授权。

Uikana 用 --workspace-only 与 --workspace-attachments 的组合向 ACP 提供用户已选择的 Obsidian Vault。写根仅合并本轮目录，禁止通过项目配置追加根目录。该模式也约束原生文件读取与搜索。未启用 Vault 的回合继续使用原有启动参数。

## macOS 构建

安装 Go 1.26 或更高版本和项目所需的 Python 环境。首次构建在模块缓存为空时需要访问 Go 模块代理及校验服务，依赖版本和校验值来自上游模块文件。模块缓存齐备后可以离线编译。

`./uikana start`、`npm run dev` 和 `npm run build:mac` 会在启动或打包前按需编译。也可以在 `apps/desktop` 手动运行以下命令。

```sh
npm run build:kernel
npm run build:kernel -- --arch x64
```

默认目标取当前 Electron 开发所用的 Node 架构。Go 的 `darwin/amd64` 对应 Electron 的 `darwin-x64` 资源目录。完整 Intel 安装包仍需要对应架构的 Python 服务组件。构建脚本注入版本 `v2.61.0` 和上游提交。缺少 Go 时使用相同版本的官方发行包，下载脚本会校验 SHA-256。也可以通过 `npm run setup:kernel -- --archive /path/to/archive.tar.gz` 手动使用已下载的发行包。

## Go 依赖管理

Go 依赖通过模块缓存复用。用当前 CLI 源码在临时目录执行 `go mod vendor`，生成了 3,904 个文件，共 157,078,340 字节（149.80 MiB）。考虑到首次联网下载后可以离线复用，这批依赖保留在 Go 缓存中。
