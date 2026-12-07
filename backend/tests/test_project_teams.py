import shlex
import subprocess
from pathlib import Path

import pytest
from httpx import AsyncClient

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
