import asyncio
import hashlib
import json
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from starlette.types import Message
from test_context_compression import embedding_runtime

from context_compression.memory import ConversationMemoryError, ConversationMemoryStore
from context_compression.models import ContextMemoryRebuildInternalIn
from context_compression.service import ContextCompressionEngine
from dependencies import get_context_compression_engine
from main import app
from rag_embeddings import OpenAIEmbeddingProvider
from rag_vector_store import ChromaVectorStore

pytestmark = pytest.mark.anyio


def rebuild(**overrides: Any) -> ContextMemoryRebuildInternalIn:
    return ContextMemoryRebuildInternalIn.model_validate(
        {
            "requestId": "rebuild-a",
            "conversationId": "conversation-a",
            "snapshotId": "snapshot-a",
            "sourceSha256": "a" * 64,
            "messages": [
                {
                    "id": "fruit",
                    "role": "user",
                    "content": "苹果水果项目",
                    "createdAt": 1,
                },
                {
                    "id": "server",
                    "role": "assistant",
                    "content": "计算机服务项目",
                    "createdAt": 2,
                },
            ],
            "embedding": embedding_runtime(),
            **overrides,
        }
    )


def semantic_store(root: Path, calls: list[dict[str, Any]]) -> ConversationMemoryStore:
    async def provider(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        assert request.headers["Authorization"] == "Bearer fixture-embedding-key"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "index": i,
                        "embedding": (
                            [1.0, 0.01]
                            if any(word in text for word in ("水果", "食物"))
                            else [0.01, 1.0]
                        ),
                    }
                    for i, text in enumerate(payload["input"])
                ]
            },
        )

    return ConversationMemoryStore(
        root,
        provider_factory=lambda runtime: OpenAIEmbeddingProvider(
            runtime, transport=httpx.MockTransport(provider)
        ),
    )


async def test_rebuild_real_adapter_semantic_query_restart_idempotency_and_scope(
    tmp_path: Path,
) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    request = rebuild()
    result = await memory.rebuild(request)
    assert len(calls) == 1
    assert calls[0]["model"] == "fixture-semantic"
    assert calls[0]["dimensions"] == 2
    again = await semantic_store(tmp_path, calls).rebuild(request)
    assert result == again
    assert len(calls) == 1
    hits = await memory.query(
        "conversation-a",
        result.memory_generation_id,
        "食物",
        2,
        embedding=embedding_runtime(),
    )
    assert hits[0].chunk.text == "苹果水果项目"
    manifest = memory._store.validate(result.memory_generation_id)
    assert manifest.conversation_id == "conversation-a"
    assert manifest.embedding_adapter == "online"
    for conversation_id, embedding in [
        ("conversation-b", embedding_runtime()),
        ("conversation-a", embedding_runtime().model_copy(update={"dimensions": 3})),
        ("conversation-a", embedding_runtime().model_copy(update={"model": "another"})),
    ]:
        with pytest.raises(ConversationMemoryError):
            await memory.query(
                conversation_id=conversation_id,
                generation_id=result.memory_generation_id,
                query="x",
                limit=1,
                embedding=embedding,
            )
    changed = request.model_copy(update={"source_sha256": "b" * 64})
    with pytest.raises(ConversationMemoryError) as error:
        await semantic_store(tmp_path, calls).rebuild(changed)
    assert error.value.code == "context_memory_rebuild_conflict"


async def test_no_embedding_means_no_network_or_index(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    with pytest.raises(ConversationMemoryError):
        await memory.index("conversation-a", [{"id": "x", "content": "内容"}])
    assert calls == []
    assert not list(tmp_path.rglob("manifest.json"))


@pytest.mark.parametrize("size", ["messages", "bytes"])
async def test_rebuild_limit_safe_400_no_provider(tmp_path: Path, size: str) -> None:
    calls: list[dict[str, Any]] = []
    request = rebuild()
    payload = request.model_dump(mode="json", by_alias=True)
    payload["embedding"]["apiKey"] = "fixture-embedding-key"
    payload["messages"] = (
        [
            {"id": str(i), "role": "user", "content": "x", "createdAt": i}
            for i in range(2001)
        ]
        if size == "messages"
        else [
            {
                "id": "x",
                "role": "user",
                "content": "x" * (8 * 1024 * 1024),
                "createdAt": 1,
            }
        ]
    )
    engine = ContextCompressionEngine(semantic_store(tmp_path, calls))
    app.dependency_overrides[get_context_compression_engine] = lambda: engine
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/internal/v1/context-compression/memory/rebuild", json=payload
            )
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "context_memory_limit_exceeded"
        assert "fixture-embedding-key" not in response.text
        assert not calls
    finally:
        app.dependency_overrides.pop(get_context_compression_engine, None)


async def test_cancel_native_publication_fenced_and_global_writer_stays_busy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    entered, release = threading.Event(), threading.Event()
    original = ChromaVectorStore.publish

    def delayed(self: ChromaVectorStore, *args: Any, **kwargs: Any) -> None:
        entered.set()
        release.wait(5)
        original(self, *args, **kwargs)

    monkeypatch.setattr(ChromaVectorStore, "publish", delayed)
    task = asyncio.create_task(memory.rebuild(rebuild()))
    await asyncio.to_thread(entered.wait, 3)
    assert entered.is_set()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert memory._write_lock.locked()
    release.set()
    await asyncio.gather(*tuple(memory._jobs), return_exceptions=True)
    assert not list(tmp_path.rglob("manifest.json"))


async def test_repeated_owner_cancellation_cannot_interrupt_native_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory = semantic_store(tmp_path, [])
    entered, release = threading.Event(), threading.Event()
    original = ChromaVectorStore.publish

    def delayed(self: ChromaVectorStore, *args: Any, **kwargs: Any) -> None:
        entered.set()
        if not release.wait(5):
            raise AssertionError("测试未释放原生写入")
        original(self, *args, **kwargs)

    monkeypatch.setattr(ChromaVectorStore, "publish", delayed)
    waiter = asyncio.create_task(memory.rebuild(rebuild()))
    assert await asyncio.to_thread(entered.wait, 3)
    owner = next(iter(memory._jobs))
    guard = next(iter(memory._guards))
    cancelled = asyncio.Event()
    original_cancel = guard.cancel

    def cancel_guard() -> None:
        original_cancel()
        cancelled.set()

    monkeypatch.setattr(guard, "cancel", cancel_guard)
    try:
        for _ in range(3):
            cancelled.clear()
            owner.cancel()
            await asyncio.wait_for(cancelled.wait(), 1)
            assert memory._write_lock.locked() and owner in memory._jobs
            assert len(memory._inflight) == 1 and not owner.done()
        await memory.close()
        assert not owner.done()
    finally:
        release.set()
        await asyncio.gather(waiter, owner, return_exceptions=True)
        await memory.close()
    assert not memory._jobs and not memory._inflight
    assert not memory._write_lock.locked()
    assert not list(tmp_path.rglob("manifest.json"))


@pytest.mark.parametrize("shutdown", [False, True])
async def test_two_cancelled_waiters_keep_native_owner_until_real_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shutdown: bool
) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    entered, release = threading.Event(), threading.Event()
    counter_lock = threading.Lock()
    active = peak = 0
    original = ChromaVectorStore.publish

    def delayed(self: ChromaVectorStore, *args: Any, **kwargs: Any) -> None:
        nonlocal active, peak
        with counter_lock:
            active += 1
            peak = max(peak, active)
        entered.set()
        try:
            if not release.wait(5):
                raise AssertionError("测试未释放原生写入")
            original(self, *args, **kwargs)
        finally:
            with counter_lock:
                active -= 1

    monkeypatch.setattr(ChromaVectorStore, "publish", delayed)
    first = asyncio.create_task(memory.rebuild(rebuild()))
    await asyncio.to_thread(entered.wait, 3)
    assert entered.is_set()
    # 协程推进到首次 await 后即已加入同一个 owner，无需用 sleep 猜调度。
    joined = asyncio.Event()
    original_wait = memory._wait_for_job

    async def joined_wait(*args: Any) -> str:
        joined.set()
        return await original_wait(*args)

    monkeypatch.setattr(memory, "_wait_for_job", joined_wait)
    second = asyncio.create_task(memory.rebuild(rebuild()))
    await joined.wait()
    owners = tuple(memory._jobs)
    try:
        for waiter in (first, second):
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
        if shutdown:
            await memory.close()
            await memory.close()
        assert memory._write_lock.locked()
        assert tuple(memory._jobs) == owners
        assert len(memory._inflight) == 1
        with pytest.raises(ConversationMemoryError):
            await memory.rebuild(rebuild(requestId="second-native"))
        assert active == peak == 1
    finally:
        release.set()
        await asyncio.gather(first, second, *owners, return_exceptions=True)
        await memory.close()
    assert active == 0 and peak == 1
    assert not memory._write_lock.locked()
    assert not memory._jobs and not memory._inflight and not memory._guards
    assert not list(tmp_path.rglob("manifest.json"))


async def test_corruption_isolates_only_requested_generation(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    first = await memory.rebuild(rebuild())
    second = await memory.rebuild(rebuild(conversationId="conversation-b"))
    path = (
        tmp_path
        / "chroma"
        / "generations"
        / first.memory_generation_id
        / "manifest.json"
    )
    path.write_text("{损坏", encoding="utf-8")
    with pytest.raises(ConversationMemoryError):
        await memory.query(
            "conversation-a",
            first.memory_generation_id,
            "食物",
            2,
            embedding=embedding_runtime(),
        )
    assert (
        memory._store.validate(second.memory_generation_id).conversation_id
        == "conversation-b"
    )
    assert len(list((tmp_path / "chroma" / "quarantine").iterdir())) == 1
    assert (
        await memory.rebuild(rebuild())
    ).memory_generation_id == first.memory_generation_id


async def test_rebuild_single_writer_duplicate_join_and_bounded_batches(
    tmp_path: Path,
) -> None:
    entered, release = asyncio.Event(), asyncio.Event()
    batches: list[int] = []

    class Provider:
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            batches.append(len(texts))
            entered.set()
            await release.wait()
            return [[1.0, 0.1] for _ in texts]

    memory = ConversationMemoryStore(tmp_path, provider_factory=lambda _: Provider())
    request = rebuild(
        messages=[
            {"id": str(i), "role": "user", "content": f"历史{i}", "createdAt": i}
            for i in range(260)
        ]
    )
    first = asyncio.create_task(memory.rebuild(request))
    await entered.wait()
    duplicate = asyncio.create_task(memory.rebuild(request))
    with pytest.raises(ConversationMemoryError):
        await memory.rebuild(rebuild(requestId="different"))
    release.set()
    left, right = await asyncio.gather(first, duplicate)
    assert left == right
    assert batches == [128, 128, 4]
    await memory.close()


async def test_rebuild_and_query_deadlines_are_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import context_compression.memory as module

    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    result = await memory.rebuild(rebuild())
    cancelled = asyncio.Event()

    class Provider:
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
            return []

    monkeypatch.setattr(module, "QUERY_TIMEOUT", 0.02)
    monkeypatch.setattr(module, "REBUILD_TIMEOUT", 0.02)
    memory._provider_factory = lambda _: Provider()
    with pytest.raises(ConversationMemoryError) as error:
        await memory.query(
            "conversation-a",
            result.memory_generation_id,
            "食物",
            1,
            embedding=embedding_runtime(),
        )
    assert error.value.code == "context_memory_degraded"
    assert cancelled.is_set()
    cancelled.clear()
    with pytest.raises(ConversationMemoryError):
        await memory.rebuild(rebuild(requestId="timeout"))
    await asyncio.gather(*tuple(memory._jobs), return_exceptions=True)
    assert cancelled.is_set()
    assert len(list(tmp_path.rglob("manifest.json"))) == 1
    await memory.close()


async def test_rebuild_http_conflict_and_unavailable_are_safe(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    engine = ContextCompressionEngine(semantic_store(tmp_path, calls))
    app.dependency_overrides[get_context_compression_engine] = lambda: engine
    payload = rebuild().model_dump(mode="json", by_alias=True)
    payload["embedding"]["apiKey"] = "fixture-embedding-key"
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/internal/v1/context-compression/memory/rebuild", json=payload
            )
            assert response.status_code == 200
            payload["sourceSha256"] = "b" * 64
            response = await client.post(
                "/internal/v1/context-compression/memory/rebuild", json=payload
            )
            assert response.status_code == 409
            assert (
                response.json()["detail"]["code"] == "context_memory_rebuild_conflict"
            )
            await engine.close()
            response = await client.post(
                "/internal/v1/context-compression/memory/rebuild", json=payload
            )
            assert response.status_code == 503
            for value in ("fixture-embedding-key", str(tmp_path), "苹果", "计算机"):
                assert value not in response.text
    finally:
        app.dependency_overrides.pop(get_context_compression_engine, None)


@pytest.mark.parametrize("shared", [False, True], ids=["only-waiter", "shared-waiter"])
async def test_rebuild_http_disconnect_revokes_only_its_waiter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared: bool
) -> None:
    entered, release, joined = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = 0

    class Provider:
        async def embed(self, texts: Sequence[str]) -> list[list[float]]:
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                await release.wait()
            return [[1.0, 0.0] for _ in texts]

    memory = ConversationMemoryStore(tmp_path, provider_factory=lambda _: Provider())
    engine = ContextCompressionEngine(memory)
    original_wait = memory._wait_for_job
    waiters = 0

    async def record_wait(*args: Any) -> str:
        nonlocal waiters
        waiters += 1
        if waiters == 2:
            joined.set()
        return await original_wait(*args)

    monkeypatch.setattr(memory, "_wait_for_job", record_wait)
    app.dependency_overrides[get_context_compression_engine] = lambda: engine
    request = rebuild()
    payload = request.model_dump(mode="json", by_alias=True)
    payload["embedding"]["apiKey"] = "fixture-embedding-key"
    path = "/internal/v1/context-compression/memory/rebuild"
    incoming: asyncio.Queue[Message] = asyncio.Queue()
    incoming.put_nowait(
        {
            "type": "http.request",
            "body": json.dumps(payload).encode(),
            "more_body": False,
        }
    )
    sent: list[Message] = []
    disconnected = asyncio.Event()

    async def receive() -> Message:
        message = await incoming.get()
        if message["type"] == "http.disconnect":
            disconnected.set()
        return message

    async def send(message: Message) -> None:
        sent.append(message)

    first = asyncio.create_task(
        app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.4"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": path,
                "query_string": b"",
                "headers": [(b"content-type", b"application/json")],
            },
            receive,
            send,
        )
    )
    second: asyncio.Task[httpx.Response] | None = None
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            await asyncio.wait_for(entered.wait(), 3)
            owner = next(iter(memory._jobs))
            if shared:
                second = asyncio.create_task(client.post(path, json=payload))
                await asyncio.wait_for(joined.wait(), 3)
            incoming.put_nowait({"type": "http.disconnect"})
            await asyncio.wait_for(disconnected.wait(), 1)
            await asyncio.wait_for(first, 1)
            assert [item["status"] for item in sent if "status" in item] == [503]
            assert memory._write_lock.locked() and not owner.done()
            if not shared:
                abandoned = await client.post(path, json=payload)
                assert abandoned.status_code == 503
                assert calls == 1 and tuple(memory._jobs) == (owner,)
            release.set()
            if second is not None:
                response = await asyncio.wait_for(second, 3)
                assert response.status_code == 200
                generation = response.json()["memoryGenerationId"]
                repeated = await client.post(path, json=payload)
                assert repeated.status_code == 200
                assert repeated.json() == response.json()
                assert calls == 1
                hits = await memory.query(
                    request.conversation_id,
                    generation,
                    "水果",
                    2,
                    embedding=request.embedding,
                )
                assert len(hits) == 2
            else:
                await asyncio.gather(owner, return_exceptions=True)
                assert calls == 1
                assert not list(tmp_path.rglob("manifest.json"))
                identity = hashlib.sha256(b"conversation-a:rebuild-a").hexdigest()
                generation = memory.generation_id(request.conversation_id, identity)
                with pytest.raises(ConversationMemoryError):
                    await memory.query(
                        request.conversation_id,
                        generation,
                        "水果",
                        2,
                        embedding=request.embedding,
                    )
    finally:
        release.set()
        await asyncio.gather(first, return_exceptions=True)
        if second is not None:
            await asyncio.gather(second, return_exceptions=True)
        await engine.close()
        await asyncio.gather(*tuple(memory._jobs), return_exceptions=True)
        app.dependency_overrides.pop(get_context_compression_engine, None)


@pytest.mark.parametrize("configured", [False, True])
async def test_missing_memory_private_notification_keeps_summary_chat(
    tmp_path: Path, configured: bool
) -> None:
    from typing import cast

    from test_context_closeout import chat
    from test_context_compression import SummaryGateway, compact_payload
    from test_internal_api import parse_sse_events

    from context_compression.models import ContextCompressionInternalIn
    from dependencies import get_chat_graph
    from graphs.chat import ChatGraph
    from llm.openai_compatible import ChatModelChunk, OpenAICompatibleGateway

    calls: list[dict[str, Any]] = []
    engine = ContextCompressionEngine(
        semantic_store(tmp_path, calls), gateway=SummaryGateway()
    )
    draft = await engine.compact(
        ContextCompressionInternalIn.model_validate(compact_payload())
    )
    snapshot = draft.snapshot.model_dump(mode="json", by_alias=True)
    snapshot.update(
        compressionId="snapshot-a",
        conversationId="conversation-a",
        coverage={
            "dividerMessageId": None,
            "fromMessageId": "m-1",
            "throughMessageId": "m-3",
            "messageCount": 3,
            "sourceSha256": "a" * 64,
        },
        tokens={
            "contextWindow": 32768,
            "before": 100,
            "after": 50,
            "compressionRatio": 0.5,
            "countMethod": "estimated",
            "counterVersion": "v1",
        },
    )
    context: dict[str, Any] = {
        "snapshotId": "snapshot-a",
        "snapshot": snapshot,
        "memoryGenerationId": ConversationMemoryStore.generation_id(
            "conversation-a", "missing"
        ),
        "memoryTopK": 2,
        "memoryMaxContextChars": 1000,
        "embedding": (
            embedding_runtime().model_dump(mode="json", by_alias=True)
            if configured
            else None
        ),
    }
    if configured:
        context["embedding"]["apiKey"] = "fixture-embedding-key"

    class Gateway:
        async def stream_chat_with_reasoning(self, **kwargs: Any) -> Any:
            assert any(
                "整理计划并完成验证" in str(item.content) for item in kwargs["messages"]
            )
            yield ChatModelChunk(content="摘要继续可用", thinking="")

    app.dependency_overrides[get_context_compression_engine] = lambda: engine
    app.dependency_overrides[get_chat_graph] = lambda: ChatGraph(
        cast(OpenAICompatibleGateway, Gateway())
    )
    try:
        request = chat(contextCompression=context)
        payload = request.model_dump(mode="json", by_alias=True)
        payload["apiKey"] = "private-key"
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post("/internal/v1/chat/stream", json=payload)
        assert response.status_code == 200
        events = parse_sse_events(response.text)
        assert events[0] == (
            "message",
            {
                "kind": "_context_memory_degraded",
                "conversationId": "conversation-a",
                "snapshotId": "snapshot-a",
                "memoryGenerationId": context["memoryGenerationId"],
                "code": "context_memory_degraded",
            },
        )
        assert any(kind == "delta" for kind, _ in events)
        assert events[-1][0] == "done"
        assert not calls
        for secret in (
            "private-key",
            "fixture-embedding-key",
            str(tmp_path),
            "整理计划并完成验证",
        ):
            assert secret not in response.text
    finally:
        app.dependency_overrides.pop(get_context_compression_engine, None)
        app.dependency_overrides.pop(get_chat_graph, None)
        await engine.close()


async def test_memory_sanitizes_before_embedding_and_publishing(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    sensitive = {
        "apiKey": "private-canary",
        "thinking": "hidden-reasoning",
        "rawCommand": "curl forbidden-host",
        "privatePayload": "private-operation",
        "path": "/private/workspace/canary.txt",
        "windows": "C:\\private\\canary.txt",
        "ordinary": "fixture-embedding-key",
    }
    request = rebuild(
        messages=[
            {
                "id": "source",
                "role": "user",
                "createdAt": 1,
                "content": json.dumps(sensitive),
            }
        ]
    )
    result = await memory.rebuild(request)
    hits = await memory.query(
        "conversation-a",
        result.memory_generation_id,
        "水果",
        1,
        embedding=embedding_runtime(),
    )
    serialized = json.dumps(calls) + str(hits)
    for value in sensitive.values():
        assert value not in serialized
    assert "fixture-embedding-key" not in repr(request)
    await memory.close()


@pytest.mark.parametrize("stop", ["timeout", "shutdown"])
async def test_native_late_write_cannot_publish_after_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    import context_compression.memory as module

    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    entered, release = threading.Event(), threading.Event()
    original = ChromaVectorStore.publish

    def delayed(self: ChromaVectorStore, *args: Any, **kwargs: Any) -> None:
        entered.set()
        release.wait(5)
        original(self, *args, **kwargs)

    monkeypatch.setattr(ChromaVectorStore, "publish", delayed)
    if stop == "timeout":
        monkeypatch.setattr(module, "REBUILD_TIMEOUT", 0.2)
    task = asyncio.create_task(memory.rebuild(rebuild()))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        if stop == "shutdown":
            await memory.close()
        else:
            with pytest.raises(ConversationMemoryError):
                await task
        assert memory._write_lock.locked()
    finally:
        release.set()
        await asyncio.gather(task, *tuple(memory._jobs), return_exceptions=True)
        await memory.close()
    assert not list(tmp_path.rglob("manifest.json"))
    assert not memory._jobs


async def test_legacy_or_wrong_conversation_manifest_rejected_before_provider(
    tmp_path: Path,
) -> None:
    calls: list[dict[str, Any]] = []
    memory = semantic_store(tmp_path, calls)
    result = await memory.rebuild(rebuild())
    path = (
        tmp_path
        / "chroma"
        / "generations"
        / result.memory_generation_id
        / "manifest.json"
    )
    original = json.loads(path.read_text())
    for changes in (
        {"conversationId": "conversation-b"},
        {"embeddingModel": "uikana-conversation-hash-v1"},
        {"conversationId": None, "embeddingAdapter": None},
    ):
        path.write_text(json.dumps({**original, **changes}), encoding="utf-8")
        with pytest.raises(ConversationMemoryError):
            await memory.query(
                "conversation-a",
                result.memory_generation_id,
                "水果",
                1,
                embedding=embedding_runtime(),
            )
    assert len(calls) == 1
    await memory.close()
