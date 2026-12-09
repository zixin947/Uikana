"""Business API integration for the pinned Kernel ACP engine."""

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import stat
from collections.abc import AsyncGenerator, Awaitable
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from weakref import WeakValueDictionary

from anyio import CancelScope
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.errors import ApiError
from app.schemas.agent_runtime import (
    AgentQuestionOut,
    AgentRunOut,
    AgentRunsOut,
    ApprovalDecisionIn,
    ApprovalOut,
    CommandJobOut,
    QuestionReplyIn,
    RunStatus,
    SessionPermissionMode,
    StopCommandIn,
    ToolApprovalMode,
    ToolSettingsOut,
)
from app.schemas.chat import ChatMessageIn, ChatStreamIn
from app.schemas.conversations import ChildSteerIn, ConversationCreateIn
from app.schemas.skills import AgentExtensionsSnapshotInternalIn
from app.schemas.vault import VaultAttribution
from app.services.chat_history import ChatHistoryService
from app.services.extension_snapshot import ExtensionSnapshotService
from app.services.kernel_acp import AcpClient, AcpError
from app.services.kernel_control import KernelControl
from app.services.kernel_extensions import (
    install_skills,
    knowledge_server_spec,
    mcp_server_spec,
    prompt_blocks,
    with_history,
    workspace_root,
)
from app.services.kernel_migration import BACKUP_DIR, LEGACY_LOCAL_ID
from app.services.kernel_questions import (
    ASK_METHOD,
    QUESTION_TIMEOUT,
    PendingQuestion,
    check_answers,
    kernel_reply,
    parse_question,
)
from app.services.kernel_vault import VaultPathFilter, focus_resource, vault_source
from app.services.model_catalog import provider_base_url
from app.services.model_channels import ChannelWire, ModelChannels
from app.services.network_proxy import NetworkProxy
from app.services.project_memory import memory_dirs
from app.services.rag import RagService
from app.services.settings import SettingsFile, SettingsService
from app.services.vault import VaultBinding, VaultService, vault_attributions_path
from app.services.workspace_settings import ToolAuditLedger, WorkspaceSettingsService
from app.sse import encode_sse
from app.store import JsonObject, LocalStore, now_ms

_T = TypeVar("_T")
_PROVIDER_PATH = "/internal/v1/kernel/provider/chat/completions"
_RESPONSES_PATH = "/internal/v1/kernel/provider/responses"
_FILE_TOOLS = ("read_file", "ls", "glob", "grep", "write_file", "edit_file")
_MUTATIONS = ("write_file", "edit_file", "bash")
_CHAT_TOOLS = (
    "todo_write",
    "exit_plan_mode",
    "complete_step",
    "run_skill",
    "read_subagent_result",
    "spawn_agents",
)
_BUILTINS = (*_FILE_TOOLS, "bash", *_CHAT_TOOLS)
# 原生 ask 会暂停回合向用户提问，只在有人值守的顶层会话开放。
_ASK_TOOL = "ask"
_MEMORY_READ_TOOLS = ("memory",)
_MEMORY_WRITE_TOOLS = ("memory", "remember", "forget")
_ORGANIZER_TOOLS = {
    "list_todos",
    "save_todo",
    "install_extension",
    "install_uikana_skill",
    "install_uikana_mcp",
    "list_automations",
    "get_automation",
    "create_automation",
    "update_automation",
    "delete_automation",
    "run_automation_now",
    "list_calendar_events",
    "get_calendar_event",
    "create_calendar_event",
    "update_calendar_event",
    "delete_calendar_event",
}


def _object(value: Any) -> JsonObject:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


class TurnCancelled(Exception):
    pass


class KernelStreamResponse(StreamingResponse):
    def __init__(self, body: AsyncGenerator[bytes, None]) -> None:
        super().__init__(
            body,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self._body = body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                await self._body.aclose()


@dataclass(frozen=True)
class ProviderLease:
    api_key: str = field(repr=False)
    endpoint: str
    model: str
    temperature: float
    rag: JsonObject | None = field(default=None, repr=False)
    vault: VaultBinding | None = field(default=None, repr=False)
    chat_only: bool = False
    todo_run_id: UUID | None = None
    run_id: UUID | None = None
    conversation_id: str = ""
    channel_id: str = "default"
    wire: ChannelWire = "completions"


@dataclass
class TaskBudget:
    deadline: float
    model_calls: int = 0
    deadline_timer: asyncio.TimerHandle | None = None


@dataclass
class PendingApproval:
    item: ApprovalOut
    options: dict[str, str]
    decision: asyncio.Future[str]
    mode: ToolApprovalMode


@dataclass
class KernelTurn:
    run: AgentRunOut
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    approvals: dict[UUID, PendingApproval] = field(default_factory=dict)
    questions: dict[UUID, PendingQuestion] = field(default_factory=dict)
    tools: dict[str, JsonObject] = field(default_factory=dict)
    client: AcpClient | None = None
    session_id: str | None = None
    steer_method: str | None = None
    supports_goal_pause: bool = False
    collaboration_mode: str = "chat"
    mode_ready: bool = False
    workspace_id: str | None = None
    ancestors: tuple[str, ...] = ()
    read_only: bool = False
    chat_only: bool = False
    # 由定时任务启动的回合记录任务 id，本机工具据此限制可用操作。
    automation_id: str | None = None
    ask_user: bool = False
    memory: tuple[Path, Path] | None = None
    provider_key: str = field(default="", repr=False)
    has_background_commands: bool = False
    vault: VaultBinding | None = None
    vault_filter: VaultPathFilter | None = None
    vault_reads: dict[str, VaultAttribution] = field(default_factory=dict)
    vault_attributions: dict[str, VaultAttribution] = field(default_factory=dict)
    # 已发出的正文与思考长度（UTF-16 单位，与前端字符串长度一致），
    # 用来标记每个工具调用落在思维链和正文的哪个位置。
    content_units: int = 0
    thinking_units: int = 0

    @property
    def can_ask(self) -> bool:
        # 只有主会话界面能作答；定时任务无人值守，纯对话不调用工具，子会话由父会话驱动。
        return (
            self.ask_user
            and self.automation_id is None
            and not self.chat_only
            and not self.ancestors
        )

    @property
    def can_remember(self) -> bool:
        # 写记忆可能需要用户确认；定时任务和子会话只读。
        return self.automation_id is None and not self.chat_only and not self.ancestors

    def set_mode(self, mode: str) -> None:
        self.collaboration_mode = mode
        self.run.tool_approval_mode = "plan" if mode == "plan" else "auto"

    def set_status(self, status: RunStatus, failure: str | None = None) -> None:
        self.run.status = status
        self.run.updated_at = now_ms()
        self.run.failure_reason = failure
        if status not in {"running", "waiting_approval"}:
            self.run.finished_at = self.run.updated_at

    async def until_cancelled(self, call: Awaitable[_T]) -> _T:
        work = asyncio.ensure_future(call)
        stopped = asyncio.create_task(self.cancelled.wait())
        try:
            await asyncio.wait({work, stopped}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                return work.result()
            raise TurnCancelled
        finally:
            for pending in (work, stopped):
                if not pending.done():
                    pending.cancel()
            with CancelScope(shield=True):
                await asyncio.gather(work, stopped, return_exceptions=True)

    def delta(self, kind: str, delta: str) -> bytes:
        units = len(delta.encode("utf-16-le")) // 2
        if kind == "agent_message_chunk":
            self.content_units += units
            return encode_sse("delta", {"delta": delta})
        self.thinking_units += units
        return self.message("thinking_delta", delta=delta)

    def message(self, kind: str, **fields: Any) -> bytes:
        return encode_sse(
            "message",
            {
                "role": "assistant",
                "kind": kind,
                "runId": str(self.run.id),
                "conversationId": self.run.conversation_id,
                "runtimeOwner": "kernel",
                **fields,
            },
        )


def _native_rules(rules: list[JsonObject]) -> tuple[list[str], list[str]]:
    # 第一阶段保护优先。两套规则的通配符和路径解析不同，拒绝规则按类别收紧，
    # 包括可能经 shell 执行等效操作的路径；不把旧 allow 规则变成新内核豁免。
    deny: set[str] = set()
    ask: set[str] = set()
    for rule in rules:
        tool = rule.get("toolName")
        decision = rule.get("decision")
        if decision not in {"deny", "ask"}:
            continue
        target = deny if decision == "deny" else ask
        if tool in {
            "read_file",
            "list_files",
            "list_dir",
            "ls",
            "search_files",
            "grep",
            "glob",
        }:
            target.update((*_FILE_TOOLS, "bash"))
        elif tool in {"write_file", "edit_file", "multi_edit", "move_file"}:
            target.update(_MUTATIONS)
        elif tool in {"bash", "bash_output", "bash_kill", "command", "run_command"}:
            target.add("bash")
        elif tool == "*":
            target.update(_BUILTINS)
        elif tool in _BUILTINS:
            target.add(tool)
        elif decision == "deny":
            # 暂未接入的工具没有调用入口。遇到无法识别的规则，保留安全边界。
            target.update(_BUILTINS)
    return sorted(deny), sorted(ask - deny)


def _can_grant_for_session(tool_name: str, meta: JsonObject) -> bool:
    powershell = {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}
    if meta.get("fresh") is True or tool_name.lower() in powershell | {
        "exit_plan_mode"
    }:
        return False
    if tool_name != "bash":
        return True
    # 命令级授权只接受内核证明为静态的 argv，PowerShell 始终单次确认。
    argv = meta.get("argv")
    return (
        meta.get("commandSchemaVersion") == 1
        and isinstance(argv, list)
        and bool(argv)
        and all(
            isinstance(arg, str)
            and Path(arg.replace("\\", "/")).name.lower() not in powershell
            for arg in argv
        )
    )


def _provider_endpoint(value: str, wire: ChannelWire = "completions") -> str:
    base = provider_base_url(value)
    if not urlsplit(base).path and urlsplit(base).hostname != "api.deepseek.com":
        base += "/v1"
    suffix = "/responses" if wire == "responses" else "/chat/completions"
    return base if base.endswith(suffix) else base + suffix


def _write_private(path: Path, text: str) -> None:
    # 私有目录中的原子替换避免中断后留下半份配置。
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _config_text(
    settings: SettingsFile,
    origin: str,
    data_dir: Path,
    skills_path: Path,
    deny: list[str],
    ask: list[str],
    *,
    bound_workspace: bool,
    vision: bool,
    vault: VaultBinding | None = None,
    proxy_mode: str = "auto",
    wire: ChannelWire = "completions",
    ask_user: bool = False,
    memory: tuple[Path, Path] | None = None,
    remember: bool = False,
) -> str:
    window = settings.context_windows_for(settings.base_url).get(settings.model)
    protected = (
        [str(data_dir)]
        if bound_workspace
        else [
            str(data_dir / name)
            for name in (
                "store",
                "rag",
                "kernel",
                "memory",
                LEGACY_LOCAL_ID,
                BACKUP_DIR,
                "settings.json",
            )
        ]
    )
    if vault is not None:
        protected.extend(str(vault.root / name) for name in (".obsidian", ".trash"))

    def quoted(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    relay_path = _RESPONSES_PATH if wire == "responses" else _PROVIDER_PATH
    tools = [*(_BUILTINS if bound_workspace or vault else _CHAT_TOOLS)]
    if memory is not None:
        # 项目记忆：读取随时可用，写入和删除只给有人值守的会话。
        tools.extend(_MEMORY_WRITE_TOOLS if remember else _MEMORY_READ_TOOLS)
    lines = [
        'default_model = "uikana"',
        "[agent]",
        "max_subagent_depth = 2",
        "max_subagent_concurrency = 4",
        "[network]",
        f"proxy_mode = {quoted(proxy_mode)}",
        "[sandbox]",
        f"forbid_read = {quoted(protected)}",
        "[permissions]",
        f"deny = {quoted(deny)}",
        f"ask = {quoted(ask)}",
        "[tools]",
        f"enabled = {quoted([*tools, _ASK_TOOL] if ask_user else tools)}",
        f"disabled = {quoted([] if ask_user else [_ASK_TOOL])}",
        "browser_tools = false",
        "setting_tool = false",
        "present_files = false",
        "[skills]",
        f"paths = {quoted([str(skills_path)])}",
        "[[providers]]",
        'name = "uikana"',
        f"kind = {quoted('responses' if wire == 'responses' else 'openai')}",
        f"model = {quoted(settings.model)}",
        f'request_url = "{origin}{relay_path}"',
        f'base_url = "{origin}/internal/v1/kernel/provider"',
        'api_key_env = "UIKANA_KERNEL_RELAY_TOKEN"',
        f"vision = {'true' if vision else 'false'}",
    ]
    if memory is not None:
        lines[lines.index("[skills]") : lines.index("[skills]")] = [
            "[memory]",
            'proactive = "auto"',
            f"project_dir = {quoted(str(memory[0]))}",
            f"global_dir = {quoted(str(memory[1]))}",
        ]
    if wire == "responses":
        lines.append('responses_mode = "stateless"')
    elif urlsplit(settings.base_url).hostname == "api.deepseek.com":
        lines.append('reasoning_protocol = "deepseek"')
    if window is not None:
        lines.append(f"context_window = {window}")
    return "\n".join(lines) + "\n"


_TOOL_OUTPUT_LIMIT = 4000


def _tool_output(update: JsonObject, secret: str) -> str:
    """取工具结果的文本，供界面展开查看；超长时截断。"""
    parts: list[str] = []
    content = update.get("content")
    for item in content if isinstance(content, list) else []:
        block = _object(_object(item).get("content"))
        if block.get("type") == "text":
            parts.append(_text(block.get("text")))
    text = "\n".join(part for part in parts if part)
    if not text and isinstance(update.get("rawOutput"), str):
        text = update["rawOutput"]
    if secret:
        text = text.replace(secret, "[redacted]")
    if len(text) > _TOOL_OUTPUT_LIMIT:
        text = text[:_TOOL_OUTPUT_LIMIT] + "\n…（输出过长，已截断）"
    return text


def _tool_args(raw: JsonObject, root: Path, secret: str) -> JsonObject:
    args: JsonObject = {}
    path = _text(raw.get("file_path") or raw.get("path"))
    if path and "\x00" not in path:
        try:
            target = (root / path).resolve()
        except (OSError, RuntimeError, ValueError):
            target = None
        if target is not None and target.is_relative_to(root):
            args["path"] = str(target.relative_to(root))
    command = _text(raw.get("command") or raw.get("cmd"))
    if command:
        args["command"] = (
            command.replace(secret, "[redacted]")[:2048] if secret else command[:2048]
        )
    if raw.get("action") in {"call", "inspect"}:
        capability = _text(raw.get("capability_id"))
        if capability:
            args["capabilityId"] = capability[:256]
    plan = _text(raw.get("plan") or raw.get("reason"))
    todos = raw.get("todos")
    if not plan and isinstance(todos, list):
        steps = [_text(_object(todo).get("content"))[:512] for todo in todos[:32]]
        plan = "\n".join(f"- {step}" for step in steps if step)
    if plan:
        args["plan"] = (
            plan.replace(secret, "[redacted]")[:16_384] if secret else plan[:16_384]
        )
    return args


class KernelRuntime:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        self.leases: dict[str, ProviderLease] = {}
        self.active: dict[UUID, KernelTurn] = {}
        self.task_budgets: dict[str, TaskBudget] = {}
        self._mode_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.control = KernelControl(self)

    def revoke_vault(self, vault_id: UUID) -> None:
        for turn in self.active.values():
            if turn.vault is not None and turn.vault.summary.vault_id == vault_id:
                turn.cancelled.set()

    def _mode_lock(self, conversation_id: str) -> asyncio.Lock:
        return self._mode_locks.setdefault(conversation_id, asyncio.Lock())

    @staticmethod
    async def _set_native_mode(turn: KernelTurn, mode: str) -> None:
        assert turn.client is not None and turn.session_id is not None
        await turn.client.call(
            "session/set_mode",
            {
                "sessionId": turn.session_id,
                "modeId": "normal" if mode == "chat" else mode,
            },
        )

    async def set_tool_settings(
        self, conversation_id: str, mode: SessionPermissionMode
    ) -> ToolSettingsOut:
        service = WorkspaceSettingsService(self.store)
        history = ChatHistoryService(self.store)
        conversation = await history.get_conversation(conversation_id)
        if mode == "plan" and conversation.mode == "chat":
            raise ApiError(400, "chat_mode_tools", "纯对话不能进入计划模式。")
        if mode == "auto" and conversation.parent_id:
            ancestors = await history.ancestors(conversation_id)
            if await self.inherited_plan(tuple(parent.id for parent in ancestors)):
                raise ApiError(409, "child_parent_plan", "父会话仍处于计划模式。")

        async def save() -> ToolSettingsOut:
            settings = await service.save_tool_settings(conversation_id, mode)
            if mode == "plan":
                self._stop_tree(conversation_id, descendants_only=True)
            return settings

        with CancelScope(shield=True):
            async with self._mode_lock(conversation_id):
                turn = next(
                    (
                        item
                        for item in self.active.values()
                        if item.run.conversation_id == conversation_id
                        and item.mode_ready
                        and not item.cancelled.is_set()
                    ),
                    None,
                )
                if turn is None:
                    return await save()
                previous = turn.collaboration_mode
                next_mode = (
                    "plan"
                    if mode == "plan"
                    else ("goal" if previous == "goal" else "chat")
                )
                if previous == next_mode:
                    return await save()
                try:
                    await self._set_native_mode(turn, next_mode)
                except (AcpError, TimeoutError) as error:
                    if isinstance(error, TimeoutError):
                        # 确认超时后无法判定实际执行档，停止本轮。
                        turn.cancelled.set()
                    raise ApiError(
                        409,
                        "kernel_mode_switch_failed",
                        "内核未能切换权限模式。",
                    ) from error
                try:
                    settings = await save()
                except (ApiError, OSError, RuntimeError):
                    try:
                        await self._set_native_mode(turn, previous)
                    except (AcpError, TimeoutError):
                        turn.cancelled.set()
                    raise
                turn.set_mode(next_mode)
                if next_mode == "plan":
                    for approval in turn.approvals.values():
                        if (
                            approval.item.tool_name != "exit_plan_mode"
                            and not approval.decision.done()
                        ):
                            approval.item.status = "interrupted"
                            approval.item.resolved_at = now_ms()
                            approval.decision.set_result(
                                approval.options["reject_once"]
                            )
        return settings

    def conversation_busy(self, conversation_id: str) -> bool:
        return conversation_id in self.control.busy or any(
            turn.run.conversation_id == conversation_id for turn in self.active.values()
        )

    def workspace_busy(self, conversation_id: str) -> bool:
        return self.conversation_busy(conversation_id) or any(
            conversation_id in turn.ancestors for turn in self.active.values()
        )

    @staticmethod
    def task_root(turn: KernelTurn) -> str:
        return turn.ancestors[-1] if turn.ancestors else turn.run.conversation_id

    def _stop_tree(
        self, conversation_id: str, *, descendants_only: bool = False
    ) -> None:
        for turn in self.active.values():
            if conversation_id in turn.ancestors or (
                not descendants_only and turn.run.conversation_id == conversation_id
            ):
                turn.cancelled.set()

    def reserve_model_call(self, turn_id: UUID | None) -> None:
        turn = self.active.get(turn_id) if turn_id is not None else None
        if turn is None:
            return
        budget = self.task_budgets.get(self.task_root(turn))
        if budget is None:
            return
        if budget.model_calls >= 48:
            raise ApiError(429, "child_model_budget", "当前任务树已达到模型调用上限。")
        budget.model_calls += 1

    async def inherited_plan(self, ancestors: tuple[str, ...]) -> bool:
        service = WorkspaceSettingsService(self.store)
        for parent in ancestors:
            if (
                any(
                    turn.run.conversation_id == parent
                    and turn.collaboration_mode == "plan"
                    for turn in self.active.values()
                )
                or (await service.get_tool_settings(parent)).tool_approval_mode
                == "plan"
            ):
                return True
        return False

    def snapshot(self, run_id: UUID) -> AgentRunOut | None:
        turn = self.active.get(run_id)
        if turn is not None:
            return turn.run.model_copy()
        row = self.store.read_json(f"kernel/runs/{run_id}.json")
        return AgentRunOut.model_validate(row) if row is not None else None

    def history(
        self, conversation_id: str, limit: int, cursor: UUID | None
    ) -> AgentRunsOut:
        runs = [
            item.run.model_copy()
            for item in self.active.values()
            if item.run.conversation_id == conversation_id
        ]
        known = {item.id for item in runs}
        for path in self.store.path("kernel/runs").glob("*.json"):
            try:
                run_id = UUID(path.stem)
            except ValueError:
                continue
            if (
                run_id not in known
                and (run := self.snapshot(run_id))
                and run.conversation_id == conversation_id
            ):
                runs.append(run)
        runs.sort(key=lambda run: (run.created_at, str(run.id)), reverse=True)
        if cursor is not None:
            boundary = next(
                (index for index, run in enumerate(runs) if run.id == cursor), None
            )
            if boundary is None:
                raise ApiError(400, "kernel_cursor_invalid", "运行列表游标无效。")
            runs = runs[boundary + 1 :]
        return AgentRunsOut(
            conversationId=conversation_id,
            items=runs[:limit],
            nextCursor=str(runs[limit - 1].id) if len(runs) > limit else None,
        )

    def cancel(self, run_id: UUID, conversation_id: str) -> AgentRunOut | None:
        run = self.snapshot(run_id)
        if run is None:
            return None
        if run.conversation_id != conversation_id:
            raise ApiError(404, "agent_run_not_found", "运行不存在。")
        turn = self.active.get(run_id)
        if turn is not None:
            self._stop_tree(conversation_id)
        return run

    async def steer_child(
        self, parent_id: str, child_id: str, request: ChildSteerIn
    ) -> JsonObject:
        child = await ChatHistoryService(self.store).get_conversation(child_id)
        owner = self.active.get(request.run_id)
        if (
            child.parent_id != parent_id
            or owner is None
            or owner.run.conversation_id != child_id
        ):
            raise ApiError(404, "child_run_not_found", "当前子会话的活动回合不存在。")
        return await self.steer(request.run_id, request.text)

    async def _read_command_jobs(self, turn: KernelTurn) -> list[CommandJobOut]:
        if not turn.client or not turn.session_id or not turn.has_background_commands:
            return turn.run.command_jobs
        reply = await turn.client.call(
            "_uikana.local/session/commands/list",
            {"sessionId": turn.session_id},
            timeout=3,
        )

        def redact(value: object, limit: int) -> str:
            text = _text(value)
            if turn.provider_key:
                text = text.replace(turn.provider_key, "[redacted]")
            return text[:limit]

        rows = reply.get("jobs")
        if not isinstance(rows, list):
            return turn.run.command_jobs
        result = [
            CommandJobOut.model_validate(
                {
                    "id": row["id"],
                    "command": redact(row.get("detail") or row.get("label"), 4096),
                    "status": row["status"],
                    "output": redact(row.get("output"), 4096),
                    "startedAt": row["startedAt"],
                    "exitCode": row.get("exitCode"),
                }
            )
            for row in rows[:24]
        ]
        turn.run.command_jobs = result
        return result

    async def command_jobs(
        self, run_id: UUID, conversation_id: str
    ) -> list[CommandJobOut]:
        run = self.snapshot(run_id)
        if run is None or run.conversation_id != conversation_id:
            raise ApiError(404, "agent_run_not_found", "运行不存在。")
        turn = self.active.get(run_id)
        if turn and not turn.chat_only and turn.run.finished_at is None:
            try:
                return await self._read_command_jobs(turn)
            except (AcpError, TimeoutError):
                return turn.run.command_jobs
        return run.command_jobs

    async def stop_command(self, run_id: UUID, request: StopCommandIn) -> JsonObject:
        turn = self.active.get(run_id)
        if not turn or turn.run.conversation_id != request.conversation_id:
            raise ApiError(404, "agent_run_not_found", "当前回合未在运行。")
        task_id = request.id
        if request.kind == "call":
            prefix = f"{run_id}:"
            if not task_id.startswith(prefix) or not any(
                step["toolCallId"] == task_id
                and step["toolName"] == "bash"
                and step["status"] == "running"
                for step in turn.run.steps
            ):
                raise ApiError(404, "command_not_found", "运行中的命令不存在。")
            task_id = task_id.removeprefix(prefix)
        elif not any(
            job.id == task_id
            for job in await self.command_jobs(run_id, request.conversation_id)
        ):
            raise ApiError(404, "command_not_found", "后台命令不存在。")
        if not turn.client or not turn.session_id or turn.chat_only:
            raise ApiError(409, "command_not_running", "命令已结束。")
        try:
            outcome = await turn.client.call(
                "_uikana.local/session/commands/stop",
                {"sessionId": turn.session_id, "id": task_id, "kind": request.kind},
                timeout=3,
            )
        except (AcpError, TimeoutError) as error:
            raise ApiError(409, "command_stop_failed", "未能确认命令停止。") from error
        if outcome.get("stopping") is not True:
            raise ApiError(409, "command_not_running", "命令已结束。")
        return {"stopping": True}

    async def decide(
        self, run_id: UUID, approval_id: UUID, request: ApprovalDecisionIn
    ) -> ApprovalOut | None:
        turn = self.active.get(run_id)
        if turn is None:
            if self.snapshot(run_id) is not None:
                raise ApiError(409, "approval_expired", "该内核回合已结束。")
            return None
        approval = turn.approvals.get(approval_id)
        if approval is None:
            raise ApiError(404, "approval_not_found", "审批不存在。")
        scope = request.decision_scope or "once"
        approved = request.decision == "approved"
        if scope == "workspace" or (scope == "conversation" and not approved):
            raise ApiError(409, "approval_scope_unsupported", "该审批选项不可用。")
        async with self._mode_lock(turn.run.conversation_id):
            if approval.decision.done() or turn.cancelled.is_set():
                raise ApiError(409, "approval_expired", "该审批已处理或过期。")
            if (
                approved
                and turn.ancestors
                and await self.inherited_plan(turn.ancestors)
            ):
                raise ApiError(
                    409, "child_plan_inherited", "请先在父会话结束计划模式。"
                )
            kind = (
                "allow_always"
                if scope == "conversation"
                else ("allow_once" if approved else "reject_once")
            )
            option = approval.options.get(kind)
            if not option:
                raise ApiError(409, "approval_option_unavailable", "该审批选项不可用。")
            if (
                approved
                and approval.item.tool_name == "exit_plan_mode"
                and turn.collaboration_mode == "plan"
            ):
                # 放行计划由原生审批完成，切换持久模式以衔接后续执行与会话恢复。
                await WorkspaceSettingsService(self.store).save_tool_settings(
                    turn.run.conversation_id, "auto"
                )
                turn.set_mode("chat")
            if approval.decision.done() or turn.cancelled.is_set():
                raise ApiError(409, "approval_expired", "该审批已处理或过期。")
            approval.item.status = request.decision
            approval.item.resolved_at = now_ms()
            approval.item.decision_scope = scope
            approval.decision.set_result(option)
            return approval.item.model_copy()

    async def answer_question(
        self, run_id: UUID, question_id: UUID, request: QuestionReplyIn
    ) -> AgentQuestionOut:
        turn = self.active.get(run_id)
        if turn is None:
            if self.snapshot(run_id) is not None:
                raise ApiError(409, "question_expired", "该内核回合已结束。")
            raise ApiError(404, "question_not_found", "问题不存在。")
        pending = turn.questions.get(question_id)
        if pending is None:
            raise ApiError(404, "question_not_found", "问题不存在。")
        answers = check_answers(pending.item, request.answers)
        if pending.reply.done() or turn.cancelled.is_set():
            raise ApiError(409, "question_expired", "这个问题已回答或已过期。")
        pending.item.status = "answered" if answers else "skipped"
        pending.item.answers = answers
        pending.item.resolved_at = now_ms()
        pending.reply.set_result(answers)
        return pending.item.model_copy()

    async def steer(self, run_id: UUID, text: str) -> JsonObject:
        turn = self.active.get(run_id)
        if not turn or not turn.steer_method or not turn.client or not turn.session_id:
            raise ApiError(409, "kernel_steer_unavailable", "该回合当前无法接收指引。")
        try:
            result = await turn.client.call(
                turn.steer_method,
                {
                    "sessionId": turn.session_id,
                    "prompt": [{"type": "text", "text": text}],
                },
            )
        except (AcpError, TimeoutError) as error:
            raise ApiError(
                409, "kernel_steer_refused", "内核未接收这条指引。"
            ) from error
        return {
            "itemId": _text(result.get("itemId")) or None,
            "disposition": _text(result.get("disposition")),
        }

    async def pause_goal(self, run_id: UUID) -> JsonObject:
        turn = self.active.get(run_id)
        if (
            not turn
            or not turn.supports_goal_pause
            or not turn.client
            or not turn.session_id
        ):
            raise ApiError(409, "kernel_goal_unavailable", "当前没有可暂停的目标回合。")
        try:
            outcome = await turn.client.call(
                "_uikana.local/session/goal/pause",
                {"sessionId": turn.session_id},
            )
        except (AcpError, TimeoutError) as error:
            raise ApiError(
                409, "kernel_goal_pause_failed", "内核未接受暂停。"
            ) from error
        turn.run.goal = self._goal(_object(outcome.get("goal")))
        return turn.run.goal

    async def response(
        self,
        request: ChatStreamIn,
        settings_service: SettingsService,
        binary: Path | None,
        server: tuple[str, int] | None,
        extensions: ExtensionSnapshotService,
        rag_service: RagService,
        *,
        allow_vault: bool = False,
        channel_id: str | None = None,
        automation_id: str | None = None,
    ) -> StreamingResponse:
        conversation_id = request.conversation_id
        history = ChatHistoryService(self.store)
        conversation = (
            await history.get_conversation(conversation_id) if conversation_id else None
        )
        ancestors = (
            await history.ancestors(conversation_id)
            if conversation_id and conversation and conversation.parent_id
            else []
        )
        lineage = tuple(parent.id for parent in ancestors)
        chat_only = conversation is not None and conversation.mode == "chat"
        child_read_only = bool(conversation and conversation.read_only)
        if chat_only and conversation_id:
            # 纯对话可以带文本附件和图片，但不加载技能、笔记库或目标推进。
            if (
                request.skill_ids
                or request.vault_focus
                or request.collaboration_mode != "chat"
                or request.resume_goal
            ):
                raise ApiError(400, "chat_mode_tools", "纯对话不能使用技能和工具。")
            trigger_id = next(
                (m.id for m in reversed(request.messages) if m.role == "user"), None
            )
            stored = await history.list_messages(conversation_id)
            saved_messages = []
            for message in stored.messages:
                if message.role not in {"user", "assistant"}:
                    continue
                saved_messages.append(
                    ChatMessageIn(
                        id=message.id,
                        role=message.role,
                        content=message.content,
                        imageAttachmentIds=message.image_attachment_ids or None,
                    )
                )
                if message.role == "user" and message.id == trigger_id:
                    break
                if message.id in stored.context_dividers:
                    saved_messages.clear()
            else:
                raise ApiError(400, "chat_mode_message", "请先在当前会话保存用户消息。")
            request = request.model_copy(update={"messages": saved_messages})
        snapshot = (
            AgentExtensionsSnapshotInternalIn(
                registryRevision=1, snapshotSha256="", skills=[]
            )
            if chat_only
            else await extensions.build_snapshot(
                conversation_id=conversation_id,
                selected_skill_ids=request.skill_ids,
                ancestors=lineage,
            )
        )
        if not server or server[0] not in {"127.0.0.1", "::1"}:
            raise ApiError(503, "kernel_service_address", "内核需要本地回环服务。")
        if binary is None or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ApiError(
                503,
                "kernel_binary_missing",
                "Uikana 内核未构建，请运行 npm run build:kernel。",
            )

        selected = [
            skill.name for skill in snapshot.skills if skill.explicitly_selected
        ]
        blocks = await prompt_blocks(self.store, request, conversation_id, selected)
        settings, key, channel = await ModelChannels(self.store).select(
            "chat" if chat_only else "agent", settings_service, channel_id
        )
        if not key:
            raise ApiError(400, "api_key_required", "请先保存 API Key。")
        if not conversation_id:
            conversation_id = (
                await ChatHistoryService(self.store).create_conversation(
                    ConversationCreateIn(title="新对话")
                )
            ).id
        service = WorkspaceSettingsService(self.store)
        workspace, rules = await asyncio.gather(
            service.get_workspace(conversation_id),
            service.runtime_permission_rules(conversation_id),
        )
        if ancestors:
            if any(
                parent.workspace_path != workspace.workspace_path
                or (parent.workspace_id or "") != workspace.workspace_id
                for parent in ancestors
            ):
                raise ApiError(
                    409,
                    "child_workspace_changed",
                    "父会话的工作目录已变更，请新建子会话。",
                )
            for parent in lineage:
                rules.extend(await service.runtime_permission_rules(parent))
        folder_id = hashlib.sha256(conversation_id.encode()).hexdigest()
        root = workspace_root(workspace.workspace_path, self.store.data_dir, folder_id)
        vault = (
            VaultService(self.store).configured()
            if allow_vault and not chat_only and not lineage
            else None
        )
        if vault and not vault.summary.enabled:
            vault = None
        if vault:
            try:
                await asyncio.to_thread(vault.files().check_root)
            except ApiError:
                vault = None
                snapshot.degraded_reasons.append(
                    {
                        "code": "vault_unavailable",
                        "message": "笔记库目录不可用，请在设置中重新选择。",
                    }
                )
        if vault and (focus := vault.focus(request.vault_focus)):
            blocks.append(focus_resource(focus))
        try:
            rag = (
                None
                if chat_only
                else await rag_service.conversation_chat_rag(
                    conversation_id,
                    disabled=request.rag_mode == "disabled",
                    request_id=uuid4().hex,
                )
            )
        except ApiError as error:
            if error.code not in {
                "rag_embedding_not_configured",
                "rag_service_unavailable",
            }:
                raise
            rag = None
            snapshot.degraded_reasons.append(
                {"code": error.code, "message": "本轮知识索引不可用。"}
            )
        run_id = uuid4()
        wire = channel.wire if channel else "completions"
        lease = ProviderLease(
            key,
            _provider_endpoint(settings.base_url, wire),
            settings.model,
            settings.temperature,
            rag,
            vault=vault,
            chat_only=chat_only,
            todo_run_id=None if chat_only else run_id,
            run_id=run_id,
            conversation_id=conversation_id,
            channel_id=str(channel.id) if channel else "default",
            wire=wire,
        )
        deny, ask = _native_rules(rules)
        # 旧 MCP 规则按调用对象匹配，ACP 服务器暂无对象约束映射。保守停用外部扩展，
        # 保留同会话登记的规则与底层内核权限，不把未映射规则当成放行。
        legacy_mcp_rule = any(
            rule.get("decision") in {"ask", "deny"}
            and (
                rule.get("toolName") == "*"
                or _text(rule.get("toolName")) in _ORGANIZER_TOOLS
                or _text(rule.get("toolName")).startswith(("mcp", "use_capability"))
            )
            for rule in rules
        )
        if legacy_mcp_rule:
            snapshot.mcp_servers.clear()
            snapshot.degraded_reasons.append(
                {
                    "code": "kernel_mcp_rule_unmapped",
                    "message": "旧 MCP 规则待重新配置，本轮未启用外部 MCP。",
                }
            )
            if any(
                rule.get("toolName") == "*" and rule.get("decision") != "allow"
                for rule in rules
            ):
                lease = replace(lease, rag=None, todo_run_id=None)
            else:
                lease = replace(lease, todo_run_id=None)
        trigger = next(m.id for m in reversed(request.messages) if m.role == "user")
        started = now_ms()
        turn = KernelTurn(
            AgentRunOut(
                id=run_id,
                conversationId=conversation_id,
                triggerMessageId=trigger,
                status="running",
                workspacePath=workspace.workspace_path or "",
                workspacePlatform="macos",
                toolApprovalMode="auto",
                model=settings.model,
                failureReason=None,
                interruptedReason=None,
                createdAt=started,
                updatedAt=started,
                startedAt=started,
                finishedAt=None,
            ),
            workspace_id=workspace.workspace_id or None,
            ancestors=lineage,
            read_only=child_read_only,
            chat_only=chat_only,
            automation_id=automation_id,
            ask_user=request.ask_user,
            memory=memory_dirs(
                self.store,
                (conversation.folder_id if conversation else None)
                or next((item.folder_id for item in ancestors if item.folder_id), None),
            ),
            provider_key=key,
            vault=vault,
            vault_filter=VaultPathFilter(vault.root) if vault else None,
        )
        host = f"[{server[0]}]" if ":" in server[0] else server[0]
        origin = f"http://{host}:{server[1]}"
        home = self.store.data_dir / "kernel" / folder_id
        return KernelStreamResponse(
            self.stream(
                turn,
                binary.resolve(),
                root,
                home,
                settings,
                origin,
                lease,
                deny,
                ask,
                blocks,
                snapshot,
                request,
            )
        )

    async def compact(
        self,
        conversation_id: str,
        settings_service: SettingsService,
        binary: Path | None,
        server: tuple[str, int] | None,
    ) -> JsonObject:
        if not server or server[0] not in {"127.0.0.1", "::1"}:
            raise ApiError(503, "kernel_service_address", "内核需要本地回环服务。")
        async with self.control.hold(conversation_id):
            session = await self.control.session(conversation_id)
            conversation = await ChatHistoryService(self.store).get_conversation(
                conversation_id
            )
            settings, key, channel = await ModelChannels(self.store).select(
                "chat" if conversation.mode == "chat" else "agent", settings_service
            )
            if not key:
                raise ApiError(400, "api_key_required", "请先保存 API Key。")
            wire = channel.wire if channel else "completions"
            host = f"[{server[0]}]" if ":" in server[0] else server[0]
            origin = f"http://{host}:{server[1]}"
            relay_token = secrets.token_urlsafe(32)
            relay_file = session.home / ".env"
            skills = install_skills(session.home, [])
            try:
                _write_private(
                    session.home / "config.toml",
                    _config_text(
                        settings,
                        origin,
                        self.store.data_dir,
                        skills,
                        [],
                        [],
                        bound_workspace=session.bound,
                        vision=self._known_vision_model(settings.model),
                        wire=wire,
                    ),
                )
                _write_private(relay_file, f"UIKANA_KERNEL_RELAY_TOKEN={relay_token}\n")
                self.leases[relay_token] = ProviderLease(
                    key,
                    _provider_endpoint(settings.base_url, wire),
                    settings.model,
                    settings.temperature,
                    run_id=uuid4(),
                    conversation_id=conversation_id,
                    channel_id=str(channel.id) if channel else "default",
                    wire=wire,
                )
                async with self.control.client(binary, session) as client:
                    result = await self.control.request(
                        client, "POST", "/compact", json={}, timeout=120
                    )
                    verdict = _object(result)
                    if not isinstance(verdict.get("compacted"), bool):
                        raise ApiError(
                            502,
                            "kernel_compaction_unconfirmed",
                            "内核尚未确认上下文压缩结果。",
                        )
                    return verdict
            finally:
                self.leases.pop(relay_token, None)
                relay_file.unlink(missing_ok=True)
                shutil.rmtree(skills)

    @staticmethod
    def _goal(goal: JsonObject) -> JsonObject:
        runtime = _object(goal.get("runtime"))
        return {
            "status": _text(goal.get("status")) or "idle",
            "objective": _text(goal.get("objective")),
            "continuations": runtime.get("turnsUsed"),
            "stopCause": _text(runtime.get("stopCause")) or None,
        }

    async def _open_session(
        self,
        turn: KernelTurn,
        client: AcpClient,
        root: Path,
        server_specs: list[JsonObject],
        request: ChatStreamIn,
        mapping: str,
        posture: str,
    ) -> bool:
        initialized = await turn.until_cancelled(
            client.call(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientInfo": {"name": "uikana", "version": "025"},
                    "clientCapabilities": {
                        "_meta": {
                            "uikana.local": {
                                "statusUpdates": {"supported": True},
                                "askQuestions": {"supported": True},
                            }
                        }
                    },
                },
            )
        )
        if initialized.get("protocolVersion") != 1:
            raise AcpError("Incompatible ACP version")
        capabilities = _object(initialized.get("agentCapabilities"))
        meta = _object(capabilities.get("_meta"))
        vendor = _object(meta.get("uikana.local"))
        steer = _text(_object(vendor.get("sessionSteer")).get("method"))
        if not turn.chat_only and steer.startswith("_uikana.local/"):
            turn.steer_method = steer
        turn.supports_goal_pause = "_uikana.local/session/goal/pause" in meta
        async with self.store.transaction():
            saved = _object(self.store.read_json(mapping))
        params: JsonObject = {"cwd": str(root), "mcpServers": server_specs}
        if turn.vault is not None:
            params["additionalDirectories"] = [str(turn.vault.root)]
        resume = (
            not request.reset_session
            and saved.get("cwd") == str(root)
            and bool(_text(saved.get("sessionId")))
        )
        if request.resume_goal and (not resume or request.collaboration_mode != "goal"):
            raise AcpError("No ACP goal to resume", code="kernel_goal_unavailable")
        if resume:
            turn.session_id = _text(saved.get("sessionId"))
            await turn.until_cancelled(
                client.call("session/resume", {"sessionId": turn.session_id, **params})
            )
            if posture != "read-only":
                # ACP 恢复时会读旧的原生权限档，必须先应用宿主选择的执行档。
                await turn.until_cancelled(
                    client.call(
                        "session/set_config_option",
                        {
                            "sessionId": turn.session_id,
                            "configId": "tool_approval",
                            "value": posture,
                        },
                    )
                )
        else:
            opened = await turn.until_cancelled(client.call("session/new", params))
            turn.session_id = _text(opened.get("sessionId"))
            if not turn.session_id:
                raise AcpError("Missing ACP session id")
            async with self.store.transaction():
                self.store.write_json(
                    mapping, {"cwd": str(root), "sessionId": turn.session_id}
                )

        if turn.chat_only:
            return resume
        async with self._mode_lock(turn.run.conversation_id):
            settings = await WorkspaceSettingsService(self.store).get_tool_settings(
                turn.run.conversation_id
            )
            mode = (
                "plan"
                if settings.tool_approval_mode == "plan"
                or await self.inherited_plan(turn.ancestors)
                else request.collaboration_mode
            )
            if request.resume_goal and mode != "goal":
                raise AcpError("No ACP goal to resume", code="kernel_goal_unavailable")
            set_mode = True
            if mode == "goal" and resume:
                session = {"sessionId": turn.session_id}
                status = await turn.until_cancelled(
                    client.call("_uikana.local/session/status", session)
                )
                phase = self._goal(_object(status.get("goal")))["status"]
                if phase in {"running", "failed"}:
                    set_mode = False
                elif request.resume_goal:
                    if "_uikana.local/session/goal/resume" not in meta:
                        raise AcpError(
                            "Goal resume not supported",
                            code="kernel_goal_unavailable",
                        )
                    await turn.until_cancelled(
                        client.call("_uikana.local/session/goal/resume", session)
                    )
                    set_mode = False
            if set_mode:
                await turn.until_cancelled(self._set_native_mode(turn, mode))
            turn.set_mode(mode)
            turn.mode_ready = True
        return resume

    async def stream(
        self,
        turn: KernelTurn,
        binary: Path,
        root: Path,
        home: Path,
        settings: SettingsFile,
        origin: str,
        lease: ProviderLease,
        deny: list[str],
        ask: list[str],
        blocks: list[JsonObject],
        extensions: AgentExtensionsSnapshotInternalIn,
        request: ChatStreamIn,
    ) -> AsyncGenerator[bytes, None]:
        if self.conversation_busy(turn.run.conversation_id):
            yield encode_sse(
                "error",
                {"code": "kernel_turn_busy", "message": "此会话已有运行中的回合。"},
            )
            return

        root_id = self.task_root(turn)
        loop = asyncio.get_running_loop()
        budget = self.task_budgets.setdefault(root_id, TaskBudget(loop.time() + 900))
        active = sum(self.task_root(item) == root_id for item in self.active.values())
        if active >= 4 or loop.time() >= budget.deadline or budget.model_calls >= 48:
            yield encode_sse(
                "error",
                {
                    "code": "child_budget",
                    "message": "当前任务树已达到并行、时间或模型调用上限。",
                },
            )
            return
        if budget.deadline_timer is None:
            budget.deadline_timer = loop.call_at(
                budget.deadline, self._stop_tree, root_id
            )
        self.active[turn.run.id] = turn
        mapping = f"kernel/conversations/{home.name}.json"
        relay_token = secrets.token_urlsafe(32)
        client: AcpClient | None = None
        prompt_task: asyncio.Task[JsonObject] | None = None
        relay_file: Path | None = None
        skills_path: Path | None = None
        native_reason = ""
        native_outcome = ""
        try:
            workspace = await WorkspaceSettingsService(self.store).get_workspace(
                turn.run.conversation_id
            )
            if (
                workspace.workspace_id != (turn.workspace_id or "")
                or (workspace.workspace_path or "") != turn.run.workspace_path
            ):
                raise AcpError(
                    "工作文件夹已变更，请重新发送消息。", code="workspace_changed"
                )
            if turn.ancestors:
                actual = await ChatHistoryService(self.store).ancestors(
                    turn.run.conversation_id
                )
                if tuple(parent.id for parent in actual) != turn.ancestors or any(
                    parent.workspace_path != workspace.workspace_path
                    or (parent.workspace_id or "") != workspace.workspace_id
                    for parent in actual
                ):
                    raise AcpError(
                        "父会话的工作目录已变更。", code="child_workspace_changed"
                    )
            if turn.vault:
                vault = VaultService(self.store).require(turn.vault.summary.vault_id)
                await asyncio.to_thread(vault.files().check_root)
            yield turn.message("assistant_start")
            if turn.cancelled.is_set():
                raise TurnCancelled
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            if home.resolve() != home or not stat.S_ISDIR(home.lstat().st_mode):
                raise AcpError("Invalid ACP state directory")
            home.chmod(0o700)
            skills_path = install_skills(home, extensions.skills)
            is_bound = bool(turn.run.workspace_path)
            network = NetworkProxy(self.store)
            proxy_settings = network.load()
            proxy_mode = {"system": "auto", "direct": "off", "manual": "env"}[
                proxy_settings.mode
            ]
            _write_private(
                home / "config.toml",
                _config_text(
                    settings,
                    origin,
                    self.store.data_dir,
                    skills_path,
                    deny,
                    ask,
                    bound_workspace=is_bound,
                    vision=any(b["type"] == "image" for b in blocks)
                    or self._known_vision_model(settings.model),
                    vault=turn.vault,
                    proxy_mode=proxy_mode,
                    wire=lease.wire,
                    ask_user=turn.can_ask,
                    memory=turn.memory,
                    remember=turn.can_remember,
                ),
            )
            relay_file = home / ".env"
            _write_private(relay_file, f"UIKANA_KERNEL_RELAY_TOKEN={relay_token}\n")
            self.leases[relay_token] = lease
            server_specs = [
                mcp_server_spec(
                    server,
                    (
                        network.extension_environment(server.stdio.env, proxy_settings)
                        if server.stdio is not None
                        else None
                    ),
                )
                for server in extensions.mcp_servers
                if not turn.read_only
            ]
            if lease.rag is not None:
                server_specs.append(knowledge_server_spec(origin, relay_token))
            if lease.todo_run_id is not None:
                from app.services.organizer_tools import ORGANIZER_MCP_PATH

                server_specs.append(
                    {
                        "name": "uikana_todos",
                        "type": "http",
                        "url": origin + ORGANIZER_MCP_PATH + "/",
                        "headers": [
                            {"name": "Authorization", "value": f"Bearer {relay_token}"}
                        ],
                    }
                )
            # 显式询问规则仍可触发原生确认，普通绑定会话使用最宽松执行档。
            posture = (
                ("auto" if ask else "yolo")
                if (is_bound or turn.vault) and not turn.read_only
                else "read-only"
            )
            with CancelScope(shield=True):
                client = await AcpClient.start(
                    binary,
                    home,
                    posture,
                    workspace_attachments=turn.vault is not None,
                    chat_only=turn.chat_only,
                    conversation_depth=len(turn.ancestors),
                    proxy_environment=network.kernel_environment(proxy_settings),
                )
            assert client is not None
            turn.client = client
            resumed = await self._open_session(
                turn, client, root, server_specs, request, mapping, posture
            )
            for reason in extensions.degraded_reasons:
                yield turn.message("kernel_notice", **reason)
            if not resumed:
                blocks = with_history(blocks, request)
            prompt_task = asyncio.create_task(
                client.call(
                    "session/prompt",
                    {"sessionId": turn.session_id, "prompt": blocks},
                    timeout=900,
                )
            )
            async with aclosing(client.updates_until(prompt_task)) as updates:
                while (
                    packet := await turn.until_cancelled(anext(updates, None))
                ) is not None:
                    if isinstance(packet, bytes):
                        yield packet
                        continue
                    method = packet.get("method")
                    params = _object(packet.get("params"))
                    if (
                        method == "session/update"
                        and params.get("sessionId") == turn.session_id
                    ):
                        event = self.update(
                            turn, root, _object(params.get("update")), lease.api_key
                        )
                        if event:
                            yield event
                    elif (
                        method == "_uikana.local/session/status_update"
                        and params.get("sessionId") == turn.session_id
                    ):
                        status = _object(params.get("status"))
                        if turn.collaboration_mode == "goal" and isinstance(
                            status.get("goal"), dict
                        ):
                            turn.run.goal = self._goal(status["goal"])
                            yield turn.message("kernel_goal", goal=turn.run.goal)
                    elif (
                        method == "session/request_permission"
                        and params.get("sessionId") == turn.session_id
                        and "id" in packet
                    ):
                        if turn.chat_only:
                            await client.reject(packet)
                            continue
                        async with aclosing(
                            self.permission(turn, root, client, packet, lease.api_key)
                        ) as events:
                            async for event in events:
                                yield event
                    elif (
                        method == ASK_METHOD
                        and params.get("sessionId") == turn.session_id
                        and "id" in packet
                    ):
                        async with aclosing(
                            self.question(turn, client, packet)
                        ) as events:
                            async for event in events:
                                yield event
                    elif method and "id" in packet:
                        await client.reject(packet)
            result = await turn.until_cancelled(prompt_task)
            if turn.vault_filter:
                for channel in ("agent_message_chunk", "agent_thought_chunk"):
                    if delta := turn.vault_filter.finish(channel):
                        yield turn.delta(channel, delta)
            native_reason = _text(result.get("stopReason"))
            vendor = _object(_object(result.get("_meta")).get("uikana.local"))
            transcript = _text(vendor.get("transcriptPath"))
            if transcript:
                native_path = Path(transcript).resolve()
                if native_path.is_relative_to(home) and native_path.is_file():
                    async with self.store.transaction():
                        self.store.write_json(
                            mapping,
                            {
                                "cwd": str(root),
                                "sessionId": turn.session_id,
                                "transcript": str(native_path.relative_to(home)),
                            },
                        )
            status = await turn.until_cancelled(
                client.call(
                    "_uikana.local/session/status", {"sessionId": turn.session_id}
                )
            )
            if (
                status.get("sessionId") != turn.session_id
                or status.get("schemaVersion") != 1
            ):
                raise AcpError("Invalid ACP status")
            outcome = _object(status.get("turnOutcome"))
            native_outcome = _text(outcome.get("kind"))
            if native_reason == "cancelled" or native_outcome == "cancelled":
                raise TurnCancelled
            if native_reason != "end_turn" or native_outcome not in {
                "completed",
                "paused",
            }:
                raise AcpError("ACP turn did not finish")
            usage = _object(_object(status.get("usage")).get("turn"))
            if turn.collaboration_mode == "goal":
                turn.run.goal = self._goal(_object(status.get("goal")))
                yield turn.message("kernel_goal", goal=turn.run.goal)
            yield turn.message(
                "kernel_usage",
                inputTokens=usage.get("promptTokens"),
                outputTokens=usage.get("completionTokens"),
                estimated=usage.get("estimated") is True,
            )
            turn.set_status("paused" if native_outcome == "paused" else "completed")
        except TurnCancelled:
            turn.set_status("cancelled")
        except (asyncio.CancelledError, GeneratorExit):
            turn.set_status("cancelled")
            raise
        except (AcpError, ApiError, OSError, TimeoutError) as error:
            turn.set_status(
                "failed",
                error.code if isinstance(error, AcpError) else "kernel_turn_failed",
            )
        finally:
            turn.mode_ready = False
            with CancelScope(shield=True):
                try:
                    if prompt_task is not None:
                        if not prompt_task.done():
                            prompt_task.cancel()
                        await asyncio.gather(prompt_task, return_exceptions=True)
                    if client is not None:
                        if turn.has_background_commands:
                            with suppress(AcpError, TimeoutError):
                                await self._read_command_jobs(turn)
                        await client.close(
                            turn.session_id,
                            cancel=turn.run.status not in {"completed", "paused"},
                        )
                        for job in turn.run.command_jobs:
                            if job.status == "running":
                                job.status = "interrupted"
                    for item in turn.run.approvals:
                        if item.status == "pending":
                            item.status = "interrupted"
                            item.resolved_at = now_ms()
                    for question in turn.run.questions:
                        if question.status == "pending":
                            question.status = "interrupted"
                            question.resolved_at = now_ms()
                    for step in turn.run.steps:
                        if step["status"] == "running":
                            step["status"] = "interrupted"
                    async with self.store.transaction():
                        self._record_tool_audit(turn)
                        if (
                            turn.run.status in {"completed", "paused"}
                            and request.assistant_message_id
                            and turn.vault_attributions
                        ):
                            self.store.write_json(
                                vault_attributions_path(
                                    self.store,
                                    turn.run.conversation_id,
                                    request.assistant_message_id,
                                ),
                                [
                                    entry.model_dump(mode="json", by_alias=True)
                                    for entry in turn.vault_attributions.values()
                                ],
                            )
                        self.store.write_json(
                            f"kernel/runs/{turn.run.id}.json",
                            turn.run.model_dump(mode="json", by_alias=True),
                        )
                finally:
                    self.leases.pop(relay_token, None)
                    self.active.pop(turn.run.id, None)
                    if not any(
                        self.task_root(item) == root_id for item in self.active.values()
                    ):
                        self.task_budgets.pop(root_id, None)
                        if budget.deadline_timer is not None:
                            budget.deadline_timer.cancel()
                    if relay_file is not None:
                        relay_file.unlink(missing_ok=True)
                    if skills_path is not None:
                        shutil.rmtree(skills_path)

        yield turn.message(
            "run_status",
            **{
                key: value
                for key, value in turn.run.model_dump(
                    mode="json", by_alias=True
                ).items()
                if key != "conversationId"
            },
        )
        if turn.run.status in {"completed", "paused"}:
            if turn.vault_attributions:
                yield turn.message(
                    "vault_attribution",
                    items=[
                        entry.model_dump(mode="json", by_alias=True)
                        for entry in turn.vault_attributions.values()
                    ],
                )
            yield encode_sse(
                "done",
                {
                    "runId": str(turn.run.id),
                    "status": turn.run.status,
                    "stopReason": native_reason,
                },
            )
        elif turn.run.status == "cancelled":
            yield encode_sse(
                "abort", {"runId": str(turn.run.id), "status": "cancelled"}
            )
        else:
            yield encode_sse(
                "error",
                {
                    "code": turn.run.failure_reason or "kernel_turn_failed",
                    "message": "内核回合未完成，请检查模型设置或本地服务日志。",
                },
            )

    def _record_tool_audit(self, turn: KernelTurn) -> None:
        ledger = ToolAuditLedger(self.store)
        common = {
            "run_id": str(turn.run.id),
            "conversation_id": turn.run.conversation_id,
            "workspace_id": turn.workspace_id,
            "mode": turn.run.tool_approval_mode,
        }
        for step in turn.run.steps:
            fact = {
                **common,
                "mode": step.get("mode", turn.run.tool_approval_mode),
                "record_type": "tool_execution",
                "tool_name": step["toolName"],
                "relative_path": step["args"].get("path"),
            }
            ledger.append(
                {
                    **fact,
                    "id": f"{step['toolCallId']}:started",
                    "event": "started",
                    "status": "started",
                    "created_at": turn.run.created_at,
                }
            )
            if step["status"] in {"completed", "failed"}:
                ledger.append(
                    {
                        **fact,
                        "id": f"{step['toolCallId']}:done",
                        "event": "done",
                        "status": (
                            "succeeded" if step["status"] == "completed" else "failed"
                        ),
                        "created_at": turn.run.updated_at,
                    }
                )
        for approval in turn.run.approvals:
            if approval.status in {"approved", "denied", "expired"}:
                ledger.append(
                    {
                        **common,
                        "mode": turn.approvals[approval.id].mode,
                        "id": f"{approval.id}:kernel-approval",
                        "approval_id": str(approval.id),
                        "record_type": "approval_decision",
                        "event": "approval_resolved",
                        "tool_name": approval.tool_name,
                        "status": approval.status,
                        "decision": {"approved": "allow", "denied": "deny"}.get(
                            approval.status
                        ),
                        "decision_scope": approval.decision_scope,
                        "relative_path": approval.args.get("path"),
                        "created_at": approval.resolved_at or turn.run.updated_at,
                    }
                )

    @staticmethod
    def _known_vision_model(model: str) -> bool:
        return model.lower() in {
            "deepseek-flash",
            "deepseek-v4-flash",
            "deepseek-v4-flash-vision-exp",
            "deepseek-v4.1-flash",
        }

    @staticmethod
    def update(
        turn: KernelTurn, root: Path, update: JsonObject, secret: str
    ) -> bytes | None:
        kind = update.get("sessionUpdate")
        if kind in {"agent_message_chunk", "agent_thought_chunk"}:
            content = _object(update.get("content"))
            delta = _text(content.get("text")) if content.get("type") == "text" else ""
            if turn.vault_filter:
                delta = turn.vault_filter.feed(kind, delta)
            if delta:
                return turn.delta(kind, delta)
        if turn.chat_only and kind != "usage_update":
            return None
        tool_id = _text(update.get("toolCallId"))
        if kind == "tool_call" and tool_id:
            tool_name = _text(update.get("name") or update.get("title"))
            raw = _object(update.get("rawInput"))
            args = _tool_args(raw, root, secret)
            if turn.vault and (
                source := vault_source(turn.vault, root, tool_name, raw)
            ):
                turn.vault_reads[tool_id] = source
                args["path"] = f"Vault/{source.path}"
            if turn.vault_filter:
                args = {
                    key: turn.vault_filter.redact(value) for key, value in args.items()
                }
            turn.tools[tool_id] = {
                "toolName": tool_name,
                "toolCallId": f"{turn.run.id}:{tool_id}",
                "args": args,
                "startedAt": now_ms(),
                "contentOffset": turn.content_units,
                "thinkingOffset": turn.thinking_units,
            }
            if len(turn.run.steps) < 200:
                turn.run.steps.append(
                    {
                        **turn.tools[tool_id],
                        "status": "running",
                        "mode": turn.run.tool_approval_mode,
                    }
                )
            return turn.message("tool_call_started", **turn.tools[tool_id])
        if kind == "tool_call_update" and tool_id in turn.tools:
            status = update.get("status")
            if status in {"failed", "completed"}:
                source = turn.vault_reads.pop(tool_id, None)
                if (
                    status == "completed"
                    and source
                    and len(turn.vault_attributions) < 32
                ):
                    turn.vault_attributions[source.path] = source
                finished: JsonObject = {"finishedAt": now_ms()}
                execution = _object(_object(update.get("_meta")).get("uikana.local"))
                if turn.tools[tool_id]["toolName"] == "bash":
                    if execution.get("state") in {"cancelled", "timed_out"}:
                        finished["commandState"] = execution["state"]
                    if isinstance(execution.get("exitCode"), int):
                        finished["exitCode"] = execution["exitCode"]
                    if isinstance(execution.get("jobId"), str) and execution["jobId"]:
                        finished["jobId"] = execution["jobId"]
                        turn.has_background_commands = True
                if output := _tool_output(update, secret):
                    if turn.vault_filter:
                        output = turn.vault_filter.redact(output)
                    finished["output"] = output
                for step in reversed(turn.run.steps):
                    if step["toolCallId"] == turn.tools[tool_id]["toolCallId"]:
                        step.update(finished, status=status)
                        break
                return turn.message(
                    "tool_call_done",
                    **turn.tools.pop(tool_id),
                    **finished,
                    result={"ok": status == "completed"},
                )
            return turn.message("tool_call_progress", **turn.tools[tool_id])
        if kind == "plan" and isinstance(update.get("entries"), list):
            return turn.message("kernel_plan", entries=update["entries"])
        if kind == "usage_update":
            return turn.message(
                "kernel_usage", used=update.get("used"), size=update.get("size")
            )
        return None

    async def permission(
        self,
        turn: KernelTurn,
        root: Path,
        client: AcpClient,
        packet: JsonObject,
        secret: str,
    ) -> AsyncGenerator[bytes, None]:
        params = _object(packet.get("params"))
        tool = _object(params.get("toolCall"))
        tool_name = _text(tool.get("name") or tool.get("title")) or "kernel"
        meta = _object(_object(tool.get("_meta")).get("uikana.local"))
        args = _tool_args(_object(tool.get("rawInput")), root, secret)
        if turn.vault_filter:
            args = {key: turn.vault_filter.redact(value) for key, value in args.items()}
        candidates = params.get("options")
        if not isinstance(candidates, list):
            raise AcpError("Malformed ACP permissions")
        options = {
            entry["kind"]: entry["optionId"]
            for entry in candidates
            if isinstance(entry, dict)
            and isinstance(entry.get("kind"), str)
            and isinstance(entry.get("optionId"), str)
            and (entry["kind"] != "allow_always" or entry["optionId"] == "allow_always")
        }
        if not {"allow_once", "reject_once"} <= options.keys():
            await client.send(
                id=packet["id"], result={"outcome": {"outcome": "cancelled"}}
            )
            return
        if not _can_grant_for_session(tool_name, meta):
            options.pop("allow_always", None)
        item = ApprovalOut(
            id=uuid4(),
            runId=turn.run.id,
            conversationId=turn.run.conversation_id,
            toolName=tool_name,
            subject=args.get("path")
            or args.get("command")
            or (
                turn.vault_filter.redact(_text(tool.get("title")))
                if turn.vault_filter
                else _text(tool.get("title"))
            )[:1024],
            args=args,
            status="pending",
            decisionScope=None,
            approvalScope="once",
            allowAlways="allow_always" in options,
            reason=None,
            createdAt=now_ms(),
            resolvedAt=None,
        )
        approval = PendingApproval(
            item,
            options,
            asyncio.get_running_loop().create_future(),
            turn.run.tool_approval_mode,
        )
        turn.approvals[item.id] = approval
        turn.run.approvals.append(item)
        turn.set_status("waiting_approval")
        yield turn.message(
            "approval_requested", **item.model_dump(mode="json", by_alias=True)
        )

        async def wait_for_decision() -> str:
            return await approval.decision

        try:
            async with asyncio.timeout(600):
                option = await turn.until_cancelled(wait_for_decision())
        except TimeoutError:
            option = options["reject_once"]
            item.status = "expired"
            item.resolved_at = now_ms()
        await client.send(
            id=packet["id"],
            result={"outcome": {"outcome": "selected", "optionId": option}},
        )
        turn.set_status("running")
        yield turn.message(
            "approval_resolved", **item.model_dump(mode="json", by_alias=True)
        )

    async def question(
        self, turn: KernelTurn, client: AcpClient, packet: JsonObject
    ) -> AsyncGenerator[bytes, None]:
        item = (
            parse_question(
                turn.run.id,
                turn.run.conversation_id,
                _object(packet.get("params")),
                turn.vault_filter.redact if turn.vault_filter else lambda text: text,
            )
            if turn.can_ask
            else None
        )
        if item is None:
            await client.send(id=packet["id"], result=kernel_reply([]))
            return
        pending = PendingQuestion(item, asyncio.get_running_loop().create_future())
        turn.questions[item.id] = pending
        turn.run.questions.append(item)
        turn.set_status("waiting_approval")
        yield turn.message(
            "question_requested", **item.model_dump(mode="json", by_alias=True)
        )

        async def wait_for_reply() -> list[Any]:
            return await pending.reply

        try:
            async with asyncio.timeout(QUESTION_TIMEOUT):
                answers = await turn.until_cancelled(wait_for_reply())
        except TimeoutError:
            answers = []
            item.status = "expired"
            item.resolved_at = now_ms()
        await client.send(id=packet["id"], result=kernel_reply(answers))
        turn.set_status("running")
        yield turn.message(
            "question_resolved", **item.model_dump(mode="json", by_alias=True)
        )


def get_kernel_runtime(store: LocalStore) -> KernelRuntime:
    if store.kernel_runtime is None:
        store.kernel_runtime = KernelRuntime(store)
    return store.kernel_runtime
