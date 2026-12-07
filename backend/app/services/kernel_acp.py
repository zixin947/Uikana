"""Kernel stdio transport. One reader dispatches responses and host requests."""

import asyncio
import json
import logging
import os
import signal
from collections.abc import AsyncGenerator
from contextlib import suppress
from pathlib import Path
from typing import Any

from app.store import JsonObject

logger = logging.getLogger(__name__)
_FRAME_LIMIT = 32 * 1024 * 1024


class AcpError(Exception):
    """ACP failed without exposing an upstream error body or process arguments."""

    def __init__(self, message: str, *, code: str = "kernel_protocol_error") -> None:
        super().__init__(message)
        self.code = code


class AcpClient:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self._sequence = 0
        self._pending: dict[int, asyncio.Future[JsonObject]] = {}
        self._updates: asyncio.Queue[JsonObject | bytes | None] = asyncio.Queue()
        self._reader = asyncio.create_task(self._read_stdout())
        self._diagnostics = asyncio.create_task(self._drain_stderr())
        self._write_lock = asyncio.Lock()

    @classmethod
    async def start(
        cls,
        binary: Path,
        home: Path,
        mode: str,
        *,
        workspace_attachments: bool = False,
        chat_only: bool = False,
        conversation_depth: int = 0,
        proxy_environment: dict[str, str] | None = None,
    ) -> "AcpClient":
        env = {
            name: os.environ[name]
            for name in ("HOME", "LANG", "LC_ALL", "TMPDIR", "USER")
            if name in os.environ
        }
        env.update(
            KERNEL_HOME=str(home),
            PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            NO_PROXY="localhost,127.0.0.1,::1",
        )
        if proxy_environment:
            env.update(proxy_environment)
        process = await asyncio.create_subprocess_exec(
            str(binary),
            "acp",
            "--model",
            "uikana",
            "--permission-mode",
            mode,
            "--workspace-only",
            *(("--chat-only",) if chat_only else ()),
            *(
                ("--conversation-depth", str(conversation_depth))
                if conversation_depth
                else ()
            ),
            *(("--workspace-attachments",) if workspace_attachments else ()),
            "--sandbox-network",
            "off",
            "--sandbox-bash",
            "auto" if chat_only else "enforce",
            cwd=home,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=_FRAME_LIMIT,
        )
        return cls(process)

    async def send(self, **fields: Any) -> None:
        stdin = self.process.stdin
        if stdin is None or stdin.is_closing():
            raise AcpError("ACP stdin closed")
        try:
            frame = json.dumps({"jsonrpc": "2.0", **fields}, ensure_ascii=False)
            data = frame.encode("utf-8") + b"\n"
            if len(data) > _FRAME_LIMIT:
                raise AcpError("ACP request too large", code="kernel_prompt_too_large")
            async with self._write_lock:
                stdin.write(data)
                await stdin.drain()
        except (ConnectionError, OSError) as error:
            raise AcpError("ACP stdin closed") from error

    @staticmethod
    def _result(packet: JsonObject) -> JsonObject:
        value = packet.get("result")
        if packet.get("error") is not None or not isinstance(value, dict):
            error = packet.get("error")
            data = error.get("data") if isinstance(error, dict) else None
            code = data.get("code") if isinstance(data, dict) else None
            safe_code = (
                code
                if isinstance(code, str)
                and code
                in {
                    "busy.session_in_use",
                    "session.lease_unprovable",
                    "turn_failed",
                    "inbox.paused",
                    "inbox.closed",
                    "inbox.capacity_items",
                    "inbox.empty",
                }
                else "kernel_request_failed"
            )
            raise AcpError("ACP request failed", code=safe_code)
        return value

    async def _read_stdout(self) -> None:
        stdout = self.process.stdout
        assert stdout is not None
        try:
            while line := await stdout.readline():
                packet = json.loads(line)
                if not isinstance(packet, dict) or packet.get("jsonrpc") != "2.0":
                    break
                if "method" in packet:
                    # 上游异常刷屏时终止连接，防止进程间队列占满宿主内存。
                    if self._updates.qsize() >= 2048:
                        break
                    self._updates.put_nowait(packet)
                    continue
                request_id = packet.get("id")
                if isinstance(request_id, int):
                    waiter = self._pending.get(request_id)
                    if waiter is not None and not waiter.done():
                        waiter.set_result(packet)
        except (UnicodeError, ValueError, RecursionError, OSError):
            logger.debug("Kernel ACP 连接帧读取失败。")
        finally:
            for waiter in self._pending.values():
                if not waiter.done():
                    waiter.set_result({})
            self._updates.put_nowait(None)

    async def call(
        self, method: str, params: JsonObject, *, timeout: float = 20
    ) -> JsonObject:
        if self._reader.done():
            raise AcpError("ACP stdout closed")
        self._sequence += 1
        request_id = self._sequence
        waiter: asyncio.Future[JsonObject] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = waiter
        try:
            async with asyncio.timeout(timeout):
                await self.send(id=request_id, method=method, params=params)
                return self._result(await waiter)
        finally:
            self._pending.pop(request_id, None)

    def push_host_event(self, frame: bytes) -> None:
        self._updates.put_nowait(frame)

    async def updates_until(
        self, completed: asyncio.Task[JsonObject]
    ) -> AsyncGenerator[JsonObject | bytes, None]:
        while not completed.done() or not self._updates.empty():
            if self._updates.empty():
                update = asyncio.create_task(self._updates.get())
                try:
                    await asyncio.wait(
                        (update, completed), return_when=asyncio.FIRST_COMPLETED
                    )
                    if not update.done():
                        return
                    packet = update.result()
                finally:
                    if not update.done():
                        update.cancel()
                    with suppress(asyncio.CancelledError):
                        await update
            else:
                packet = self._updates.get_nowait()
            if packet is None:
                if completed.done():
                    return
                raise AcpError("ACP stdout closed")
            yield packet

    async def reject(self, packet: JsonObject) -> None:
        await self.send(
            id=packet["id"],
            error={"code": -32601, "message": "Unsupported client capability"},
        )

    async def _drain_stderr(self) -> None:
        stderr = self.process.stderr
        assert stderr is not None
        had_diagnostics = False
        while await stderr.read(8192):
            had_diagnostics = True
        if had_diagnostics:
            logger.debug("Kernel ACP 子进程产生了诊断输出。")

    async def close(self, session_id: str | None, *, cancel: bool) -> None:
        if session_id and self.process.returncode is None:
            with suppress(AcpError, TimeoutError):
                async with asyncio.timeout(0.6):
                    if cancel:
                        await self.send(
                            method="session/cancel", params={"sessionId": session_id}
                        )
                    else:
                        await self.call("session/close", {"sessionId": session_id})
        if self.process.stdin is not None:
            self.process.stdin.close()
        try:
            try:
                await asyncio.wait_for(self.process.wait(), 1.2)
            except TimeoutError:
                self._signal_group(signal.SIGTERM)
                try:
                    await asyncio.wait_for(self.process.wait(), 0.7)
                except TimeoutError:
                    self._signal_group(signal.SIGKILL)
                    await self.process.wait()
            self._signal_group(signal.SIGKILL)
        finally:
            self._reader.cancel()
            self._diagnostics.cancel()
            await asyncio.gather(
                self._reader, self._diagnostics, return_exceptions=True
            )

    def _signal_group(self, value: signal.Signals) -> None:
        with suppress(ProcessLookupError):
            os.killpg(self.process.pid, value)
