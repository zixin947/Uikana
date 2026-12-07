from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import signal
from contextlib import nullcontext
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.config import get_config
from app.errors import ApiError
from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.kernel_runtime import get_kernel_runtime
from app.services.managed_worktrees import TEAM_INDEX, WORKTREE_INDEX, owned_base
from app.services.workspace_files import WorkspaceFileService
from app.services.workspace_git import _LOCKS, WorkspaceGit
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import JsonObject, LocalStore, now_ms

_WORKTREE_LIMIT = 64
# 正在由本进程创建的任务。重启后遗留的 preparing 记录不在其中。
_CREATING: set[str] = set()


class ProjectTeamIn(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    title: str = Field(min_length=1, max_length=100)
    folders: list[str] = Field(min_length=1, max_length=4)


class ProjectCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(min_length=1, max_length=4096)
    revision: str = Field(pattern=r"^[0-9a-f]{40,64}$")


class ProjectMergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    approved: bool = False


class ProjectTeams:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        self.history = ChatHistoryService(store)
        self.git = WorkspaceGit(store, "")

    async def accessible_projects(self) -> list[JsonObject]:
        state = await self.history.list_conversations()
        return [
            {"id": row.id, "name": row.name}
            for row in state.folders
            if row.kind == "workspace" and row.workspace_path
        ]

    async def list_teams(self) -> list[JsonObject]:
        async with self.store.transaction():
            rows = self.store.read_items(TEAM_INDEX)
            tasks = self.store.read_items(WORKTREE_INDEX)
            return [self._team(row, tasks) for row in reversed(rows)]

    @staticmethod
    def _public(task: JsonObject) -> JsonObject:
        output = {
            key: value
            for key, value in task.items()
            if key not in {"source", "checkout", "teamId"}
        }
        if task.get("state") == "preparing" and task.get("id") not in _CREATING:
            output.update(state="failed", error="创建过程已中断，请删除后重新创建。")
        return output

    @classmethod
    def _team(cls, row: JsonObject, tasks: list[JsonObject]) -> JsonObject:
        return {
            **row,
            "worktrees": [
                cls._public(task)
                for task in tasks
                if task.get("teamId") == row.get("id")
            ],
        }

    async def _source(self, folder: str) -> tuple[Path, str]:
        async with self.store.transaction():
            project = self.history._require_folder_record(folder)
            path = project.get("workspace_path")
            name = str(project.get("name") or "本地项目")
        if not isinstance(path, str) or not path:
            raise ApiError(409, "project_not_bound", "项目未绑定本地工作区。")
        root = await asyncio.to_thread(
            WorkspaceFileService(self.store)._canonical_workspace_root, path
        )
        if str(root) != path or self.store.data_dir.resolve().is_relative_to(root):
            raise ApiError(403, "project_path_invalid", "项目目录不在授权范围内。")
        await self.git._validate(root)
        return root, name

    async def _main(self, root: Path) -> str:
        result, _ = await self.git._git(
            root, "rev-parse", "--verify", "refs/heads/main", limit=128
        )
        return result.decode("ascii").strip()

    def _find(self, task_id: str) -> JsonObject:
        item = next(
            (
                row
                for row in self.store.read_items(WORKTREE_INDEX)
                if row["id"] == task_id
            ),
            None,
        )
        if item is None:
            raise ApiError(404, "project_task_not_found", "任务工作树不存在。")
        return item

    async def _change(self, task_id: str, **updates: object) -> None:
        async with self.store.transaction():
            rows = self.store.read_items(WORKTREE_INDEX)
            task = next(row for row in rows if row["id"] == task_id)
            task.update(updates)
            self.store.write_items(WORKTREE_INDEX, rows)

    async def create(self, request: ProjectTeamIn) -> JsonObject:
        title = request.title.strip()
        if not title or len(set(request.folders)) != len(request.folders):
            raise ApiError(
                400, "project_selection_invalid", "请填写名称并选择不同的项目。"
            )
        snapshots: list[tuple[str, Path, str, str]] = []
        for folder in request.folders:
            root, name = await self._source(folder)
            snapshots.append((folder, root, name, await self._main(root)))
        if len({row[1] for row in snapshots}) != len(snapshots):
            raise ApiError(
                409, "duplicate_project_repository", "同一仓库只能选择一次。"
            )
        base = owned_base(self.store)
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        if base.resolve() != base or base.stat().st_uid != os.getuid():
            raise ApiError(403, "worktree_parent_invalid", "应用工作树目录无效。")
        team = {"id": str(uuid4()), "title": title, "createdAt": now_ms()}
        tasks: list[JsonObject] = []
        for folder, source, name, ref in snapshots:
            identifier = uuid4()
            tasks.append(
                {
                    "id": str(identifier),
                    "teamId": team["id"],
                    "folderId": folder,
                    "project": name,
                    "source": str(source),
                    "checkout": str(base / identifier.hex),
                    "base": ref,
                    "state": "preparing",
                    "conversationId": None,
                    "createdAt": now_ms(),
                }
            )
        creating = {str(task["id"]) for task in tasks}
        _CREATING.update(creating)
        try:
            async with self.store.transaction():
                teams = self.store.read_items(TEAM_INDEX)
                projects = self.store.read_items(WORKTREE_INDEX)
                if len(projects) + len(tasks) > _WORKTREE_LIMIT:
                    raise ApiError(
                        409,
                        "project_task_limit",
                        f"任务工作树最多 {_WORKTREE_LIMIT} 个，"
                        "请先删除不再需要的工作树。",
                    )
                self.store.write_items(TEAM_INDEX, [*teams, team])
                self.store.write_items(WORKTREE_INDEX, [*projects, *tasks])
            await self._prepare(title, tasks)
        finally:
            _CREATING.difference_update(creating)
        return self._team(team, [self._find(str(task["id"])) for task in tasks])

    async def _prepare(self, title: str, tasks: list[JsonObject]) -> None:
        for task in tasks:
            task_id = str(task["id"])
            source = Path(str(task["source"]))
            try:
                async with _LOCKS.setdefault(source, asyncio.Lock()):
                    actual, _ = await self._source(str(task["folderId"]))
                    if actual != source or await self._main(source) != task["base"]:
                        raise ApiError(
                            409, "project_moved", "项目工作区或 main 已变更，请重试。"
                        )
                    await self.git._git(
                        source,
                        "worktree",
                        "add",
                        "--detach",
                        str(task["checkout"]),
                        str(task["base"]),
                    )
                conversation = await self.history.create_conversation(
                    ConversationCreateIn(
                        title=title + " · " + str(task["project"]),
                        folderId=str(task["folderId"]),
                        activate=False,
                    )
                )
                await WorkspaceSettingsService(self.store).save_workspace(
                    conversation.id,
                    WorkspaceIn(
                        workspacePath=str(task["checkout"]), bindingMode="explicit"
                    ),
                )
                await self._change(
                    task_id, state="ready", conversationId=conversation.id
                )
            except (ApiError, OSError) as error:
                await self._change(
                    task_id,
                    state="failed",
                    error=(
                        error.message
                        if isinstance(error, ApiError)
                        else "无法创建工作树。"
                    ),
                )

    def current(self, conversation: str) -> JsonObject | None:
        row = next(
            (
                item
                for item in self.store.read_items(WORKTREE_INDEX)
                if item.get("conversationId") == conversation
            ),
            None,
        )
        return self._public(row) if row else None

    async def _check_owner(self, record: JsonObject) -> tuple[Path, Path, WorkspaceGit]:
        if record.get("state") not in {"ready", "merged"} or not record.get(
            "conversationId"
        ):
            raise ApiError(409, "project_task_not_ready", "任务工作树尚未就绪。")
        source, _ = await self._source(str(record["folderId"]))
        if str(source) != record.get("source"):
            raise ApiError(409, "project_moved", "原项目工作目录已变更。")
        git = WorkspaceGit(self.store, str(record["conversationId"]))
        checkout = await git._root()
        if str(checkout) != record.get("checkout"):
            raise ApiError(409, "worktree_binding_changed", "会话的工作目录已变更。")
        await git._validate(checkout)
        return source, checkout, git

    async def inspect(self, task_id: str) -> JsonObject:
        record = self._find(task_id)
        source, checkout, git = await self._check_owner(record)
        live = await git._status(checkout)
        main = await self._main(source)
        diff, truncated = await git._git(
            checkout,
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--ignore-submodules=all",
            main,
            "--",
            limit=192 * 1024,
        )
        return {
            "id": task_id,
            "main": main,
            "base": record["base"],
            "head": live.head,
            "dirty": bool(live.files),
            "busy": live.busy,
            "files": [
                item.model_dump(mode="json", by_alias=True) for item in live.files
            ],
            "diff": diff.decode("utf-8", "replace"),
            "truncated": truncated,
            "result": record.get("result"),
            "merged": record.get("state") == "merged",
        }

    def _require_idle(self, task: JsonObject) -> None:
        runtime = self.store.kernel_runtime
        if runtime and runtime.workspace_busy(str(task["conversationId"])):
            raise ApiError(409, "worktree_busy", "请先结束当前工作树内的 Agent 回合。")

    async def verify(self, task_id: str, request: ProjectCheckIn) -> JsonObject:
        try:
            argv = shlex.split(request.command)
        except ValueError as error:
            raise ApiError(
                422, "project_check_command", "验收命令需配对引号。"
            ) from error
        if not argv or len(argv) > 32:
            raise ApiError(422, "project_check_command", "请输入有效的验收命令。")
        initial = self._find(task_id)
        _, checkout, _ = await self._check_owner(initial)
        async with _LOCKS.setdefault(checkout, asyncio.Lock()):
            task = self._find(task_id)
            self._require_idle(task)
            _, actual, git = await self._check_owner(task)
            before = await git._status(actual)
            if (
                actual != checkout
                or before.busy
                or before.files
                or before.head != request.revision
            ):
                raise ApiError(
                    409, "check_revision_changed", "请先提交并刷新要验收的版本。"
                )
            await self._change(task_id, result=None)
            result = await run_project_check(checkout, argv, self.store.data_dir)
            after = await git._status(checkout)
            consistent = (
                before.head == after.head == request.revision
                and not after.files
                and not after.busy
            )
            result.update(at=now_ms(), revision=request.revision)
            result["passed"] = result["exitCode"] == 0 and consistent
            if not consistent:
                result["reason"] = "验收过程中版本或文件已变更。"
            await self._change(task_id, result=result)
            return result

    async def merge(self, task_id: str, request: ProjectMergeIn) -> JsonObject:
        if not request.approved:
            raise ApiError(400, "worktree_merge_confirmation", "请确认此版本的合并。")
        record = self._find(task_id)
        original, checkout, _ = await self._check_owner(record)
        async with _LOCKS.setdefault(original, asyncio.Lock()):
            async with _LOCKS.setdefault(checkout, asyncio.Lock()):
                task = self._find(task_id)
                self._require_idle(task)
                source, current, git = await self._check_owner(task)
                proof = task.get("result")
                if (
                    (source, current) != (original, checkout)
                    or not isinstance(proof, dict)
                    or proof.get("passed") is not True
                    or proof.get("revision") != request.revision
                ):
                    raise ApiError(
                        409, "worktree_check_required", "请先通过此版本的项目验收。"
                    )
                live = await git._status(checkout)
                target = await git._status(source)
                if live.files or live.busy or live.head != request.revision:
                    raise ApiError(
                        409, "worktree_stale_revision", "工作树已变化，请重新验收。"
                    )
                if target.head == request.revision and target.branch == "main":
                    await self._change(task_id, state="merged", mergedAt=now_ms())
                    return {"merged": True, "revision": target.head}
                if (
                    target.files
                    or target.busy
                    or target.branch != "main"
                    or target.head != task["base"]
                ):
                    raise ApiError(
                        409,
                        "worktree_stale_main",
                        "原项目 main 分支有变化或未提交文件。",
                    )
                await git._git(
                    source,
                    "merge",
                    "--ff-only",
                    "--no-edit",
                    "--no-overwrite-ignore",
                    request.revision,
                )
                after = await git._status(source)
                if after.head != request.revision or after.branch != "main":
                    raise ApiError(
                        409,
                        "worktree_merge_unconfirmed",
                        "无法确认项目切换到验收版本。",
                    )
                await self._change(task_id, state="merged", mergedAt=now_ms())
                return {"merged": True, "revision": after.head}

    async def remove(self, task_id: str, *, discard: bool) -> JsonObject:
        """删除任务工作树，保留会话记录。

        先删检出目录，再清理原仓库的工作树元数据，最后删除登记，中途失败可以重试。
        """
        record = self._find(task_id)
        source = Path(str(record["source"]))
        base = owned_base(self.store)
        checkout = base / UUID(task_id).hex
        if (
            record.get("checkout") != str(checkout)
            or base.resolve() != base
            or checkout.is_symlink()
        ):
            raise ApiError(403, "worktree_path_invalid", "工作树路径不在授权位置。")
        async with _LOCKS.setdefault(source, asyncio.Lock()):
            async with _LOCKS.setdefault(checkout, asyncio.Lock()):
                if task_id in _CREATING:
                    raise ApiError(409, "worktree_creating", "工作树仍在创建中。")
                task = self._find(task_id)
                owner = task.get("conversationId")
                if owner:
                    self._require_idle(task)
                control = get_kernel_runtime(self.store).control
                async with control.hold(str(owner)) if owner else nullcontext():
                    if not discard:
                        await self._require_saved(task, source, checkout)
                    await self._delete_checkout(source, checkout)
                    async with self.store.transaction():
                        rows = [
                            row
                            for row in self.store.read_items(WORKTREE_INDEX)
                            if row["id"] != task_id
                        ]
                        self.store.write_items(WORKTREE_INDEX, rows)
                        if all(row.get("teamId") != task["teamId"] for row in rows):
                            teams = self.store.read_items(TEAM_INDEX)
                            self.store.write_items(
                                TEAM_INDEX,
                                [row for row in teams if row["id"] != task["teamId"]],
                            )
        return {"removed": True}

    async def _require_saved(
        self, task: JsonObject, source: Path, checkout: Path
    ) -> None:
        """确认删除不会丢失内容；无法确认时同样要求用户明确放弃。"""
        if not checkout.exists() and not self._metadata(source, checkout).exists():
            return
        try:
            _, root, git = await self._check_owner(task)
            live = await git._status(root)
            # 工作树使用分离的 HEAD，未被任何本地分支包含的提交会随删除丢失。
            lost, _ = await git._git(
                root, "rev-list", "--max-count=1", "HEAD", "--not", "--branches"
            )
        except (ApiError, OSError) as error:
            raise ApiError(
                409,
                "worktree_discard_required",
                "无法确认工作树内的改动是否已保存。",
            ) from error
        if live.files or live.busy or lost.strip():
            raise ApiError(
                409,
                "worktree_discard_required",
                "工作树有未提交的改动或未合入的提交。",
            )

    @staticmethod
    def _metadata(source: Path, checkout: Path) -> Path:
        return source / ".git" / "worktrees" / checkout.name

    async def _delete_checkout(self, source: Path, checkout: Path) -> None:
        entry = self._metadata(source, checkout)
        try:
            if checkout.exists():
                await asyncio.to_thread(shutil.rmtree, checkout)
            registered = entry.is_dir()
            if registered and entry.resolve() != entry:
                raise ApiError(
                    403, "worktree_path_invalid", "工作树元数据不在授权位置。"
                )
        except OSError as error:
            raise ApiError(
                409,
                "worktree_remove_failed",
                "工作树目录未能完整删除，请关闭占用它的程序并检查权限后重试。",
            ) from error
        # 原项目可能已被移走。创建中断会留下带锁的元数据，需要两次 --force。
        if registered:
            await self.git._git(
                source, "worktree", "remove", "--force", "--force", str(checkout)
            )


async def run_project_check(root: Path, argv: list[str], private: Path) -> JsonObject:
    if any(not value or len(value) > 2048 or "\x00" in value for value in argv):
        raise ApiError(422, "project_check_command", "验收命令含有无效参数。")
    binary = get_config().kernel_binary
    if binary is None or not binary.is_file():
        raise ApiError(
            503, "project_check_kernel", "请先构建 Uikana 内核以运行隔离验收。"
        )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT", "PATHEXT"}
    }
    try:
        process = await asyncio.create_subprocess_exec(
            str(binary.resolve()),
            "desktop-check",
            "--private",
            str(private.resolve()),
            "--",
            *argv,
            cwd=root,
            env=environment,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as error:
        raise ApiError(422, "project_check_start", "验收命令无法启动。") from error
    assert process.stdout is not None
    text = b""
    try:
        async with asyncio.timeout(180):
            try:
                text = await process.stdout.readexactly(65_537)
            except asyncio.IncompleteReadError as finished:
                text = finished.partial
            if len(text) > 65_536:
                return {
                    "exitCode": None,
                    "output": text[:65536].decode("utf-8", "replace"),
                    "reason": "验收输出超过 64 KiB。",
                }
            code = await process.wait()
            return {"exitCode": code, "output": text.decode("utf-8", "replace")}
    except TimeoutError:
        return {"exitCode": None, "output": "", "reason": "验收超过 180 秒。"}
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.communicate()
