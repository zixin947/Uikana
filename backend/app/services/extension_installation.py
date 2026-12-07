import asyncio
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from app.dependencies import get_mcp_service
from app.schemas.agent_runtime import ApprovalOut
from app.schemas.mcp import McpHttpConfigIn, McpServerCreateIn
from app.schemas.skills import SkillImportUrlIn
from app.services.kernel_runtime import KernelTurn, PendingApproval, TurnCancelled
from app.services.skills import PackageValidation, SkillService
from app.store import LocalStore, now_ms


def _remote_address(value: str, *, mcp: bool = False) -> str:
    if len(value) > 1024 or any(char.isspace() or ord(char) < 32 for char in value):
        raise ValueError("扩展地址无效。")
    target = urlsplit(value)
    local = target.hostname in {"127.0.0.1", "::1", "localhost"}
    if (
        not target.hostname
        or target.username is not None
        or target.password is not None
        or target.query
        or target.fragment
        or not (target.scheme == "https" or (mcp and local and target.scheme == "http"))
    ):
        raise ValueError(
            "请使用不含凭据、参数和片段的 HTTPS 扩展地址。本机 MCP 支持 HTTP。"
        )
    return target.geturl()


def _require_writable_turn(turn: KernelTurn) -> None:
    if turn.chat_only or turn.read_only or turn.collaboration_mode == "plan":
        raise ValueError("当前会话模式无法安装全局扩展。")
    if not turn.mode_ready or turn.cancelled.is_set() or turn.run.finished_at:
        raise ValueError("本轮已无法安装扩展。")


def _reject_provider_key(turn: KernelTurn, *values: str) -> None:
    if turn.provider_key and any(turn.provider_key in value for value in values):
        raise ValueError("请勿将模型凭据用于扩展配置。")


async def _confirm(turn: KernelTurn, subject: str) -> None:
    _require_writable_turn(turn)
    client = turn.client
    if client is None:
        raise ValueError("本轮已无法安装扩展。")
    if any(not request.decision.done() for request in turn.approvals.values()):
        raise ValueError("请先处理当前待确认的操作。")
    if sum(item.tool_name == "install_extension" for item in turn.run.approvals) >= 4:
        raise ValueError("当前回合已达到扩展安装请求上限。")
    item = ApprovalOut(
        id=uuid4(),
        runId=turn.run.id,
        conversationId=turn.run.conversation_id,
        toolName="install_extension",
        subject=subject,
        args={},
        status="pending",
        decisionScope=None,
        approvalScope="once",
        allowAlways=False,
        reason="安装将把该扩展添加到应用的全局目录。",
        createdAt=now_ms(),
        resolvedAt=None,
    )
    decision: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    turn.approvals[item.id] = PendingApproval(
        item,
        {"allow_once": "approved", "reject_once": "denied"},
        decision,
        turn.run.tool_approval_mode,
    )
    turn.run.approvals.append(item)
    turn.set_status("waiting_approval")
    client.push_host_event(
        turn.message(
            "approval_requested", **item.model_dump(mode="json", by_alias=True)
        )
    )
    try:
        async with asyncio.timeout(180):
            value = await turn.until_cancelled(decision)
    except TimeoutError as error:
        item.status = "expired"
        raise ValueError("安装确认超时，未注册扩展。") from error
    except TurnCancelled as error:
        raise ValueError("会话已停止，未注册扩展。") from error
    finally:
        if item.status == "pending":
            item.status = "interrupted"
        if item.resolved_at is None:
            item.resolved_at = now_ms()
        if (
            not turn.cancelled.is_set()
            and not turn.run.finished_at
            and all(request.decision.done() for request in turn.approvals.values())
        ):
            turn.set_status("running")
        client.push_host_event(
            turn.message(
                "approval_resolved", **item.model_dump(mode="json", by_alias=True)
            )
        )
    if value != "approved":
        raise ValueError("未获得安装确认，扩展尚未注册。")
    _require_writable_turn(turn)


async def install_skill(store: LocalStore, turn: KernelTurn, source: str) -> str:
    _require_writable_turn(turn)
    _reject_provider_key(turn, source)
    source = source.strip()
    service = SkillService(store)
    remote = source.lower().startswith("https://")
    if remote:
        source = _remote_address(source)
        label = source
    else:
        parts = tuple(source.split("/"))
        if (
            not turn.run.workspace_path
            or len(source) > 1024
            or len(parts) > 24
            or any(not part or part.startswith(".") for part in parts)
            or "\\" in source
            or any(ord(char) < 32 for char in source)
        ):
            raise ValueError("请选择当前工作区内的相对路径或 HTTPS 安装包。")
        label = "当前工作区/" + source

    async def confirm(package: PackageValidation) -> None:
        version = " ".join((package.version or "").split())[:80]
        name = " ".join(package.name.split())
        _reject_provider_key(turn, name, version, package.instructions)
        title = f"{name} · {version}" if version else name
        await _confirm(
            turn, f"全局 Skill · {title}\n{label}\nSHA-256 {package.content_sha256}"
        )

    if remote:
        item = await service.import_url_skill(
            SkillImportUrlIn(url=source), confirm=confirm
        )
    else:
        try:
            item = await service.import_workspace_skill(
                Path(turn.run.workspace_path), parts, confirm
            )
        except OSError as error:
            raise ValueError(
                "无法读取工作区内的 Skill 包。请检查路径和符号链接。"
            ) from error
    saved = await service.get_skill(item.id)
    if not saved.enabled or saved.validation_status != "valid":
        raise ValueError("Skill 已写入注册表，但当前不可用。请在设置中检查。")
    if turn.client is not None:
        turn.client.push_host_event(
            turn.message(
                "kernel_extension_installed",
                extensionType="skill",
                extensionId=saved.id,
            )
        )
    return saved.model_dump_json(
        by_alias=True, include={"id", "name", "enabled", "revision"}
    )


async def install_mcp(
    store: LocalStore, turn: KernelTurn, name: str, slug: str, url: str
) -> str:
    _require_writable_turn(turn)
    _reject_provider_key(turn, name, slug, url)
    target = _remote_address(url.strip(), mcp=True)
    if not name.strip() or len(name) > 80 or not name.isprintable():
        raise ValueError("MCP 显示名称无效。")
    body = McpServerCreateIn(
        name=name.strip(),
        slug=slug,
        transport="streamable_http",
        http=McpHttpConfigIn(url=target),
        enabled=True,
    )
    await _confirm(turn, f"全局 HTTP MCP · {body.name}\n{target}")
    service = get_mcp_service(store)
    saved = await service.create_server(body)
    actual = await service.get_server(saved.id)
    if not actual.enabled:
        raise ValueError("MCP 已登记，但当前未启用。请在设置中检查。")
    if turn.client is not None:
        turn.client.push_host_event(
            turn.message(
                "kernel_extension_installed", extensionType="mcp", extensionId=actual.id
            )
        )
    return actual.model_dump_json(
        by_alias=True, include={"id", "name", "enabled", "runtime_status"}
    )
