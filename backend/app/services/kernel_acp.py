"""Kernel stdio transport. ACP frames and child diagnostics use separate pipes."""

import asyncio
import json
import logging
import os
import signal
from pathlib import Path
from typing import Any

from app.store import JsonObject

logger = logging.getLogger(__name__)
_FRAME_LIMIT = 8 * 1024 * 1024


class AcpError(Exception):
    """ACP failed without exposing an upstream error body or process arguments."""


class AcpClient:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process
        self._sequence = 0
        self._diagnostics = asyncio.create_task(self._drain_stderr())

    @classmethod
    async def start(cls, binary: Path, home: Path, mode: str) -> "AcpClient":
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
        process = await asyncio.create_subprocess_exec(
            str(binary),
            "acp",
            "--model",
            "uikana",
            "--permission-mode",
            mode,
            "--workspace-only",
            "--sandbox-network",
            "off",
            "--sandbox-bash",
            "enforce",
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
            stdin.write(frame.encode("utf-8") + b"\n")
            await stdin.drain()
        except (ConnectionError, OSError) as error:
            raise AcpError("ACP stdin closed") from error

    async def request(self, method: str, params: JsonObject) -> int:
        self._sequence += 1
        await self.send(id=self._sequence, method=method, params=params)
        return self._sequence

    async def receive(self) -> JsonObject:
        stdout = self.process.stdout
        assert stdout is not None
        try:
            line = await stdout.readline()
            packet = json.loads(line)
        except (UnicodeError, ValueError, RecursionError) as error:
            raise AcpError("Invalid ACP frame") from error
        if not isinstance(packet, dict) or packet.get("jsonrpc") != "2.0":
            raise AcpError("Invalid ACP frame")
        return packet

    @staticmethod
    def result(packet: JsonObject) -> JsonObject:
        value = packet.get("result")
        if packet.get("error") is not None or not isinstance(value, dict):
            raise AcpError("ACP request failed")
        return value

    async def reject(self, packet: JsonObject) -> None:
        await self.send(
            id=packet["id"],
            error={"code": -32601, "message": "Unsupported client capability"},
        )

    async def call(self, method: str, params: JsonObject) -> JsonObject:
        async with asyncio.timeout(20):
            request_id = await self.request(method, params)
            while True:
                packet = await self.receive()
                if "method" in packet and "id" in packet:
                    await self.reject(packet)
                elif "method" not in packet and packet.get("id") == request_id:
                    return self.result(packet)

    async def _drain_stderr(self) -> None:
        stderr = self.process.stderr
        assert stderr is not None
        had_diagnostics = False
        while await stderr.read(8192):
            had_diagnostics = True
        if had_diagnostics:
            # 上游诊断可能包含用户文件和工具参数，仅记录是否收到。
            logger.debug("Kernel ACP 子进程产生了诊断输出。")

    async def close(self, session_id: str | None, *, cancel: bool) -> None:
        if session_id and self.process.returncode is None:
            try:
                async with asyncio.timeout(0.6):
                    if cancel:
                        await self.send(
                            method="session/cancel", params={"sessionId": session_id}
                        )
                    else:
                        await self.call("session/close", {"sessionId": session_id})
            except (AcpError, TimeoutError):
                pass
        if self.process.stdin is not None:
            self.process.stdin.close()
        # 先消费余下 stdout，避免管道写满使进程无法正常退出。
        stdout = self.process.stdout
        assert stdout is not None

        async def drain() -> None:
            while await stdout.read(8192):
                pass

        drain_task = asyncio.create_task(drain())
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
            # Kernel 退出后也收掉同组的工具子进程。
            self._signal_group(signal.SIGKILL)
        finally:
            drain_task.cancel()
            self._diagnostics.cancel()
            await asyncio.gather(drain_task, self._diagnostics, return_exceptions=True)

    def _signal_group(self, value: signal.Signals) -> None:
        try:
            os.killpg(self.process.pid, value)
        except ProcessLookupError:
            pass
