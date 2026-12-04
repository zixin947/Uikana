import asyncio
import codecs
import json
import os
import signal
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from errors import OrchestrationError

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
DISABLE_SANDBOX = os.environ.get("UIKANA_DISABLE_SANDBOX") == "1"
FOREGROUND_TIMEOUT_SECONDS = 30.0
TERMINATE_GRACE_SECONDS = 5.0
MAX_BACKGROUND_JOBS_PER_CONVERSATION = 3
MEMORY_OUTPUT_LIMIT = 1024 * 1024

SYSTEM_READ_SUBPATHS = (
    "/System",
    "/bin",
    "/sbin",
    "/usr/bin",
    "/usr/lib",
    "/usr/libexec",
    "/usr/sbin",
    "/usr/share",
    "/Library/Apple",
    "/private/var/db/dyld",
    "/private/var/db/timezone",
)
TOOLCHAIN_READ_SUBPATHS = (
    "/usr/local",
    "/opt/homebrew",
)
COMMAND_PATH_SYSTEM_DIRS = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "/usr/bin",
    "/bin",
    "/usr/sbin",
    "/sbin",
)
SYSTEM_READ_FILES = (
    "/",
    "/dev/null",
    "/opt",
    "/private",
    "/private/var",
    "/usr",
    "/var",
    "/private/etc/localtime",
    "/private/etc/zshenv",
)

EventPublisher = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class CommandRuntimeError(OrchestrationError):
    code = "command_runtime_error"


class SandboxUnavailableError(CommandRuntimeError):
    code = "sandbox_unavailable"


class WorkspaceSubprocessPermissionMismatchError(CommandRuntimeError):
    code = "workspace_subprocess_permission_mismatch"


class CommandJobLimitReachedError(CommandRuntimeError):
    code = "command_job_limit_reached"


class CommandJobWorkspaceChangedError(CommandRuntimeError):
    code = "command_job_workspace_changed"


@dataclass
class CommandJob:
    id: str
    run_id: str
    conversation_id: str
    command: str
    cwd: str
    run_in_background: bool
    process: asyncio.subprocess.Process
    process_group_id: int | None
    request_id: str | None = None
    rerun_from_job_id: str | None = None
    project_origin: tuple[str, int] | None = None
    output: str = ""
    output_start_offset: int = 0
    output_end_offset: int = 0
    status: str = "running"
    exit_code: int | None = None
    monitor_task: asyncio.Task[None] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class CommandUpdate:
    event: dict[str, Any] | None = None
    result: dict[str, Any] | None = None


class CommandManager:
    def __init__(
        self,
        *,
        runtime_instance_id: str,
        runtime_epoch: int,
        publish_event: EventPublisher,
        probe: Callable[[], Awaitable[bool]] | None = None,
        runtime_temp_dir: str | None = None,
    ) -> None:
        self.runtime_instance_id = runtime_instance_id
        self.runtime_epoch = runtime_epoch
        self._publish_event = publish_event
        self._probe = probe or self._probe_sandbox
        self._runtime_temp_dir = os.path.realpath(
            runtime_temp_dir or tempfile.mkdtemp(prefix="uikana-ai-runtime-")
        )
        self._sandbox_available: bool | None = None
        self._jobs: dict[str, CommandJob] = {}
        self._probe_lock = asyncio.Lock()
        self._job_start_lock = asyncio.Lock()

    @property
    def active_job_ids(self) -> list[str]:
        return sorted(
            job.id
            for job in self._jobs.values()
            if job.status == "running" and job.process.returncode is None
        )

    async def ensure_sandbox(self) -> None:
        if DISABLE_SANDBOX:
            self._sandbox_available = True
            return
        if self._sandbox_available is None:
            async with self._probe_lock:
                if self._sandbox_available is None:
                    self._sandbox_available = await self._probe()
        if not self._sandbox_available:
            raise SandboxUnavailableError("macOS 沙箱不可用，已禁止执行 Bash。")

    async def preflight_workspace(self, workspace_path: str) -> None:
        await self.ensure_sandbox()
        canonical_workspace = os.path.realpath(workspace_path)
        if not os.path.isdir(canonical_workspace):
            raise CommandRuntimeError("工作区不存在或不是目录。")
        process: asyncio.subprocess.Process | None = None
        try:
            process = await asyncio.create_subprocess_exec(
                SANDBOX_EXEC,
                "-p",
                self._sandbox_profile(canonical_workspace),
                "/bin/zsh",
                "-f",
                "-c",
                "/bin/test -r . && /usr/bin/true",
                cwd=canonical_workspace,
                env=self._command_environment(canonical_workspace),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=5.0)
        except asyncio.CancelledError:
            if process is not None:
                await asyncio.shield(self._terminate_process(process))
            raise
        except (OSError, TimeoutError) as error:
            if process is not None:
                await self._terminate_process(process)
            raise WorkspaceSubprocessPermissionMismatchError(
                "Bash 子进程无法访问工作区，请检查 macOS 权限。"
            ) from error
        if process.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace").lower()
            message = "Bash 子进程无法访问工作区，请检查 macOS 权限。"
            if "operation not permitted" in detail or "permission denied" in detail:
                raise WorkspaceSubprocessPermissionMismatchError(message)
            raise WorkspaceSubprocessPermissionMismatchError(message)

    @staticmethod
    async def _terminate_process(process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        try:
            if process.pid is not None:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            return
        await process.wait()

    async def run_bash(
        self,
        *,
        run_id: str,
        conversation_id: str,
        workspace_path: str,
        command: str,
        cwd: str | None,
        run_in_background: bool,
        timeout_seconds: float = FOREGROUND_TIMEOUT_SECONDS,
        request_id: str | None = None,
        rerun_from_job_id: str | None = None,
        project_origin: tuple[str, int] | None = None,
    ) -> AsyncIterator[CommandUpdate]:
        await self.ensure_sandbox()
        canonical_workspace = os.path.realpath(workspace_path)
        canonical_cwd = self._canonical_cwd(cwd, canonical_workspace)
        async with self._job_start_lock:
            if run_in_background:
                active_count = sum(
                    1
                    for job in self._jobs.values()
                    if job.conversation_id == conversation_id
                    and job.run_in_background
                    and job.status == "running"
                    and job.process.returncode is None
                )
                if active_count >= MAX_BACKGROUND_JOBS_PER_CONVERSATION:
                    raise CommandJobLimitReachedError(
                        "当前会话最多同时运行 3 个后台任务。"
                    )

            job = await self._start_job(
                run_id=run_id,
                conversation_id=conversation_id,
                workspace_path=canonical_workspace,
                command=command,
                cwd=canonical_cwd,
                run_in_background=run_in_background,
                request_id=request_id,
                rerun_from_job_id=rerun_from_job_id,
                project_origin=project_origin,
            )
        started = await self._publish_event(self._started_event(job))
        yield CommandUpdate(event=started)

        if run_in_background:
            job.monitor_task = asyncio.create_task(
                self._monitor_background(job),
                name=f"command-job-{job.id}",
            )
            yield CommandUpdate(
                result={"jobId": job.id, "status": "running", "background": True}
            )
            return

        try:
            async with asyncio.timeout(timeout_seconds):
                async for payload in self._read_output(job):
                    yield CommandUpdate(event=payload)
                exit_code = await job.process.wait()
        except TimeoutError:
            await self._terminate_job(job)
            status_event = await self._finish_job(job, "failed", exit_code=None)
            status_event["error"] = "command_timeout"
            yield CommandUpdate(event=status_event)
            yield CommandUpdate(
                result={"jobId": job.id, "status": "failed", "error": "命令执行超时。"}
            )
            return
        except asyncio.CancelledError:
            await asyncio.shield(self._terminate_job(job))
            await asyncio.shield(self._finish_job(job, "killed", exit_code=None))
            raise

        status = "succeeded" if exit_code == 0 else "failed"
        yield CommandUpdate(event=await self._finish_job(job, status, exit_code))
        yield CommandUpdate(
            result={
                "jobId": job.id,
                "status": status,
                "exitCode": exit_code,
                "output": job.output,
            }
        )

    async def rerun_background(
        self,
        *,
        request_id: str,
        source_job_id: str,
        run_id: str,
        conversation_id: str,
        workspace_path: str,
        cwd: str,
        command: str,
    ) -> dict[str, Any]:
        try:
            await self.preflight_workspace(workspace_path)
            result: dict[str, Any] | None = None
            async for update in self.run_bash(
                run_id=run_id,
                conversation_id=conversation_id,
                workspace_path=workspace_path,
                command=command,
                cwd=cwd,
                run_in_background=True,
                request_id=request_id,
                rerun_from_job_id=source_job_id,
            ):
                if update.result is not None:
                    result = update.result
        except (SandboxUnavailableError, WorkspaceSubprocessPermissionMismatchError):
            raise
        except CommandJobLimitReachedError:
            raise
        except CommandRuntimeError as error:
            raise CommandJobWorkspaceChangedError(
                "工作区或命令工作目录已变化，无法重新运行。"
            ) from error
        except OSError as error:
            raise WorkspaceSubprocessPermissionMismatchError(
                "Bash 子进程无法访问工作区，请检查 macOS 权限。"
            ) from error
        if result is None:
            raise CommandRuntimeError("命令任务启动失败。")
        return {
            **result,
            "requestId": request_id,
            "rerunFromJobId": source_job_id,
        }

    def bash_output(self, job_id: str, cursor: int = 0) -> dict[str, Any]:
        job = self._require_job(job_id)
        effective_cursor = max(cursor, job.output_start_offset)
        index = max(0, effective_cursor - job.output_start_offset)
        return {
            "jobId": job.id,
            "status": job.status,
            "output": job.output[index:],
            "exitCode": job.exit_code,
            "cursor": job.output_end_offset,
            "truncated": cursor < job.output_start_offset,
        }

    def validate_job_scope(self, job_id: str, conversation_id: str) -> None:
        if self._require_job(job_id).conversation_id != conversation_id:
            raise CommandRuntimeError("命令任务不属于当前会话。")

    async def wait(self, job_id: str, timeout_seconds: float = 30.0) -> dict[str, Any]:
        job = self._require_job(job_id)
        try:
            if job.process.returncode is None:
                await asyncio.wait_for(
                    job.process.wait(),
                    timeout=max(0.0, timeout_seconds),
                )
        except TimeoutError:
            return {"jobId": job.id, "status": job.status, "timedOut": True}
        if job.monitor_task is not None:
            await asyncio.shield(job.monitor_task)
        return {
            "jobId": job.id,
            "status": job.status,
            "exitCode": job.exit_code,
            "timedOut": False,
        }

    async def kill(self, job_id: str) -> dict[str, Any]:
        job = self._require_job(job_id)
        if job.status == "running" and job.process.returncode is None:
            await self._terminate_job(job)
            await self._finish_job(job, "killed", exit_code=None)
        return {"jobId": job.id, "status": job.status}

    async def close(self) -> None:
        jobs = [
            job
            for job in self._jobs.values()
            if job.status == "running" and job.process.returncode is None
        ]
        await asyncio.gather(
            *(self._terminate_job(job) for job in jobs),
            return_exceptions=True,
        )
        tasks = [job.monitor_task for job in jobs if job.monitor_task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _start_job(
        self,
        *,
        run_id: str,
        conversation_id: str,
        workspace_path: str,
        command: str,
        cwd: str,
        run_in_background: bool,
        request_id: str | None,
        rerun_from_job_id: str | None,
        project_origin: tuple[str, int] | None = None,
    ) -> CommandJob:
        env = self._command_environment(workspace_path)
        if DISABLE_SANDBOX:
            process = await asyncio.create_subprocess_exec(
                "/bin/zsh",
                "-f",
                "-c",
                command,
                cwd=cwd,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        else:
            profile = self._sandbox_profile(workspace_path)
            process = await asyncio.create_subprocess_exec(
                SANDBOX_EXEC,
                "-p",
                profile,
                "/bin/zsh",
                "-f",
                "-c",
                command,
                cwd=cwd,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
        job_id = str(uuid4())
        process_group_id = process.pid if process.pid is not None else None
        job = CommandJob(
            id=job_id,
            run_id=run_id,
            conversation_id=conversation_id,
            command=command,
            cwd=cwd,
            run_in_background=run_in_background,
            process=process,
            process_group_id=process_group_id,
            request_id=request_id,
            rerun_from_job_id=rerun_from_job_id,
            project_origin=project_origin,
        )
        self._jobs[job_id] = job
        return job

    async def _monitor_background(self, job: CommandJob) -> None:
        try:
            async for _ in self._read_output(job):
                pass
            exit_code = await job.process.wait()
            status = "succeeded" if exit_code == 0 else "failed"
            await self._finish_job(job, status, exit_code)
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._terminate_job(job)
            await self._finish_job(job, "failed", exit_code=None)

    async def _read_output(self, job: CommandJob) -> AsyncIterator[dict[str, Any]]:
        stdout = job.process.stdout
        if stdout is None:
            return
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            chunk = await stdout.read(4096)
            if not chunk:
                break
            output = decoder.decode(chunk)
            if output:
                yield await self._record_output(job, output)
        trailing = decoder.decode(b"", final=True)
        if trailing:
            yield await self._record_output(job, trailing)

    async def _record_output(
        self,
        job: CommandJob,
        output: str,
    ) -> dict[str, Any]:
        output_start = job.output_end_offset
        job.output_end_offset += len(output)
        job.output += output
        if len(job.output) > MEMORY_OUTPUT_LIMIT:
            job.output = job.output[-MEMORY_OUTPUT_LIMIT:]
            job.output_start_offset = job.output_end_offset - len(job.output)
        event = {
            "kind": "command_job_output",
            "runId": job.run_id,
            "conversationId": job.conversation_id,
            "jobId": job.id,
            "output": output,
            "outputStartOffset": output_start,
            "outputEndOffset": job.output_end_offset,
            "cursor": job.output_end_offset,
            "outputCursor": job.output_end_offset,
        }
        self._add_rerun_metadata(event, job)
        return await self._publish_event(event)

    async def _finish_job(
        self,
        job: CommandJob,
        status: str,
        exit_code: int | None,
    ) -> dict[str, Any]:
        job.status = status
        job.exit_code = exit_code
        event = {
            "kind": "command_job_status",
            "runId": job.run_id,
            "conversationId": job.conversation_id,
            "jobId": job.id,
            "command": job.command,
            "cwd": job.cwd,
            "pid": job.process.pid,
            "processGroupId": job.process_group_id,
            "status": status,
            "exitCode": exit_code,
            "runInBackground": job.run_in_background,
            "runtimeInstanceId": self.runtime_instance_id,
            "runtimeEpoch": self.runtime_epoch,
        }
        self._add_rerun_metadata(event, job)
        return await self._publish_event(event)

    def _started_event(self, job: CommandJob) -> dict[str, Any]:
        event = {
            "kind": "command_job_started",
            "runId": job.run_id,
            "conversationId": job.conversation_id,
            "jobId": job.id,
            "command": job.command,
            "cwd": job.cwd,
            "pid": job.process.pid,
            "processGroupId": job.process_group_id,
            "status": "running",
            "exitCode": None,
            "runInBackground": job.run_in_background,
            "runtimeInstanceId": self.runtime_instance_id,
            "runtimeEpoch": self.runtime_epoch,
        }
        self._add_rerun_metadata(event, job)
        if job.project_origin is not None:
            event["projectOrigin"] = {
                "toolCallId": job.project_origin[0],
                "effectRevision": job.project_origin[1],
            }
        return event

    @staticmethod
    def _add_rerun_metadata(event: dict[str, Any], job: CommandJob) -> None:
        if job.request_id is not None:
            event["requestId"] = job.request_id
        if job.rerun_from_job_id is not None:
            event["rerunFromJobId"] = job.rerun_from_job_id

    async def _terminate_job(self, job: CommandJob) -> None:
        if job.process.returncode is not None:
            return
        process_group_id = job.process_group_id
        if process_group_id is None:
            job.process.terminate()
        else:
            try:
                os.killpg(process_group_id, signal.SIGTERM)
            except ProcessLookupError:
                await job.process.wait()
                return
        try:
            await asyncio.wait_for(job.process.wait(), TERMINATE_GRACE_SECONDS)
            return
        except TimeoutError:
            pass
        if process_group_id is None:
            job.process.kill()
        else:
            try:
                os.killpg(process_group_id, signal.SIGKILL)
            except ProcessLookupError:
                await job.process.wait()
                return
        await job.process.wait()

    def _require_job(self, job_id: str) -> CommandJob:
        job = self._jobs.get(job_id)
        if job is None:
            raise CommandRuntimeError("命令任务不存在或运行时已重启。")
        return job

    @staticmethod
    def _canonical_cwd(cwd: str | None, workspace_path: str) -> str:
        cwd_candidate = (
            workspace_path
            if cwd is None
            else cwd if os.path.isabs(cwd) else os.path.join(workspace_path, cwd)
        )
        canonical_cwd = os.path.realpath(cwd_candidate)
        try:
            inside_workspace = os.path.commonpath(
                [canonical_cwd, workspace_path]
            ) == os.path.commonpath([workspace_path])
        except ValueError:
            inside_workspace = False
        if not inside_workspace or not os.path.isdir(canonical_cwd):
            raise CommandRuntimeError("命令工作目录必须位于已绑定工作区内。")
        return canonical_cwd

    def _sandbox_profile(self, workspace_path: str) -> str:
        workspace = self._sandbox_string_literal(workspace_path)
        runtime_temp = self._sandbox_string_literal(self._runtime_temp_dir)
        read_only_roots = self._configured_read_only_roots()
        return "\n".join(
            (
                "(version 1)",
                "(deny default)",
                "(allow process*)",
                "(allow sysctl-read)",
                self._file_read_rule(
                    (workspace_path, self._runtime_temp_dir, *read_only_roots)
                ),
                "(allow network*)",
                "(allow file-write*",
                '  (literal "/dev/null")',
                f"  (subpath {workspace})",
                f"  (subpath {runtime_temp})",
                ")",
            )
        )

    @staticmethod
    def _configured_read_only_roots() -> tuple[str, ...]:
        configured = os.environ.get("UIKANA_DATA_DIR")
        if not configured:
            return ()
        skills_root = os.path.realpath(
            os.path.join(os.path.expanduser(configured), "extensions", "skills")
        )
        return (skills_root,)

    @staticmethod
    async def _probe_sandbox() -> bool:
        if not Path(SANDBOX_EXEC).is_file() or not os.access(SANDBOX_EXEC, os.X_OK):
            return False
        profile = "\n".join(
            (
                "(version 1)",
                "(deny default)",
                "(allow process*)",
                "(allow sysctl-read)",
                CommandManager._file_read_rule(()),
            )
        )
        try:
            process = await asyncio.create_subprocess_exec(
                SANDBOX_EXEC,
                "-p",
                profile,
                "/usr/bin/true",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            return await process.wait() == 0
        except OSError:
            return False

    @staticmethod
    def _file_read_rule(extra_subpaths: tuple[str, ...]) -> str:
        subpaths = (
            *SYSTEM_READ_SUBPATHS,
            *TOOLCHAIN_READ_SUBPATHS,
            *extra_subpaths,
        )
        filters = [
            *(
                f"  (subpath {CommandManager._sandbox_string_literal(path)})"
                for path in subpaths
            ),
            *(
                f"  (literal {CommandManager._sandbox_string_literal(path)})"
                for path in SYSTEM_READ_FILES
            ),
        ]
        return "\n".join(("(allow file-read*", *filters, ")"))

    @staticmethod
    def _sandbox_string_literal(value: str) -> str:
        """生成 sandbox-exec 可识别且保留 UTF-8 的安全字符串字面量。"""
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def _command_path(workspace_path: str) -> str:
        workspace_tool_dirs = (
            os.path.join(workspace_path, "node_modules", ".bin"),
            os.path.join(workspace_path, ".venv", "bin"),
        )
        return os.pathsep.join((*workspace_tool_dirs, *COMMAND_PATH_SYSTEM_DIRS))

    def _command_environment(self, workspace_path: str) -> dict[str, str]:
        return {
            **os.environ,
            "PATH": self._command_path(workspace_path),
            "HOME": self._runtime_temp_dir,
            "TMPDIR": self._runtime_temp_dir,
            "XDG_CONFIG_HOME": self._runtime_temp_dir,
            "XDG_CACHE_HOME": self._runtime_temp_dir,
        }
