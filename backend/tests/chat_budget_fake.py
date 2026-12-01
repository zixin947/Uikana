from typing import Any

from app.schemas.context_compression import ContextBudgetInternalOut
from app.services.ai_client import AiServiceClient


class BudgetPassingAiClient(AiServiceClient):
    """普通聊天行为测试不依赖预算；预算契约另用真实 ASGI 验证。"""

    async def check_context_budget(
        self, chat: dict[str, Any]
    ) -> ContextBudgetInternalOut:
        return ContextBudgetInternalOut.model_validate(
            {
                "estimate": {
                    "model": chat["model"],
                    "contextWindowTokens": 32768,
                    "inputTokens": 100,
                    "usageRatio": 0.01,
                    "countMethod": "estimated",
                    "counterVersion": "uikana-conservative-v1",
                },
                "protectedTokens": 100,
                "outputReserveTokens": 3276,
                "fits": True,
            }
        )
