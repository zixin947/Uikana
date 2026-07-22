from __future__ import annotations

import asyncio
import gzip
import importlib.metadata
import json
import os
import socket
import subprocess
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpcore
import httpx
import pytest
from mcp.client.stdio import StdioServerParameters, stdio_client

from mcp_spike import (
    MAX_STDERR_BYTES,
    BoundedAsyncTransport,
    McpSpikeError,
    PinnedNetworkBackend,
    SafeStderrRing,
    ValidatedHttpTarget,
    _free_port,
    _self_command,
    _stop_process_group,
    _wait_for_port,
    canonical_workspace,
    probe_http,
    probe_stdio,
    resolve_streamable_http_target,
    run_self_test,
    validate_streamable_http_url,
    verify_http_cancel,
    verify_stdio_cancel,
)


class RecordingNetworkBackend(httpcore.AsyncNetworkBackend):
    def __init__(self) -> None:
        self.connected_hosts: list[tuple[str, int]] = []

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        del timeout, local_address, socket_options
        self.connected_hosts.append((host, port))
        return httpcore.AsyncMockStream([])

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        del path, timeout, socket_options
        raise AssertionError("MCP HTTP 不应使用 Unix socket。")

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class CountingOverflowStream(httpx.AsyncByteStream):
    def __init__(self, limit: int) -> None:
        self._chunks = [b"x" * (64 * 1024)] * (limit // (64 * 1024)) + [b"x"]
        self.yielded_bytes = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            self.yielded_bytes += len(chunk)
            yield chunk

    async def aclose(self) -> None:
        return None


class SingleChunkStream(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self._content = content
        self.yielded = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        self.yielded = True
        yield self._content

    async def aclose(self) -> None:
        return None


class StaticResponseTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        stream: httpx.AsyncByteStream,
        headers: dict[str, str],
    ) -> None:
        self._stream = stream
        self._headers = headers
        self.request: httpx.Request | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.request = request
        return httpx.Response(
            200,
            headers=self._headers,
            stream=self._stream,
            request=request,
        )


@asynccontextmanager
async def running_http_server(workspace: Path) -> AsyncIterator[str]:
    port = _free_port()
    command, args = _self_command("serve-http", "--port", str(port))
    process = await asyncio.create_subprocess_exec(
        command,
        *args,
        cwd=workspace,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        await _wait_for_port(port)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        await _stop_process_group(process)


@asynccontextmanager
async def raw_http_server(response: bytes) -> AsyncIterator[str]:
    async def handle(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        await reader.read(65536)
        writer.write(response)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    socket_name = server.sockets[0].getsockname()
    try:
        yield f"http://127.0.0.1:{socket_name[1]}/mcp"
    finally:
        server.close()
        await server.wait_closed()


def process_exists(pid: int) -> bool:
    result = subprocess.run(
        ["/bin/ps", "-o", "stat=", "-p", str(pid)],
        check=False,
        capture_output=True,
        text=True,
    )
    return bool(result.stdout.strip())


async def wait_until_processes_exit(*pids: int) -> None:
    for _ in range(100):
        if all(not process_exists(pid) for pid in pids):
            return
        await asyncio.sleep(0.05)
    pytest.fail("MCP 进程组未在限时内清理。")


def test_official_mcp_sdk_is_exact_stable_mit_release() -> None:
    distribution = importlib.metadata.distribution("mcp")
    assert distribution.version == "1.28.1"
    assert distribution.metadata["License"] == "MIT"
    assert not distribution.version.startswith("2.")


@pytest.mark.anyio
async def test_stdio_initialize_list_call_restart_and_cancel(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command, args = _self_command("serve-stdio")

    first = await probe_stdio(command=command, args=args, workspace=workspace)
    restarted = await probe_stdio(command=command, args=args, workspace=workspace)
    cancelled = await verify_stdio_cancel(
        command=command,
        args=args,
        workspace=workspace,
    )

    assert first == {"transport": "stdio", "toolCount": 3, "called": "echo"}
    assert restarted == first
    assert cancelled is True


@pytest.mark.anyio
async def test_http_initialize_list_call_restart_and_cancel(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    async with running_http_server(workspace) as url:
        first = await probe_http(url=url)
        restarted = await probe_http(url=url)
        cancelled = await verify_http_cancel(url=url)

    assert first == {
        "transport": "streamable-http",
        "toolCount": 3,
        "called": "echo",
    }
    assert restarted == first
    assert cancelled is True


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["malformed", "crash"])
async def test_stdio_malformed_and_crash_have_safe_errors(
    tmp_path: Path,
    mode: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command, args = _self_command(mode)

    with pytest.raises(McpSpikeError) as captured:
        await probe_stdio(
            command=command,
            args=args,
            workspace=workspace,
            timeout_seconds=1,
        )

    assert captured.value.code == "mcp_protocol_error"
    assert str(tmp_path) not in str(captured.value)


@pytest.mark.anyio
async def test_stdio_timeout_and_oversize_are_bounded(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command, args = _self_command("serve-stdio")

    with pytest.raises(McpSpikeError) as timeout:
        await probe_stdio(
            command=command,
            args=args,
            workspace=workspace,
            call_name="wait",
            call_args={"delay": 2.0},
            call_timeout_seconds=0.05,
        )
    with pytest.raises(McpSpikeError) as oversize:
        await probe_stdio(
            command=command,
            args=args,
            workspace=workspace,
            call_name="oversized",
            call_args={"size": 1024 * 1024},
        )

    assert timeout.value.code == "mcp_timeout"
    assert oversize.value.code == "mcp_result_too_large"


@pytest.mark.anyio
async def test_http_oversize_redirect_and_malformed_are_safe(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    async with running_http_server(workspace) as url:
        with pytest.raises(McpSpikeError) as oversize:
            await probe_http(
                url=url,
                response_limit=64 * 1024,
                call_name="oversized",
                call_args={"size": 128 * 1024},
            )

    redirect_response = (
        b"HTTP/1.1 307 Temporary Redirect\r\n"
        b"Location: http://169.254.169.254/latest/meta-data\r\n"
        b"Content-Length: 0\r\nConnection: close\r\n\r\n"
    )
    async with raw_http_server(redirect_response) as url:
        with pytest.raises(McpSpikeError) as redirect:
            await probe_http(url=url)

    malformed_body = b'{"not":'
    malformed_response = (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(malformed_body)}\r\n".encode()
        + b"Connection: close\r\n\r\n"
        + malformed_body
    )
    async with raw_http_server(malformed_response) as url:
        with pytest.raises(McpSpikeError) as malformed:
            await probe_http(url=url)

    assert oversize.value.code == "mcp_result_too_large"
    assert redirect.value.code == "mcp_ssrf_denied"
    assert malformed.value.code == "mcp_protocol_error"


@pytest.mark.anyio
async def test_http_ssrf_policy_and_workspace_realpath(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    link = tmp_path / "workspace-link"
    link.symlink_to(workspace, target_is_directory=True)

    def public_address(
        host: str,
        port: int,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        address = "93.184.216.34" if host == "public.example" else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", public_address)
    assert canonical_workspace(link) == workspace.resolve()
    assert (
        await validate_streamable_http_url("https://public.example/mcp")
        == "https://public.example/mcp"
    )
    assert (
        await validate_streamable_http_url("http://127.0.0.1:8000/mcp")
        == "http://127.0.0.1:8000/mcp"
    )

    denied = [
        "http://public.example/mcp",
        "https://user:password@public.example/mcp",
        "https://public.example/mcp#fragment",
        "file:///tmp/server",
    ]
    for url in denied:
        with pytest.raises(McpSpikeError) as captured:
            await validate_streamable_http_url(url)
        assert captured.value.code == "mcp_ssrf_denied"

    def private_address(
        _host: str,
        port: int,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]

    monkeypatch.setattr(socket, "getaddrinfo", private_address)
    with pytest.raises(McpSpikeError) as metadata:
        await validate_streamable_http_url("https://metadata.example/mcp")
    assert metadata.value.code == "mcp_ssrf_denied"


@pytest.mark.anyio
async def test_http_connection_uses_only_pinned_dns_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver_calls = 0

    def alternating_dns(
        _host: str,
        port: int,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        nonlocal resolver_calls
        resolver_calls += 1
        address = "93.184.216.34" if resolver_calls == 1 else "169.254.169.254"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", alternating_dns)
    target = await resolve_streamable_http_target("https://rebind.example/mcp")
    recording = RecordingNetworkBackend()
    backend = PinnedNetworkBackend(target, recording)

    await backend.connect_tcp("rebind.example", 443)

    assert resolver_calls == 1
    assert target.address == "93.184.216.34"
    assert recording.connected_hosts == [("93.184.216.34", 443)]
    assert recording.connected_hosts[0][0] != "169.254.169.254"


@pytest.mark.anyio
async def test_pinned_transport_does_not_resolve_hostname_during_real_connect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received_request = b""

    async def handle(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        nonlocal received_request
        received_request = await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Content-Length: 2\r\nConnection: close\r\n\r\n{}"
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    resolver_calls = 0

    def alternating_dns(
        _host: str,
        resolved_port: int,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        nonlocal resolver_calls
        resolver_calls += 1
        address = "127.0.0.1" if resolver_calls == 1 else "169.254.169.254"
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (address, resolved_port),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", alternating_dns)
    url = f"http://localhost:{port}/mcp"
    target = await resolve_streamable_http_target(url)
    try:
        async with httpx.AsyncClient(
            transport=BoundedAsyncTransport(target),
        ) as client:
            response = await client.get(url)
    finally:
        server.close()
        await server.wait_closed()

    assert response.json() == {}
    assert resolver_calls == 1
    assert f"host: localhost:{port}".encode() in received_request.lower()


@pytest.mark.anyio
@pytest.mark.parametrize("declared_length", [None, "16"])
async def test_json_body_is_bounded_without_trusting_content_length(
    declared_length: str | None,
) -> None:
    target = ValidatedHttpTarget(
        url="https://safe.example/mcp",
        host="safe.example",
        port=443,
        address="93.184.216.34",
    )
    stream = CountingOverflowStream(1024 * 1024)
    headers = {"content-type": "application/json"}
    if declared_length is not None:
        headers["content-length"] = declared_length
    transport = BoundedAsyncTransport(
        target,
        1024 * 1024,
        transport=StaticResponseTransport(stream, headers),
    )

    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(McpSpikeError) as captured:
            await client.get(target.url)

    assert captured.value.code == "mcp_result_too_large"
    assert stream.yielded_bytes == 1024 * 1024 + 1


@pytest.mark.anyio
async def test_compressed_response_is_rejected_before_decode_expansion() -> None:
    target = ValidatedHttpTarget(
        url="https://safe.example/mcp",
        host="safe.example",
        port=443,
        address="93.184.216.34",
    )
    compressed = gzip.compress(b"data: " + (b"x" * (2 * 1024 * 1024)))
    stream = SingleChunkStream(compressed)
    inner = StaticResponseTransport(
        stream,
        {
            "content-type": "text/event-stream",
            "content-encoding": "gzip",
            "content-length": str(len(compressed)),
        },
    )
    transport = BoundedAsyncTransport(target, 1024 * 1024, transport=inner)

    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(McpSpikeError) as captured:
            await client.get(target.url)

    assert captured.value.code == "mcp_result_too_large"
    assert stream.yielded is False
    assert inner.request is not None
    assert inner.request.headers["accept-encoding"] == "identity"


def test_stderr_ring_redacts_and_bounds_sensitive_data(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    secret = "opaque-secret-value"
    ring = SafeStderrRing(workspace=workspace.resolve(), secrets=[secret])
    ring.ingest(
        f"failure at {workspace}/secret.md Authorization: Bearer {secret}\n"
        f"api_key={secret}\n" + ("x" * (MAX_STDERR_BYTES + 1024))
    )
    ring.finish()

    assert len(ring.text.encode()) <= MAX_STDERR_BYTES
    assert secret not in ring.text
    assert str(workspace) not in ring.text


def test_stderr_redaction_survives_every_chunk_boundary(tmp_path: Path) -> None:
    workspace = (tmp_path / "workspace").resolve()
    workspace.mkdir()
    known_secret = "known-split-secret"
    cases = [
        (f"cwd={workspace}/private.txt\n", str(workspace)),
        (f"value={known_secret}\n", known_secret),
        ("Authorization: Bearer bearer-split-secret\n", "bearer-split-secret"),
        ("api_key=api-split-secret\n", "api-split-secret"),
        ("token=token-split-secret\n", "token-split-secret"),
        ("password=password-split-secret\n", "password-split-secret"),
    ]

    for message, sensitive_value in cases:
        for split_at in range(len(message) + 1):
            ring = SafeStderrRing(workspace=workspace, secrets=[known_secret])
            ring.ingest(message[:split_at])
            ring.ingest(message[split_at:])
            ring.finish()
            assert sensitive_value not in ring.text


def test_stderr_overlong_record_drops_tail_until_newline(tmp_path: Path) -> None:
    workspace = (tmp_path / "workspace").resolve()
    workspace.mkdir()
    leaked_tail = "unknown-secret-after-reset"
    ring = SafeStderrRing(workspace=workspace)

    ring.ingest(("x" * (64 * 1024)) + "api_key=")
    ring.ingest(leaked_tail + "\nnext-safe-record\n")
    ring.finish()

    assert leaked_tail not in ring.text
    assert "[stderr 超长记录已隐藏]" in ring.text
    assert "next-safe-record" in ring.text


@pytest.mark.anyio
async def test_stdio_stderr_flood_is_drained_into_safe_ring(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    secret = "runtime-stderr-secret"
    ring = SafeStderrRing(workspace=workspace.resolve(), secrets=[secret])
    command, args = _self_command("serve-stdio-flood")

    result = await probe_stdio(
        command=command,
        args=args,
        workspace=workspace,
        stderr_ring=ring,
        env={"UIKANA_MCP_SPIKE_SECRET": secret},
    )

    assert result["transport"] == "stdio"
    assert len(ring.text.encode()) <= MAX_STDERR_BYTES
    assert "TAIL_MARKER" in ring.text
    assert secret not in ring.text
    assert str(workspace) not in ring.text


@pytest.mark.anyio
async def test_sdk_stdio_process_group_cleanup_has_no_orphan(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    pid_file = tmp_path / "pids.json"
    command, args = _self_command("stubborn", "--pid-file", str(pid_file))
    parameters = StdioServerParameters(command=command, args=args, cwd=workspace)

    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr_file:
        async with stdio_client(parameters, errlog=stderr_file):
            for _ in range(100):
                if pid_file.exists():
                    break
                await asyncio.sleep(0.02)
            assert pid_file.exists()
            pids = json.loads(pid_file.read_text(encoding="utf-8"))

    await wait_until_processes_exit(pids["parent"], pids["child"])


@pytest.mark.anyio
async def test_self_test_uses_isolated_data_dir_and_refuses_business_store(
    tmp_path: Path,
) -> None:
    result = await run_self_test(tmp_path / "isolated-data")
    assert result["ok"] is True
    assert result["stdio"]["cancelled"] is True
    assert result["streamableHttp"]["cancelled"] is True

    business_data = tmp_path / "business-data"
    (business_data / "store" / "v1").mkdir(parents=True)
    with pytest.raises(McpSpikeError) as captured:
        await run_self_test(business_data)
    assert captured.value.code == "mcp_workspace_invalid"
    assert not os.listdir(business_data / "store" / "v1")
