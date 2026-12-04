from typing import Any

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail


class FileChangeApiError(ApiError):
    """文件变更 API 使用冻结的 details 错误字段。"""


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(FileChangeApiError)
    async def handle_file_change_api_error(
        _request: Request, error: FileChangeApiError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            content={
                "code": error.code,
                "message": error.message,
                "details": error.detail,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation_error(
        request: Request, error: RequestValidationError
    ) -> JSONResponse:
        if (
            request.url.path == "/api/v1/attachments"
            and isinstance(error.body, dict)
            and "content" in error.body
        ):
            return JSONResponse(
                status_code=422,
                content={
                    "code": "invalid_attachment",
                    "message": "附件来源参数无效。",
                    "detail": None,
                },
            )
        if (
            request.url.path == "/api/v1/chat/stream"
            and isinstance(error.body, dict)
            and "sourceInput" in error.body
        ):
            return JSONResponse(
                status_code=422,
                content={
                    "code": "agent_input_invalid",
                    "message": "聊天请求来源参数无效。",
                    "detail": None,
                },
            )
        if request.url.path.startswith(
            "/api/v1/agent-runs/"
        ) and request.url.path.endswith("/inputs"):
            return JSONResponse(
                status_code=422,
                content={
                    "code": "agent_input_invalid",
                    "message": "运行补充参数无效。",
                    "detail": None,
                },
            )
        if "/mcp-servers" in request.url.path and any(
            item.get("loc", ())[:1] == ("body",) for item in error.errors()
        ):
            return JSONResponse(
                status_code=400,
                content={
                    "code": "mcp_config_invalid",
                    "message": "MCP 配置请求无效。",
                    "detail": None,
                },
            )
        if request.method == "PATCH" and "/file-changes" in request.url.path:
            return JSONResponse(
                status_code=422,
                content={
                    "code": "invalid_file_change_decision",
                    "message": "文件变更决策请求无效。",
                    "details": None,
                },
            )
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(ApiError)
    async def handle_api_error(_request: Request, error: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=error.status_code,
            content={
                "code": error.code,
                "message": error.message,
                "detail": error.detail,
            },
        )
