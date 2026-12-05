"""Business API integration for the pinned Kernel ACP engine."""

import asyncio
import hashlib
import json
import os
import secrets
import stat
from collections.abc import AsyncGenerator, Coroutine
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
    ApprovalDecisionIn,
    ApprovalOut,
    RunStatus,
    ToolApprovalMode,
)
from app.schemas.chat import ChatStreamIn
from app.services.agent_runtime import AgentRuntimeService
from app.services.kernel_acp import AcpClient, AcpError
from app.services.settings import SettingsFile, SettingsService
from app.sse import encode_sse
from app.store import JsonObject, LocalStore, now_ms

_T = TypeVar("_T")
_PROVIDER_PATH = "/internal/v1/kernel/provider/chat/completions"
_FILE_TOOLS = ("read_file", "ls", "glob", "grep", "write_file", "edit_file")
_MUTATIONS = ("write_file", "edit_file", "bash")
_BUILTINS = (*_FILE_TOOLS, "bash", "todo_write", "exit_plan_mode")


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

    def set_status(self, status: RunStatus, failure: str | None = None) -> None:
        self.run.status = status
        self.run.updated_at = now_ms()
        self.run.failure_reason = failure
        if status not in {"running", "waiting_approval", "waiting_host"}:
            self.run.finished_at = self.run.updated_at

    async def until_cancelled(self, call: Coroutine[Any, Any, _T]) -> _T:
        work = asyncio.create_task(call)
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


def _workspace_path(raw: str, data_dir: Path) -> Path:
    try:
        root = Path(raw).resolve(strict=True)
    except OSError as error:
        raise ApiError(409, "workspace_missing", "工作区目录不存在。") from error
    if (
        not root.is_dir()
        or root.is_relative_to(data_dir)
        or data_dir.is_relative_to(root)
    ):
        raise ApiError(409, "kernel_workspace_invalid", "请选择独立的项目工作区。")
    # 此阶段扩展仅由 Uikana 管理。项目原有的 Kernel 配置会在 ACP 启动时加载。
    for config in (
        "kernel.toml",
        ".kernel",
        ".mcp.json",
        ".claude/settings.json",
        ".claude/settings.local.json",
    ):
        try:
            (root / config).lstat()
        except FileNotFoundError:
            continue
        raise ApiError(
            409,
            "kernel_project_config_pending",
            "当前工作区含独立的 Kernel、Claude 或 MCP 配置，需等扩展接入后使用。",
        )
    return root


def _provider_endpoint(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        _ = parsed.port
    except ValueError as error:
        raise ApiError(
            400, "kernel_provider_invalid", "请检查模型 Base URL。"
        ) from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ApiError(
            400, "kernel_provider_invalid", "请检查模型设置中的 Base URL。"
        )
    base = parsed.geturl().rstrip("/")
    if not parsed.path.strip("/"):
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
    port: int,
    data_dir: Path,
    deny: list[str],
    ask: list[str],
) -> str:
    window = settings.context_windows_for(settings.base_url).get(settings.model)

    # JSON 字符串转义与这里使用的 TOML 字符串及数组兼容。
    def quoted(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = [
        'default_model = "uikana"',
        "[sandbox]",
        f"forbid_read = {quoted([str(data_dir)])}",
        "[permissions]",
        f"deny = {quoted(deny)}",
        f"ask = {quoted(ask)}",
        "[tools]",
        f"enabled = {quoted(_BUILTINS)}",
        "browser_tools = false",
        "setting_tool = false",
        "present_files = false",
        "[[providers]]",
        'name = "uikana"',
        'kind = "openai"',
        f"model = {quoted(settings.model)}",
        f'request_url = "http://127.0.0.1:{port}{_PROVIDER_PATH}"',
        f'base_url = "http://127.0.0.1:{port}/internal/v1/kernel/provider"',
        'api_key_env = "UIKANA_KERNEL_RELAY_TOKEN"',
    ]
    if window is not None:
        lines.append(f"context_window = {window}")
    return "\n".join(lines) + "\n"


def _tool_args(raw: JsonObject, root: Path) -> JsonObject:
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
        args["command"] = command[:2048]
    return args


class KernelRuntime:
    def __init__(self, store: LocalStore) -> None:
        self.store = store
        self.leases: dict[str, ProviderLease] = {}
        self.active: dict[UUID, KernelTurn] = {}

    def snapshot(self, run_id: UUID) -> AgentRunOut | None:
        turn = self.active.get(run_id)
        if turn is not None:
            return turn.run.model_copy()
        row = self.store.read_json(f"kernel/runs/{run_id}.json")
        return AgentRunOut.model_validate(row) if row is not None else None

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

    async def response(
        self,
        request: ChatStreamIn,
        settings_service: SettingsService,
        binary: Path,
        server: tuple[str, int] | None,
    ) -> StreamingResponse | None:
        conversation_id = request.conversation_id
        if not conversation_id:
            return None
        service = AgentRuntimeService(self.store)
        workspace = await service.get_workspace(conversation_id)
        if not workspace.workspace_path:
            return None
        if not server or server[0] not in {"127.0.0.1", "::1"}:
            raise ApiError(
                503, "kernel_service_address", "Kernel 需要本地回环服务。"
            )
        if not binary.is_file() or not os.access(binary, os.X_OK):
            raise ApiError(
                503, "kernel_binary_missing", "Kernel 程序缺失，请运行安装脚本。"
            )
        if (
            request.collaboration_mode == "goal"
            or request.plan_id
            or request.attachment_ids
            or request.skill_ids
            or any(message.image_attachment_ids for message in request.messages)
        ):
            raise ApiError(
                409,
                "kernel_feature_pending",
                "这类附件、Skill、确认计划或长期目标尚未接入 Kernel。",
            )
        prompt = next(
            (
                message
                for message in reversed(request.messages)
                if message.role == "user"
            ),
            None,
        )
        if prompt is None or not prompt.content.strip():
            raise ApiError(400, "kernel_prompt_required", "请输入要发送的用户消息。")
        if len(prompt.content.encode("utf-8")) > 1024 * 1024:
            raise ApiError(413, "kernel_prompt_too_large", "消息过长，请缩短后重试。")
        root = _workspace_path(workspace.workspace_path, self.store.data_dir)
        settings, key, tool_settings, rules = await asyncio.gather(
            settings_service.load_file(),
            settings_service.get_api_key(),
            service.get_tool_settings(conversation_id),
            service.runtime_permission_rules(conversation_id),
        )
        if not key:
            raise ApiError(400, "api_key_required", "请先保存 API Key。")
        lease = ProviderLease(
            key,
            _provider_endpoint(settings.base_url),
            settings.model,
            settings.temperature,
        )
        mode: ToolApprovalMode = (
            "ask" if tool_settings.tool_approval_mode == "ask" else "auto"
        )
        deny, ask = _native_rules(rules, mode)
        started = now_ms()
        turn = KernelTurn(
            AgentRunOut(
                id=uuid4(),
                conversationId=conversation_id,
                triggerMessageId=prompt.id,
                status="running",
                workspacePath=str(root),
                workspacePlatform="macos",
                toolApprovalMode=mode,
                model=settings.model,
                runtimeInstanceId=None,
                runtimeEpoch=None,
                failureReason=None,
                interruptedReason=None,
                createdAt=started,
                updatedAt=started,
                startedAt=started,
                finishedAt=None,
            )
        )
        return KernelStreamResponse(
            self.stream(
                turn,
                binary.resolve(),
                root,
                _config_text(settings, server[1], self.store.data_dir, deny, ask),
                lease,
                prompt.content,
                plan=request.collaboration_mode == "plan",
            )
        )

    async def stream(
        self,
        turn: KernelTurn,
        binary: Path,
        root: Path,
        config: str,
        lease: ProviderLease,
        text: str,
        *,
        plan: bool,
    ) -> AsyncGenerator[bytes, None]:
        conversation_id = turn.run.conversation_id
        if any(
            item.run.conversation_id == conversation_id for item in self.active.values()
        ):
            yield encode_sse(
                "error",
                {"code": "kernel_turn_busy", "message": "此会话已有运行中的回合。"},
            )
            return

        self.active[turn.run.id] = turn
        folder_id = hashlib.sha256(conversation_id.encode()).hexdigest()
        home = self.store.data_dir / "kernel" / folder_id
        mapping = f"kernel/conversations/{folder_id}.json"
        relay_token = secrets.token_urlsafe(32)
        client: AcpClient | None = None
        relay_file: Path | None = None
        session_id = ""
        success = False
        native_reason = ""
        try:
            yield turn.message("assistant_start")
            if turn.cancelled.is_set():
                raise TurnCancelled
            home.mkdir(mode=0o700, parents=True, exist_ok=True)
            if home.resolve() != home or not stat.S_ISDIR(home.lstat().st_mode):
                raise AcpError("Invalid ACP state directory")
            home.chmod(0o700)
            _write_private(home / "config.toml", config)
            _write_private(
                home / ".env", f"UIKANA_KERNEL_RELAY_TOKEN={relay_token}\n"
            )
            relay_file = home / ".env"
            self.leases[relay_token] = lease
            # 保证断连发生在 spawn 的同时也能获得进程句柄并回收。
            with CancelScope(shield=True):
                client = await AcpClient.start(
                    binary, home, turn.run.tool_approval_mode
                )
            assert client is not None
            initialized = await turn.until_cancelled(
                client.call(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientInfo": {"name": "uikana", "version": "025"},
                        "clientCapabilities": {},
                    },
                )
            )
            if initialized.get("protocolVersion") != 1:
                raise AcpError("Incompatible ACP version")
            async with self.store.transaction():
                saved = _object(self.store.read_json(mapping))
            session_args: JsonObject = {"cwd": str(root), "mcpServers": []}
            if saved.get("cwd") == str(root) and _text(saved.get("sessionId")):
                session_id = saved["sessionId"]
                await turn.until_cancelled(
                    client.call(
                        "session/resume", {"sessionId": session_id, **session_args}
                    )
                )
            else:
                session = await turn.until_cancelled(
                    client.call("session/new", session_args)
                )
                session_id = _text(session.get("sessionId"))
                if not session_id:
                    raise AcpError("Missing ACP session id")
                async with self.store.transaction():
                    self.store.write_json(
                        mapping, {"cwd": str(root), "sessionId": session_id}
                    )
            await turn.until_cancelled(
                client.call(
                    "session/set_mode",
                    {"sessionId": session_id, "modeId": "plan" if plan else "normal"},
                )
            )
            prompt_id = await client.request(
                "session/prompt",
                {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
            )
            async with asyncio.timeout(900):
                while True:
                    packet = await turn.until_cancelled(client.receive())
                    method = packet.get("method")
                    params = _object(packet.get("params"))
                    if not method and packet.get("id") == prompt_id:
                        result = client.result(packet)
                        native_reason = _text(result.get("stopReason"))
                        status = await turn.until_cancelled(
                            client.call(
                                "_kernel.io/session/status", {"sessionId": session_id}
                            )
                        )
                        if (
                            status.get("sessionId") != session_id
                            or status.get("schemaVersion") != 1
                        ):
                            raise AcpError("Invalid ACP status")
                        outcome = _text(_object(status.get("turnOutcome")).get("kind"))
                        if native_reason == "cancelled" or outcome == "cancelled":
                            raise TurnCancelled
                        if native_reason != "end_turn" or outcome != "completed":
                            raise AcpError("ACP turn did not finish")
                        usage = _object(_object(status.get("usage")).get("turn"))
                        yield turn.message(
                            "kernel_usage",
                            inputTokens=usage.get("promptTokens"),
                            outputTokens=usage.get("completionTokens"),
                            estimated=usage.get("estimated") is True,
                        )
                        success = True
                        break
                    if (
                        method == "session/update"
                        and params.get("sessionId") == session_id
                    ):
                        event = self.update(turn, root, _object(params.get("update")))
                        if event:
                            yield event
                    elif (
                        method == "session/request_permission"
                        and params.get("sessionId") == session_id
                        and "id" in packet
                    ):
                        async with aclosing(
                            self.permission(turn, root, client, packet)
                        ) as events:
                            async for event in events:
                                yield event
                    elif method and "id" in packet:
                        await client.reject(packet)
        except TurnCancelled:
            turn.set_status("cancelled")
        except (asyncio.CancelledError, GeneratorExit):
            turn.set_status("cancelled")
            raise
        except (AcpError, OSError, TimeoutError):
            turn.set_status("failed", "kernel_turn_failed")
        finally:
            with CancelScope(shield=True):
                try:
                    if client is not None:
                        await client.close(session_id, cancel=not success)
                    if success:
                        turn.set_status("completed")
                    async with self.store.transaction():
                        self.store.write_json(
                            f"kernel/runs/{turn.run.id}.json",
                            turn.run.model_dump(mode="json", by_alias=True),
                        )
                finally:
                    self.leases.pop(relay_token, None)
                    self.active.pop(turn.run.id, None)
                    if relay_file is not None:
                        relay_file.unlink(missing_ok=True)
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
        if success:
            yield encode_sse(
                "done",
                {
                    "runId": str(turn.run.id),
                    "status": "completed",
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
                    "code": "kernel_turn_failed",
                    "message": "Kernel 回合未完成，请检查模型设置或本地服务日志。",
                },
            )

    @staticmethod
    def update(turn: KernelTurn, root: Path, update: JsonObject) -> bytes | None:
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
                "args": _tool_args(_object(update.get("rawInput")), root),
            }
            return turn.message("tool_call_started", **turn.tools[tool_id])
        if kind == "tool_call_update" and tool_id in turn.tools:
            status = update.get("status")
            if status in {"failed", "completed"}:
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
        self, turn: KernelTurn, root: Path, client: AcpClient, packet: JsonObject
    ) -> AsyncGenerator[bytes, None]:
        params = _object(packet.get("params"))
        tool = _object(params.get("toolCall"))
        args = _tool_args(_object(tool.get("rawInput")), root)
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
