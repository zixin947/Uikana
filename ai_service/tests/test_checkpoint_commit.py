from pathlib import Path
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.types import Message, Receive, Scope, Send
from test_agent_loop import decision, request
from test_commands import EventCollector, command_manager
from test_internal_api import parse_sse_events
from test_runtime import ScriptedGateway, tool_round

from dependencies import get_agent_runtime
from llm.openai_compatible import AgentModelChunk, OpenAICompatibleGateway
from main import app
from runtime import AgentRuntime

pytestmark = pytest.mark.anyio
RESUME = "/internal/v1/agent-runs/run-1/resume/stream"


def checkpoint_path(checkpoint: dict[str, Any]) -> str:
    checkpoint_id = checkpoint["checkpointId"]
    return f"/internal/v1/agent-runs/run-1/checkpoints/{checkpoint_id}/resolve"


def commit_payload(ready: dict[str, Any]) -> dict[str, Any]:
    return {
        **{
            key: ready[key]
            for key in (
                "runtimeInstanceId",
                "runtimeEpoch",
                "sequence",
                "localRevision",
                "businessRevision",
            )
        },
        "decision": "committed",
    }


def native_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[AgentRuntime, ScriptedGateway, EventCollector]:
    manager, events = command_manager(tmp_path, monkeypatch)
    gateway = ScriptedGateway(
        [tool_round("echo fixture"), [AgentModelChunk("缓存候选", ())]]
    )
    return (
        AgentRuntime(cast(OpenAICompatibleGateway, gateway), command_manager=manager),
        gateway,
        events,
    )


async def start(client: AsyncClient, workspace: Path) -> dict[str, Any]:
    payload = request(
        messages=[{"role": "user", "content": "运行 `echo fixture`"}],
        workspacePath=str(workspace),
    ).model_dump(mode="json", by_alias=True)
    payload["apiKey"] = "secret-test-key"
    response = await client.post("/internal/v1/chat/stream", json=payload)
    assert response.status_code == 200
    return next(
        data
        for _, data in parse_sse_events(response.text)
        if data.get("kind") == "_agent_readiness_requested"
    )


async def test_asgi_commit_and_same_run_recheck_do_not_repeat_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, gateway, commands = native_runtime(tmp_path, monkeypatch)
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    in_flight: tuple[str, dict[str, Any]] | None = None
    during_delivery: list[int] = []

    async def observe_delivery(scope: Scope, receive: Receive, send: Send) -> None:
        async def observe(message: Message) -> None:
            if (
                scope["path"] == RESUME
                and in_flight is not None
                and message.get("body", b"").startswith(b"event: delta")
            ):
                path, commit = in_flight
                response = await client.post(path, json=commit)
                during_delivery.append(response.status_code)
            await send(message)

        await app(scope, receive, observe)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=observe_delivery), base_url="http://test"
        ) as client:
            first = await start(client, tmp_path)
            path = checkpoint_path(first)
            ready = decision(first).model_dump(mode="json", by_alias=True)
            commit = commit_payload(ready)
            assert (await client.post(path, json=commit)).status_code == 409
            assert (await client.post(path, json=ready)).status_code == 200
            assert (await client.post(path, json=commit)).status_code == 409
            in_flight = (path, commit)
            emitted = parse_sse_events((await client.post(RESUME)).text)
            in_flight = None
            assert emitted[0][0] == "delta" and emitted[0][1]["delta"] == "缓存候选"
            assert during_delivery == [409]
            assert emitted[-1][1]["loop"]["revision"] == ready["localRevision"] + 1

            assert "run-1" in runtime.health()["activeRunIds"]
            assert (await client.post(path, json=ready)).status_code == 409
            response = await client.post(RESUME)
            assert response.status_code == 200
            events = parse_sse_events(response.text)
            second = next(
                row
                for _, row in events
                if row.get("kind") == "_agent_readiness_requested"
            )
            assert second["sequence"] == first["sequence"] + 1
            assert second["checkpointId"] != first["checkpointId"]
            assert "缓存候选" not in response.text
            assert (await client.post(path, json=commit)).status_code == 409

            second_path = checkpoint_path(second)
            retry = decision(second, decision="retry", businessRevision=1).model_dump(
                mode="json", by_alias=True
            )
            assert (await client.post(second_path, json=retry)).status_code == 409
            assert (
                await client.post(second_path, json={**retry, "decision": "wait"})
            ).status_code == 200
            assert (
                parse_sse_events((await client.post(RESUME)).text)[-1][1]["status"]
                == "waiting_host"
            )
            third = next(
                row
                for _, row in parse_sse_events((await client.post(RESUME)).text)
                if row.get("kind") == "_agent_readiness_requested"
            )
            third_path = checkpoint_path(third)
            retry = decision(third, decision="retry", businessRevision=2).model_dump(
                mode="json", by_alias=True
            )
            assert (await client.post(third_path, json=retry)).status_code == 409
            ready = {**retry, "decision": "ready"}
            assert (await client.post(third_path, json=ready)).status_code == 200
            response = await client.post(RESUME)
            assert response.status_code == 200
            assert [
                row["delta"]
                for event, row in parse_sse_events(response.text)
                if event == "delta"
            ] == ["缓存候选"]
            commit = commit_payload(ready)
            for key in (
                "runtimeEpoch",
                "sequence",
                "localRevision",
                "businessRevision",
            ):
                assert (
                    await client.post(third_path, json={**commit, key: commit[key] + 1})
                ).status_code == 409
            assert (
                await client.post(
                    third_path, json={**commit, "runtimeInstanceId": "other"}
                )
            ).status_code == 409
            for key in ("evidence", "pendingJobIds", "candidate"):
                invalid = await client.post(
                    third_path, json={**commit, key: "private-canary"}
                )
                assert (
                    invalid.status_code == 422 and "private-canary" not in invalid.text
                )
            assert (await client.post(third_path, json=commit)).json() == {
                "runId": "run-1",
                "checkpointId": third["checkpointId"],
                "sequence": third["sequence"],
                "status": "resolved",
            }
            assert "run-1" not in runtime._sessions
            assert (await client.post(third_path, json=commit)).status_code == 404
        assert len(gateway.messages) == 2
        assert sum(row["kind"] == "command_job_started" for row in commands.events) == 1
    finally:
        app.dependency_overrides.pop(get_agent_runtime, None)
        await runtime.close()


@pytest.mark.parametrize("replacement", ["expired", "new_epoch"])
async def test_asgi_unconfirmed_candidate_uses_existing_ttl_and_epoch(
    replacement: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime, gateway, commands = native_runtime(tmp_path, monkeypatch)
    restarted = AgentRuntime(cast(OpenAICompatibleGateway, ScriptedGateway([])))
    clock = [0.0]
    runtime._clock = lambda: clock[0]
    app.dependency_overrides[get_agent_runtime] = lambda: runtime
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = await start(client, tmp_path)
            path = checkpoint_path(first)
            ready = decision(first).model_dump(mode="json", by_alias=True)
            assert (await client.post(path, json=ready)).status_code == 200
            assert (
                parse_sse_events((await client.post(RESUME)).text)[-1][1]["status"]
                == "completed"
            )
            assert "run-1" in runtime._sessions
            if replacement == "expired":
                clock[0] = 1801
                assert "run-1" not in runtime.health()["activeRunIds"]
            else:
                app.dependency_overrides[get_agent_runtime] = lambda: restarted
            response = await client.post(path, json=commit_payload(ready))
            assert response.status_code == (410 if replacement == "expired" else 404)
            assert len(gateway.messages) == 2
            assert (
                sum(row["kind"] == "command_job_started" for row in commands.events)
                == 1
            )
    finally:
        app.dependency_overrides.pop(get_agent_runtime, None)
        await runtime.close()
        await restarted.close()
