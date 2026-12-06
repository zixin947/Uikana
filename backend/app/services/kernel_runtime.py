"""Business API integration for the pinned Kernel ACP engine."""

import asyncio
import hashlib
import json
import os
import secrets
import shutil
import stat
from collections.abc import AsyncGenerator, Awaitable
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from anyio import CancelScope
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.errors import ApiError
from app.schemas.agent_runtime import (
    AgentRunOut,
    AgentRunsOut,
    ApprovalDecisionIn,
    ApprovalOut,
    RunStatus,
    ToolApprovalMode,
)
from app.schemas.chat import ChatStreamIn
from app.schemas.conversations import ConversationCreateIn
from app.schemas.skills import AgentExtensionsSnapshotInternalIn
from app.services.chat_history import ChatHistoryService
from app.services.extension_snapshot import ExtensionSnapshotService
from app.services.model_catalog import provider_base_url
from app.services.rag import RagService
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
from app.services.settings import SettingsFile, SettingsService
from app.services.workspace_settings import ToolAuditLedger, WorkspaceSettingsService
from app.sse import encode_sse
from app.store import JsonObject, LocalStore, now_ms

_T = TypeVar("_T")
_PROVIDER_PATH = "/internal/v1/kernel/provider/chat/completions"
_FILE_TOOLS = ("read_file", "ls", "glob", "grep", "write_file", "edit_file")
_MUTATIONS = ("write_file", "edit_file", "bash")
_CHAT_TOOLS = (
    "todo_write",
    "exit_plan_mode",
    "run_skill",
    "read_subagent_result",
    "spawn_agents",
)
_BUILTINS = (*_FILE_TOOLS, "bash", *_CHAT_TOOLS)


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


@dataclass
class PendingApproval:
    item: ApprovalOut
    options: dict[str, str]
    decision: asyncio.Future[str]


@dataclass
class KernelTurn:
    run: AgentRunOut
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    approvals: dict[UUID, PendingApproval] = field(default_factory=dict)
    tools: dict[str, JsonObject] = field(default_factory=dict)
    client: AcpClient | None = None
    session_id: str | None = None
    steer_method: str | None = None
    supports_goal_pause: bool = False
    collaboration_mode: str = "chat"
    workspace_id: str | None = None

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


def _native_rules(
    rules: list[JsonObject], mode: ToolApprovalMode
) -> tuple[list[str], list[str]]:
    # 第一阶段保护优先。两套规则的通配符和路径解析不同，拒绝规则按类别收紧，
    # 包括可能经 shell 执行等效操作的路径；不把旧 allow 规则变成新内核豁免。
    deny: set[str] = set()
    ask = set((*_FILE_TOOLS, "bash")) if mode == "ask" else set()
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
        elif tool not in _BUILTINS and decision == "deny":
            # 暂未接入的工具没有调用入口。遇到无法识别的规则，保留安全边界。
            target.update(_BUILTINS)
    return sorted(deny), sorted(ask - deny)


def _provider_endpoint(value: str) -> str:
    base = provider_base_url(value)
    if not urlsplit(base).path and urlsplit(base).hostname != "api.deepseek.com":
        base += "/v1"
    return base if base.endswith("/chat/completions") else f"{base}/chat/completions"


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
) -> str:
    window = settings.context_windows_for(settings.base_url).get(settings.model)
    protected = (
        [str(data_dir)]
        if bound_workspace
        else [
            str(data_dir / name)
            for name in ("store", "rag", "kernel", "settings.json")
        ]
    )

    def quoted(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = [
        'default_model = "uikana"',
        "[sandbox]",
        f"forbid_read = {quoted(protected)}",
        "[permissions]",
        f"deny = {quoted(deny)}",
        f"ask = {quoted(ask)}",
        "[tools]",
        f"enabled = {quoted(_BUILTINS if bound_workspace else _CHAT_TOOLS)}",
        "browser_tools = false",
        "setting_tool = false",
        "present_files = false",
        "[skills]",
        f"paths = {quoted([str(skills_path)])}",
        "[[providers]]",
        'name = "uikana"',
        'kind = "openai"',
        f"model = {quoted(settings.model)}",
        f'request_url = "{origin}{_PROVIDER_PATH}"',
        f'base_url = "{origin}/internal/v1/kernel/provider"',
        'api_key_env = "UIKANA_KERNEL_RELAY_TOKEN"',
        f"vision = {'true' if vision else 'false'}",
    ]
    if urlsplit(settings.base_url).hostname == "api.deepseek.com":
        lines.append('reasoning_protocol = "deepseek"')
    if window is not None:
        lines.append(f"context_window = {window}")
    return "\n".join(lines) + "\n"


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
        self.control = KernelControl(self)

    def conversation_busy(self, conversation_id: str) -> bool:
        return conversation_id in self.control.busy or any(
            turn.run.conversation_id == conversation_id for turn in self.active.values()
        )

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
            turn.cancelled.set()
        return run

    def decide(
        self, run_id: UUID, approval_id: UUID, request: ApprovalDecisionIn
    ) -> ApprovalOut | None:
        turn = self.active.get(run_id)
        if turn is None:
            if self.snapshot(run_id) is not None:
                raise ApiError(409, "approval_expired", "该 Kernel 回合已结束。")
            return None
        approval = turn.approvals.get(approval_id)
        if approval is None:
            raise ApiError(404, "approval_not_found", "审批不存在。")
        if request.decision_scope not in (None, "once"):
            raise ApiError(409, "approval_scope_unsupported", "当前仅支持本次审批。")
        if approval.decision.done() or turn.cancelled.is_set():
            raise ApiError(409, "approval_expired", "该审批已处理或过期。")
        kind = "allow_once" if request.decision == "approved" else "reject_once"
        option = approval.options.get(kind)
        if not option:
            raise ApiError(409, "approval_option_unavailable", "该审批选项不可用。")
        approval.item.status = request.decision
        approval.item.resolved_at = now_ms()
        approval.item.decision_scope = "once"
        approval.decision.set_result(option)
        return approval.item.model_copy()

    async def steer(self, run_id: UUID, text: str) -> JsonObject:
        turn = self.active.get(run_id)
        if not turn or not turn.steer_method or not turn.client or not turn.session_id:
            raise ApiError(
                409, "kernel_steer_unavailable", "该回合当前无法接收指引。"
            )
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
                409, "kernel_steer_refused", "Kernel 未接收这条指引。"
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
            raise ApiError(
                409, "kernel_goal_unavailable", "当前没有可暂停的目标回合。"
            )
        try:
            outcome = await turn.client.call(
                "_kernel.io/session/goal/pause",
                {"sessionId": turn.session_id},
            )
        except (AcpError, TimeoutError) as error:
            raise ApiError(
                409, "kernel_goal_pause_failed", "Kernel 未接受暂停。"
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
    ) -> StreamingResponse:
        conversation_id = request.conversation_id
        snapshot = await extensions.build_snapshot(
            conversation_id=conversation_id, selected_skill_ids=request.skill_ids
        )
        if not server or server[0] not in {"127.0.0.1", "::1"}:
            raise ApiError(
                503, "kernel_service_address", "Kernel 需要本地回环服务。"
            )
        if binary is None or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ApiError(
                503, "kernel_binary_missing", "Kernel 程序缺失，请运行安装脚本。"
            )

        selected = [
            skill.name for skill in snapshot.skills if skill.explicitly_selected
        ]
        blocks = await prompt_blocks(self.store, request, conversation_id, selected)
        settings, key = await asyncio.gather(
            settings_service.load_file(),
            settings_service.get_api_key(),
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
        workspace, tool_settings, rules = await asyncio.gather(
            service.get_workspace(conversation_id),
            service.get_tool_settings(conversation_id),
            service.runtime_permission_rules(conversation_id),
        )
        folder_id = hashlib.sha256(conversation_id.encode()).hexdigest()
        root = workspace_root(workspace.workspace_path, self.store.data_dir, folder_id)
        try:
            rag = await rag_service.conversation_chat_rag(
                conversation_id,
                disabled=request.rag_mode == "disabled",
                request_id=uuid4().hex,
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
        lease = ProviderLease(
            key,
            _provider_endpoint(settings.base_url),
            settings.model,
            settings.temperature,
            rag,
        )
        mode: ToolApprovalMode = (
            "ask" if tool_settings.tool_approval_mode == "ask" else "auto"
        )
        deny, ask = _native_rules(rules, mode)
        # 旧 MCP 规则按调用对象匹配，ACP 服务器暂无对象约束映射。保守停用外部扩展，
        # 保留同会话登记的规则与底层 Kernel 权限，不把未映射规则当成放行。
        legacy_mcp_rule = any(
            rule.get("decision") in {"ask", "deny"}
            and (
                rule.get("toolName") == "*"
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
                lease = ProviderLease(
                    lease.api_key, lease.endpoint, lease.model, lease.temperature
                )
        trigger = next(m.id for m in reversed(request.messages) if m.role == "user")
        started = now_ms()
        turn = KernelTurn(
            AgentRunOut(
                id=uuid4(),
                conversationId=conversation_id,
                triggerMessageId=trigger,
                status="running",
                workspacePath=workspace.workspace_path or "",
                workspacePlatform="macos",
                toolApprovalMode=mode,
                model=settings.model,
                failureReason=None,
                interruptedReason=None,
                createdAt=started,
                updatedAt=started,
                startedAt=started,
                finishedAt=None,
            ),
            collaboration_mode=request.collaboration_mode,
            workspace_id=workspace.workspace_id or None,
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
            raise ApiError(
                503, "kernel_service_address", "Kernel 需要本地回环服务。"
            )
        async with self.control.hold(conversation_id):
            session = await self.control.session(conversation_id)
            settings, key = await asyncio.gather(
                settings_service.load_file(), settings_service.get_api_key()
            )
            if not key:
                raise ApiError(400, "api_key_required", "请先保存 API Key。")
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
                    ),
                )
                _write_private(
                    relay_file, f"UIKANA_KERNEL_RELAY_TOKEN={relay_token}\n"
                )
                self.leases[relay_token] = ProviderLease(
                    key,
                    _provider_endpoint(settings.base_url),
                    settings.model,
                    settings.temperature,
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
                            "Kernel 尚未确认上下文压缩结果。",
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
    ) -> bool:
        initialized = await turn.until_cancelled(
            client.call(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientInfo": {"name": "uikana", "version": "025"},
                    "clientCapabilities": {
                        "_meta": {"kernel.io": {"statusUpdates": {"supported": True}}}
                    },
                },
            )
        )
        if initialized.get("protocolVersion") != 1:
            raise AcpError("Incompatible ACP version")
        capabilities = _object(initialized.get("agentCapabilities"))
        meta = _object(capabilities.get("_meta"))
        vendor = _object(meta.get("kernel.io"))
        steer = _text(_object(vendor.get("sessionSteer")).get("method"))
        if steer.startswith("_kernel.io/"):
            turn.steer_method = steer
        turn.supports_goal_pause = "_kernel.io/session/goal/pause" in meta
        async with self.store.transaction():
            saved = _object(self.store.read_json(mapping))
        params: JsonObject = {"cwd": str(root), "mcpServers": server_specs}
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
        else:
            opened = await turn.until_cancelled(client.call("session/new", params))
            turn.session_id = _text(opened.get("sessionId"))
            if not turn.session_id:
                raise AcpError("Missing ACP session id")
            async with self.store.transaction():
                self.store.write_json(
                    mapping, {"cwd": str(root), "sessionId": turn.session_id}
                )

        mode = {"chat": "normal", "plan": "plan", "goal": "goal"}[
            request.collaboration_mode
        ]
        session = {"sessionId": turn.session_id}
        if mode == "goal" and resume:
            status = await turn.until_cancelled(
                client.call("_kernel.io/session/status", session)
            )
            native_goal = self._goal(_object(status.get("goal")))
            phase = native_goal["status"]
            if request.resume_goal and phase not in {"running", "failed"}:
                if "_kernel.io/session/goal/resume" not in meta:
                    raise AcpError(
                        "Goal resume not supported", code="kernel_goal_unavailable"
                    )
                await turn.until_cancelled(
                    client.call("_kernel.io/session/goal/resume", session)
                )
                return resume
            if phase in {"running", "failed"}:
                return resume
        await turn.until_cancelled(
            client.call("session/set_mode", {**session, "modeId": mode})
        )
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
            yield turn.message("assistant_start")
            if turn.cancelled.is_set():
                raise TurnCancelled
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            if home.resolve() != home or not stat.S_ISDIR(home.lstat().st_mode):
                raise AcpError("Invalid ACP state directory")
            home.chmod(0o700)
            skills_path = install_skills(home, extensions.skills)
            is_bound = bool(turn.run.workspace_path)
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
                ),
            )
            relay_file = home / ".env"
            _write_private(relay_file, f"UIKANA_KERNEL_RELAY_TOKEN={relay_token}\n")
            self.leases[relay_token] = lease
            server_specs = [
                mcp_server_spec(server) for server in extensions.mcp_servers
            ]
            if lease.rag is not None:
                server_specs.append(knowledge_server_spec(origin, relay_token))
            with CancelScope(shield=True):
                client = await AcpClient.start(
                    binary,
                    home,
                    turn.run.tool_approval_mode if is_bound else "read-only",
                )
            assert client is not None
            turn.client = client
            resumed = await self._open_session(
                turn, client, root, server_specs, request, mapping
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
                        method == "_kernel.io/session/status_update"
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
                        async with aclosing(
                            self.permission(turn, root, client, packet, lease.api_key)
                        ) as events:
                            async for event in events:
                                yield event
                    elif method and "id" in packet:
                        await client.reject(packet)
            result = await turn.until_cancelled(prompt_task)
            native_reason = _text(result.get("stopReason"))
            vendor = _object(_object(result.get("_meta")).get("kernel.io"))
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
                    "_kernel.io/session/status", {"sessionId": turn.session_id}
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
            with CancelScope(shield=True):
                try:
                    if prompt_task is not None:
                        if not prompt_task.done():
                            prompt_task.cancel()
                        await asyncio.gather(prompt_task, return_exceptions=True)
                    if client is not None:
                        await client.close(
                            turn.session_id,
                            cancel=turn.run.status not in {"completed", "paused"},
                        )
                    for item in turn.run.approvals:
                        if item.status == "pending":
                            item.status = "interrupted"
                            item.resolved_at = now_ms()
                    for step in turn.run.steps:
                        if step["status"] == "running":
                            step["status"] = "interrupted"
                    async with self.store.transaction():
                        self._record_tool_audit(turn)
                        self.store.write_json(
                            f"kernel/runs/{turn.run.id}.json",
                            turn.run.model_dump(mode="json", by_alias=True),
                        )
                finally:
                    self.leases.pop(relay_token, None)
                    self.active.pop(turn.run.id, None)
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
                    "message": "Kernel 回合未完成，请检查模型设置或本地服务日志。",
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
                "record_type": "tool_execution",
                "tool_name": step["toolName"],
                "relative_path": step["args"].get("path"),
            }
            ledger.append(
                {
                    **fact,
                    "id": f'{step["toolCallId"]}:started',
                    "event": "started",
                    "status": "started",
                    "created_at": turn.run.created_at,
                }
            )
            if step["status"] in {"completed", "failed"}:
                ledger.append(
                    {
                        **fact,
                        "id": f'{step["toolCallId"]}:done',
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
            if delta:
                if kind == "agent_message_chunk":
                    return encode_sse("delta", {"delta": delta})
                return turn.message("thinking_delta", delta=delta)
        tool_id = _text(update.get("toolCallId"))
        if kind == "tool_call" and tool_id:
            tool_name = _text(update.get("name") or update.get("title"))
            turn.tools[tool_id] = {
                "toolName": tool_name,
                "toolCallId": f"{turn.run.id}:{tool_id}",
                "args": _tool_args(_object(update.get("rawInput")), root, secret),
            }
            if len(turn.run.steps) < 200:
                turn.run.steps.append({**turn.tools[tool_id], "status": "running"})
            return turn.message("tool_call_started", **turn.tools[tool_id])
        if kind == "tool_call_update" and tool_id in turn.tools:
            status = update.get("status")
            if status in {"failed", "completed"}:
                for step in reversed(turn.run.steps):
                    if step["toolCallId"] == turn.tools[tool_id]["toolCallId"]:
                        step["status"] = status
                        break
                return turn.message(
                    "tool_call_done",
                    **turn.tools.pop(tool_id),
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
        args = _tool_args(_object(tool.get("rawInput")), root, secret)
        candidates = params.get("options")
        if not isinstance(candidates, list):
            raise AcpError("Malformed ACP permissions")
        options = {
            entry["kind"]: entry["optionId"]
            for entry in candidates
            if isinstance(entry, dict)
            and isinstance(entry.get("kind"), str)
            and isinstance(entry.get("optionId"), str)
        }
        if not {"allow_once", "reject_once"} <= options.keys():
            await client.send(
                id=packet["id"], result={"outcome": {"outcome": "cancelled"}}
            )
            return
        item = ApprovalOut(
            id=uuid4(),
            runId=turn.run.id,
            conversationId=turn.run.conversation_id,
            toolName=_text(tool.get("name") or tool.get("title")) or "kernel",
            subject=args.get("path")
            or args.get("command")
            or _text(tool.get("title"))[:1024],
            args=args,
            status="pending",
            decisionScope=None,
            approvalScope="once",
            reason=None,
            createdAt=now_ms(),
            resolvedAt=None,
        )
        approval = PendingApproval(
            item, options, asyncio.get_running_loop().create_future()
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


def get_kernel_runtime(store: LocalStore) -> KernelRuntime:
    if store.kernel_runtime is None:
        store.kernel_runtime = KernelRuntime(store)
    return store.kernel_runtime
