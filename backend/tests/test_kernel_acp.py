"""Run the pinned Darwin CLI against a loopback model fixture and the real API."""

import contextlib
import hashlib
import io
import json
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from app.sse import parse_sse_event

FIXTURE_KEY = "uikana-025-local-provider-fixture"
MODEL = "uikana-test-model"
ARCH = {"arm64": "arm64", "x86_64": "x64"}.get(platform.machine())
NATIVE_BINARY = (
    Path(__file__).resolve().parents[2]
    / f"apps/desktop/resources/kernel/darwin-{ARCH}/uikana-kernel"
)


class ModelFixture(BaseHTTPRequestHandler):
    received: list[dict[str, object]]
    protocol_version = "HTTP/1.1"
    spawned = False
    delayed = False
    plan_approved_fixture = False
    wrote_agent_fixture = False

    def do_POST(self) -> None:
        if (
            self.path != "/v1/chat/completions"
            or self.headers.get("Authorization") != f"Bearer {FIXTURE_KEY}"
        ):
            self.send_error(401)
            return
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if len(type(self).received) >= 70:
            self.send_error(400)
            return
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
            if "委派两个只读小任务" in prompt and not type(self).spawned:
                type(self).spawned = True
                call = (
                    "use_capability",
                    {
                        "action": "call",
                        "capability_id": "task:subagent",
                        "arguments": {
                            "tasks": [
                                {
                                    "title": "目录检查",
                                    "task": "并行验收一，只报告简短状态。",
                                    "tools": ["read_file"],
                                },
                                {
                                    "title": "文件检查",
                                    "task": "并行验收二，只报告简短状态。",
                                    "tools": ["read_file"],
                                },
                            ]
                        },
                    },
                )

            elif type(self).plan_approved_fixture and all(
                '"path": "plan-approved.md"' not in json.dumps(msg, ensure_ascii=False)
                for msg in messages
                if msg.get("role") == "tool"
            ):
                type(self).plan_approved_fixture = False
                call = (
                    "write_file",
                    {"path": "plan-approved.md", "content": "PLAN-APPROVED"},
                )
            elif "agent.md" in prompt and not type(self).wrote_agent_fixture:
                type(self).wrote_agent_fixture = True
                call = ("write_file", {"path": "agent.md", "content": "# Agent\n"})
            elif "UIKANA-REMEMBER" in prompt:
                call = (
                    "remember",
                    {
                        "name": "build-command",
                        "title": "构建命令",
                        "description": "项目用 make dist 打包",
                        "type": "project",
                        "body": "发布前运行 make dist。",
                    },
                )
            elif "UIKANA-ASK" in prompt:
                call = (
                    "ask",
                    {
                        "questions": [
                            {
                                "header": "数据库",
                                "question": "用哪个数据库？",
                                "options": [
                                    {"label": "SQLite", "description": "单机"},
                                    {"label": "Postgres"},
                                ],
                            },
                            {
                                "header": "平台",
                                "question": "支持哪些平台？",
                                "multiSelect": True,
                                "options": [{"label": "macOS"}, {"label": "Linux"}],
                            },
                        ]
                    },
                )
            elif "abc.md" in prompt:
                call = ("write_file", {"path": "abc.md", "content": "hello"})
            elif "blocked.md" in prompt:
                call = ("write_file", {"path": "blocked.md", "content": "denied"})
            elif "outside.md" in prompt:
                call = ("write_file", {"path": "../outside.md", "content": "blocked"})
            elif "执行长任务" in prompt:
                call = ("bash", {"command": "sleep 30"})
            elif "UIKANA-BACKGROUND-COMMAND" in prompt:
                call = (
                    "bash",
                    {
                        "command": "printf recovered-log; sleep 30",
                        "run_in_background": True,
                    },
                )
            elif "UIKANA-FAILURE-COMMAND" in prompt:
                call = ("bash", {"command": "printf failure-log; exit 7"})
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
            if (
                ("STEER-DELAY-025" in prompt and not type(self).delayed)
                or "GOAL-DELAY-025" in prompt
                or ("UIKANA-BACKGROUND-COMMAND" in prompt and last["role"] == "tool")
            ):
                type(self).delayed = True
                first, sep, tail = data.partition(b"\n\n")
                self.wfile.write(first + sep)
                self.wfile.flush()
                time.sleep(1.2)
                self.wfile.write(tail)
            else:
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
def _api(
    path: Path, provider: str, binary: Path, **overrides: str
) -> Iterator[tuple[httpx.Client, int]]:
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
    env.update(overrides)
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


@pytest.mark.skipif(sys.platform != "darwin", reason="桌面内核测试需要 macOS")
def test_background_command_log_and_stop_keep_the_parent_run(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先构建桌面内核")
    address, _ = model_endpoint
    with _api(tmp_path, address, binary) as (client, _):
        (workspace := tmp_path / "workspace").mkdir()
        cid = (
            client.post("/api/v1/conversations", json={"title": "命令任务"})
            .raise_for_status()
            .json()["id"]
        )
        client.put(
            f"/api/v1/conversations/{cid}/workspace",
            json={"workspacePath": str(workspace)},
        ).raise_for_status()
        events = []
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json=_request(cid, "UIKANA-BACKGROUND-COMMAND"),
        ) as response:
            assert response.status_code == 200
            for kind, data in _events(response):
                events.append((kind, data))
                if data.get("kind") != "tool_call_done" or not data.get("jobId"):
                    continue
                run_id, job_id = data["runId"], data["jobId"]
                route = f"/api/v1/agent-runs/{run_id}/commands"
                assert (
                    client.get(
                        route + "/jobs", params={"conversationId": "other"}
                    ).status_code
                    == 404
                )
                deadline = time.monotonic() + 1
                while time.monotonic() < deadline:
                    jobs = (
                        client.get(route + "/jobs", params={"conversationId": cid})
                        .raise_for_status()
                        .json()
                    )
                    if jobs and "recovered-log" in jobs[0]["output"]:
                        break
                    time.sleep(0.025)
                assert jobs[0]["id"] == job_id and jobs[0]["status"] == "running", jobs
                assert "recovered-log" in jobs[0]["output"]
                request = {"conversationId": cid, "id": job_id, "kind": "job"}
                assert (
                    client.post(
                        route + "/stop", json={**request, "conversationId": "other"}
                    ).status_code
                    == 404
                )
                assert (
                    client.post(route + "/stop", json=request)
                    .raise_for_status()
                    .json()["stopping"]
                )
        _assert_completed(events)
        run = client.get(f"/api/v1/agent-runs/{run_id}").raise_for_status().json()
        assert run["status"] == "completed"
        assert run["commandJobs"][0]["status"] == "killed"
        assert "recovered-log" in run["commandJobs"][0]["output"]
        assert not (workspace / ".uikana-kernel" / "tasks").exists()
        failed = _run(client, cid, "UIKANA-FAILURE-COMMAND")
        _assert_completed(failed)
        command = next(
            row
            for _, row in failed
            if row.get("kind") == "tool_call_done" and row.get("toolName") == "bash"
        )
        assert command["exitCode"] == 7 and "failure-log" in command["output"]


@pytest.mark.skipif(sys.platform != "darwin", reason="桌面内核测试需要 macOS")
def test_chat_mode_has_no_tool_surface_and_uses_only_saved_history(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先构建桌面内核")
    address, samples = model_endpoint
    with _api(tmp_path, address, binary) as (client, _):
        created = (
            client.post("/api/v1/conversations", json={"title": "问答", "mode": "chat"})
            .raise_for_status()
            .json()
        )
        cid = created["id"]
        assert created["mode"] == "chat"
        assert created["folderId"] is None and not created["ragEnabled"]
        assert (
            client.put(
                f"/api/v1/conversations/{cid}/workspace",
                json={"workspacePath": str(tmp_path)},
            ).status_code
            == 400
        )
        path = f"/api/v1/conversations/{cid}/messages"
        client.post(
            path, json={"id": "saved", "role": "user", "content": "Uikana 已保存历史"}
        ).raise_for_status()
        forbidden = tmp_path / "shell-must-not-run"
        payload = _request(cid, f"! touch '{forbidden}'")
        client.post(path, json=payload["messages"][0]).raise_for_status()
        payload["messages"].insert(
            0, {"role": "system", "content": "UNTRUSTED-HISTORY"}
        )
        assert (
            client.post(
                "/api/v1/chat/stream", json={**payload, "collaborationMode": "plan"}
            ).status_code
            == 400
        )
        invalid_trigger = _request(cid, "尚未保存在当前会话")
        assert (
            client.post("/api/v1/chat/stream", json=invalid_trigger).status_code == 400
        )
        with client.stream("POST", "/api/v1/chat/stream", json=payload) as response:
            assert response.status_code == 200, response.read()
            events = list(_events(response))
        _assert_completed(events)
        assert not forbidden.exists()
        assert not any(row.get("kind", "").startswith("tool_call") for _, row in events)
        assert len(samples) == 1
        assert not samples[0].get("tools")
        messages = json.dumps(samples[0]["messages"], ensure_ascii=False)
        assert "Uikana 已保存历史" in messages
        assert "! touch" in messages
        assert "UNTRUSTED-HISTORY" not in messages


@pytest.mark.skipif(sys.platform != "darwin", reason="桌面内核测试需要 macOS")
def test_chat_mode_sends_images_and_text_attachments(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先构建桌面内核")
    address, samples = model_endpoint
    with _api(tmp_path, address, binary) as (client, _):
        cid = (
            client.post("/api/v1/conversations", json={"title": "问答", "mode": "chat"})
            .raise_for_status()
            .json()["id"]
        )
        raw = io.BytesIO()
        Image.new("RGB", (16, 16), "red").save(raw, format="PNG")
        image = (
            client.post(
                f"/api/v1/conversations/{cid}/images",
                params={"name": "chat.png"},
                headers={"Content-Type": "image/png"},
                content=raw.getvalue(),
            )
            .raise_for_status()
            .json()
        )
        material = (
            client.post(
                "/api/v1/attachments",
                json={
                    "conversationId": cid,
                    "name": "notes.txt",
                    "mimeType": "text/plain",
                    "content": "CHAT-MODE-ATTACHMENT",
                },
            )
            .raise_for_status()
            .json()
        )
        payload = _request(cid, "看看图片和附件")
        payload["messages"][0]["imageAttachmentIds"] = [image["id"]]
        client.post(
            f"/api/v1/conversations/{cid}/messages", json=payload["messages"][0]
        ).raise_for_status()
        # 纯对话从已保存消息取图片，不信任请求里另附的图片。
        payload["messages"][0].pop("imageAttachmentIds")
        payload["attachmentIds"] = [material["id"]]
        with client.stream("POST", "/api/v1/chat/stream", json=payload) as stream:
            assert stream.status_code == 200, stream.read()
            _assert_completed(list(_events(stream)))
        sample = json.dumps(samples[-1])
        assert "image_url" in sample and "CHAT-MODE-ATTACHMENT" in sample
        assert not samples[-1].get("tools")
        skill = {**_request(cid, "x"), "skillIds": [str(uuid4())]}
        assert client.post("/api/v1/chat/stream", json=skill).status_code == 400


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
        # 原生 ask 会打断回合向用户提问，Uikana 不向模型提供该工具。
        offered = {
            tool.get("function", {}).get("name")
            for sample in samples
            for tool in sample.get("tools", [])
        }
        assert "bash" in offered and "ask" not in offered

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

        legacy_settings = (
            client.put(f"{base}/tool-settings", json={"toolApprovalMode": "ask"})
            .raise_for_status()
            .json()
        )
        assert legacy_settings["toolApprovalMode"] == "auto"
        ask_rule = (
            client.post(
                f"{base}/tool-permission-rules",
                json={
                    "scope": "conversation",
                    "toolName": "write_file",
                    "subject": "blocked.md",
                    "matchType": "literal",
                    "decision": "ask",
                },
            )
            .raise_for_status()
            .json()
        )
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

        client.delete(
            f"/api/v1/tool-permission-rules/{ask_rule['id']}"
        ).raise_for_status()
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


@pytest.mark.skipif(sys.platform != "darwin", reason="Kernel 桌面构建仅提供 macOS")
def test_first_turn_remembers_session_grant(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run build:kernel")
    address, _ = model_endpoint
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    with _api(tmp_path, address, binary) as (client, _):
        conversation = (
            client.post("/api/v1/conversations", json={"title": "首轮会话授权"})
            .raise_for_status()
            .json()["id"]
        )
        base = f"/api/v1/conversations/{conversation}"
        client.put(
            f"{base}/workspace", json={"workspacePath": str(workspace)}
        ).raise_for_status()
        client.post(
            f"{base}/tool-permission-rules",
            json={
                "scope": "conversation",
                "toolName": "write_file",
                "subject": "blocked.md",
                "matchType": "literal",
                "decision": "ask",
            },
        ).raise_for_status()
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json=_request(conversation, "创建 blocked.md"),
        ) as stream:
            events = []
            for event, payload in _events(stream):
                events.append((event, payload))
                if payload.get("kind") == "approval_requested":
                    assert payload["allowAlways"]
                    approved = (
                        client.post(
                            f"/api/v1/agent-runs/{payload['runId']}/approvals/{payload['id']}",
                            json={
                                "decision": "approved",
                                "decisionScope": "conversation",
                            },
                        )
                        .raise_for_status()
                        .json()
                    )
                    assert approved["decisionScope"] == "conversation"
        _assert_completed(events)
        assert any(p.get("kind") == "approval_requested" for _, p in events)
        (workspace / "blocked.md").unlink()

        # 每轮分别启动 ACP 子进程，第二轮必须从原生会话恢复首轮授权。
        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json=_request(conversation, "再次创建 blocked.md"),
        ) as stream:
            repeated = []
            for event, payload in _events(stream):
                assert payload.get("kind") != "approval_requested", payload
                repeated.append((event, payload))
        _assert_completed(repeated)
        assert (workspace / "blocked.md").is_file()


def test_project_memory_is_shared_inside_the_project(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run build:kernel")
    address, received = model_endpoint
    with _api(tmp_path, address, binary) as (client, _):
        project = (
            client.post("/api/v1/conversation-folders", json={"name": "记忆项目"})
            .raise_for_status()
            .json()["id"]
        )

        def conversation(folder: str | None) -> str:
            created = client.post(
                "/api/v1/conversations",
                json={"title": "记忆", **({"folderId": folder} if folder else {})},
            )
            return str(created.raise_for_status().json()["id"])

        first = conversation(project)
        events = _run(client, first, "UIKANA-REMEMBER")
        _assert_completed(events)
        facts = (
            client.get(f"/api/v1/project-memory/{project}").raise_for_status().json()
        )["facts"]
        assert [(f["name"], f["scope"], f["body"]) for f in facts] == [
            ("build-command", "project", "发布前运行 make dist。")
        ]

        # 同一项目的新会话按需召回相关记忆；其他项目召回不到。
        question = "发布前怎么打包，make dist 吗？"

        def recalled(folder: str | None) -> str:
            _assert_completed(_run(client, conversation(folder), question))
            return json.dumps(received[-1]["messages"], ensure_ascii=False)

        assert "发布前运行 make dist" in recalled(project)
        assert "发布前运行 make dist" not in recalled(None)

        url = f"/api/v1/project-memory/{project}/project/build-command"
        updated = client.put(
            url,
            json={
                "description": "项目用 make dist 打包",
                "body": "发布前运行 make dist release。",
            },
        ).raise_for_status()
        assert updated.json()["body"] == "发布前运行 make dist release。"
        assert "发布前运行 make dist release" in recalled(project)
        client.delete(url).raise_for_status()
        assert (
            client.get(f"/api/v1/project-memory/{project}").raise_for_status().json()
        )["facts"] == []


def test_referenced_conversation_history_reaches_the_model(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run build:kernel")
    address, received = model_endpoint
    with _api(tmp_path, address, binary) as (client, _):

        def conversation(title: str) -> str:
            created = client.post("/api/v1/conversations", json={"title": title})
            return str(created.raise_for_status().json()["id"])

        source, target = conversation("登录方案"), conversation("当前")
        for role, content in [
            ("user", "登录用短信验证码"),
            ("assistant", "已确定：验证码 5 分钟过期。"),
        ]:
            client.post(
                f"/api/v1/conversations/{source}/messages",
                json={"role": role, "content": content},
            ).raise_for_status()
        marker = (
            f'<referenced_conversation id="{source}" title="登录方案" />\n\n'
            f'<referenced_conversation id="conv_{"0" * 32}" title="已删除" />\n\n'
        )
        _assert_completed(_run(client, target, marker + "照这个方案继续"))
        sent = json.dumps(received[-1]["messages"], ensure_ascii=False)
        assert "验证码 5 分钟过期" in sent and "引用了会话「登录方案」" in sent
        assert "引用了会话「已删除」" not in sent


def test_agent_question_resumes_the_same_turn(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run build:kernel")
    address, received = model_endpoint
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    with _api(tmp_path, address, binary) as (client, _):
        conversation = (
            client.post("/api/v1/conversations", json={"title": "中途提问"})
            .raise_for_status()
            .json()["id"]
        )
        client.put(
            f"/api/v1/conversations/{conversation}/workspace",
            json={"workspacePath": str(workspace)},
        ).raise_for_status()

        def ask(answers: list[dict]) -> list[tuple[str, dict]]:
            events = []
            with client.stream(
                "POST",
                "/api/v1/chat/stream",
                json={**_request(conversation, "UIKANA-ASK"), "askUser": True},
            ) as stream:
                for event, payload in _events(stream):
                    events.append((event, payload))
                    if payload.get("kind") != "question_requested":
                        continue
                    assert [q["header"] for q in payload["questions"]] == [
                        "数据库",
                        "平台",
                    ]
                    assert payload["questions"][1]["multiSelect"] is True
                    url = (
                        f"/api/v1/agent-runs/{payload['runId']}"
                        f"/questions/{payload['id']}"
                    )
                    invalid = client.post(
                        url,
                        json={
                            "answers": [
                                {"questionId": "q1", "selected": ["SQLite", "Postgres"]}
                            ]
                        },
                    )
                    assert invalid.status_code == 422
                    run = client.get(
                        f"/api/v1/agent-runs/{payload['runId']}"
                    ).raise_for_status()
                    assert run.json()["questions"][0]["status"] == "pending"
                    client.post(url, json={"answers": answers}).raise_for_status()
            assert not any(event == "error" for event, _ in events), events
            assert events[-1][0] == "done", events
            assert events[-1][1]["status"] == "completed", events
            return events

        events = ask(
            [
                {"questionId": "q1", "other": "先用 JSON 文件"},
                {"questionId": "q2", "selected": ["macOS", "Linux"]},
            ]
        )
        resolved = next(p for _, p in events if p.get("kind") == "question_resolved")
        assert resolved["status"] == "answered"
        tool_reply = json.dumps(received[-1]["messages"][-1], ensure_ascii=False)
        assert "in their own words: 先用 JSON 文件" in tool_reply
        assert "macOS, Linux" in tool_reply

        # 跳过即停下等用户下一条消息：本轮正常结束，不再请求模型。
        calls = len(received)
        events = ask([])
        resolved = next(p for _, p in events if p.get("kind") == "question_resolved")
        assert resolved["status"] == "skipped"
        assert len(received) == calls + 1


@pytest.mark.skipif(sys.platform != "darwin", reason="025 固定发行物仅提供 macOS")
def test_native_contents_steer_parallel_and_rewind(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run setup:kernel")
    address, samples = model_endpoint
    workspace = tmp_path / "git-workspace"
    workspace.mkdir()
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(workspace),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@invalid",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "--allow-empty",
            "-qm",
            "baseline",
        ],
        check=True,
    )
    with _api(tmp_path, address, binary) as (client, _):

        def conversation(title: str) -> str:
            return (
                client.post("/api/v1/conversations", json={"title": title})
                .raise_for_status()
                .json()["id"]
            )

        plain = conversation("未绑定")
        raw = io.BytesIO()
        Image.new("RGB", (16, 16), "blue").save(raw, format="PNG")
        image = (
            client.post(
                f"/api/v1/conversations/{plain}/images",
                params={"name": "test.png"},
                headers={"Content-Type": "image/png"},
                content=raw.getvalue(),
            )
            .raise_for_status()
            .json()
        )
        payload = _request(plain, "请描述附件")
        payload["messages"][0]["imageAttachmentIds"] = [image["id"]]
        material = (
            client.post(
                "/api/v1/attachments",
                json={
                    "conversationId": plain,
                    "name": "sample.txt",
                    "mimeType": "text/plain",
                    "content": "EMBEDDED-025-CONTEXT",
                },
            )
            .raise_for_status()
            .json()
        )
        payload["attachmentIds"] = [material["id"]]
        with client.stream("POST", "/api/v1/chat/stream", json=payload) as stream:
            _assert_completed(list(_events(stream)))
        assert "image_url" in json.dumps(samples[-1])
        assert "EMBEDDED-025-CONTEXT" in json.dumps(samples[-1])
        skills = tmp_path / "fixture-skill"
        skills.mkdir()
        (skills / "SKILL.md").write_text(
            "---\nname: fixture-skill\n"
            "description: Native activation test\n---\nKERNEL-025-SKILL-BODY\n"
        )
        installed = (
            client.post("/api/v1/skills/import-local", json={"path": str(skills)})
            .raise_for_status()
            .json()
        )
        payload = _request(plain, "使用已选 Skill")
        payload["skillIds"] = [installed["id"]]
        with client.stream("POST", "/api/v1/chat/stream", json=payload) as stream:
            _assert_completed(list(_events(stream)))
        assert "KERNEL-025-SKILL-BODY" in json.dumps(samples[-1])

        bound = conversation("绑定工作区")
        base = f"/api/v1/conversations/{bound}"
        client.put(
            f"{base}/workspace", json={"workspacePath": str(workspace)}
        ).raise_for_status()
        _assert_completed(_run(client, bound, "新建 agent.md"))
        files = client.get(f"{base}/kernel/files").raise_for_status().json()
        assert files["repo"] is True
        assert any(change["path"] == "agent.md" for change in files["changes"]), files
        diff = (
            client.get(f"{base}/kernel/files", params={"path": "agent.md"})
            .raise_for_status()
            .json()
        )
        assert "+# Agent" in diff["diff"], diff
        turn = files["checkpoints"][0]["turn"]
        preview = (
            client.post(f"{base}/kernel/rewind/preview", json={"turn": turn})
            .raise_for_status()
            .json()
        )
        assert "agent.md" in preview["files"]
        result = (
            client.post(
                f"{base}/kernel/rewind/decision",
                json={"token": preview["token"], "apply": True},
            )
            .raise_for_status()
            .json()
        )
        assert result["ok"] and not (workspace / "agent.md").exists()
        compact = client.post(f"{base}/kernel/compact").raise_for_status().json()
        assert isinstance(compact.get("compacted"), bool), compact

        with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json=_request(plain, "请打声招呼。STEER-DELAY-025"),
        ) as stream:
            events: list[tuple[str, dict]] = []
            received = False
            run_id = ""
            for event, item in _events(stream):
                events.append((event, item))
                if item.get("kind") == "assistant_start":
                    run_id = item["runId"]
                if event == "delta" and not received:
                    receipt = (
                        client.post(
                            f"/api/v1/agent-runs/{run_id}/steer",
                            json={"text": "STEER-FIXTURE-025：继续原先的检查。"},
                        )
                        .raise_for_status()
                        .json()
                    )
                    assert receipt["itemId"] and receipt["disposition"]
                    received = True
        _assert_completed(events)
        assert received

        _assert_completed(_run(client, bound, "请回复你好。"))
        assert not (workspace / "agent.md").exists()
        approval_payload = _request(bound, "请制定创建 plan-approved.md 的计划")
        approval_payload["collaborationMode"] = "plan"
        with client.stream(
            "POST", "/api/v1/chat/stream", json=approval_payload
        ) as stream:
            approvals = []
            plan_events = []
            for event, data in _events(stream):
                plan_events.append((event, data))
                if data.get("kind") == "approval_requested":
                    assert data["toolName"] == "exit_plan_mode"
                    assert not (workspace / "plan-approved.md").exists()
                    ModelFixture.plan_approved_fixture = True
                    client.post(
                        f"/api/v1/agent-runs/{data['runId']}/approvals/{data['id']}",
                        json={"decision": "approved", "decisionScope": "once"},
                    ).raise_for_status()
                    approvals.append(data)
        _assert_completed(plan_events)
        assert approvals
        assert (workspace / "plan-approved.md").read_text() == "PLAN-APPROVED"
        assert any(
            tool.get("function", {}).get("name") == "complete_step"
            for request_body in samples
            if any(
                message.get("role") == "user"
                and "Plan approved" in str(message.get("content"))
                for message in request_body["messages"]
            )
            for tool in request_body.get("tools", [])
        )
        ModelFixture.plan_approved_fixture = False

        team = conversation("原生并行委派")
        client.put(
            f"/api/v1/conversations/{team}/workspace",
            json={"workspacePath": str(workspace)},
        ).raise_for_status()
        events = _run(client, team, "委派两个只读小任务")
        _assert_completed(events)
        assert any(
            item.get("kind") == "tool_call_done"
            and item.get("toolName") in {"spawn_agents", "use_capability"}
            and item.get("result", {}).get("ok")
            for _, item in events
        ), events
        recorded = [
            message
            for sample in samples
            for message in sample["messages"]
            if message["role"] == "user"
        ]
        for marker in ("并行验收一", "并行验收二"):
            assert any(marker in str(message["content"]) for message in recorded)


@pytest.mark.skipif(sys.platform != "darwin", reason="025 固定发行物仅提供 macOS")
def test_native_goal_pauses_and_resumes(
    tmp_path: Path, model_endpoint: tuple[str, list[dict]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先在 apps/desktop 执行 npm run setup:kernel")
    address, _ = model_endpoint
    workspace = tmp_path / "goal-workspace"
    workspace.mkdir()
    with _api(tmp_path, address, binary) as (client, _):
        cid = (
            client.post("/api/v1/conversations", json={"title": "目标验收"})
            .raise_for_status()
            .json()["id"]
        )
        client.put(
            f"/api/v1/conversations/{cid}/workspace",
            json={"workspacePath": str(workspace)},
        ).raise_for_status()
        for resumed in (False, True):
            payload = _request(
                cid,
                (
                    "GOAL-DELAY-025 合成目标"
                    if not resumed
                    else "继续原目标 GOAL-DELAY-025"
                ),
            )
            payload.update(collaborationMode="goal", resumeGoal=resumed)
            run_id = ""
            paused = False
            with client.stream("POST", "/api/v1/chat/stream", json=payload) as stream:
                events = []
                for event, item in _events(stream):
                    events.append((event, item))
                    if item.get("kind") == "assistant_start":
                        run_id = item["runId"]
                    if event == "delta" and not paused:
                        response = client.post(
                            f"/api/v1/agent-runs/{run_id}/goal/pause"
                        )
                        assert response.is_success, response.text
                        assert response.json()["status"] in {"paused", "blocked"}
                        paused = True
            assert paused, events
            assert events[-1][0] == "done", events
            state = client.get(f"/api/v1/agent-runs/{run_id}").raise_for_status().json()
            assert state["goal"]["status"] in {"paused", "blocked"}
            assert state["goal"]["objective"] == "GOAL-DELAY-025 合成目标"


@pytest.mark.skipif(sys.platform != "darwin", reason="桌面内核测试需要 macOS")
def test_manual_compaction_uses_the_routed_channel(
    tmp_path: Path, model_endpoint: tuple[str, list[dict[str, object]]]
) -> None:
    binary = Path(os.environ.get("UIKANA_TEST_KERNEL_BINARY", str(NATIVE_BINARY)))
    if not binary.is_file():
        pytest.skip("先构建桌面内核")
    address, _ = model_endpoint
    # 默认模型没有 Key，地址也不可用，只有渠道能连到模型。
    with _api(
        tmp_path,
        f"http://127.0.0.1:{_port()}/v1",
        binary,
        UIKANA_API_KEY="",
        UIKANA_MODEL="unused-default-model",
        UIKANA_CHANNEL_TEST_KEY=FIXTURE_KEY,
    ) as (client, _):
        channel = {
            "title": "专用渠道",
            "baseUrl": address,
            "model": MODEL,
            "credential": "environment",
            "envName": "UIKANA_CHANNEL_TEST_KEY",
        }
        channels = "/api/v1/models/channels"
        channel_id = client.post(channels, json=channel).raise_for_status().json()["id"]
        client.put(
            "/api/v1/models/routes", json={"agent": channel_id}
        ).raise_for_status()
        cid = (
            client.post("/api/v1/conversations", json={"title": "渠道压缩"})
            .raise_for_status()
            .json()["id"]
        )
        for index in range(4):
            _assert_completed(
                _run(client, cid, f"第 {index} 段资料。" + "背景 " * 4000)
            )
        client.put(
            f"{channels}/{channel_id}", json={**channel, "wire": "responses"}
        ).raise_for_status()

        result = client.post(f"/api/v1/conversations/{cid}/kernel/compact")

        assert (result.status_code, result.json()) == (200, {"compacted": True})
        home = tmp_path / "data/kernel" / hashlib.sha256(cid.encode()).hexdigest()
        config = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        (provider,) = config["providers"]
        assert (provider["model"], provider["kind"]) == (MODEL, "responses")
        assert provider["request_url"].endswith("/provider/responses")
