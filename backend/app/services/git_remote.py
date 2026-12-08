"""Git 面板访问远端：推送与获取。

本地操作在隔离配置下运行。访问远端需要用户自己的凭据助手、SSH 设置和代理，
因此读取系统与全局配置，同时拒绝会替换这些命令的仓库级配置。
"""

import asyncio
import os
import re
import shutil
import signal
from pathlib import Path
from urllib.parse import urlsplit

from app.errors import ApiError
from app.services.network_proxy import NetworkProxy
from app.store import LocalStore

_TIMEOUT = 120
_OUTPUT_LIMIT = 64 * 1024
_CONFIG = (
    "core.hooksPath=" + os.devnull,
    "core.fsmonitor=false",
    "maintenance.auto=false",
    "gc.auto=0",
    "push.gpgSign=false",
    "push.recurseSubmodules=no",
    "fetch.recurseSubmodules=false",
    "submodule.recurse=false",
    "protocol.allow=never",
    "protocol.https.allow=always",
    "protocol.http.allow=always",
    "protocol.ssh.allow=always",
    "protocol.file.allow=always",
)
_PROXY_NAMES = ("http_proxy", "https_proxy", "all_proxy", "no_proxy")
# 仓库级配置可以借这些键执行命令或替换访问方式。
_COMMAND_KEYS = re.compile(
    rb"credential\.(.*\.)?helper"
    rb"|core\.(sshcommand|askpass|gitproxy)"
    rb"|remote\..*\.(uploadpack|receivepack|vcs)"
    rb"|merge\..*\.driver"
    rb"|url\..*"
)
_FAILURES = (
    (
        ("fetch first", "non-fast-forward", "stale info"),
        "git_push_rejected",
        "远端有本地没有的提交，请先拉取。",
    ),
    (
        ("host key verification failed",),
        "git_host_untrusted",
        "尚未信任该 SSH 主机，请先在终端连接一次。",
    ),
    (
        (
            "authentication failed",
            "could not read username",
            "could not read password",
            "terminal prompts disabled",
            "permission denied",
            "returned error: 401",
            "returned error: 403",
        ),
        "git_auth_required",
        "远端拒绝了访问，请先在终端登录该 Git 服务或配置 SSH 密钥。",
    ),
    (
        ("repository not found", "does not appear to be a git repository"),
        "git_remote_missing",
        "远端仓库不存在，或当前账号没有访问权限。",
    ),
    (
        (
            "could not resolve host",
            "failed to connect",
            "couldn't connect",
            "connection refused",
            "connection reset",
            "connection closed",
            "timed out",
            "no route to host",
            "ssl_error",
            "could not resolve proxy",
        ),
        "git_network_failed",
        "无法连接远端，请检查网络和代理设置。",
    ),
)


def check_config(keys: list[bytes]) -> None:
    if any(_COMMAND_KEYS.fullmatch(key) for key in keys):
        raise ApiError(
            409,
            "git_remote_custom",
            "此仓库自定义了远端地址、凭据或合并命令，请在终端中推送和拉取。",
        )


def check_lfs(root: Path, git_dir: Path) -> None:
    attributes = root / ".gitattributes"
    try:
        uses_lfs = (git_dir / "lfs").exists() or (
            attributes.is_file() and b"filter=lfs" in attributes.read_bytes()[:65536]
        )
    except OSError:
        uses_lfs = False
    if uses_lfs:
        raise ApiError(
            409, "git_lfs_unsupported", "此仓库使用 Git LFS，请在终端中推送和拉取。"
        )


def explain_failure(output: str) -> ApiError:
    lowered = output.lower()
    for marks, code, message in _FAILURES:
        if any(mark in lowered for mark in marks):
            return ApiError(409, code, message)
    lines = [
        line.strip()
        for line in output.splitlines()
        if line.startswith(("fatal:", "error:", "remote:", " ! "))
    ]
    # 地址里可能带有账号或令牌。
    detail = re.sub(r"://[^/\s@]+@", "://", "；".join(lines[:3]))[:300]
    return ApiError(
        409,
        "git_remote_failed",
        f"远端操作未完成：{detail}" if detail else "远端操作未完成，请在终端中重试。",
    )


class GitRemote:
    def __init__(self, store: LocalStore, root: Path, git_dir: Path) -> None:
        self.store = store
        self.root = root
        self.git_dir = git_dir

    async def run(self, remote: str, *args: str) -> None:
        url = await self._url(remote, push=args[0] == "push")
        code, output = await self._execute(await self._environment(url), *args)
        if code:
            raise explain_failure(output.decode("utf-8", "replace"))

    async def _url(self, remote: str, *, push: bool) -> str:
        args = ["remote", "get-url", *(["--push"] if push else []), "--", remote]
        code, output = await self._execute({}, *args)
        url = output.decode("utf-8", "replace").strip()
        if code or not url or "\n" in url:
            raise ApiError(409, "git_remote_missing", "当前仓库没有可用的远端地址。")
        is_remote = "://" in url or re.match(r"[^/\\]+:", url)
        if url.startswith("file://") or not is_remote:
            # 工作区内的仓库可能带有自己的钩子，不作为远端使用。
            path = Path(self.root, url.removeprefix("file://")).resolve()
            if path.is_relative_to(self.root):
                raise ApiError(
                    409, "git_remote_custom", "远端位于工作区内，请在终端中操作。"
                )
        return url

    async def _environment(self, url: str) -> dict[str, str]:
        code, output = await self._execute(
            {}, "config", "--global", "--get", "core.sshCommand"
        )
        command = output.decode("utf-8", "replace").strip() if not code else ""
        env = {"GIT_SSH_COMMAND": command or "ssh"}
        if urlsplit(url).scheme in {"http", "https"}:
            proxy = await NetworkProxy(self.store).route(url)
            names = ("http_proxy", "https_proxy") if proxy else ()
            env.update(dict.fromkeys(names, proxy or ""))
        return env

    async def _execute(self, extra: dict[str, str], *args: str) -> tuple[int, bytes]:
        git = shutil.which("git")
        if git is None:
            raise ApiError(503, "git_unavailable", "系统尚未安装 Git。")
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("GIT_")
            and key.lower() not in _PROXY_NAMES
            and key != "SSH_ASKPASS"
        }
        env.update(
            GIT_TERMINAL_PROMPT="0",
            # 空值让 Git 跳过图形密码框。没有终端时 SSH 也不会等待输入。
            GIT_ASKPASS="",
            SSH_ASKPASS_REQUIRE="never",
            LC_ALL="C",
            **extra,
        )
        argv = [git, "--no-pager", f"--git-dir={self.git_dir}", "--work-tree=."]
        for setting in _CONFIG:
            argv += ["-c", setting]
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                *args,
                cwd=self.root,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as error:
            raise ApiError(503, "git_unavailable", "系统 Git 无法启动。") from error
        assert process.stdout is not None
        output = b""
        try:
            async with asyncio.timeout(_TIMEOUT):
                while chunk := await process.stdout.read(8192):
                    output = (output + chunk)[-_OUTPUT_LIMIT:]
                return await process.wait(), output
        except TimeoutError as error:
            raise ApiError(
                504, "git_timeout", "远端长时间没有响应，请检查网络后重试。"
            ) from error
        finally:
            if process.returncode is None:
                # git 会另起 ssh 或 git-remote-https，需要一并结束。
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()
