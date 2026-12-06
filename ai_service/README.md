# Uikana AI Service

仅供 Uikana Business API 在本机回环地址调用的本地知识检索服务，负责知识源解析、向量索引（Chroma）和检索。Agent 运行由 Kernel 承担，不在本服务内。服务不读取业务 store，也不保存 API Key。

## 本地运行

```bash
uv sync
uv run uvicorn main:app --host 127.0.0.1 --port 8001 --no-access-log
```

不要将该服务监听到公网地址。

## 质量检查

```bash
uv run ruff check .
uv run black --check .
uv run mypy .
uv run pytest -q
```
