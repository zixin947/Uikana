import asyncio
import difflib
import hashlib
import os
import shutil
import stat
from pathlib import Path, PureWindowsPath
from weakref import WeakValueDictionary

from app.errors import ApiError
from app.schemas.workspace_git import (
    GitDiffOut,
    GitFileOut,
    GitMutationIn,
    GitRemoteIn,
    GitStatusOut,
)
from app.services.chat_history import ChatHistoryService
from app.services.git_remote import GitRemote, check_config, check_lfs
from app.services.managed_worktrees import (
    check_pointer,
    managed_git_dir,
    managed_paths,
    managed_record,
)
from app.services.workspace_files import WorkspaceFileService
from app.store import LocalStore

_LOCKS: WeakValueDictionary[Path, asyncio.Lock] = WeakValueDictionary()
_OUTPUT_LIMIT = 1024 * 1024
_DIFF_LIMIT = 192 * 1024
_METADATA_LIMIT = 100_000
_IN_PROGRESS = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-apply",
    "rebase-merge",
    "BISECT_START",
    "sequencer",
    "index.lock",
)
_ISOLATED_CONFIG = (
    "core.hooksPath=" + os.devnull,
    "core.fsmonitor=false",
    "core.untrackedCache=false",
    "core.attributesFile=" + os.devnull,
    "core.excludesFile=" + os.devnull,
    "commit.gpgSign=false",
    "maintenance.auto=false",
    "gc.auto=0",
    "submodule.recurse=false",
    "rerere.enabled=false",
    "merge.conflictStyle=merge",
    "protocol.allow=never",
)


def _unsupported() -> ApiError:
    return ApiError(
        409, "git_repository_unsupported", "请选择 Git 元数据位于工作区内的独立仓库。"
    )


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _raise_walk_error(error: OSError) -> None:
    raise error


def _check_metadata(root: Path, worktrees: dict[str, Path] | None = None) -> None:
    git_dir = root / ".git"
    if not git_dir.exists() and not git_dir.is_symlink():
        raise ApiError(404, "git_repository_missing", "当前工作区不是 Git 仓库根目录。")
    if _linked(git_dir) or not git_dir.is_dir():
        raise _unsupported()
    if any(
        (git_dir / path).exists()
        for path in (
            "commondir",
            "config.worktree",
            "objects/info/alternates",
            "objects/info/http-alternates",
        )
    ):
        raise _unsupported()
    worktree_index = git_dir / "worktrees"
    if worktree_index.exists() or worktree_index.is_symlink():
        if _linked(worktree_index) or not worktree_index.is_dir():
            raise _unsupported()
        for item in worktree_index.iterdir():
            expected = (worktrees or {}).get(item.name)
            if expected is None or _linked(item) or not item.is_dir():
                raise _unsupported()
            check_pointer(item / "gitdir", str(expected / ".git"))
            check_pointer(item / "commondir", "../..")
    inspected = 0
    # Git 会查找引用、对象和索引。先防止仓库元数据重定向到工作区外部。
    for directory, directories, files in os.walk(git_dir, onerror=_raise_walk_error):
        for name in directories + files:
            inspected += 1
            if inspected > _METADATA_LIMIT:
                raise ApiError(
                    413, "git_metadata_limit", "仓库元数据超出面板的安全扫描上限。"
                )
            item = Path(directory, name)
            details = item.lstat()
            if _linked(item) or not (
                stat.S_ISDIR(details.st_mode)
                or (stat.S_ISREG(details.st_mode) and details.st_nlink == 1)
            ):
                raise _unsupported()


def _path(root: Path, value: str) -> Path:
    components = value.split("/")
    if (
        PureWindowsPath(value).drive
        or "\\" in value
        or any(
            not part or part.casefold() in {".", "..", ".git", ".ssh", ".gnupg"}
            for part in components
        )
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ApiError(403, "git_path_denied", "请选择仓库内的普通文件。")
    current = root
    for part in components:
        current /= part
        if _linked(current):
            raise ApiError(403, "git_path_denied", "Git 面板不通过链接操作文件。")
    return current


def _status_file(
    root: Path, code: str, path: str
) -> tuple[GitFileOut, tuple[int, ...]]:
    stamp: tuple[int, ...] = ()
    try:
        target = _path(root, path)
        info = target.stat()
        selectable = stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        stamp = (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    except FileNotFoundError:
        selectable = True
    except (ApiError, OSError):
        selectable = False
    return (
        GitFileOut(
            path=path,
            staged=None if code[0] == "." else code[0],
            working=None if code[1] == "." else code[1],
            selectable=selectable,
        ),
        stamp,
    )


class WorkspaceGit:
    def __init__(self, store: LocalStore, conversation_id: str) -> None:
        self.store = store
        self.conversation_id = conversation_id

    async def _root(self) -> Path:
        async with self.store.transaction():
            record = ChatHistoryService(self.store)._require_conversation_record(
                self.conversation_id
            )
            path = record.get("workspace_path")
        if not isinstance(path, str) or not path:
            raise ApiError(409, "workspace_not_bound", "请先为会话绑定工作区。")
        root = await asyncio.to_thread(
            WorkspaceFileService(self.store)._canonical_workspace_root, path
        )
        if self.store.data_dir.resolve().is_relative_to(root):
            raise ApiError(
                403, "protected_path_denied", "Git 仓库不能包含 Uikana 的业务数据目录。"
            )
        return root

    async def _git(
        self,
        root: Path,
        *args: str,
        limit: int = _OUTPUT_LIMIT,
        accept_missing: bool = False,
        global_config: bool = False,
        identity: dict[str, str] | None = None,
        timeout: float = 12,
    ) -> tuple[bytes, bool]:
        git = shutil.which("git")
        if git is None:
            raise ApiError(503, "git_unavailable", "系统尚未安装 Git。")
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("GIT_")
        }
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_OPTIONAL_LOCKS="0",
            GIT_TERMINAL_PROMPT="0",
            GIT_NO_LAZY_FETCH="1",
            LC_ALL="C",
        )
        if not global_config:
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1")
        env.update(identity or {})
        argv = [git, "--no-pager", "--literal-pathspecs"]
        if global_config or (args[0] == "config" and "--file" in args):
            argv += [f"--git-dir={os.devnull}"]
        else:
            argv += [f"--git-dir={managed_git_dir(self.store, root)}", "--work-tree=."]
        for setting in _ISOLATED_CONFIG:
            argv += ["-c", setting]
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                *args,
                cwd=root,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as error:
            raise ApiError(503, "git_unavailable", "系统 Git 无法启动。") from error
        assert process.stdout is not None
        try:
            async with asyncio.timeout(timeout):
                try:
                    data = await process.stdout.readexactly(limit + 1)
                except asyncio.IncompleteReadError as complete:
                    data = complete.partial
                if len(data) > limit:
                    return data[:limit], True
                code = await process.wait()
                if code and not (accept_missing and code == 1):
                    raise ApiError(
                        409, "git_command_failed", "Git 未完成操作，请刷新仓库状态。"
                    )
                return data, False
        except TimeoutError as error:
            raise ApiError(
                504, "git_timeout", "Git 操作等待超时，请刷新仓库状态。"
            ) from error
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                # 释放被已读取到上限的 stdout 管道。
                await process.communicate()

    async def _validate(self, root: Path) -> list[bytes]:
        """检查仓库元数据，返回仓库级配置的键名。"""
        try:
            checkout = managed_record(self.store, root)
            origin = Path(str(checkout["source"])) if checkout else root
            await asyncio.to_thread(
                _check_metadata, origin, managed_paths(self.store, origin)
            )
            if checkout:
                managed_git_dir(self.store, root)
        except OSError as error:
            raise ApiError(
                403, "git_repository_unreadable", "无法安全读取仓库元数据。"
            ) from error
        config, truncated = await self._git(
            origin,
            "config",
            "--file",
            ".git/config",
            "--no-includes",
            "--name-only",
            "--null",
            "--list",
        )
        keys = config.lower().split(b"\0")
        if truncated or any(
            key.startswith((b"include.", b"includeif.", b"filter.", b"extensions."))
            or (key.startswith(b"remote.") and key.endswith(b".promisor"))
            or key
            in {
                b"core.worktree",
                b"core.alternaterefscommand",
                b"core.alternaterefsprefixes",
            }
            for key in keys
        ):
            raise _unsupported()
        return keys

    async def _status(self, root: Path) -> GitStatusOut:
        raw, truncated = await self._git(
            root,
            "status",
            "--porcelain=v2",
            "--branch",
            "-z",
            "--untracked-files=all",
            "--no-renames",
            "--ignore-submodules=all",
        )
        refs, refs_truncated = await self._git(
            root,
            "for-each-ref",
            "--format=%(refname:strip=2)%00%(objectname)",
            "refs/heads",
        )
        if truncated or refs_truncated:
            raise ApiError(413, "git_output_limit", "仓库变更过多，无法完整显示。")
        remotes, _ = await self._git(root, "remote")
        revision = hashlib.sha256(os.fsencode(root) + b"\0" + raw + refs)
        head = branch = upstream = None
        ahead = behind = 0
        git_dir = managed_git_dir(self.store, root)
        busy = any((git_dir / marker).exists() for marker in _IN_PROGRESS)
        files: list[GitFileOut] = []
        for item in raw.decode("utf-8", "surrogateescape").split("\0"):
            if item.startswith("# branch.head "):
                branch = item.removeprefix("# branch.head ")
            elif item.startswith("# branch.oid "):
                head = item.removeprefix("# branch.oid ")
            elif item.startswith("# branch.upstream "):
                upstream = item.removeprefix("# branch.upstream ")
            elif item.startswith("# branch.ab "):
                ahead, behind = (abs(int(part)) for part in item.split()[2:4])
            elif item.startswith(("1 ", "? ", "u ")):
                if item.startswith("1 "):
                    fields = item.split(" ", 8)
                    code, path = fields[1], fields[8]
                elif item.startswith("u "):
                    fields = item.split(" ", 10)
                    code, path = fields[1], fields[10]
                    busy = True
                else:
                    code, path = ".?", item[2:]
                if any(0xD800 <= ord(char) <= 0xDFFF for char in path):
                    raise ApiError(
                        422, "git_path_encoding", "仓库含无法显示的非 UTF-8 文件路径。"
                    )
                file, stamp = _status_file(root, code, path)
                revision.update(repr(stamp).encode())
                files.append(file)
        revision.update(str(busy).encode())
        return GitStatusOut(
            branch=None if branch == "(detached)" else branch,
            head=None if head == "(initial)" else head,
            files=files,
            revision=revision.hexdigest(),
            busy=busy,
            branches=[
                row.split(b"\0", 1)[0].decode("utf-8", "replace")
                for row in refs.splitlines()
            ],
            remotes=remotes.decode("utf-8", "replace").splitlines(),
            upstream=upstream,
            ahead=ahead,
            behind=behind,
        )

    async def status(self) -> GitStatusOut:
        root = await self._root()
        async with _LOCKS.setdefault(root, asyncio.Lock()):
            await self._validate(root)
            return await self._status(root)

    async def diff(self, path: str, staged: bool) -> GitDiffOut:
        root = await self._root()
        async with _LOCKS.setdefault(root, asyncio.Lock()):
            await self._validate(root)
            state = await self._status(root)
            file = next(
                (item for item in state.files if item.path == path and item.selectable),
                None,
            )
            if file is None or not (file.staged if staged else file.working):
                raise ApiError(
                    409, "git_file_changed", "文件状态已变化，请刷新 Git 面板。"
                )
            if file.working == "?" and not staged:
                return await asyncio.to_thread(self._untracked_diff, root, path)
            args = [
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--no-renames",
                "--ignore-submodules=all",
            ]
            if staged:
                args.append("--cached")
            data, truncated = await self._git(
                root, *args, "--", path, limit=_DIFF_LIMIT
            )
            return GitDiffOut(text=data.decode("utf-8", "replace"), truncated=truncated)

    @staticmethod
    def _untracked_diff(root: Path, path: str) -> GitDiffOut:
        try:
            target = _path(root, path)
            flags = (
                os.O_RDONLY
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_NONBLOCK", 0)
            )
            with os.fdopen(os.open(target, flags), "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ApiError(403, "git_path_denied", "请选择仓库内的普通文件。")
                data = stream.read(_DIFF_LIMIT + 1)
        except OSError as error:
            raise ApiError(
                409, "git_file_changed", "文件状态已变化，请刷新 Git 面板。"
            ) from error
        try:
            body = data.decode("utf-8")
            if "\0" in body:
                return GitDiffOut(text="", truncated=False, binary=True)
        except UnicodeDecodeError:
            return GitDiffOut(text="", truncated=False, binary=True)
        patch = "".join(
            difflib.unified_diff(
                [],
                body.splitlines(keepends=True),
                fromfile="/dev/null",
                tofile=f"b/{path}",
            )
        )
        return GitDiffOut(
            text=patch[:_DIFF_LIMIT],
            truncated=len(data) > _DIFF_LIMIT or len(patch) > _DIFF_LIMIT,
        )

    async def _setting(self, root: Path, name: str) -> str:
        """读取仓库级配置，没有时读取用户全局配置。无法使用的值返回空文本。"""
        data, oversized = await self._git(
            root,
            "config",
            "--no-includes",
            "--get",
            name,
            accept_missing=True,
            limit=1024,
        )
        if not data:
            data, oversized = await self._git(
                root,
                "config",
                "--global",
                "--no-includes",
                "--get",
                name,
                accept_missing=True,
                global_config=True,
                limit=1024,
            )
        value = data.decode("utf-8", "replace").strip()
        if oversized or any(ord(char) < 32 for char in value):
            return ""
        return value

    async def _identity(self, root: Path) -> dict[str, str]:
        identity: dict[str, str] = {}
        for field in ("name", "email"):
            value = await self._setting(root, f"user.{field}")
            if not value:
                raise ApiError(
                    409, "git_identity_required", "请先在 Git 中配置提交者姓名和邮箱。"
                )
            identity[f"GIT_AUTHOR_{field.upper()}"] = value
            identity[f"GIT_COMMITTER_{field.upper()}"] = value
        return identity

    async def _create_branch(self, root: Path, state: GitStatusOut, name: str) -> None:
        # 大小写不敏感的文件系统上，仅大小写不同的分支会互相覆盖。
        if name.casefold() in {item.casefold() for item in state.branches}:
            raise ApiError(409, "git_branch_exists", "同名分支已存在。")
        try:
            if name.startswith("-"):
                raise ValueError
            await self._git(root, "check-ref-format", f"refs/heads/{name}")
        except (ApiError, ValueError) as error:
            raise ApiError(
                422,
                "git_branch_invalid",
                "分支名无效，请勿使用空格、连续的点或 ~ ^ : ? * [ 等符号。",
            ) from error
        await self._git(root, "switch", "--no-guess", "-c", name)

    async def _tracking(
        self, root: Path, state: GitStatusOut
    ) -> tuple[str, str, str | None]:
        """返回当前分支、远端名，以及已跟踪的远端引用。"""
        if state.branch is None or state.head is None:
            raise ApiError(409, "git_branch_required", "请先切换到已有提交的本地分支。")
        if not state.remotes:
            raise ApiError(409, "git_remote_missing", "当前仓库还没有配置远端。")
        tracked: list[str] = []
        for field in ("remote", "merge"):
            data, _ = await self._git(
                root,
                "config",
                "--no-includes",
                "--get",
                f"branch.{state.branch}.{field}",
                accept_missing=True,
                limit=1024,
            )
            tracked.append(data.decode("utf-8", "replace").strip())
        remote, merge = tracked
        if remote and merge:
            if remote not in state.remotes or not merge.startswith("refs/heads/"):
                raise ApiError(
                    409, "git_remote_custom", "当前分支的跟踪设置请在终端中处理。"
                )
            return state.branch, remote, merge
        if "origin" not in state.remotes and len(state.remotes) > 1:
            raise ApiError(
                409, "git_remote_ambiguous", "有多个远端，请先在终端为分支设置上游。"
            )
        return (
            state.branch,
            "origin" if "origin" in state.remotes else state.remotes[0],
            None,
        )

    async def _push(self, root: Path, state: GitStatusOut) -> None:
        branch, remote, merge = await self._tracking(root, state)
        await GitRemote(self.store, root, managed_git_dir(self.store, root)).run(
            remote,
            "push",
            "--no-verify",
            "--porcelain",
            *([] if merge else ["--set-upstream"]),
            "--",
            remote,
            f"refs/heads/{branch}:{merge or f'refs/heads/{branch}'}",
        )

    async def _pull(self, root: Path, state: GitStatusOut) -> None:
        branch, remote, merge = await self._tracking(root, state)
        await GitRemote(self.store, root, managed_git_dir(self.store, root)).run(
            remote, "fetch", "--no-recurse-submodules", "--", remote
        )
        if merge is None:
            found, _ = await self._git(
                root,
                "rev-parse",
                "--quiet",
                "--verify",
                f"refs/remotes/{remote}/{branch}",
                accept_missing=True,
            )
            if not found:
                raise ApiError(
                    409,
                    "git_upstream_missing",
                    "远端还没有同名分支，请先推送当前分支。",
                )
            await self._git(
                root, "branch", f"--set-upstream-to={remote}/{branch}", "--", branch
            )
        latest = await self._status(root)
        if latest.upstream is None or not latest.behind:
            return
        if (latest.branch, latest.head) != (state.branch, state.head):
            raise ApiError(409, "git_stale_state", "仓库状态已变化，请刷新后重试。")
        if not latest.ahead:
            try:
                await self._git(
                    root,
                    "merge",
                    "--ff-only",
                    "--no-overwrite-ignore",
                    "@{upstream}",
                    timeout=60,
                )
            except ApiError as error:
                raise ApiError(
                    409,
                    "git_pull_blocked",
                    "未提交的改动与远端更新涉及相同文件，请先提交后再拉取。",
                ) from error
            return
        if any(item.working != "?" for item in latest.files):
            raise ApiError(
                409,
                "git_pull_blocked",
                "本地和远端都有新提交，请先提交当前改动再拉取。",
            )
        await self._integrate(root)

    async def _integrate(self, root: Path) -> None:
        """合并已分叉的远端提交，沿用用户的 pull.rebase 设置。有冲突时恢复原状。"""
        identity = await self._identity(root)
        rebase = (await self._setting(root, "pull.rebase")).lower() in {
            "true",
            "yes",
            "on",
            "1",
        }
        command = "rebase" if rebase else "merge"
        options = ["--no-autostash"] if rebase else ["--no-edit", "--no-gpg-sign"]
        try:
            await self._git(
                root,
                command,
                *options,
                "@{upstream}",
                identity=identity,
                timeout=60,
            )
        except ApiError as error:
            names, _ = await self._git(
                root, "diff", "--name-only", "--diff-filter=U", "-z"
            )
            git_dir = managed_git_dir(self.store, root)
            if any((git_dir / marker).exists() for marker in _IN_PROGRESS):
                await self._git(root, command, "--abort", identity=identity)
            files = [
                item for item in names.decode("utf-8", "replace").split("\0") if item
            ]
            listed = "、".join(files[:5]) + (" 等" if len(files) > 5 else "")
            raise ApiError(
                409,
                "git_pull_conflict",
                (
                    f"与远端修改冲突：{listed}。仓库已恢复原状，请在终端中处理。"
                    if files
                    else "无法合并远端更新，仓库已恢复原状，请在终端中处理。"
                ),
            ) from error

    async def mutate(self, request: GitMutationIn) -> GitStatusOut:
        root = await self._root()
        async with _LOCKS.setdefault(root, asyncio.Lock()):
            config_keys = await self._validate(root)
            state = await self._status(root)
            if state.revision != request.revision:
                raise ApiError(409, "git_stale_state", "仓库状态已变化，请刷新后重试。")
            if root != await self._root():
                raise ApiError(409, "git_stale_state", "工作区已变化，请刷新后重试。")
            if state.busy:
                raise ApiError(
                    409,
                    "git_repository_busy",
                    "请先在 Git 中完成当前合并、变基或冲突处理。",
                )
            if (
                request.action in {"switch", "create_branch", "push", "pull"}
                and managed_record(self.store, root) is not None
            ):
                raise ApiError(
                    409, "worktree_switch_denied", "任务工作树使用独立验收版本。"
                )
            if request.action == "create_branch":
                await self._create_branch(root, state, request.branch.strip())
            elif isinstance(request, GitRemoteIn):
                check_config(config_keys)
                await asyncio.to_thread(
                    check_lfs, root, managed_git_dir(self.store, root)
                )
                if request.action == "push":
                    await self._push(root, state)
                else:
                    await self._pull(root, state)
            elif request.action == "switch":
                if request.branch not in state.branches or state.files:
                    raise ApiError(
                        409,
                        "git_switch_denied",
                        "只可在无未提交改动时切换现有本地分支。",
                    )
                await self._git(
                    root,
                    "switch",
                    "--no-guess",
                    "--no-overwrite-ignore",
                    "--",
                    request.branch,
                )
            elif request.action == "commit":
                message = request.message.strip()
                if (
                    not message
                    or "\0" in message
                    or not any(item.staged for item in state.files)
                ):
                    raise ApiError(
                        422,
                        "git_commit_invalid",
                        "请填写提交说明并暂存需要提交的文件。",
                    )
                await self._git(
                    root,
                    "commit",
                    "--no-gpg-sign",
                    "--cleanup=verbatim",
                    "-m",
                    message,
                    identity=await self._identity(root),
                )
            else:
                file = next(
                    (
                        item
                        for item in state.files
                        if item.path == request.path and item.selectable
                    ),
                    None,
                )
                if file is None or not (
                    file.working if request.action == "stage" else file.staged
                ):
                    raise ApiError(
                        409, "git_file_changed", "请选择当前列表中的有效变更文件。"
                    )
                if request.action == "stage":
                    await self._git(root, "add", "-A", "--", file.path)
                elif state.head is None:
                    await self._git(
                        root, "update-index", "--force-remove", "--", file.path
                    )
                else:
                    await self._git(root, "restore", "--staged", "--", file.path)
            return await self._status(root)
