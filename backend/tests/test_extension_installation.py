import asyncio
import json
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from app.errors import ApiError
from app.schemas.agent_runtime import AgentRunOut, ApprovalDecisionIn
from app.services.extension_installation import install_mcp, install_skill
from app.services.kernel_acp import AcpClient
from app.services.kernel_runtime import KernelTurn, get_kernel_runtime
from app.services.skills import SkillService
from app.store import LocalStore, now_ms

pytestmark = pytest.mark.anyio


class HostEvents:
    def __init__(self) -> None:
        self.frames: asyncio.Queue[bytes] = asyncio.Queue()

    def push_host_event(self, frame: bytes) -> None:
        self.frames.put_nowait(frame)

    async def next_event(self) -> dict:
        frame = await asyncio.wait_for(self.frames.get(), 5)
        return json.loads(frame.split(b"data: ", 1)[1])


def active_turn(store: LocalStore, root: Path) -> tuple[KernelTurn, HostEvents]:
    frames = HostEvents()
    timestamp = now_ms()
    turn = KernelTurn(
        AgentRunOut(
            id=uuid4(),
            conversationId="extension-test",
            triggerMessageId=None,
            status="running",
            workspacePath=str(root.resolve()),
            workspacePlatform="macos",
            toolApprovalMode="auto",
            model="test",
            failureReason=None,
            interruptedReason=None,
            createdAt=timestamp,
            updatedAt=timestamp,
            startedAt=timestamp,
            finishedAt=None,
        ),
        client=cast(AcpClient, frames),
        mode_ready=True,
    )
    get_kernel_runtime(store).active[turn.run.id] = turn
    return turn, frames


def pack(root: Path, instructions: str) -> Path:
    folder = root / "extension-package"
    folder.mkdir(exist_ok=True)
    file = folder / "SKILL.md"
    file.write_text(
        f"---\nname: scoped-install\ndescription: 验证全局安装\n---\n{instructions}\n"
    )
    return file


async def read_registry(store: LocalStore) -> list:
    return (
        await SkillService(store).list_skills(cursor=None, limit=50, enabled=None)
    ).items


async def test_skill_installs_the_reviewed_snapshot_after_confirmation(
    tmp_path: Path, local_store: LocalStore
) -> None:
    turn, frames = active_turn(local_store, tmp_path)
    pack(tmp_path, "确认前的内容")
    install = asyncio.create_task(install_skill(local_store, turn, "extension-package"))
    asked = await frames.next_event()
    assert asked["kind"] == "approval_requested"
    assert asked["allowAlways"] is False
    assert "SHA-256" in asked["subject"]
    assert not install.done() and not await read_registry(local_store)
    approval = turn.run.approvals[0]
    runtime = get_kernel_runtime(local_store)
    with pytest.raises(ApiError, match="审批选项不可用"):
        await runtime.decide(
            turn.run.id,
            approval.id,
            ApprovalDecisionIn(decision="approved", decisionScope="conversation"),
        )
    pack(tmp_path, "未经确认的修改")
    await runtime.decide(
        turn.run.id,
        approval.id,
        ApprovalDecisionIn(decision="approved", decisionScope="once"),
    )
    saved = json.loads(await install)
    assert saved["enabled"] is True
    detail = await SkillService(local_store).get_skill(saved["id"])
    assert detail.instructions.strip() == "确认前的内容"
    assert (await frames.next_event())["status"] == "approved"
    assert (await frames.next_event())["extensionId"] == saved["id"]


@pytest.mark.parametrize("cancel", [False, True])
async def test_skill_rejection_or_cancellation_does_not_register(
    tmp_path: Path, local_store: LocalStore, cancel: bool
) -> None:
    turn, frames = active_turn(local_store, tmp_path)
    pack(tmp_path, "仅待确认")
    install = asyncio.create_task(
        install_skill(local_store, turn, "extension-package/SKILL.md")
    )
    assert (await frames.next_event())["kind"] == "approval_requested"
    if cancel:
        turn.cancelled.set()
    else:
        await get_kernel_runtime(local_store).decide(
            turn.run.id,
            turn.run.approvals[0].id,
            ApprovalDecisionIn(decision="denied", decisionScope="once"),
        )
    with pytest.raises(ValueError, match="未注册|尚未注册"):
        await install
    assert (await frames.next_event())["status"] == (
        "interrupted" if cancel else "denied"
    )
    assert not await read_registry(local_store)
    assert not list(local_store.path("extensions/skills/staging").glob("*"))


async def test_installation_rejects_links_and_unwritable_turns(
    tmp_path: Path, local_store: LocalStore
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "link").symlink_to(pack(tmp_path, "工作区外").parent)
    turn, frames = active_turn(local_store, root)
    with pytest.raises(ValueError, match="符号链接"):
        await install_skill(local_store, turn, "link")
    with pytest.raises(ValueError, match="相对路径"):
        await install_skill(local_store, turn, "../extension-package")
    with pytest.raises(ValueError, match="凭据"):
        await install_mcp(
            local_store, turn, "测试", "example", "https://test.example/?token=private"
        )
    turn.collaboration_mode = "plan"
    with pytest.raises(ValueError, match="无法安装"):
        await install_mcp(
            local_store, turn, "测试", "example", "http://127.0.0.1:12345/mcp"
        )
    assert frames.frames.empty()


async def test_mcp_reports_saved_record_without_claiming_connection(
    tmp_path: Path, local_store: LocalStore
) -> None:
    turn, frames = active_turn(local_store, tmp_path)
    install = asyncio.create_task(
        install_mcp(
            local_store,
            turn,
            "本机测试",
            "local-extension",
            "http://127.0.0.1:12345/mcp",
        )
    )
    asked = await frames.next_event()
    assert asked["kind"] == "approval_requested" and not install.done()
    await get_kernel_runtime(local_store).decide(
        turn.run.id,
        turn.run.approvals[0].id,
        ApprovalDecisionIn(decision="approved", decisionScope="once"),
    )
    registered = json.loads(await install)
    assert registered["enabled"] and registered["runtimeStatus"] == "unknown"
    assert (await frames.next_event())["status"] == "approved"
    assert (await frames.next_event())["extensionType"] == "mcp"
