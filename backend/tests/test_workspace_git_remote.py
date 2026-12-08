import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient, Response

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.git_remote import explain_failure
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(not shutil.which("git"), reason="系统缺少 Git"),
]


def git(root: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
    return subprocess.run(
        ["git", "-C", str(root), *args],
        env={**env, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def commit(root: Path, name: str, text: str, message: str) -> None:
    (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "--", name)
    git(root, "commit", "-m", message)


class Panel:
    """模拟 Git 面板：每次操作都带上刚读取的仓库状态。"""

    def __init__(self, client: AsyncClient, root: Path, remote: Path) -> None:
        self.client = client
        self.root = root
        self.remote = remote
        self.url = "/api/v1/conversations/conv/workspace/git"

    async def read(self) -> dict[str, Any]:
        return (await self.client.get(self.url)).raise_for_status().json()

    async def act(self, action: str, **fields: str) -> Response:
        revision = (await self.read())["revision"]
        return await self.client.post(
            self.url, json={"revision": revision, "action": action, **fields}
        )


def clone(source: Path, target: Path, name: str) -> Path:
    git(
        source.parent, "clone", "--no-hardlinks", "-b", "main", str(source), str(target)
    )
    git(target, "config", "user.name", name)
    git(target, "config", "user.email", f"{name.lower()}@example.test")
    return target


@pytest.fixture
async def panel(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Panel]:
    # 隔离本机的 Git 全局配置。
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    git(seed, "config", "user.name", "Seed")
    git(seed, "config", "user.email", "seed@example.test")
    commit(seed, "a.txt", "one\n", "初始提交")
    git(seed, "push", str(remote), "main")
    root = clone(remote, tmp_path / "workspace", "Local")
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="conv", title="临时 Git 仓库")
    )
    await WorkspaceSettingsService(local_store).save_workspace(
        "conv", WorkspaceIn(workspacePath=str(root))
    )
    async with api_client as client:
        yield Panel(client, root, remote)


async def test_create_branch_and_first_push(panel: Panel) -> None:
    (panel.root / "a.txt").write_text("未提交\n", encoding="utf-8")
    created = await panel.act("create_branch", branch="feature/登录")
    assert created.status_code == 200, created.text
    state = created.json()
    assert state["branch"] == "feature/登录" and state["upstream"] is None
    # 未提交的改动跟随到新分支。
    assert [item["path"] for item in state["files"]] == ["a.txt"]
    for name in ("main", "MAIN"):
        assert (await panel.act("create_branch", branch=name)).status_code == 409
    for name in ("-x", "a b", "a..b", "@{-1}", "x.lock", "/x"):
        refused = await panel.act("create_branch", branch=name)
        assert refused.json()["code"] == "git_branch_invalid", name

    await panel.act("stage", path="a.txt")
    await panel.act("commit", message="登录")
    missing = await panel.act("pull")
    assert missing.json()["code"] == "git_upstream_missing"
    pushed = await panel.act("push")
    assert pushed.status_code == 200, pushed.text
    assert pushed.json()["upstream"] == "origin/feature/登录"
    assert (pushed.json()["ahead"], pushed.json()["behind"]) == (0, 0)
    assert git(panel.remote, "log", "-1", "--format=%s", "feature/登录") == "登录"


async def test_pull_fast_forwards_and_protects_local_changes(
    panel: Panel, tmp_path: Path
) -> None:
    other = clone(panel.remote, tmp_path / "other", "Other")
    commit(other, "a.txt", "two\n", "远端修改")
    git(other, "push")
    (panel.root / "b.txt").write_text("本地新文件\n", encoding="utf-8")
    (panel.root / "a.txt").write_text("本地改动\n", encoding="utf-8")
    blocked = await panel.act("pull")
    assert blocked.json()["code"] == "git_pull_blocked"
    assert (panel.root / "a.txt").read_text(encoding="utf-8") == "本地改动\n"
    assert (await panel.read())["behind"] == 1

    git(panel.root, "checkout", "--", "a.txt")
    pulled = await panel.act("pull")
    assert pulled.status_code == 200, pulled.text
    assert (panel.root / "a.txt").read_text() == "two\n"
    assert (panel.root / "b.txt").exists()
    assert pulled.json()["behind"] == 0
    assert (await panel.act("pull")).status_code == 200


@pytest.mark.parametrize("rebase", [False, True])
async def test_diverged_branches_follow_pull_setting(
    panel: Panel, tmp_path: Path, rebase: bool
) -> None:
    if rebase:
        Path(os.environ["HOME"], ".gitconfig").write_text("[pull]\n\trebase = true\n")
    other = clone(panel.remote, tmp_path / "other", "Other")
    commit(other, "b.txt", "remote\n", "远端提交")
    git(other, "push")
    commit(panel.root, "c.txt", "local\n", "本地提交")
    git(panel.root, "config", "user.name", "Committer")

    rejected = await panel.act("push")
    assert rejected.json()["code"] == "git_push_rejected"
    (panel.root / "a.txt").write_text("未提交\n", encoding="utf-8")
    assert (await panel.act("pull")).json()["code"] == "git_pull_blocked"
    git(panel.root, "checkout", "--", "a.txt")

    pulled = await panel.act("pull")
    assert pulled.status_code == 200, pulled.text
    parents = git(panel.root, "log", "-1", "--format=%P").split()
    assert len(parents) == (1 if rebase else 2)
    assert pulled.json()["ahead"] == (1 if rebase else 2)
    if rebase:
        assert git(panel.root, "log", "-1", "--format=%an") == "Local"
    assert (await panel.act("push")).json()["ahead"] == 0


@pytest.mark.parametrize("rebase", ["false", "true"])
async def test_conflicting_pull_restores_repository(
    panel: Panel, tmp_path: Path, rebase: str
) -> None:
    git(panel.root, "config", "pull.rebase", rebase)
    other = clone(panel.remote, tmp_path / "other", "Other")
    commit(other, "a.txt", "remote\n", "远端提交")
    git(other, "push")
    commit(panel.root, "a.txt", "local\n", "本地提交")
    head = git(panel.root, "rev-parse", "HEAD")
    conflict = await panel.act("pull")
    assert conflict.json()["code"] == "git_pull_conflict"
    assert "a.txt" in conflict.json()["message"]
    state = await panel.read()
    assert (state["head"], state["branch"], state["busy"]) == (head, "main", False)
    assert state["files"] == [] and (panel.root / "a.txt").read_text() == "local\n"


async def test_remote_hooks_and_custom_commands_are_not_used(
    panel: Panel, tmp_path: Path
) -> None:
    marker = tmp_path / "executed"
    hook = panel.root / ".git/hooks/pre-push"
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    hook.chmod(0o700)
    commit(panel.root, "b.txt", "b\n", "提交")
    assert (await panel.act("push")).status_code == 200
    for key in (
        "credential.helper",
        "credential.https://example.test.helper",
        "core.sshCommand",
        "remote.origin.uploadpack",
        "merge.custom.driver",
        "url.ext::sh.insteadOf",
    ):
        git(panel.root, "config", key, f"!touch '{marker}'")
        refused = await panel.act("pull")
        assert refused.json()["code"] == "git_remote_custom", key
        git(panel.root, "config", "--unset", key)
    assert (await panel.act("pull")).status_code == 200
    git(panel.root, "remote", "set-url", "origin", f"ext::sh -c touch% {marker}")
    assert (await panel.act("pull")).status_code == 409
    nested = panel.root / "nested.git"
    shutil.copytree(panel.remote, nested)
    git(panel.root, "remote", "set-url", "origin", "nested.git")
    assert (await panel.act("push")).json()["code"] == "git_remote_custom"
    assert not marker.exists()


async def test_repositories_that_need_the_terminal(panel: Panel) -> None:
    (panel.root / ".gitattributes").write_text("*.bin filter=lfs\n", encoding="utf-8")
    assert (await panel.act("push")).json()["code"] == "git_lfs_unsupported"
    (panel.root / ".gitattributes").unlink()
    git(panel.root, "checkout", "--detach")
    assert (await panel.act("push")).json()["code"] == "git_branch_required"
    git(panel.root, "switch", "main")
    git(panel.root, "remote", "remove", "origin")
    state = await panel.read()
    assert (state["remotes"], state["upstream"]) == ([], None)
    assert (await panel.act("push")).json()["code"] == "git_remote_missing"


@pytest.mark.parametrize(
    ("output", "code"),
    [
        ("fatal: could not read Username for 'https://x': terminal", "git_auth"),
        ("git@github.com: Permission denied (publickey).", "git_auth"),
        ("Host key verification failed.", "git_host_untrusted"),
        ("fatal: unable to access: Could not resolve host: x", "git_network_failed"),
        ("remote: Repository not found.", "git_remote_missing"),
        ("!\tmain:main\t[rejected] (fetch first)", "git_push_rejected"),
        ("fatal: odd https://user:secret@example.test/x", "git_remote_failed"),
    ],
)
async def test_remote_failures_are_explained(output: str, code: str) -> None:
    error = explain_failure(output)
    assert error.code.startswith(code)
    assert "secret" not in error.message
