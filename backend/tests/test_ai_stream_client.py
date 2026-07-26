from typing import Any

import httpx
import pytest

from app.services.ai_client import AiServiceClient, AiServiceError

pytestmark = pytest.mark.anyio


class FakeStreamContext:
    def __init__(self, response: httpx.Response) -> None:
        self.response = response

    async def __aenter__(self) -> httpx.Response:
        return self.response

    async def __aexit__(self, *_args: Any) -> None:
        return None


class FakeAsyncClient:
    response: httpx.Response

    def __init__(self, **_kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> "FakeAsyncClient":
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None

    def stream(self, method: str, url: str, **_kwargs: Any) -> FakeStreamContext:
        assert method == "POST"
        assert url == "http://ai.test/internal/v1/chat/stream"
        return FakeStreamContext(self.response)


async def test_stream_chat_preserves_structured_safe_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx.Request("POST", "http://ai.test/internal/v1/chat/stream")
    FakeAsyncClient.response = httpx.Response(
        502,
        request=request,
        json={
            "detail": {
                "code": "model_error",
                "message": "第三方模型拒绝了当前请求。",
            }
        },
    )
    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = AiServiceClient("http://ai.test")

    with pytest.raises(AiServiceError) as captured:
        _ = [chunk async for chunk in client.stream_chat({"messages": []})]

    assert captured.value.code == "model_error"
    assert captured.value.status_code == 502
    assert str(captured.value) == "第三方模型拒绝了当前请求。"


async def test_stream_chat_reports_validation_error_without_stream_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx.Request("POST", "http://ai.test/internal/v1/chat/stream")
    FakeAsyncClient.response = httpx.Response(
        422,
        request=request,
        json={
            "detail": [
                {
                    "loc": ["body", "toolApprovalMode"],
                    "msg": "Field required",
                    "type": "missing",
                }
            ]
        },
    )
    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    client = AiServiceClient("http://ai.test")

    with pytest.raises(AiServiceError) as captured:
        _ = [chunk async for chunk in client.stream_chat({"messages": []})]

    assert captured.value.code == "ai_service_invalid_request"
    assert captured.value.status_code == 422
    assert "toolApprovalMode" in str(captured.value)
