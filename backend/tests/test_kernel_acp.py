"""Run the pinned Darwin CLI against a loopback model fixture and the real API."""

import contextlib
import json
import os
import platform
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.sse import parse_sse_event

FIXTURE_KEY = "uikana-025-local-provider-fixture"
MODEL = "uikana-test-model"
ARCH = {"arm64": "arm64", "x86_64": "x64"}.get(platform.machine())
NATIVE_BINARY = (
    Path(__file__).resolve().parents[2]
    / f"apps/desktop/resources/kernel/darwin-{ARCH}/kernel"
)


class ModelFixture(BaseHTTPRequestHandler):
    received: list[dict[str, object]]
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        if (
            self.path != "/v1/chat/completions"
            or self.headers.get("Authorization") != f"Bearer {FIXTURE_KEY}"
        ):
            self.send_error(401)
            return
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).received.append(message)
        if message.get("model") != MODEL:
            self.send_error(400)
            return
        messages = message["messages"]
        prompt = next(
            (
                str(item.get("content", ""))
                for item in reversed(messages)
                if item["role"] == "user"
            ),
            "",
        )
        last = messages[-1]
        call = None
        if last["role"] != "tool":
            if "agent.md" in prompt:
                call = ("write_file", {"path": "agent.md", "content": "# Agent\n"})
            elif "abc.md" in prompt:
                call = ("write_file", {"path": "abc.md", "content": "hello"})
            elif "blocked.md" in prompt:
                call = ("write_file", {"path": "blocked.md", "content": "denied"})
            elif "outside.md" in prompt:
                call = ("write_file", {"path": "../outside.md", "content": "blocked"})
            elif "执行长任务" in prompt:
                call = ("bash", {"command": "sleep 30"})
            elif "运行 ls" in prompt:
                call = ("bash", {"command": "ls"})
        if call is not None:
            name, args = call
            delta = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "index": 0,
                        "id": f"call_{uuid4().hex}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ],
            }
            stop = "tool_calls"
        else:
            delta = {"role": "assistant", "content": "本轮检查结束。"}
            stop = "stop"
        head = {
            "id": f"chatcmpl_{uuid4().hex}",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": MODEL,
        }
        chunks = [
            {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {
                "choices": [{"index": 0, "delta": {}, "finish_reason": stop}],
                "usage": {
                    "prompt_tokens": 37,
                    "completion_tokens": 5,
                    "total_tokens": 42,
                },
            },
        ]
        data = (
            b"".join(
                f"data: {json.dumps({**head, **chunk})}\n\n".encode()
                for chunk in chunks
            )
            + b"data: [DONE]\n\n"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(data)

    def log_message(self, _format: str, *args: object) -> None:
        pass


@pytest.fixture
def model_endpoint() -> Iterator[tuple[str, list[dict[str, object]]]]:
    class Handler(ModelFixture):
        received = []

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    runner = threading.Thread(target=server.serve_forever, daemon=True)
    runner.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", Handler.received
    finally:
        server.shutdown()
        runner.join(timeout=2)
        server.server_close()


def _port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return server.getsockname()[1]


@contextlib.contextmanager
def _api(path: Path, provider: str, binary: Path) -> Iterator[tuple[httpx.Client, int]]:
    port = _port()
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("UIKANA_")
    }
    env.update(
        UIKANA_DATA_DIR=str(path / "data"),
        UIKANA_BASE_URL=provider,
        UIKANA_MODEL=MODEL,
        UIKANA_API_KEY=FIXTURE_KEY,
        UIKANA_AI_SERVICE_URL=f"http://127.0.0.1:{_port()}",
        UIKANA_KERNEL_BINARY=str(binary),
        UIKANA_KEYCHAIN_SERVICE=f"Uikana-025-Test-{uuid4().hex}",
    )
    with (path / "business.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=20
            ) as client:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline and process.poll() is None:
                    ready = False
                    with contextlib.suppress(httpx.TransportError):
                        ready = client.get("/api/v1/system/health").is_success
                    if ready:
                        yield client, process.pid
                        return
                    time.sleep(0.05)
                log.seek(0)
                pytest.fail(log.read())
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def _events(response: httpx.Response) -> Iterator[tuple[str, dict]]:
    lines = []
    for line in response.iter_lines():
        if line:
            lines.append(line)
            continue
        value = parse_sse_event("\n".join(lines))
        lines.clear()
        if value is not None:
            yield value


def _request(conversation_id: str, text: str) -> dict:
    return {
        "conversationId": conversation_id,
        "messages": [{"id": f"msg_{uuid4().hex}", "role": "user", "content": text}],
    }


def _run(
    client: httpx.Client, conversation_id: str, text: str
) -> list[tuple[str, dict]]:
    with client.stream(
        "POST", "/api/v1/chat/stream", json=_request(conversation_id, text)
    ) as stream:
        assert stream.status_code == 200, stream.read()
        return list(_events(stream))


def _assert_completed(events: list[tuple[str, dict]]) -> None:
    assert not any(event == "error" for event, _ in events), events
    assert events[-1][0] == "done" and events[-1][1]["status"] == "completed", events
    assert any(event == "delta" for event, _ in events), events


@pytest.mark.skipif(sys.platform != "darwin", reason="025 固定发行物仅提供 macOS")
def test_real_kernel_rounds(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run setup:kernel")
    address, samples = model_endpoint
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    with _api(tmp_path, address, binary) as (client, business_pid):
        conversation_id = (
            client.post("/api/v1/conversations", json={"title": "025 验收"})
            .raise_for_status()
            .json()["id"]
        )
        base = f"/api/v1/conversations/{conversation_id}"
        client.put(
            f"{base}/workspace", json={"workspacePath": str(workspace)}
        ).raise_for_status()
        assert client.get(f"{base}/tool-settings").json()["toolApprovalMode"] == "auto"

        for text in (
            "在本机目录下创建一个agent.md文件",
            "帮我新建 abc.md 并写入 hello",
            "运行 ls",
        ):
            events = _run(client, conversation_id, text)
            _assert_completed(events)
            assert any(
                payload.get("kind") == "tool_call_done" and payload["result"]["ok"]
                for _, payload in events
            ), events
            assert not any(
                payload.get("kind") == "approval_requested" for _, payload in events
            )
        assert (workspace / "agent.md").read_text() == "# Agent\n"
        assert (workspace / "abc.md").read_text() == "hello"
        tool_results = [
            str(message["content"])
            for sample in samples
            for message in sample["messages"]
            if message["role"] == "tool"
        ]
        assert any("agent.md" in text and "abc.md" in text for text in tool_results)
        assert samples[-1]["temperature"] == 0.7

        events = _run(client, conversation_id, "在上一级新建 outside.md")
        assert not (tmp_path / "outside.md").exists()
        assert any(
            payload.get("kind") == "tool_call_done" and not payload["result"]["ok"]
            for _, payload in events
        ), events

        planning = _request(conversation_id, "请为新建 blocked.md 制定计划")
        planning["collaborationMode"] = "plan"
        with client.stream("POST", "/api/v1/chat/stream", json=planning) as stream:
            plan_events = []
            for event, payload in _events(stream):
                plan_events.append((event, payload))
                if payload.get("kind") == "approval_requested":
                    assert payload["toolName"] == "exit_plan_mode"
                    run_id, approval_id = payload["runId"], payload["id"]
                    decision_path = (
                        f"/api/v1/agent-runs/{run_id}" f"/approvals/{approval_id}"
                    )
                    client.post(
                        decision_path, json={"decision": "denied"}
                    ).raise_for_status()
        _assert_completed(plan_events)
        assert any(
            payload.get("kind") == "approval_resolved" for _, payload in plan_events
        )
        assert not (workspace / "blocked.md").exists()

        client.put(
            f"{base}/tool-settings", json={"toolApprovalMode": "ask"}
        ).raise_for_status()
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json=_request(conversation_id, "新建 blocked.md"),
        ) as stream:
            denied = False
            events = []
            for event, payload in _events(stream):
                events.append((event, payload))
                if payload.get("kind") == "approval_requested":
                    run_id, approval_id = payload["runId"], payload["id"]
                    reply = client.post(
                        f"/api/v1/agent-runs/{run_id}/approvals/{approval_id}",
                        json={"decision": "denied"},
                    ).raise_for_status()
                    assert reply.json()["status"] == "denied"
                    denied = True
        assert denied and not (workspace / "blocked.md").exists()
        _assert_completed(events)

        client.put(
            f"{base}/tool-settings", json={"toolApprovalMode": "auto"}
        ).raise_for_status()
        rule = (
            client.post(
                f"{base}/tool-permission-rules",
                json={
                    "scope": "conversation",
                    "toolName": "write_file",
                    "subject": "blocked.md",
                    "matchType": "literal",
                    "decision": "deny",
                },
            )
            .raise_for_status()
            .json()
        )
        events = _run(client, conversation_id, "再试一次新建 blocked.md")
        _assert_completed(events)
        assert not (workspace / "blocked.md").exists()
        assert any(
            payload.get("kind") == "tool_call_done" and not payload["result"]["ok"]
            for _, payload in events
        ), events
        assert not any(
            payload.get("kind") == "approval_requested" for _, payload in events
        )
        client.delete(f"/api/v1/tool-permission-rules/{rule['id']}").raise_for_status()

        with client.stream(
            "POST", "/api/v1/chat/stream", json=_request(conversation_id, "执行长任务")
        ) as stream:
            cancelled = False
            for event, payload in _events(stream):
                if (
                    payload.get("kind") == "tool_call_started"
                    and payload.get("toolName") == "bash"
                ):
                    run_id = payload["runId"]
                    active = (
                        subprocess.run(
                            ["pgrep", "-P", str(business_pid)],
                            capture_output=True,
                            text=True,
                            check=True,
                        )
                        .stdout.strip()
                        .splitlines()
                    )
                    assert active
                    result = client.post(
                        f"/api/v1/agent-runs/{run_id}/cancel",
                        json={"conversationId": conversation_id},
                    )
                    assert result.status_code == 202
                if event == "abort":
                    cancelled = True
        assert cancelled
        assert (
            client.get(f"/api/v1/agent-runs/{run_id}").json()["status"] == "cancelled"
        )
        assert all(
            subprocess.run(["ps", "-p", pid], capture_output=True).returncode != 0
            for pid in active
        )

    mapping = next((tmp_path / "data/store/v1/kernel/conversations").glob("*.json"))
    session_id = json.loads(mapping.read_text())["sessionId"]
    request_count = len(samples)
    with _api(tmp_path, address, binary) as (client, _):
        events = _run(client, conversation_id, "请继续我们之前的对话")
        _assert_completed(events)
        assert any(
            "agent.md" in str(message["content"])
            for sample in samples[request_count:]
            for message in sample["messages"]
            if message["role"] == "user"
        )
    assert json.loads(mapping.read_text())["sessionId"] == session_id
    assert not list((tmp_path / "data/kernel").rglob(".env"))
    for path in (tmp_path / "data/kernel").rglob("*.toml"):
        assert FIXTURE_KEY not in path.read_text()
