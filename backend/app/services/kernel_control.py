"""Kernel 原生检查点与压缩，仅在会话空闲时打开私有控制进程。"""

import asyncio
import hashlib
import os
import secrets
import signal
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

import httpx
from anyio import CancelScope

from app.errors import ApiError
from app.services.kernel_extensions import workspace_root
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import JsonObject

if TYPE_CHECKING:
    from app.services.kernel_runtime import KernelRuntime


@dataclass(frozen=True)
class NativeSession:
    home: Path
    root: Path
    transcript: Path
    id: str
    bound: bool


@dataclass
class RewindPreview:
    stack: AsyncExitStack
    client: httpx.AsyncClient
    session: NativeSession
    expiry: asyncio.TimerHandle
    token: str
    plan_id: str


class KernelControl:
    def __init__(self, runtime: "KernelRuntime") -> None:
        self.runtime = runtime
        self.busy: set[str] = set()
        self.previews: dict[str, RewindPreview] = {}

    async def session(self, conversation_id: str) -> NativeSession:
        store = self.runtime.store
        workspace = await WorkspaceSettingsService(store).get_workspace(conversation_id)
        key = hashlib.sha256(conversation_id.encode()).hexdigest()
        root = workspace_root(workspace.workspace_path, store.data_dir, key)
        home = store.data_dir / "kernel" / key
        async with store.transaction():
            mapping = store.read_json(f"kernel/conversations/{key}.json") or {}
        transcript = mapping.get("transcript")
        session_id = mapping.get("sessionId")
        if (
            mapping.get("cwd") != str(root)
            or not isinstance(transcript, str)
            or not isinstance(session_id, str)
        ):
            raise ApiError(
                404, "kernel_session_missing", "此会话尚无 Kernel 检查点。"
            )
        path = (home / transcript).resolve()
        if (
            home.resolve() != home
            or not path.is_relative_to(home / "sessions")
            or not path.is_file()
        ):
            raise ApiError(
                404, "kernel_session_missing", "此会话的 Kernel 记录不可用。"
            )
        return NativeSession(
            home, root, path, session_id, bool(workspace.workspace_path)
        )

    @asynccontextmanager
    async def hold(self, conversation_id: str) -> AsyncIterator[None]:
        if self.runtime.conversation_busy(conversation_id):
            raise ApiError(409, "kernel_turn_busy", "请在当前操作完成后重试。")
        self.busy.add(conversation_id)
        try:
            yield
        finally:
            self.busy.discard(conversation_id)

    @staticmethod
    @asynccontextmanager
    async def client(
        binary: Path | None, session: NativeSession
    ) -> AsyncIterator[httpx.AsyncClient]:
        if binary is None or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ApiError(503, "kernel_binary_missing", "Kernel 程序缺失。")
        with TemporaryDirectory(
            prefix="uikana-kernel-control-", dir=session.home
        ) as temp:
            directory = Path(temp)
            address_file = directory / "address"
            token = secrets.token_urlsafe(32)
            token_file = directory / "token"
            fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(token)
            env = {
                key: os.environ[key]
                for key in ("HOME", "LANG", "LC_ALL", "TMPDIR", "USER")
                if key in os.environ
            }
            env.update(
                KERNEL_HOME=str(session.home),
                NO_PROXY="127.0.0.1,localhost",
                PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            )
            process = await asyncio.create_subprocess_exec(
                str(binary.resolve()),
                "serve",
                "-model",
                "uikana",
                "-dir",
                str(session.root),
                "-resume",
                str(session.transcript),
                "-addr",
                "127.0.0.1:0",
                "-port-file",
                str(address_file),
                "-auth",
                "token",
                "-token-file",
                str(token_file),
                "-no-open",
                env=env,
                cwd=session.home,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                async with asyncio.timeout(8):
                    while not address_file.is_file():
                        if process.returncode is not None:
                            raise ApiError(
                                502,
                                "kernel_control_failed",
                                "Kernel 检查点进程未启动。",
                            )
                        await asyncio.sleep(0.03)
                host, _, port = address_file.read_text().strip().partition(":")
                if (
                    host != "127.0.0.1"
                    or not port.isascii()
                    or not port.isdecimal()
                    or not 1 <= int(port) <= 65535
                ):
                    raise ApiError(
                        502, "kernel_control_failed", "Kernel 控制地址无效。"
                    )
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{port}",
                    trust_env=False,
                    timeout=25,
                    headers={"Authorization": f"Bearer {token}"},
                ) as client:
                    status = await KernelControl.request(client, "GET", "/status")
                    if not isinstance(status, dict) or status.get(
                        "workspaceRoot"
                    ) != str(session.root):
                        raise ApiError(
                            409,
                            "kernel_workspace_changed",
                            "Kernel 检查点的工作区已变化。",
                        )
                    yield client
            except (TimeoutError, OSError):
                raise ApiError(
                    502, "kernel_control_failed", "Kernel 控制进程不可用。"
                ) from None
            finally:
                with CancelScope(shield=True):
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                    try:
                        await asyncio.wait_for(process.wait(), 2)
                    except TimeoutError:
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
                        await process.wait()

    @staticmethod
    async def request(
        client: httpx.AsyncClient, method: str, path: str, **options: Any
    ) -> Any:
        try:
            result = await client.request(method, path, **options)
            if result.status_code == 204:
                return {}
            if (
                method == "POST"
                and path in {"/rewind/commit", "/rewind/prepare"}
                and result.is_error
            ):
                raise ApiError(
                    409,
                    "kernel_rewind_conflict",
                    "Kernel 未应用回退，请刷新检查点后重试。",
                )
            result.raise_for_status()
            return result.json()
        except (httpx.HTTPError, ValueError):
            raise ApiError(
                502, "kernel_control_failed", "Kernel 原生操作未完成。"
            ) from None

    @staticmethod
    def checked_path(root: Path, path: str) -> str:
        candidate = Path(path)
        if (
            candidate.is_absolute()
            or not candidate.parts
            or ".." in candidate.parts
            or not (root / candidate).resolve().is_relative_to(root)
        ):
            raise ApiError(422, "kernel_path_invalid", "文件必须位于绑定的工作区。")
        return candidate.as_posix()

    async def files(
        self, binary: Path | None, conversation_id: str, path: str | None
    ) -> JsonObject:
        async with self.hold(conversation_id):
            try:
                session = await self.session(conversation_id)
            except ApiError as error:
                if error.code == "kernel_session_missing" and path is None:
                    return {"repo": False, "changes": [], "checkpoints": []}
                raise
            if not session.bound:
                return {"repo": False, "changes": [], "checkpoints": []}
            git_marker = session.root / ".git"
            git_root = git_marker.exists() and not git_marker.is_symlink()
            async with self.client(binary, session) as client:
                if path is not None:
                    if not git_root:
                        raise ApiError(
                            409,
                            "kernel_git_root_required",
                            "逐文件 Diff 需要绑定 Git 仓库根目录。",
                        )
                    diff = await self.request(
                        client,
                        "GET",
                        "/changes/diff",
                        params={"path": self.checked_path(session.root, path)},
                    )
                    if not isinstance(diff, dict):
                        raise ApiError(
                            502, "kernel_control_failed", "Kernel 未返回有效 Diff。"
                        )
                    return diff
                changes = (
                    await self.request(client, "GET", "/changes")
                    if git_root
                    else {"repo": False, "changes": []}
                )
                checkpoints = await self.request(client, "GET", "/checkpoints")
                if not isinstance(changes, dict) or not isinstance(checkpoints, list):
                    raise ApiError(
                        502, "kernel_control_failed", "Kernel 未返回有效检查点。"
                    )
                return {**changes, "checkpoints": checkpoints}

    async def preview(
        self, binary: Path | None, conversation_id: str, turn: int
    ) -> JsonObject:
        if len(self.previews) >= 4:
            raise ApiError(409, "kernel_rewind_busy", "请先完成已打开的回退确认。")
        stack = AsyncExitStack()
        try:
            await stack.enter_async_context(self.hold(conversation_id))
            session = await self.session(conversation_id)
            if not session.bound:
                raise ApiError(
                    409, "kernel_workspace_required", "文件回退需要绑定工作区。"
                )
            client = await stack.enter_async_context(self.client(binary, session))
            plan = await self.request(
                client, "POST", "/rewind/prepare", json={"turn": turn, "scope": "code"}
            )
            if not isinstance(plan, dict) or not isinstance(plan.get("planId"), str):
                raise ApiError(
                    502, "kernel_control_failed", "Kernel 未返回有效回退计划。"
                )
            if not plan.get("canFiles") or not plan.get("files"):
                raise ApiError(
                    409, "kernel_rewind_empty", "这个检查点没有可回退的文件。"
                )
            for file in plan["files"]:
                self.checked_path(session.root, file)
            token = secrets.token_urlsafe(24)
            loop = asyncio.get_running_loop()

            def expire() -> None:
                loop.create_task(self.discard(conversation_id, token))

            self.previews[conversation_id] = RewindPreview(
                stack,
                client,
                session,
                loop.call_later(90, expire),
                token,
                plan["planId"],
            )
            return {
                "token": token,
                "turn": turn,
                "files": plan["files"],
                "coverage": plan.get("coverage"),
                "coverageGaps": plan.get("coverageGaps", []),
            }
        except BaseException:
            with CancelScope(shield=True):
                await stack.aclose()
            raise

    def take_preview(self, conversation_id: str, token: str) -> RewindPreview | None:
        preview = self.previews.get(conversation_id)
        if preview is None or not secrets.compare_digest(preview.token, token):
            return None
        del self.previews[conversation_id]
        preview.expiry.cancel()
        return preview

    async def discard(self, conversation_id: str, token: str) -> None:
        preview = self.take_preview(conversation_id, token)
        if preview is not None:
            with CancelScope(shield=True):
                await preview.stack.aclose()

    async def commit(self, conversation_id: str, token: str) -> JsonObject:
        preview = self.take_preview(conversation_id, token)
        if preview is None:
            raise ApiError(
                409, "kernel_rewind_expired", "回退确认已过期，请重新预览。"
            )
        with CancelScope(shield=True):
            try:
                if await self.session(conversation_id) != preview.session:
                    raise ApiError(
                        409,
                        "kernel_workspace_changed",
                        "会话或工作区已变化，请重新预览。",
                    )
                result = await self.request(
                    preview.client,
                    "POST",
                    "/rewind/commit",
                    json={"planId": preview.plan_id},
                )
                if not isinstance(result, dict) or result.get("ok") is not True:
                    raise ApiError(
                        409,
                        "kernel_rewind_conflict",
                        "Kernel 未应用回退，文件可能已发生变化。",
                    )
                return result
            finally:
                await preview.stack.aclose()
        raise ApiError(502, "kernel_control_failed", "Kernel 回退已中断。")

    async def close(self) -> None:
        for conversation_id, preview in list(self.previews.items()):
            await self.discard(conversation_id, preview.token)
