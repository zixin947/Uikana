"""MCP SDK 双 transport 与安全边界的一次性技术 Spike。"""

from __future__ import annotations

import argparse
import asyncio
import codecs
import contextlib
import ipaddress
import json
import os
import re
import signal
import socket
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, BinaryIO, cast
from urllib.parse import urlsplit

import httpcore
import httpx
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP
from mcp.shared.exceptions import McpError

MAX_RESULT_BYTES = 1024 * 1024
MAX_STDERR_BYTES = 256 * 1024
MAX_STDERR_PENDING_CHARS = 64 * 1024
DEFAULT_TIMEOUT_SECONDS = 15.0
_SAFE_ERROR_MESSAGES = {
    "mcp_cancelled": "MCP 调用已取消。",
    "mcp_process_crashed": "MCP Server 进程已退出。",
    "mcp_protocol_error": "MCP Server 返回了无效协议数据。",
    "mcp_result_too_large": "MCP Server 返回内容超过安全上限。",
    "mcp_ssrf_denied": "MCP Server 地址不符合安全规则。",
    "mcp_timeout": "MCP Server 调用超时。",
    "mcp_transport_error": "MCP Server 连接失败。",
    "mcp_workspace_invalid": "MCP 工作区不可用。",
}
_SECRET_PATTERN = re.compile(
    r"(?i)(authorization\s*[:=]\s*bearer\s+|api[_-]?key\s*[:=]\s*|"
    r"token\s*[:=]\s*|password\s*[:=]\s*)([^\s\"']+|\"[^\"]*\"|'[^']*')"
)


class McpSpikeError(RuntimeError):
    """只携带稳定错误码与中文安全摘要。"""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(_SAFE_ERROR_MESSAGES[code])


class SafeStderrRing:
    """按完整记录流式脱敏 stderr，只保存有界尾部。"""

    def __init__(
        self,
        *,
        workspace: Path,
        secrets: Sequence[str] = (),
        limit: int = MAX_STDERR_BYTES,
    ) -> None:
        self._workspace = str(workspace)
        self._secrets = tuple(secret for secret in secrets if secret)
        self._limit = limit
        self._data = b""
        self._pending = ""
        self._dropping_overlong_record = False

    def ingest(self, value: str) -> None:
        """接收任意分块；不在记录边界前输出可能不完整的敏感值。"""

        for part in value.splitlines(keepends=True):
            ends_record = part.endswith(("\n", "\r"))
            if self._dropping_overlong_record:
                if ends_record:
                    self._append("[stderr 超长记录已隐藏]\n")
                    self._dropping_overlong_record = False
                continue
            self._pending += part
            if len(self._pending) > MAX_STDERR_PENDING_CHARS:
                self._pending = ""
                if ends_record:
                    self._append("[stderr 超长记录已隐藏]\n")
                else:
                    self._dropping_overlong_record = True
            elif ends_record:
                self._commit_pending()

    def finish(self) -> None:
        """流结束时安全提交最后一条未换行记录。"""

        if self._dropping_overlong_record:
            self._append("[stderr 超长记录已隐藏]\n")
            self._dropping_overlong_record = False
            self._pending = ""
            return
        self._commit_pending()

    def _commit_pending(self) -> None:
        if not self._pending:
            return
        self._append(self._sanitize(self._pending))
        self._pending = ""

    def _sanitize(self, value: str) -> str:
        sanitized = value.replace(self._workspace, "<workspace>")
        for secret in self._secrets:
            sanitized = sanitized.replace(secret, "***")
        return _SECRET_PATTERN.sub(lambda match: f"{match.group(1)}***", sanitized)

    def _append(self, value: str) -> None:
        encoded = value.encode("utf-8", errors="replace")
        self._data = (self._data + encoded)[-self._limit :]

    @property
    def text(self) -> str:
        return self._data.decode("utf-8", errors="replace")


@dataclass(frozen=True)
class ValidatedHttpTarget:
    url: str
    host: str
    port: int
    address: str


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """连接时只使用预先验证的 IP，Host 与 TLS SNI 仍由原请求保留。"""

    def __init__(
        self,
        target: ValidatedHttpTarget,
        backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self._target = target
        self._backend = backend or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        if host.rstrip(".").lower() != self._target.host or port != self._target.port:
            raise McpSpikeError("mcp_ssrf_denied")
        return await self._backend.connect_tcp(
            self._target.address,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        raise McpSpikeError("mcp_ssrf_denied")

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class _HttpcoreResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream: Any) -> None:
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._stream:
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class PinnedAsyncTransport(httpx.AsyncBaseTransport):
    def __init__(self, target: ValidatedHttpTarget) -> None:
        self._target = target
        self._pool = httpcore.AsyncConnectionPool(
            network_backend=PinnedNetworkBackend(target),
            retries=0,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if (
            request.url.host.rstrip(".").lower() != self._target.host
            or request.url.port != self._target.port
        ):
            raise McpSpikeError("mcp_ssrf_denied")
        extensions = dict(request.extensions)
        extensions["sni_hostname"] = self._target.host
        response = await self._pool.handle_async_request(
            httpcore.Request(
                method=request.method,
                url=httpcore.URL(
                    scheme=request.url.raw_scheme,
                    host=request.url.raw_host,
                    port=request.url.port,
                    target=request.url.raw_path,
                ),
                headers=request.headers.raw,
                content=request.stream,
                extensions=extensions,
            )
        )
        return httpx.Response(
            response.status,
            headers=response.headers,
            stream=_HttpcoreResponseStream(response.stream),
            extensions=response.extensions,
            request=request,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()


class _BoundedByteStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream, limit: int) -> None:
        self._stream = stream
        self._limit = limit

    async def __aiter__(self) -> AsyncIterator[bytes]:
        received = 0
        async for chunk in self._stream:
            received += len(chunk)
            if received > self._limit:
                raise McpSpikeError("mcp_result_too_large")
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()


class BoundedAsyncTransport(httpx.AsyncBaseTransport):
    """在 SDK 解析前限制单个 HTTP response body。"""

    def __init__(
        self,
        target: ValidatedHttpTarget,
        limit: int = MAX_RESULT_BYTES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._limit = limit
        self._transport = transport or PinnedAsyncTransport(target)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # 禁止透明解压后的体积膨胀绕过 wire-byte 上限。
        request.headers["accept-encoding"] = "identity"
        response = await self._transport.handle_async_request(request)
        if 300 <= response.status_code < 400:
            await response.aclose()
            raise McpSpikeError("mcp_ssrf_denied")
        content_encoding = response.headers.get("content-encoding", "").strip().lower()
        if content_encoding not in {"", "identity"}:
            await response.aclose()
            raise McpSpikeError("mcp_result_too_large")
        content_length = response.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > self._limit:
                    await response.aclose()
                    raise McpSpikeError("mcp_result_too_large")
            except ValueError:
                await response.aclose()
                raise McpSpikeError("mcp_protocol_error") from None
        content_type = response.headers.get("content-type", "").split(";", 1)[0]
        if content_type == "application/json":
            content = bytearray()
            async for chunk in cast(httpx.AsyncByteStream, response.stream):
                if len(content) + len(chunk) > self._limit:
                    await response.aclose()
                    raise McpSpikeError("mcp_result_too_large")
                content.extend(chunk)
            if content:
                try:
                    json.loads(content)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    raise McpSpikeError("mcp_protocol_error") from None
            return httpx.Response(
                response.status_code,
                headers=response.headers,
                content=bytes(content),
                extensions=response.extensions,
                request=request,
            )
        response.stream = _BoundedByteStream(
            cast(httpx.AsyncByteStream, response.stream),
            self._limit,
        )
        return response

    async def aclose(self) -> None:
        await self._transport.aclose()


def canonical_workspace(workspace: Path) -> Path:
    try:
        canonical = workspace.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise McpSpikeError("mcp_workspace_invalid") from error
    if not canonical.is_dir():
        raise McpSpikeError("mcp_workspace_invalid")
    return canonical


async def resolve_streamable_http_target(url: str) -> ValidatedHttpTarget:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise McpSpikeError("mcp_ssrf_denied")
    host = parsed.hostname.rstrip(".").lower()
    loopback_name = host == "localhost"
    if parsed.scheme == "http" and not loopback_name:
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise McpSpikeError("mcp_ssrf_denied")
        except ValueError:
            raise McpSpikeError("mcp_ssrf_denied") from None
    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo,
            host,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except OSError as error:
        raise McpSpikeError("mcp_ssrf_denied") from error
    addresses = {str(info[4][0]) for info in infos}
    if not addresses:
        raise McpSpikeError("mcp_ssrf_denied")
    for raw_address in addresses:
        address = ipaddress.ip_address(raw_address)
        if address.is_loopback:
            continue
        if (
            address.is_private
            or address.is_link_local
            or address.is_multicast
            or address.is_unspecified
            or address.is_reserved
        ):
            raise McpSpikeError("mcp_ssrf_denied")
    return ValidatedHttpTarget(
        url=url,
        host=host,
        port=parsed.port or (443 if parsed.scheme == "https" else 80),
        address=sorted(addresses)[0],
    )


async def validate_streamable_http_url(url: str) -> str:
    return (await resolve_streamable_http_target(url)).url


async def _drain_stderr_pipe(read_pipe: BinaryIO, ring: SafeStderrRing) -> None:
    reader = asyncio.StreamReader(limit=64 * 1024)
    protocol = asyncio.StreamReaderProtocol(reader)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: protocol,
        read_pipe,
    )
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while chunk := await reader.read(64 * 1024):
            ring.ingest(decoder.decode(chunk))
        ring.ingest(decoder.decode(b"", final=True))
        ring.finish()
    finally:
        transport.close()


def _ensure_result_size(result: Any) -> None:
    if hasattr(result, "model_dump_json"):
        encoded = result.model_dump_json(by_alias=True).encode("utf-8")
    else:
        encoded = json.dumps(result, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_RESULT_BYTES:
        raise McpSpikeError("mcp_result_too_large")


def _safe_transport_error(error: BaseException) -> McpSpikeError:
    if isinstance(error, McpSpikeError):
        return error
    if isinstance(error, TimeoutError):
        return McpSpikeError("mcp_timeout")
    if isinstance(error, McpError) and error.error.code == 408:
        return McpSpikeError("mcp_timeout")
    if isinstance(error, BaseExceptionGroup):
        for nested in error.exceptions:
            mapped = _safe_transport_error(nested)
            if mapped.code != "mcp_protocol_error":
                return mapped
    return McpSpikeError("mcp_protocol_error")


@asynccontextmanager
async def stdio_session(
    *,
    command: str,
    args: list[str],
    workspace: Path,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    env: dict[str, str] | None = None,
    stderr_ring: SafeStderrRing | None = None,
    message_handler: Any = None,
) -> AsyncIterator[ClientSession]:
    canonical = canonical_workspace(workspace)
    ring = stderr_ring or SafeStderrRing(workspace=canonical)
    parameters = StdioServerParameters(
        command=command,
        args=args,
        env=env,
        cwd=canonical,
    )
    read_fd, write_fd = os.pipe()
    read_pipe = os.fdopen(read_fd, "rb", buffering=0)
    write_pipe = os.fdopen(
        write_fd,
        "w",
        encoding="utf-8",
        errors="replace",
        buffering=1,
    )
    drain_task = asyncio.create_task(_drain_stderr_pipe(read_pipe, ring))
    try:
        async with stdio_client(parameters, errlog=write_pipe) as streams:
            write_pipe.close()
            async with ClientSession(
                streams[0],
                streams[1],
                read_timeout_seconds=timedelta(seconds=timeout_seconds),
                message_handler=message_handler,
            ) as session:
                await session.initialize()
                yield session
    finally:
        if not write_pipe.closed:
            write_pipe.close()
        try:
            await asyncio.wait_for(asyncio.shield(drain_task), timeout=5)
        except TimeoutError:
            drain_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await drain_task
        read_pipe.close()


@asynccontextmanager
async def http_session(
    *,
    url: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    response_limit: int = MAX_RESULT_BYTES,
    headers: dict[str, str] | None = None,
    message_handler: Any = None,
) -> AsyncIterator[ClientSession]:
    target = await resolve_streamable_http_target(url)
    transport = BoundedAsyncTransport(target, response_limit)
    async with httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,
        timeout=timeout_seconds,
        headers=headers,
    ) as client:
        try:
            async with streamable_http_client(
                target.url,
                http_client=client,
            ) as streams:
                async with ClientSession(
                    streams[0],
                    streams[1],
                    read_timeout_seconds=timedelta(seconds=timeout_seconds),
                    message_handler=message_handler,
                ) as session:
                    await session.initialize()
                    yield session
        except httpx.TooManyRedirects as error:
            raise McpSpikeError("mcp_ssrf_denied") from error


async def probe_stdio(
    *,
    command: str,
    args: list[str],
    workspace: Path,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    call_name: str = "echo",
    call_args: dict[str, Any] | None = None,
    call_timeout_seconds: float | None = None,
    stderr_ring: SafeStderrRing | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        async with stdio_session(
            command=command,
            args=args,
            workspace=workspace,
            timeout_seconds=timeout_seconds,
            stderr_ring=stderr_ring,
            env=env,
        ) as session:
            tools = await session.list_tools()
            result = await session.call_tool(
                call_name,
                call_args or {"text": "ping"},
                read_timeout_seconds=(
                    timedelta(seconds=call_timeout_seconds)
                    if call_timeout_seconds is not None
                    else None
                ),
            )
            _ensure_result_size(result)
            return {
                "transport": "stdio",
                "toolCount": len(tools.tools),
                "called": call_name,
            }
    except asyncio.CancelledError:
        raise
    except BaseException as error:
        raise _safe_transport_error(error) from None


async def probe_http(
    *,
    url: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    response_limit: int = MAX_RESULT_BYTES,
    call_name: str = "echo",
    call_args: dict[str, Any] | None = None,
    call_timeout_seconds: float | None = None,
) -> dict[str, Any]:
    try:
        async with http_session(
            url=url,
            timeout_seconds=timeout_seconds,
            response_limit=response_limit,
        ) as session:
            tools = await session.list_tools()
            result = await session.call_tool(
                call_name,
                call_args or {"text": "ping"},
                read_timeout_seconds=(
                    timedelta(seconds=call_timeout_seconds)
                    if call_timeout_seconds is not None
                    else None
                ),
            )
            _ensure_result_size(result)
            return {
                "transport": "streamable-http",
                "toolCount": len(tools.tools),
                "called": call_name,
            }
    except asyncio.CancelledError:
        raise
    except BaseException as error:
        raise _safe_transport_error(error) from None


async def verify_stdio_cancel(
    *,
    command: str,
    args: list[str],
    workspace: Path,
) -> bool:
    async with stdio_session(
        command=command,
        args=args,
        workspace=workspace,
    ) as session:
        task = asyncio.create_task(
            session.call_tool("wait", {"delay": 30.0}),
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return task.cancelled()


async def verify_http_cancel(*, url: str) -> bool:
    async with http_session(url=url) as session:
        task = asyncio.create_task(
            session.call_tool("wait", {"delay": 30.0}),
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return task.cancelled()


def build_spike_server(*, port: int = 8000) -> FastMCP[Any]:
    server: FastMCP[Any] = FastMCP(
        "uikana-mcp-sdk-spike",
        host="127.0.0.1",
        port=port,
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        log_level="ERROR",
    )

    @server.tool()
    async def echo(text: str) -> str:
        return text

    @server.tool()
    async def wait(delay: float) -> str:
        await asyncio.sleep(delay)
        return "done"

    @server.tool()
    async def oversized(size: int) -> str:
        return "x" * size

    return server


def _run_flood_server() -> None:
    secret = os.environ.get("UIKANA_MCP_SPIKE_SECRET", "missing-secret")
    chunk = b"stderr-flood-" + (b"x" * (64 * 1024 - 13))
    for _ in range(96):
        os.write(2, chunk)
    os.write(
        2,
        (f"\nTAIL_MARKER cwd={Path.cwd()} Authorization: Bearer {secret}\n").encode(),
    )
    build_spike_server().run(transport="stdio")


def _self_command(subcommand: str, *args: str) -> tuple[str, list[str]]:
    if getattr(sys, "frozen", False):
        return sys.executable, ["--mcp-spike", subcommand, *args]
    return sys.executable, [str(Path(__file__).resolve()), subcommand, *args]


async def _wait_for_port(port: int) -> None:
    for _ in range(100):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
            await writer.wait_closed()
            del reader
            return
        except OSError:
            await asyncio.sleep(0.05)
    raise McpSpikeError("mcp_transport_error")


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


async def _stop_process_group(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
        return
    except TimeoutError:
        pass
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    await process.wait()


async def run_self_test(data_dir: Path) -> dict[str, Any]:
    if (data_dir / "store" / "v1").exists():
        raise McpSpikeError("mcp_workspace_invalid")
    root = data_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    command, stdio_args = _self_command("serve-stdio")
    stdio_first = await probe_stdio(
        command=command,
        args=stdio_args,
        workspace=workspace,
    )
    stdio_restart = await probe_stdio(
        command=command,
        args=stdio_args,
        workspace=workspace,
    )
    stdio_cancelled = await verify_stdio_cancel(
        command=command,
        args=stdio_args,
        workspace=workspace,
    )

    port = _free_port()
    http_command, http_args = _self_command("serve-http", "--port", str(port))
    http_process = await asyncio.create_subprocess_exec(
        http_command,
        *http_args,
        cwd=workspace,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        await _wait_for_port(port)
        url = f"http://127.0.0.1:{port}/mcp"
        http_first = await probe_http(url=url)
        http_restart = await probe_http(url=url)
        http_cancelled = await verify_http_cancel(url=url)
    finally:
        await _stop_process_group(http_process)
    return {
        "code": "mcp_spike_ok",
        "ok": True,
        "stdio": {
            "cancelled": stdio_cancelled,
            "runs": [stdio_first, stdio_restart],
        },
        "streamableHttp": {
            "cancelled": http_cancelled,
            "runs": [http_first, http_restart],
        },
    }


def _run_stubborn(pid_file: Path) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = os.fork()
    if child == 0:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        while True:
            signal.pause()
    pid_file.write_text(
        json.dumps({"parent": os.getpid(), "child": child}),
        encoding="utf-8",
    )
    os.chmod(pid_file, 0o600)
    while True:
        signal.pause()


def cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("serve-stdio")
    subparsers.add_parser("serve-stdio-flood")
    http_parser = subparsers.add_parser("serve-http")
    http_parser.add_argument("--port", type=int, required=True)
    subparsers.add_parser("malformed")
    subparsers.add_parser("crash")
    stubborn_parser = subparsers.add_parser("stubborn")
    stubborn_parser.add_argument("--pid-file", type=Path, required=True)
    self_test_parser = subparsers.add_parser("self-test")
    self_test_parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "serve-stdio":
        build_spike_server().run(transport="stdio")
        return 0
    if args.command == "serve-stdio-flood":
        _run_flood_server()
        return 0
    if args.command == "serve-http":
        build_spike_server(port=args.port).run(transport="streamable-http")
        return 0
    if args.command == "malformed":
        print("not-json", flush=True)
        return 0
    if args.command == "crash":
        return 17
    if args.command == "stubborn":
        _run_stubborn(args.pid_file)
        return 0
    if args.command == "self-test":
        try:
            result = asyncio.run(run_self_test(args.data_dir))
        except McpSpikeError as error:
            print(
                json.dumps(
                    {"code": error.code, "message": str(error), "ok": False},
                    ensure_ascii=False,
                )
            )
            return 2
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(cli())
