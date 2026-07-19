# 012-1 Embedded Chroma Spike 报告

## 结论

**PASS**：`chromadb==1.5.9` 的 embedded `PersistentClient` 在 macOS arm64
开发环境、PyInstaller onedir sidecar 和 `build:unpack` 的 `.app` Resources
副本中均完成写入、查询、独立进程重启查询、损坏识别、隔离和重建。

本结论只放行 embedded Chroma 技术路线，不实现 012-3。Intel 只验证 wheel
可获得性，未在 Intel 机器上运行。可选本地 Embedding runtime 尚未满足双架构
证据，因此 capabilities 的 `supportedLocalModels` 保持空数组。

## Capabilities 实验桩

内部接口：`GET /internal/v1/rag/capabilities`

```json
{
  "available": true,
  "vectorStore": "chroma_embedded",
  "supportedSourceTypes": ["text", "markdown", "code", "pdf", "docx"],
  "supportedLocalModels": [],
  "maxFiles": 50000,
  "maxChunks": 500000,
  "checkpointVersion": "uikana-rag-spike-v1"
}
```

该接口不改变公共 OpenAPI 或 chat SSE。实验数据只写临时
`<data_dir>/rag/v1/chroma`，不读取或写入 `<data_dir>/store/v1`。

## 开发态证据

实验使用显式三维向量，不下载模型，也不把正文存入 Chroma。每个动作运行在
独立 Python 进程中：

1. `write` 创建 generation 和 collection，添加两条无正文向量记录。
2. `query` 在新进程打开同一路径，稳定命中预期 ID。
3. `corrupt` 人工破坏 generation 的 SQLite 文件。
4. 后续 `query` 返回 `rag_generation_corrupted` 和中文安全信息。
5. `recover` 将整个损坏 generation 移入 `quarantine`，从受控源向量重建。
6. 再次在新进程 `query` 成功，旧损坏结果不会返回。

聚焦测试命令：

```text
.venv/bin/pytest -q tests/test_rag_spike.py
```

测试同时验证不可用 data directory 映射为 `rag_index_unavailable`，输出不含
API key、正文或绝对路径，Business Store sentinel 保持不变。

## PyInstaller 与 build:unpack 证据

构建使用 PyInstaller 6.16.0、Python 3.12.6、macOS arm64。Chroma 通过配置
字符串加载 `RustBindingsAPI` 与 `Posthog`，需在 AI 代码中显式静态引用；首次
打包实验准确发现并修复了该 hidden-import 缺口。

以下两个实际副本均完成与开发态相同的六步实验，动作之间均退出进程：

- `build/services/dist/darwin-arm64/ai_service/uikana-ai-service`
- `dist/mac-arm64/Uikana.app/Contents/Resources/services/arm64/ai_service/uikana-ai-service`

最终 `.app` 副本的逐步结果为：`write`、首次 `query`、`corrupt`、
`recover` 和最终 `query` 均返回 `rag_spike_ok`；损坏后的 `query` 返回
`rag_generation_corrupted` 和冻结中文消息，退出码为 2。最终 packaging 使用
已安装且版本匹配的 Electron 39.8.10 runtime，通过
`electron-builder --dir --config.electronDist=./node_modules/electron/dist`
完成，未下载或替换 Electron。

最终可执行文件和 `chromadb_rust_bindings.abi3.so` 都是 Mach-O arm64。当前
`build:unpack` 产物只有 ad-hoc 签名，无 Team ID；正式 DMG 仍必须使用
Developer ID Application 完成 hardened runtime 签名、公证，并复跑 Chroma
写入与重启验收。

## 体积

| 项目 | 实测磁盘占用 |
|---|---:|
| 引入 Chroma 前 AI onedir 基线 | 约 45 MiB |
| 引入 Chroma 后 AI onedir | 130.9 MiB |
| `.app` Resources 内 AI onedir | 140.7 MiB |
| `.app` Resources 内 AI 主可执行文件 | 约 17 MiB |
| 对构建目录的增量 | 约 85.9 MiB |
| 打包后的 Chroma Rust binding | 49.2 MiB |
| 打包后的 gRPC native binding | 17.8 MiB |

Chroma 的依赖闭包明显增加 DMG 体积。012-3 不应再引入 PyTorch 级别的大型
runtime，正式发布前还需在签名产物上复测压缩后 DMG 增量。

## 依赖、许可与架构

| 候选 | 本轮版本/约束 | 许可 | macOS wheel/体积 | 012-1 判断 |
|---|---|---|---|---|
| Chroma | 1.5.9（已锁） | Apache-2.0 | arm64 21.7 MB；x86_64 22.6 MB | PASS |
| pathspec | `>=0.12,<1` 候选 | MPL-2.0 | 0.12.1 pure Python，约 32 KB | 012-3 可锁 0.12.1 |
| pypdf | 6.14.2 候选 | BSD-3-Clause | pure Python | PDF 首选候选 |
| python-docx | 1.2.0 候选 | MIT | pure Python，253 KB | DOCX 首选候选 |
| watchfiles | 1.2.0 候选 | MIT | arm64/x86_64 native wheel，约 0.4 MB | watcher 首选候选 |
| fastembed | 0.8.0 候选 | 元数据标记不一致，需法务复核 | 依赖 ONNX Runtime | 暂不放行 |
| ONNX Runtime | 1.27.0（Chroma 传递依赖） | MIT | macOS CPython 3.12 仅 arm64，18.4 MB | 不满足 Intel |
| sentence-transformers | 5.6.0 替代项 | Apache-2.0 | pure Python 壳，依赖大型 PyTorch | 体积风险高 |

来源：

- [Chroma PyPI](https://pypi.org/project/chromadb/)
- [pathspec PyPI](https://pypi.org/project/pathspec/0.12.1/)
- [pypdf PyPI](https://pypi.org/project/pypdf/)
- [python-docx PyPI](https://pypi.org/project/python-docx/)
- [watchfiles PyPI](https://pypi.org/project/watchfiles/)
- [fastembed PyPI](https://pypi.org/project/fastembed/)
- [ONNX Runtime PyPI](https://pypi.org/project/onnxruntime/)
- [sentence-transformers PyPI](https://pypi.org/project/sentence-transformers/)

`uv.lock` 同时记录 Chroma arm64/x86_64、gRPC universal2、mmh3
arm64/x86_64/universal2、NumPy arm64/x86_64 wheel。Intel 构建仍必须在真实
x86_64 runner 执行 `build:services`、`build:unpack` 和重启实验，不能由 wheel
存在性替代。

## 单进程 owner 风险

Chroma 是 AI Service 独占的可重建派生索引。本 spike 不证明多个 AI 进程可
安全并发拥有同一 generation；SQLite 与 Rust segment 文件存在锁竞争和部分写
风险。012-3 必须保持单 AI owner、单写队列，Business 只做任务事实与重启对账，
不得直接打开 Chroma。异常退出后先验证 generation，再决定继续、隔离或重建。

## Reviewer 重点

1. `rag_spike.py` 的两个显式 Chroma 动态实现引用不可被误删。
2. 正式运行路径只能由 AI Service 拥有 `<data_dir>/rag/v1`，不得读取 Business
   Store。
3. corruption 检测必须先于 query；损坏代次整体隔离后才能重建。
4. `supportedLocalModels=[]` 是有意的：本轮没有通过 Intel 本地 Embedding
   runtime 门禁。
5. 正式签名/公证和 Intel 实机仍是后续发布门禁，不应被本次 arm64 PASS 混淆。
