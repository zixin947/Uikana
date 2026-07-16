import asyncio
import hashlib
import json
import time
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, cast
from uuid import uuid4

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage

from commands import (
    CommandJobLimitReachedError,
    CommandJobWorkspaceChangedError,
    CommandManager,
    CommandRuntimeError,
    CommandUpdate,
    SandboxUnavailableError,
    WorkspaceSubprocessPermissionMismatchError,
)
from errors import OrchestrationError
from file_tools import FileMutationPlan, WorkspaceFileError, WorkspaceFileTools
from graphs.chat import to_langchain_messages
from llm.openai_compatible import OpenAICompatibleGateway
from permissions import ToolApprovalMode, decide_tool_permission
from schemas import (
    PRIVATE_FILE_CHANGE_INTERNAL_EVENT_ADAPTER,
    ApprovalDecisionInternalIn,
    ChatStreamInternalIn,
    CommandJobRerunInternalIn,
    ToolStepInternalEvent,
    WorkspacePreflightInternalIn,
    validate_file_change_relative_path,
)
from snapshot_spool import SNAPSHOT_TTL_SECONDS, SnapshotSpool, SnapshotSpoolError

APPROVAL_TTL_SECONDS = 1800.0
APPROVAL_TOMBSTONE_TTL_SECONDS = 300.0
MAX_APPROVAL_TOMBSTONES = 1024
MAX_AGENT_ITERATIONS = 8
JOB_EVENT_BUFFER_SIZE = 1024

AGENT_SYSTEM_PROMPT = (
    "你是 Uikana 的本地工作区 Agent。当前会话已经绑定工作区"
    " {workspace_path}，并向你提供了 "
    "read_file、write_file、edit_file 和 Bash 等工具。\n"
    "当用户要求创建、修改、读取文件或运行本地命令时，必须使用工具完成，不要声称"
    "无法访问本地文件系统，也不要只给出让用户手动执行的命令。\n"
    "所有命令都在已绑定工作区和权限策略下运行；如工具返回需要审批、拒绝或执行失败，"
    "如实向用户说明，不得编造执行结果。"
)

SseEvent = tuple[str, dict[str, Any]]

TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取当前工作区内不超过 1 MiB 的 UTF-8 文本文件。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "原子创建或覆盖当前工作区内的 UTF-8 文本文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "用唯一匹配的 oldText 精确编辑当前工作区文本文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "oldText": {"type": "string"},
                    "newText": {"type": "string"},
                },
                "required": ["path", "oldText", "newText"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "在当前会话绑定的 macOS 工作区沙箱内执行 Bash 命令。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string"},
                    "runInBackground": {"type": "boolean", "default": False},
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bash_output",
            "description": "读取后台命令从指定游标开始的增量输出。",
            "parameters": {
                "type": "object",
                "properties": {
                    "jobId": {"type": "string"},
                    "cursor": {"type": "integer", "minimum": 0, "default": 0},
                },
                "required": ["jobId"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "description": "等待后台命令结束或等待到指定超时。",
            "parameters": {
                "type": "object",
                "properties": {
                    "jobId": {"type": "string"},
                    "timeoutSeconds": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 30,
                        "default": 30,
                    },
                },
                "required": ["jobId"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kill_shell",
            "description": "终止指定的后台命令任务。",
            "parameters": {
                "type": "object",
                "properties": {"jobId": {"type": "string"}},
                "required": ["jobId"],
                "additionalProperties": False,
            },
        },
    },
)


class RuntimeStateError(OrchestrationError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class _ToolCallAccumulator:
    id: str | None = None
    name: str | None = None
    arguments: str = ""


@dataclass
class PendingApproval:
    id: str
    tool_call: ToolCall
    remaining_calls: list[ToolCall]
    subject: str
    expires_at: float
    status: str = "pending"
    decision_scope: str | None = None
    reason: str | None = None


@dataclass
class AgentSession:
    request: ChatStreamInternalIn
    messages: list[BaseMessage]
    status: str = "running"
    pending: PendingApproval | None = None
    mutation_sequence: int = 0
    mutations: dict[str, "FileMutationIdentity"] = field(default_factory=dict)


@dataclass
class FileMutationIdentity:
    change_id: str
    sequence: int
    tool_name: str
    relative_path: str
    planned_after_sha256: str
    planned_after_size: int
    result: dict[str, Any] | None = None


@dataclass(frozen=True)
class ApprovalTombstone:
    approval_id: str
    status: str
    decision_scope: str | None
    expires_at: float


@dataclass(frozen=True)
class ToolExecutionPart:
    event: dict[str, Any] | None = None
    result: dict[str, Any] | None = None


class AgentRuntime:
    def __init__(
        self,
        gateway: OpenAICompatibleGateway,
        *,
        approval_ttl_seconds: float = APPROVAL_TTL_SECONDS,
        tombstone_ttl_seconds: float = APPROVAL_TOMBSTONE_TTL_SECONDS,
        command_manager: CommandManager | None = None,
        file_tools: WorkspaceFileTools | None = None,
        snapshot_spool: SnapshotSpool | None = None,
        private_event_hook: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        snapshot_ack_timeout_seconds: float = SNAPSHOT_TTL_SECONDS,
    ) -> None:
        self.gateway = gateway
        self.runtime_instance_id = str(uuid4())
        self.runtime_epoch = time.time_ns()
        self.started_at = int(time.time() * 1000)
        self._approval_ttl_seconds = approval_ttl_seconds
        self._tombstone_ttl_seconds = tombstone_ttl_seconds
        self._sessions: dict[str, AgentSession] = {}
        self._approval_tombstones: dict[str, ApprovalTombstone] = {}
        self._event_cursor = self.runtime_epoch
        self._job_events: deque[dict[str, Any]] = deque(maxlen=JOB_EVENT_BUFFER_SIZE)
        self._event_condition = asyncio.Condition()
        self._rerun_lock = asyncio.Lock()
        self._rerun_results: dict[str, dict[str, Any]] = {}
        self._rerun_fingerprints: dict[str, str] = {}
        self._rerun_tasks: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self.commands = command_manager or CommandManager(
            runtime_instance_id=self.runtime_instance_id,
            runtime_epoch=self.runtime_epoch,
            publish_event=self.publish_job_event,
        )
        self.file_tools = file_tools or WorkspaceFileTools()
        self.snapshot_spool = snapshot_spool or SnapshotSpool()
        self._private_event_hook = private_event_hook
        self._snapshot_ack_timeout_seconds = snapshot_ack_timeout_seconds

    def health(self) -> dict[str, Any]:
        self._expire_approvals()
        return {
            "runtimeInstanceId": self.runtime_instance_id,
            "runtimeEpoch": self.runtime_epoch,
            "startedAt": self.started_at,
            "activeRunIds": sorted(
                run_id
                for run_id, session in self._sessions.items()
                if session.status in {"running", "waiting_approval"}
            ),
            "activeJobIds": self.commands.active_job_ids,
        }

    async def stream(self, request: ChatStreamInternalIn) -> AsyncIterator[SseEvent]:
        self._require_agent_request(request)
        run_id = self._required(request.run_id)
        if run_id in self._sessions or self._get_tombstone(run_id) is not None:
            raise RuntimeStateError("run_already_exists", "Agent run 已在运行。")
        session = AgentSession(
            request=request,
            messages=[
                SystemMessage(
                    content=AGENT_SYSTEM_PROMPT.format(
                        workspace_path=request.workspace_path or "（未设置）",
                    )
                ),
                *to_langchain_messages(request),
            ],
        )
        self._sessions[run_id] = session
        try:
            yield "message", self._assistant_start_event(run_id, "running")
            yield "message", self._run_status_event(run_id, "running")
            async for event in self._continue_session(session):
                yield event
        except asyncio.CancelledError:
            session.status = "cancelled"
            self._sessions.pop(run_id, None)
            raise
        except Exception:
            session.status = "failed"
            self._sessions.pop(run_id, None)
            raise

    def resolve_approval(
        self,
        run_id: str,
        approval_id: str,
        decision: ApprovalDecisionInternalIn,
    ) -> dict[str, Any]:
        tombstone = self._get_tombstone(run_id)
        if tombstone is not None:
            return self._resolve_tombstone(run_id, approval_id, decision, tombstone)
        session = self._require_session(run_id)
        pending = self._require_pending(session, approval_id)
        self._ensure_not_expired(run_id, pending)
        if pending.status != "pending":
            if pending.status == decision.decision:
                return self._approval_state(run_id, pending)
            raise RuntimeStateError(
                "approval_already_resolved",
                "审批已经处理，不能更改结果。",
            )
        pending.status = decision.decision
        pending.decision_scope = decision.decision_scope or "once"
        pending.reason = decision.reason
        state = self._approval_state(run_id, pending)
        if decision.decision == "denied":
            self._archive_approval(run_id, pending, "denied")
        return state

    async def resume(self, run_id: str) -> AsyncIterator[SseEvent]:
        session, pending = self.validate_resume(run_id)

        session.status = "running"
        try:
            yield "message", self._run_status_event(run_id, "running")
            yield "message", {
                "kind": "approval_resolved",
                "runId": run_id,
                "approvalId": pending.id,
                "toolName": pending.tool_call.name,
                "subject": pending.subject,
                "args": self._public_tool_args(pending.tool_call),
                "status": "approved",
                "decision": "approved",
                "decisionScope": pending.decision_scope,
                "reason": pending.reason,
            }
            session.pending = None
            result: dict[str, Any] | None = None
            try:
                async for part in self._execute_tool_safely(
                    session,
                    pending.tool_call,
                ):
                    if part.event is not None:
                        yield "message", part.event
                    if part.result is not None:
                        result = part.result
            except SnapshotSpoolError as error:
                yield "message", self._tool_done_event(
                    run_id,
                    pending.tool_call,
                    self._snapshot_failure_result(error),
                )
                raise
            if result is None:
                result = self._missing_tool_result()
            yield "message", self._tool_done_event(
                run_id,
                pending.tool_call,
                result,
            )
            session.messages.append(
                ToolMessage(
                    content=json.dumps(result, ensure_ascii=False),
                    tool_call_id=pending.tool_call.id,
                )
            )
            async for remaining_event in self._process_calls(
                session, pending.remaining_calls
            ):
                yield remaining_event
            if session.status == "waiting_approval":
                return
            async for continuation_event in self._continue_session(session):
                yield continuation_event
        except asyncio.CancelledError:
            session.status = "cancelled"
            self._sessions.pop(run_id, None)
            raise
        except Exception:
            session.status = "failed"
            self._sessions.pop(run_id, None)
            raise

    def validate_resume(self, run_id: str) -> tuple[AgentSession, PendingApproval]:
        session = self._require_session(run_id)
        pending = session.pending
        if pending is None:
            raise RuntimeStateError("approval_not_found", "没有可恢复的审批。", 404)
        self._ensure_not_expired(run_id, pending)
        if pending.status == "denied":
            raise RuntimeStateError("approval_denied", "审批已拒绝，不能恢复运行。")
        if pending.status != "approved":
            raise RuntimeStateError("approval_pending", "审批尚未完成。")
        return session, pending

    async def publish_job_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._event_condition:
            self._event_cursor += 1
            event = dict(payload)
            event["eventCursor"] = self._event_cursor
            self._job_events.append(event)
            self._event_condition.notify_all()
            return event

    async def stream_job_events(
        self,
        since: int,
    ) -> AsyncGenerator[dict[str, Any], None]:
        cursor = max(0, since, self.runtime_epoch)
        while True:
            events = [
                dict(event)
                for event in self._job_events
                if self._event_cursor_value(event) > cursor
            ]
            for event in events:
                cursor = max(cursor, self._event_cursor_value(event))
                yield event
            async with self._event_condition:
                await self._event_condition.wait_for(
                    lambda: self._event_cursor > cursor
                )

    async def kill_job(self, job_id: str) -> dict[str, Any]:
        return await self.commands.kill(job_id)

    async def rerun_job(
        self,
        request: CommandJobRerunInternalIn,
    ) -> dict[str, Any]:
        request_id = str(request.request_id)
        fingerprint = hashlib.sha256(
            request.model_dump_json(
                by_alias=True,
                exclude={"confirmed"},
            ).encode("utf-8")
        ).hexdigest()
        async with self._rerun_lock:
            existing = self._rerun_results.get(request_id)
            if existing is not None:
                if self._rerun_fingerprints.get(request_id) != fingerprint:
                    raise RuntimeStateError(
                        "invalid_command_job_rerun_request",
                        "requestId 已用于不同的重新运行请求。",
                        400,
                    )
                return dict(existing)

            task = self._rerun_tasks.get(request_id)
            if task is not None:
                if self._rerun_fingerprints.get(request_id) != fingerprint:
                    raise RuntimeStateError(
                        "invalid_command_job_rerun_request",
                        "requestId 已用于不同的重新运行请求。",
                        400,
                    )
            else:
                self._rerun_fingerprints[request_id] = fingerprint
                task = asyncio.create_task(
                    self._execute_rerun(request, request_id),
                    name=f"command-job-rerun-{request_id}",
                )
                self._rerun_tasks[request_id] = task

        return dict(await asyncio.shield(task))

    async def _execute_rerun(
        self,
        request: CommandJobRerunInternalIn,
        request_id: str,
    ) -> dict[str, Any]:
        try:
            result = await self._execute_rerun_once(request, request_id)
        except BaseException:
            async with self._rerun_lock:
                self._rerun_tasks.pop(request_id, None)
                self._rerun_fingerprints.pop(request_id, None)
            raise
        async with self._rerun_lock:
            self._rerun_results[request_id] = dict(result)
            self._rerun_tasks.pop(request_id, None)
        return result

    async def _execute_rerun_once(
        self,
        request: CommandJobRerunInternalIn,
        request_id: str,
    ) -> dict[str, Any]:
        permission = decide_tool_permission(
            tool_name="bash",
            subject=request.command,
            mode=request.tool_approval_mode,
            rules=request.permission_rules,
        )
        if permission.decision == "deny":
            raise RuntimeStateError(
                "command_job_rerun_denied",
                "当前权限策略禁止重新运行该命令。",
                403,
            )
        if permission.decision == "ask" and not request.confirmed:
            raise RuntimeStateError(
                "command_job_confirmation_required",
                "重新运行该命令需要用户确认。",
            )

        try:
            return await self.commands.rerun_background(
                request_id=request_id,
                source_job_id=request.source_job_id,
                run_id=str(request.run_id),
                conversation_id=request.conversation_id,
                workspace_path=request.workspace_path,
                cwd=request.cwd,
                command=request.command,
            )
        except SandboxUnavailableError as error:
            raise RuntimeStateError(error.code, str(error), 503) from error
        except WorkspaceSubprocessPermissionMismatchError as error:
            raise RuntimeStateError(
                "workspace_tcc_permission_denied",
                "Bash 子进程无法访问工作区，请检查 macOS 权限。",
                403,
            ) from error
        except CommandJobLimitReachedError as error:
            raise RuntimeStateError(error.code, str(error)) from error
        except CommandJobWorkspaceChangedError as error:
            raise RuntimeStateError(error.code, str(error)) from error
        except CommandRuntimeError as error:
            raise RuntimeStateError(
                "invalid_command_job_rerun_request",
                "命令任务重新运行失败。",
                400,
            ) from error

    async def preflight_workspace(
        self,
        request: WorkspacePreflightInternalIn,
    ) -> dict[str, Any]:
        results = {"read": False, "write": False, "bash": False}
        errors: list[tuple[str, str]] = []
        requested = set(request.checks)
        for check in ("read", "write", "bash"):
            if check not in requested:
                continue
            try:
                if check == "read":
                    await asyncio.to_thread(
                        self.file_tools.check_read_access,
                        request.workspace_path,
                    )
                elif check == "write":
                    await asyncio.to_thread(
                        self.file_tools.check_write_access,
                        request.workspace_path,
                    )
                else:
                    await self.commands.preflight_workspace(request.workspace_path)
                results[check] = True
            except (WorkspaceFileError, CommandRuntimeError) as error:
                errors.append((error.code, str(error)))

        passed = sum(results[check] for check in requested)
        if passed == len(requested):
            status = "ok"
        elif passed:
            status = "partial"
        elif any(code == "workspace_missing" for code, _ in errors):
            status = "missing"
        else:
            status = "denied"
        error_code, message = errors[0] if errors else (None, None)
        return {
            "accessStatus": status,
            "runtimeOwner": self.file_tools.runtime_owner,
            "readOk": results["read"],
            "writeOk": results["write"],
            "bashOk": results["bash"],
            "errorCode": error_code,
            "message": message,
        }

    async def close(self) -> None:
        rerun_tasks = list(self._rerun_tasks.values())
        for task in rerun_tasks:
            task.cancel()
        if rerun_tasks:
            await asyncio.gather(*rerun_tasks, return_exceptions=True)
        await self.commands.close()
        await self.snapshot_spool.close()
        self._sessions.clear()
        self._approval_tombstones.clear()
        self._rerun_tasks.clear()
        self._rerun_results.clear()
        self._rerun_fingerprints.clear()

    def mark_failed(self, run_id: str | None) -> None:
        if run_id is None:
            return
        session = self._sessions.pop(run_id, None)
        if session is not None:
            session.status = "failed"

    async def _continue_session(
        self,
        session: AgentSession,
    ) -> AsyncIterator[SseEvent]:
        run_id = self._required(session.request.run_id)
        for _ in range(MAX_AGENT_ITERATIONS):
            content = ""
            accumulators: dict[int, _ToolCallAccumulator] = {}
            async for chunk in self.gateway.stream_agent(
                api_key=session.request.api_key.get_secret_value(),
                base_url=session.request.base_url,
                model=session.request.model,
                temperature=session.request.temperature,
                messages=session.messages,
                tools=TOOL_SCHEMAS,
            ):
                if chunk.content:
                    content += chunk.content
                    yield "delta", {"delta": chunk.content, "runId": run_id}
                for fragment in chunk.tool_calls:
                    accumulator = accumulators.setdefault(
                        fragment.index,
                        _ToolCallAccumulator(),
                    )
                    accumulator.id = fragment.id or accumulator.id
                    accumulator.name = fragment.name or accumulator.name
                    accumulator.arguments += fragment.arguments

            tool_calls = self._finalize_tool_calls(accumulators)
            session.messages.append(
                AIMessage(
                    content=content,
                    tool_calls=[
                        {"id": call.id, "name": call.name, "args": call.args}
                        for call in tool_calls
                    ],
                )
            )
            if not tool_calls:
                session.status = "completed"
                yield "message", self._run_status_event(run_id, "completed")
                yield "done", {"status": "completed", "runId": run_id}
                self._sessions.pop(run_id, None)
                return

            async for event in self._process_calls(session, tool_calls):
                yield event
            if session.status == "waiting_approval":
                return

        session.status = "failed"
        self._sessions.pop(run_id, None)
        raise RuntimeStateError(
            "agent_iteration_limit",
            "Agent 已达到最大工具迭代次数。",
        )

    async def _process_calls(
        self,
        session: AgentSession,
        calls: list[ToolCall],
    ) -> AsyncIterator[SseEvent]:
        run_id = self._required(session.request.run_id)
        for index, call in enumerate(calls):
            subject = self._tool_subject(call)
            yield "message", {
                "kind": "tool_call_started",
                "runId": run_id,
                "toolCallId": call.id,
                "toolName": call.name,
                "args": self._public_tool_args(call),
            }
            permission = decide_tool_permission(
                tool_name=call.name,
                subject=subject,
                mode=cast(
                    ToolApprovalMode,
                    self._required(session.request.tool_approval_mode),
                ),
                rules=session.request.permission_rules,
            )
            if permission.decision == "ask":
                approval = PendingApproval(
                    id=str(uuid4()),
                    tool_call=call,
                    remaining_calls=calls[index + 1 :],
                    subject=subject,
                    expires_at=time.monotonic() + self._approval_ttl_seconds,
                )
                session.pending = approval
                session.status = "waiting_approval"
                yield "message", {
                    "kind": "approval_requested",
                    "runId": run_id,
                    "approvalId": approval.id,
                    "toolName": call.name,
                    "subject": subject,
                    "args": self._public_tool_args(call),
                    "status": "pending",
                }
                yield "done", {"status": "waiting_approval", "runId": run_id}
                return

            if permission.decision == "deny":
                denied_code = (
                    "path_escape_denied"
                    if permission.source == "builtin_deny"
                    and call.name in {"read_file", "write_file", "edit_file"}
                    else "tool_denied"
                )
                result: dict[str, Any] = {
                    "ok": False,
                    "code": denied_code,
                    "message": "该工具调用被权限策略拒绝。",
                }
                yield "message", self._tool_step_event(
                    session,
                    call,
                    "tool_step_started",
                )
                yield "message", self._tool_step_event(
                    session,
                    call,
                    "tool_step_failed",
                    error_code=denied_code,
                )
            else:
                execution_result: dict[str, Any] | None = None
                try:
                    async for part in self._execute_tool_safely(session, call):
                        if part.event is not None:
                            yield "message", part.event
                        if part.result is not None:
                            execution_result = part.result
                except SnapshotSpoolError as error:
                    yield "message", self._tool_done_event(
                        run_id,
                        call,
                        self._snapshot_failure_result(error),
                    )
                    raise
                result = execution_result or self._missing_tool_result()

            yield "message", self._tool_done_event(run_id, call, result)

            session.messages.append(
                ToolMessage(
                    content=json.dumps(result, ensure_ascii=False),
                    tool_call_id=call.id,
                )
            )

    async def _execute_tool_safely(
        self,
        session: AgentSession,
        call: ToolCall,
    ) -> AsyncIterator[ToolExecutionPart]:
        yield ToolExecutionPart(
            event=self._tool_step_event(session, call, "tool_step_started")
        )
        result: dict[str, Any] | None = None
        try:
            async for part in self._execute_tool(session, call):
                if part.result is not None:
                    result = part.result
                yield part
        except (CommandRuntimeError, WorkspaceFileError) as error:
            detail = self._safe_error_detail(getattr(error, "detail", {}))
            yield ToolExecutionPart(
                event=self._tool_step_event(
                    session,
                    call,
                    "tool_step_failed",
                    error_code=error.code,
                )
            )
            yield ToolExecutionPart(
                result={
                    "ok": False,
                    "code": error.code,
                    "message": str(error),
                    **detail,
                }
            )
            return
        except SnapshotSpoolError as error:
            yield ToolExecutionPart(
                event=self._tool_step_event(
                    session,
                    call,
                    "tool_step_failed",
                    error_code=error.code,
                )
            )
            raise
        yield ToolExecutionPart(
            event=self._tool_step_event(
                session,
                call,
                (
                    "tool_step_failed"
                    if result is not None and result.get("ok", True) is False
                    else "tool_step_succeeded"
                ),
                error_code=(
                    self._string_value(result.get("code"))
                    if result is not None and result.get("ok", True) is False
                    else None
                ),
            )
        )

    async def _execute_tool(
        self,
        session: AgentSession,
        call: ToolCall,
    ) -> AsyncIterator[ToolExecutionPart]:
        request = session.request
        if call.name in {"read_file", "write_file", "edit_file"}:
            workspace_path = self._required(request.workspace_path)
            relative_path = self._required_string_arg(call.args, "path")
            if call.name == "read_file":
                result = await asyncio.to_thread(
                    self.file_tools.read_file,
                    workspace_path,
                    relative_path,
                )
                yield ToolExecutionPart(result=result)
                return
            if call.name == "write_file":
                content = self._string_arg(call.args, "content")
                plan = await asyncio.to_thread(
                    self.file_tools.prepare_write,
                    workspace_path,
                    relative_path,
                    content,
                )
            else:
                old_text = self._string_arg(call.args, "oldText")
                new_text = self._string_arg(call.args, "newText")
                plan = await asyncio.to_thread(
                    self.file_tools.prepare_edit,
                    workspace_path,
                    relative_path,
                    old_text,
                    new_text,
                )
            async for part in self._execute_file_mutation(session, call, plan):
                yield part
            return

        if call.name == "bash":
            command = self._required_string_arg(call.args, "command")
            cwd = self._optional_string_arg(call.args, "cwd")
            background = call.args.get("runInBackground", False)
            if not isinstance(background, bool):
                raise CommandRuntimeError("runInBackground 必须是布尔值。")
            async for update in self.commands.run_bash(
                run_id=self._required(request.run_id),
                conversation_id=self._required(request.conversation_id),
                workspace_path=self._required(request.workspace_path),
                command=command,
                cwd=cwd,
                run_in_background=background,
            ):
                yield self._command_update_part(update)
            return

        job_id = self._required_string_arg(call.args, "jobId")
        if call.name == "bash_output":
            cursor = call.args.get("cursor", 0)
            if not isinstance(cursor, int) or isinstance(cursor, bool) or cursor < 0:
                raise CommandRuntimeError("cursor 必须是非负整数。")
            yield ToolExecutionPart(result=self.commands.bash_output(job_id, cursor))
        elif call.name == "wait":
            timeout = call.args.get("timeoutSeconds", 30)
            if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
                raise CommandRuntimeError("timeoutSeconds 必须是数字。")
            yield ToolExecutionPart(
                result=await self.commands.wait(job_id, min(30.0, max(0.0, timeout)))
            )
        elif call.name == "kill_shell":
            yield ToolExecutionPart(result=await self.commands.kill(job_id))
        else:
            raise CommandRuntimeError("模型请求了不受支持的工具。")

    async def _execute_file_mutation(
        self,
        session: AgentSession,
        call: ToolCall,
        plan: FileMutationPlan,
    ) -> AsyncIterator[ToolExecutionPart]:
        run_id = self._required(session.request.run_id)
        conversation_id = self._required(session.request.conversation_id)
        identity = self._file_mutation_identity(session, call, plan)
        if identity.result is not None:
            yield ToolExecutionPart(result=dict(identity.result))
            return

        before_entry = await self.snapshot_spool.create(
            run_id=run_id,
            change_id=identity.change_id,
            phase="before",
            content=plan.before_content,
            sha256=plan.before_sha256,
            size=plan.before_size,
        )
        prepare_event = self._private_file_change_event(
            kind="_file_change_prepare",
            run_id=run_id,
            conversation_id=conversation_id,
            call=call,
            identity=identity,
            captured_at=self._now_ms(),
            extra={
                "before": self._private_snapshot_meta(before_entry),
                "plannedAfterSha256": plan.after_sha256,
                "plannedAfterSize": plan.after_size,
            },
        )
        yield ToolExecutionPart(event=prepare_event)
        try:
            await self._await_private_ack(prepare_event, before_entry.handle)
            result = await asyncio.to_thread(self.file_tools.apply_mutation, plan)
            if (
                result.get("sha256") != identity.planned_after_sha256
                or result.get("size") != identity.planned_after_size
            ):
                raise SnapshotSpoolError(
                    "file_change_capture_failed",
                    "写入后的文件快照与计划元数据不一致。",
                    500,
                )
            after_entry = await self.snapshot_spool.create(
                run_id=run_id,
                change_id=identity.change_id,
                phase="after",
                content=plan.after_content,
                sha256=plan.after_sha256,
                size=plan.after_size,
            )
            commit_event = self._private_file_change_event(
                kind="_file_change_commit",
                run_id=run_id,
                conversation_id=conversation_id,
                call=call,
                identity=identity,
                captured_at=self._now_ms(),
                extra={"after": self._private_snapshot_meta(after_entry)},
            )
        except (Exception, asyncio.CancelledError) as error:
            abort_event = self._private_file_change_event(
                kind="_file_change_abort",
                run_id=run_id,
                conversation_id=conversation_id,
                call=call,
                identity=identity,
                captured_at=self._now_ms(),
                extra={
                    "errorCode": self._private_failure_code(error),
                    "message": "文件变更在提交前失败。",
                },
            )
            yield ToolExecutionPart(event=abort_event)
            await self._notify_private_event_best_effort(abort_event)
            raise
        yield ToolExecutionPart(event=commit_event)
        await self._await_private_ack(commit_event, after_entry.handle)
        identity.result = dict(result)
        yield ToolExecutionPart(result=result)

    async def _await_private_ack(
        self,
        event: dict[str, Any],
        handle: str,
    ) -> None:
        if self._private_event_hook is not None:
            try:
                await self._private_event_hook(dict(event))
            except SnapshotSpoolError:
                raise
            except Exception as error:
                raise SnapshotSpoolError(
                    "snapshot_ack_failed",
                    "文件快照持久化确认失败。",
                    502,
                ) from error
        await self.snapshot_spool.wait_for_ack(
            handle,
            timeout=self._snapshot_ack_timeout_seconds,
        )

    async def _notify_private_event_best_effort(
        self,
        event: dict[str, Any],
    ) -> None:
        if self._private_event_hook is None:
            return
        try:
            await self._private_event_hook(dict(event))
        except (Exception, asyncio.CancelledError):
            return

    @staticmethod
    def _private_failure_code(error: BaseException) -> str:
        code = getattr(error, "code", None)
        if isinstance(code, str) and 1 <= len(code) <= 128:
            return code
        return "file_change_prepare_failed"

    def _file_mutation_identity(
        self,
        session: AgentSession,
        call: ToolCall,
        plan: FileMutationPlan,
    ) -> FileMutationIdentity:
        existing = session.mutations.get(call.id)
        if existing is not None:
            if (
                existing.tool_name != call.name
                or existing.relative_path != plan.relative_path
                or existing.planned_after_sha256 != plan.after_sha256
                or existing.planned_after_size != plan.after_size
            ):
                raise RuntimeStateError(
                    "file_change_identity_conflict",
                    "同一 toolCallId 对应了不同的文件修改。",
                )
            return existing
        session.mutation_sequence += 1
        identity = FileMutationIdentity(
            change_id=str(uuid4()),
            sequence=session.mutation_sequence,
            tool_name=call.name,
            relative_path=plan.relative_path,
            planned_after_sha256=plan.after_sha256,
            planned_after_size=plan.after_size,
        )
        session.mutations[call.id] = identity
        return identity

    @staticmethod
    def _private_file_change_event(
        *,
        kind: str,
        run_id: str,
        conversation_id: str,
        call: ToolCall,
        identity: FileMutationIdentity,
        captured_at: int,
        extra: dict[str, Any],
    ) -> dict[str, Any]:
        phase = {
            "_file_change_prepare": "prepare",
            "_file_change_commit": "commit",
            "_file_change_abort": "abort",
        }[kind]
        payload = {
            "kind": kind,
            "schemaVersion": 1,
            "eventId": f"{run_id}:{identity.change_id}:{phase}",
            "runId": run_id,
            "conversationId": conversation_id,
            "changeId": identity.change_id,
            "toolCallId": call.id,
            "toolName": call.name,
            "relativePath": identity.relative_path,
            "sequence": identity.sequence,
            "capturedAt": captured_at,
            **extra,
        }
        return PRIVATE_FILE_CHANGE_INTERNAL_EVENT_ADAPTER.validate_python(
            payload
        ).model_dump(mode="json", by_alias=True)

    @staticmethod
    def _private_snapshot_meta(entry: Any) -> dict[str, Any]:
        return {
            "exists": entry.exists,
            "sha256": entry.sha256,
            "size": entry.size,
            "encoding": entry.encoding,
            "binary": False,
            "truncated": False,
            "snapshotHandle": entry.handle,
        }

    def _finalize_tool_calls(
        self,
        accumulators: dict[int, _ToolCallAccumulator],
    ) -> list[ToolCall]:
        calls: list[ToolCall] = []
        for index in sorted(accumulators):
            item = accumulators[index]
            if not item.name:
                raise RuntimeStateError(
                    "invalid_tool_call",
                    "模型返回的工具调用缺少名称。",
                )
            try:
                args = json.loads(item.arguments or "{}")
            except json.JSONDecodeError as error:
                raise RuntimeStateError(
                    "invalid_tool_arguments",
                    "模型返回了无效的工具参数。",
                ) from error
            if not isinstance(args, dict):
                raise RuntimeStateError(
                    "invalid_tool_arguments",
                    "模型返回的工具参数必须是 JSON 对象。",
                )
            calls.append(
                ToolCall(
                    id=item.id or str(uuid4()),
                    name=item.name,
                    args=args,
                )
            )
        return calls

    def _assistant_start_event(self, run_id: str, status: str) -> dict[str, Any]:
        return {
            "kind": "assistant_start",
            "runId": run_id,
            "status": status,
            "runtimeInstanceId": self.runtime_instance_id,
            "runtimeEpoch": self.runtime_epoch,
        }

    def _run_status_event(self, run_id: str, status: str) -> dict[str, Any]:
        return {
            "kind": "run_status",
            "runId": run_id,
            "status": status,
            "runtimeInstanceId": self.runtime_instance_id,
            "runtimeEpoch": self.runtime_epoch,
        }

    def _tool_done_event(
        self,
        run_id: str,
        call: ToolCall,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        error = None if result.get("ok", True) else result.get("message")
        return {
            "kind": "tool_call_done",
            "runId": run_id,
            "toolCallId": call.id,
            "toolName": call.name,
            "args": self._public_tool_args(call),
            "result": self._public_tool_result(call, result),
            "error": error,
        }

    def _tool_step_event(
        self,
        session: AgentSession,
        call: ToolCall,
        kind: str,
        *,
        error_code: str | None = None,
    ) -> dict[str, Any]:
        run_id = self._required(session.request.run_id)
        event = {
            "kind": kind,
            "eventId": f"{run_id}:{call.id}:{kind}",
            "runId": run_id,
            "conversationId": self._required(session.request.conversation_id),
            "toolCallId": call.id,
            "toolName": call.name,
            "errorCode": error_code,
            "createdAt": self._now_ms(),
        }
        if call.name in {"read_file", "write_file", "edit_file"}:
            relative_path = call.args.get("path")
            if isinstance(relative_path, str):
                try:
                    event["relativePath"] = validate_file_change_relative_path(
                        relative_path
                    )
                except ValueError:
                    pass
        return ToolStepInternalEvent.model_validate(event).model_dump(
            mode="json",
            by_alias=True,
        )

    @staticmethod
    def _public_tool_args(call: ToolCall) -> dict[str, Any]:
        if call.name in {"read_file", "write_file", "edit_file"}:
            relative_path = call.args.get("path")
            return (
                {"relativePath": relative_path}
                if isinstance(relative_path, str)
                else {}
            )
        return dict(call.args)

    @staticmethod
    def _public_tool_result(
        call: ToolCall,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        if call.name not in {"read_file", "write_file", "edit_file"}:
            return result
        allowed = {
            "ok",
            "code",
            "size",
            "sha256",
            "replacements",
        }
        return {key: value for key, value in result.items() if key in allowed}

    @staticmethod
    def _safe_error_detail(detail: Any) -> dict[str, Any]:
        if not isinstance(detail, dict):
            return {}
        return {
            key: value
            for key, value in detail.items()
            if key in {"matchCount", "size", "limit"}
            and isinstance(value, (str, int, bool, type(None)))
        }

    @staticmethod
    def _string_value(value: Any) -> str | None:
        return value if isinstance(value, str) else None

    @staticmethod
    def _now_ms() -> int:
        return int(time.time() * 1000)

    @staticmethod
    def _missing_tool_result() -> dict[str, Any]:
        return {
            "ok": False,
            "code": "tool_execution_failed",
            "message": "工具没有返回执行结果。",
        }

    @staticmethod
    def _snapshot_failure_result(error: SnapshotSpoolError) -> dict[str, Any]:
        return {
            "ok": False,
            "code": error.code,
            "message": "文件变更持久化确认失败。",
        }

    @staticmethod
    def _command_update_part(update: CommandUpdate) -> ToolExecutionPart:
        return ToolExecutionPart(event=update.event, result=update.result)

    @staticmethod
    def _tool_subject(call: ToolCall) -> str:
        if call.name == "bash":
            value = call.args.get("command")
        elif call.name in {"read_file", "write_file", "edit_file"}:
            value = call.args.get("path")
        else:
            value = call.args.get("jobId")
        return value if isinstance(value, str) else ""

    @staticmethod
    def _required_string_arg(args: dict[str, Any], name: str) -> str:
        value = args.get(name)
        if not isinstance(value, str) or not value.strip():
            raise CommandRuntimeError(f"{name} 必须是非空字符串。")
        return value

    @staticmethod
    def _optional_string_arg(args: dict[str, Any], name: str) -> str | None:
        value = args.get(name)
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            raise CommandRuntimeError(f"{name} 必须是字符串。")
        return value

    @staticmethod
    def _string_arg(args: dict[str, Any], name: str) -> str:
        value = args.get(name)
        if not isinstance(value, str):
            raise CommandRuntimeError(f"{name} 必须是字符串。")
        return value

    @staticmethod
    def _required(value: str | None) -> str:
        if value is None:
            raise RuntimeStateError(
                "invalid_agent_request",
                "Agent 请求缺少运行时上下文。",
                422,
            )
        return value

    @staticmethod
    def _event_cursor_value(event: dict[str, Any]) -> int:
        value = event.get("eventCursor")
        return value if isinstance(value, int) else 0

    @staticmethod
    def _require_agent_request(request: ChatStreamInternalIn) -> None:
        if not request.is_agent_request:
            raise RuntimeStateError(
                "invalid_agent_request",
                "Agent 请求必须完整提供 run、会话和工作区上下文。",
                422,
            )

    def _require_session(self, run_id: str) -> AgentSession:
        session = self._sessions.get(run_id)
        if session is None:
            tombstone = self._get_tombstone(run_id)
            if tombstone is not None:
                if tombstone.status == "denied":
                    raise RuntimeStateError(
                        "approval_denied",
                        "审批已拒绝，不能恢复运行。",
                    )
                raise RuntimeStateError("approval_expired", "审批已过期。", 410)
            raise RuntimeStateError(
                "run_not_found",
                "Agent run 不存在或运行时已重启。",
                404,
            )
        return session

    @staticmethod
    def _require_pending(
        session: AgentSession,
        approval_id: str,
    ) -> PendingApproval:
        pending = session.pending
        if pending is None or pending.id != approval_id:
            raise RuntimeStateError("approval_not_found", "审批不存在。", 404)
        return pending

    def _ensure_not_expired(
        self,
        run_id: str,
        pending: PendingApproval,
    ) -> None:
        if pending.status == "expired" or time.monotonic() >= pending.expires_at:
            self._archive_approval(run_id, pending, "expired")
            raise RuntimeStateError("approval_expired", "审批已过期。", 410)

    def _expire_approvals(self) -> None:
        self._cleanup_tombstones()
        now = time.monotonic()
        for run_id, session in list(self._sessions.items()):
            pending = session.pending
            if (
                pending is not None
                and pending.status != "expired"
                and now >= pending.expires_at
            ):
                self._archive_approval(run_id, pending, "expired")

    def _archive_approval(
        self,
        run_id: str,
        pending: PendingApproval,
        status: str,
    ) -> None:
        self._sessions.pop(run_id, None)
        self._cleanup_tombstones()
        self._approval_tombstones.pop(run_id, None)
        self._approval_tombstones[run_id] = ApprovalTombstone(
            approval_id=pending.id,
            status=status,
            decision_scope=pending.decision_scope,
            expires_at=time.monotonic() + self._tombstone_ttl_seconds,
        )
        while len(self._approval_tombstones) > MAX_APPROVAL_TOMBSTONES:
            oldest_run_id = next(iter(self._approval_tombstones))
            self._approval_tombstones.pop(oldest_run_id, None)

    def _get_tombstone(self, run_id: str) -> ApprovalTombstone | None:
        self._cleanup_tombstones()
        return self._approval_tombstones.get(run_id)

    def _cleanup_tombstones(self) -> None:
        now = time.monotonic()
        expired_run_ids = [
            run_id
            for run_id, tombstone in self._approval_tombstones.items()
            if now >= tombstone.expires_at
        ]
        for run_id in expired_run_ids:
            self._approval_tombstones.pop(run_id, None)

    def _resolve_tombstone(
        self,
        run_id: str,
        approval_id: str,
        decision: ApprovalDecisionInternalIn,
        tombstone: ApprovalTombstone,
    ) -> dict[str, Any]:
        if tombstone.approval_id != approval_id:
            raise RuntimeStateError("approval_not_found", "审批不存在。", 404)
        if tombstone.status == "expired":
            raise RuntimeStateError("approval_expired", "审批已过期。", 410)
        if decision.decision != "denied":
            raise RuntimeStateError(
                "approval_already_resolved",
                "审批已经处理，不能更改结果。",
            )
        return self._tombstone_state(run_id, tombstone)

    @staticmethod
    def _approval_state(
        run_id: str,
        pending: PendingApproval,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "status": pending.status,
            "detail": {
                "runId": run_id,
                "approvalId": pending.id,
                "decisionScope": pending.decision_scope,
            },
        }

    @staticmethod
    def _tombstone_state(
        run_id: str,
        tombstone: ApprovalTombstone,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "status": tombstone.status,
            "detail": {
                "runId": run_id,
                "approvalId": tombstone.approval_id,
                "decisionScope": tombstone.decision_scope,
            },
        }
