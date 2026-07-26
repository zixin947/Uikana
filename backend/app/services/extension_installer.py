from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.errors import ApiError
from app.schemas.mcp import McpServerCreateIn
from app.schemas.skills import SkillImportLocalIn, SkillImportUrlIn
from app.services.mcp import McpService
from app.services.skills import SkillService
from app.store import LocalStore


class ExtensionInstallService:
    """处理 AI 编排服务发起的扩展注册请求。

    AI Service 只负责提出结构化请求，真实落库必须留在 Business API，
    这样 Skill/MCP 与手动设置页共用同一套校验、持久化和安全策略。
    """

    def __init__(self, store: LocalStore, mcp_service: McpService) -> None:
        self._store = store
        self._mcp_service = mcp_service

    async def handle_ai_request(
        self,
        payload: dict[str, Any],
        *,
        default_run_id: object | None,
        default_conversation_id: str | None,
    ) -> list[tuple[str, dict[str, Any]]]:
        extension_type = self._string(payload.get("extensionType"))
        run_id = self._string(payload.get("runId")) or (
            str(default_run_id) if default_run_id is not None else ""
        )
        conversation_id = (
            self._string(payload.get("conversationId")) or default_conversation_id or ""
        )
        tool_call_id = self._string(payload.get("toolCallId"))
        base = {
            "runId": run_id,
            "conversationId": conversation_id,
            "toolCallId": tool_call_id,
            "extensionType": extension_type,
        }
        started = (
            "message",
            {
                "kind": "extension_install_started",
                **base,
                "message": self._started_message(extension_type),
            },
        )
        try:
            if extension_type == "skill":
                skill_service = SkillService(self._store)
                if payload.get("sourceType") == "url" or payload.get("url") is not None:
                    skill = await skill_service.import_url_skill(
                        SkillImportUrlIn.model_validate(
                            {
                                "url": payload.get("url"),
                                "enabled": payload.get("enabled", True),
                            }
                        )
                    )
                else:
                    skill = await skill_service.import_local_skill(
                        SkillImportLocalIn.model_validate(
                            {
                                "path": payload.get("path"),
                                "enabled": payload.get("enabled", True),
                            }
                        )
                    )
                return [
                    started,
                    (
                        "message",
                        {
                            "kind": "extension_install_succeeded",
                            **base,
                            "skill": skill.model_dump(mode="json", by_alias=True),
                            "message": "Skill 已安装到全局扩展库。",
                        },
                    ),
                ]
            if extension_type == "mcp":
                registration = payload.get("registration")
                if not isinstance(registration, dict):
                    raise ApiError(
                        400,
                        "extension_install_invalid",
                        "MCP 注册信息无效。",
                    )
                create_payload = dict(registration)
                create_payload["enabled"] = False
                create_payload["secretValues"] = []
                server = await self._mcp_service.create_server(
                    McpServerCreateIn.model_validate(create_payload)
                )
                return [
                    started,
                    (
                        "message",
                        {
                            "kind": "extension_install_succeeded",
                            **base,
                            "mcpServer": server.model_dump(
                                mode="json",
                                by_alias=True,
                            ),
                            "message": (
                                "MCP 服务已注册为停用状态，请确认配置后手动启用。"
                            ),
                        },
                    ),
                ]
            raise ApiError(400, "extension_install_invalid", "扩展类型无效。")
        except (ApiError, ValidationError, ValueError) as error:
            return [
                started,
                (
                    "message",
                    {
                        "kind": "extension_install_failed",
                        **base,
                        "code": self._error_code(error),
                        "message": self._error_message(error),
                        "retryable": False,
                    },
                ),
            ]
        except Exception:
            return [
                started,
                (
                    "message",
                    {
                        "kind": "extension_install_failed",
                        **base,
                        "code": "extension_install_failed",
                        "message": "扩展注册失败，请检查配置后重试。",
                        "retryable": True,
                    },
                ),
            ]

    @staticmethod
    def _started_message(extension_type: str) -> str:
        if extension_type == "skill":
            return "正在校验并导入 Skill。"
        if extension_type == "mcp":
            return "正在校验并注册 MCP 服务。"
        return "正在处理扩展注册请求。"

    @staticmethod
    def _string(value: object) -> str:
        return value if isinstance(value, str) else ""

    @staticmethod
    def _error_code(error: Exception) -> str:
        code = getattr(error, "code", None)
        if isinstance(code, str) and code:
            return code
        return "extension_install_invalid"

    @staticmethod
    def _error_message(error: Exception) -> str:
        message = getattr(error, "message", None)
        if isinstance(message, str) and message:
            return message
        if isinstance(error, ValidationError):
            return "扩展注册请求格式无效。"
        return str(error) or "扩展注册请求无效。"
