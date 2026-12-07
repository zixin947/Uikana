"""与聊天模型配置隔离的 OpenAI-compatible Embedding 网关。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Protocol

import httpx

from schemas import EmbeddingRuntimeInternalIn


class EmbeddingProvider(Protocol):
    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class RagEmbeddingError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class OpenAIEmbeddingProvider:
    def __init__(
        self,
        runtime: EmbeddingRuntimeInternalIn,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._runtime = runtime
        self._transport = transport

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        output: list[list[float]] = []
        for start in range(0, len(texts), self._runtime.batch_size):
            batch = list(texts[start : start + self._runtime.batch_size])
            output.extend(await self._embed_batch(batch))
        return output

    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        base_url = self._runtime.base_url
        api_key = self._runtime.api_key
        if not base_url or api_key is None:
            raise RagEmbeddingError(
                "rag_embedding_not_configured",
                "在线 Embedding 配置不完整。",
            )
        payload: dict[str, Any] = {
            "model": self._runtime.model,
            "input": texts,
            "dimensions": self._runtime.dimensions,
        }
        try:
            proxy = self._runtime.proxy_url
            async with httpx.AsyncClient(
                timeout=self._runtime.timeout_seconds,
                transport=self._transport,
                trust_env=proxy is None,
                proxy=(proxy.get_secret_value() or None) if proxy is not None else None,
            ) as client:
                response = await client.post(
                    f"{base_url.rstrip('/')}/embeddings",
                    headers={
                        "Authorization": (f"Bearer {api_key.get_secret_value()}"),
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                response.raise_for_status()
                body: Any = response.json()
        except httpx.TimeoutException as error:
            raise RagEmbeddingError(
                "rag_embedding_unavailable",
                "Embedding 服务响应超时。",
                retryable=True,
            ) from error
        except httpx.RequestError as error:
            raise RagEmbeddingError(
                "rag_embedding_unavailable",
                "无法连接 Embedding 服务。",
                retryable=True,
            ) from error
        except (httpx.HTTPStatusError, ValueError, ImportError) as error:
            raise RagEmbeddingError(
                "rag_embedding_failed",
                "Embedding 服务拒绝了请求。",
            ) from error

        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise RagEmbeddingError(
                "rag_embedding_failed",
                "Embedding 服务返回了无效结果。",
            )
        ordered: list[tuple[int, list[float]]] = []
        for fallback_index, item in enumerate(body["data"]):
            if not isinstance(item, dict):
                raise RagEmbeddingError(
                    "rag_embedding_failed",
                    "Embedding 服务返回了无效结果。",
                )
            index = item.get("index", fallback_index)
            embedding = item.get("embedding")
            if not isinstance(index, int) or not isinstance(embedding, list):
                raise RagEmbeddingError(
                    "rag_embedding_failed",
                    "Embedding 服务返回了无效结果。",
                )
            vector = [float(value) for value in embedding]
            if len(vector) != self._runtime.dimensions:
                raise RagEmbeddingError(
                    "rag_embedding_dimension_mismatch",
                    "Embedding 向量维度与配置不一致。",
                )
            ordered.append((index, vector))
        ordered.sort(key=lambda item: item[0])
        vectors = [vector for _, vector in ordered]
        if len(vectors) != len(texts):
            raise RagEmbeddingError(
                "rag_embedding_failed",
                "Embedding 服务返回的向量数量不一致。",
            )
        return vectors


EmbeddingProviderFactory = Callable[
    [EmbeddingRuntimeInternalIn],
    EmbeddingProvider,
]


def create_embedding_provider(
    runtime: EmbeddingRuntimeInternalIn,
) -> EmbeddingProvider:
    return OpenAIEmbeddingProvider(runtime)
