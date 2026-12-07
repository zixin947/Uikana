# Uikana 内核

Uikana 通过 ACP 使用此目录的 Go 内核。上游版本、提交及版权列在 [第三方声明](../THIRD_PARTY_NOTICES)，完整 MIT 许可见 [LICENSE](LICENSE)。模块路径为 `uikana/kernel`，可执行程序为 `uikana-kernel`。

内核包含 CLI、运行时资源和内嵌帮助。桌面端仅向当前会话提供用户授权的工作区及附加目录，并通过业务 API 转发模型和知识库请求。

## 构建

安装 Go 1.26 或更新版本。首次构建需要 Go 模块缓存或网络访问，依赖版本与完整性由 `go.mod` 和 `go.sum` 固定。

```sh
cd apps/desktop
npm run build:kernel
npm run build:kernel -- --arch x64
```

开发启动在可执行文件缺失或源码变化时按需构建。产物位于 `apps/desktop/resources/kernel/darwin-<arch>/uikana-kernel`，macOS 打包会附带对应架构的内核、许可证与第三方声明。Intel 安装包还需要对应架构的 Python 服务组件。
