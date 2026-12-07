import shlex
import subprocess
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.services import project_teams as teams_module
from app.services.kernel_runtime import get_kernel_runtime
from app.services.managed_worktrees import TEAM_INDEX, WORKTREE_INDEX
from app.store import JsonObject, LocalStore

pytestmark = pytest.mark.anyio


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(root), *args],
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()


async def test_team_worktrees_check_and_fast_forward(
    api_client: AsyncClient, tmp_path: Path
) -> None:
    base = "/api/v1/project-teams"
    roots, folders = [], []
    for name in ("项目甲", "项目乙"):
        repo = tmp_path / name
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.name", "测试者")
        git(repo, "config", "user.email", "sample@example.test")
        (repo / "notes.txt").write_text("initial")
        git(repo, "add", "notes.txt")
        git(repo, "commit", "-m", "base")
        project = (
            (
                await api_client.post(
                    "/api/v1/conversation-folders",
                    json={
                        "name": name,
                        "workspacePath": str(repo.resolve()),
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        roots.append(repo)
        folders.append(project["id"])

    batch = (
        (
            await api_client.post(
                base,
                json={
                    "title": "跨项目验收",
                    "folders": folders,
                },
            )
        )
        .raise_for_status()
        .json()
    )
    assert len(batch["worktrees"]) == 2
    assert {row["state"] for row in batch["worktrees"]} == {"ready"}
    for task, source in zip(batch["worktrees"], roots, strict=True):
        conversation = "/api/v1/conversations/" + task["conversationId"]
        work = (
            (await api_client.get(conversation + "/workspace"))
            .raise_for_status()
            .json()
        )
        checkout = Path(work["workspacePath"])
        assert checkout != source
        assert source.resolve() != checkout.resolve()
        (checkout / "notes.txt").write_text("reviewed change")
        assert (source / "notes.txt").read_text() == "initial"
        entry = base + "/worktrees/" + task["id"]
        review = (await api_client.get(entry)).raise_for_status().json()
        assert review["dirty"] and "reviewed change" in review["diff"]
        body = {
            "command": "python3 -c \"print('verified')\"",
            "revision": review["head"],
        }
        assert (await api_client.post(entry + "/check", json=body)).status_code == 409
        worktree_git = conversation + "/workspace/git"
        status = (await api_client.get(worktree_git)).raise_for_status().json()
        status = (
            (
                await api_client.post(
                    worktree_git,
                    json={
                        "action": "stage",
                        "path": "notes.txt",
                        "revision": status["revision"],
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        status = (
            (
                await api_client.post(
                    worktree_git,
                    json={
                        "action": "commit",
                        "message": "验收改动",
                        "revision": status["revision"],
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        head = status["head"]
        assert not status["files"] and (source / "notes.txt").read_text() == "initial"
        outside = source / "sandbox-check.txt"
        blocked = (
            (
                await api_client.post(
                    entry + "/check",
                    json={
                        "command": shlex.join(
                            [
                                "python3",
                                "-c",
                                "import sys; open(sys.argv[1], 'w').close()",
                                str(outside),
                            ]
                        ),
                        "revision": head,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert not blocked["passed"] and not outside.exists()
        assert (
            await api_client.post(
                entry + "/merge", json={"revision": head, "approved": True}
            )
        ).status_code == 409
        result = (
            (await api_client.post(entry + "/check", json={**body, "revision": head}))
            .raise_for_status()
            .json()
        )
        assert (
            result["passed"] is True
            and result["revision"] == head
            and "verified" in result["output"]
        )
        assert (
            await api_client.post(entry + "/merge", json={"revision": head})
        ).status_code == 400
        merged = (
            (
                await api_client.post(
                    entry + "/merge", json={"revision": head, "approved": True}
                )
            )
            .raise_for_status()
            .json()
        )
        assert merged["revision"] == head
        assert git(source, "rev-parse", "HEAD") == head
        assert (source / "notes.txt").read_text() == "reviewed change"


BASE = "/api/v1/project-teams"


async def make_team(
    client: AsyncClient, tmp_path: Path, *names: str
) -> tuple[list[Path], list[JsonObject]]:
    repos, folders = [], []
    for name in names:
        repo = tmp_path / name
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.name", "测试者")
        git(repo, "config", "user.email", "sample@example.test")
        (repo / "notes.txt").write_text("initial")
        git(repo, "add", "notes.txt")
        git(repo, "commit", "-m", "base")
        folder = await client.post(
            "/api/v1/conversation-folders",
            json={"name": name, "workspacePath": str(repo.resolve())},
        )
        repos.append(repo.resolve())
        folders.append(folder.raise_for_status().json()["id"])
    team = await client.post(BASE, json={"title": "清理", "folders": folders})
    tasks = team.raise_for_status().json()["worktrees"]
    assert [task["state"] for task in tasks] == ["ready"] * len(names)
    return repos, tasks


def checkout_of(store: LocalStore, task_id: str) -> Path:
    row = next(row for row in store.read_items(WORKTREE_INDEX) if row["id"] == task_id)
    return Path(row["checkout"])


def linked(repo: Path) -> int:
    """主工作树以外的登记数量。"""
    return git(repo, "worktree", "list", "--porcelain").count("worktree ") - 1


async def test_remove_clean_worktree_keeps_conversation_and_other_projects(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    (first, second), tasks = await make_team(api_client, tmp_path, "甲", "乙")
    checkouts = [checkout_of(local_store, task["id"]) for task in tasks]
    conversation = f"/api/v1/conversations/{tasks[0]['conversationId']}"

    removed = await api_client.delete(f"{BASE}/worktrees/{tasks[0]['id']}")

    assert removed.json() == {"removed": True}
    assert not checkouts[0].exists() and linked(first) == 0
    assert checkouts[1].exists() and linked(second) == 1
    (team,) = (await api_client.get(BASE)).json()
    assert [task["id"] for task in team["worktrees"]] == [tasks[1]["id"]]
    assert (await api_client.get(f"{conversation}/messages")).status_code == 200
    assert (await api_client.get(f"{conversation}/workspace")).status_code == 200
    gone = await api_client.delete(f"{BASE}/worktrees/{tasks[0]['id']}")
    assert gone.status_code == 404

    await api_client.delete(f"{BASE}/worktrees/{tasks[1]['id']}")
    assert (await api_client.get(BASE)).json() == []
    # 元数据清理干净后，原仓库仍可继续创建任务。
    again = await api_client.post(
        BASE, json={"title": "再来", "folders": [tasks[0]["folderId"]]}
    )
    assert again.json()["worktrees"][0]["state"] == "ready"


@pytest.mark.parametrize("change", ["untracked", "commit"])
async def test_remove_requires_discard_for_unsaved_work(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path, change: str
) -> None:
    (repo,), (task,) = await make_team(api_client, tmp_path, "项目")
    checkout = checkout_of(local_store, task["id"])
    (checkout / "draft.txt").write_text("未保存")
    if change == "commit":
        git(checkout, "add", "draft.txt")
        git(checkout, "commit", "-m", "草稿")
    route = f"{BASE}/worktrees/{task['id']}"

    refused = await api_client.delete(route)

    assert refused.status_code == 409
    assert refused.json()["code"] == "worktree_discard_required"
    assert (checkout / "draft.txt").exists() and linked(repo) == 1
    (await api_client.delete(route, params={"discard": True})).raise_for_status()
    assert not checkout.exists() and linked(repo) == 0


async def test_remove_accepts_commits_kept_by_a_branch(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    (repo,), (task,) = await make_team(api_client, tmp_path, "项目")
    checkout = checkout_of(local_store, task["id"])
    (checkout / "draft.txt").write_text("已保存")
    git(checkout, "add", "draft.txt")
    git(checkout, "commit", "-m", "草稿")
    git(checkout, "branch", "keep")

    (await api_client.delete(f"{BASE}/worktrees/{task['id']}")).raise_for_status()

    assert git(repo, "show", "keep:draft.txt") == "已保存"


async def test_remove_refuses_while_busy_or_creating(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, (task,) = await make_team(api_client, tmp_path, "项目")
    checkout = checkout_of(local_store, task["id"])
    route = f"{BASE}/worktrees/{task['id']}"
    async with get_kernel_runtime(local_store).control.hold(task["conversationId"]):
        busy = await api_client.delete(route, params={"discard": True})
    monkeypatch.setattr(teams_module, "_CREATING", {task["id"]})
    creating = await api_client.delete(route, params={"discard": True})

    assert (busy.status_code, busy.json()["code"]) == (409, "worktree_busy")
    assert (creating.status_code, creating.json()["code"]) == (409, "worktree_creating")
    assert checkout.exists()


async def test_remove_cleans_up_interrupted_creation(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    (repo,), (task,) = await make_team(api_client, tmp_path, "项目")
    checkout = checkout_of(local_store, task["id"])
    # 应用在 git worktree add 期间退出：登记停在 preparing，Git 元数据仍带锁。
    async with local_store.transaction():
        rows = local_store.read_items(WORKTREE_INDEX)
        rows[0].update(state="preparing", conversationId=None)
        local_store.write_items(WORKTREE_INDEX, rows)
    (repo / ".git/worktrees" / checkout.name / "locked").write_text("initializing")
    (checkout / ".git").unlink()
    (team,) = (await api_client.get(BASE)).json()
    route = f"{BASE}/worktrees/{task['id']}"

    refused = await api_client.delete(route)
    removed = await api_client.delete(route, params={"discard": True})

    assert team["worktrees"][0]["state"] == "failed"
    assert refused.json()["code"] == "worktree_discard_required"
    assert removed.status_code == 200
    assert not checkout.exists() and linked(repo) == 0
    assert local_store.read_items(TEAM_INDEX) == []


async def test_remove_works_after_the_project_is_gone(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    (repo,), (task,) = await make_team(api_client, tmp_path, "项目")
    checkout = checkout_of(local_store, task["id"])
    repo.rename(tmp_path / "已移走")
    route = f"{BASE}/worktrees/{task['id']}"

    assert (await api_client.delete(route)).status_code == 409
    (await api_client.delete(route, params={"discard": True})).raise_for_status()

    assert not checkout.exists()
    assert local_store.read_items(WORKTREE_INDEX) == []
