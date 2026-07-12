# Uikana Business API

Uikana 的 Python 业务 API。聊天历史由本服务管理，并持久化到 PostgreSQL。

## 本地环境变量配置

后端启动时会自动读取 `backend/.env` 和系统环境变量。可以复制示例文件后填入本机配置：

```bash
cp .env.example .env
```

支持的配置项：

- `UIKANA_API_KEY`：模型 API Key。Keychain 中没有保存值时会自动使用它。
- `UIKANA_BASE_URL`：默认模型服务地址。
- `UIKANA_MODEL`：默认模型名称。
- `UIKANA_TEMPERATURE`：默认温度。
- `UIKANA_AVAILABLE_MODELS`：逗号分隔的模型列表。

前端仍可在 Settings 里保存配置；保存后的本地设置会覆盖 `.env` 中的默认模型配置。API Key 优先级为：本次请求传入 > Keychain 保存值 > `UIKANA_API_KEY`。

## 本地运行

开发桌面端模型列表和聊天时，需要先启动 PostgreSQL，再同时启动业务 API(8000)和 AI 编排服务(8001)。推荐在 `backend/` 目录使用：

```bash
uv sync
docker compose up -d postgres
uv run uikana-dev-services
```

服务启动后可访问：

- 业务 API：`http://127.0.0.1:8000`
- AI 编排服务：`http://127.0.0.1:8001`
- PostgreSQL：`postgresql+asyncpg://uikana:uikana@127.0.0.1:5432/uikana`

也可以分别启动两个服务：

```bash
uv sync
docker compose up -d postgres
uv run uvicorn app.main:app --reload --port 8000
```

```bash
cd ../ai_service
uv sync
uv run uvicorn main:app --host 127.0.0.1 --port 8001
```

服务启动后可访问：

- 健康检查：`GET http://127.0.0.1:8000/api/v1/system/health`
- OpenAPI：`GET http://127.0.0.1:8000/openapi.json`
- 接口文档：`GET http://127.0.0.1:8000/docs`

## 质量检查

```bash
uv run ruff check .
uv run black --check .
uv run mypy .
uv run pytest -q
```
