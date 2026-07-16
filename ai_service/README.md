# Uikana AI Service

仅供 Uikana Business API 在本机回环地址调用的 AI 编排服务。服务本身无状态，不读取业务数据库，也不保存 API Key。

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
