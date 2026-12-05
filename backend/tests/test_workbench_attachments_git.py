import os
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient, Response
from PIL import Image

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def test_image_attachment_storage_scope_and_branch(
    api_client: AsyncClient, local_store: LocalStore
) -> None:
    history = ChatHistoryService(local_store)
    for name in ("source", "other"):
        await history.create_conversation(ConversationCreateIn(id=name, title=name))
    image = BytesIO()
    Image.new("RGB", (3, 2), "#58706c").save(image, format="PNG")
    data = image.getvalue()
    async with api_client as client:
        uploaded = await client.post(
            "/api/v1/conversations/source/images",
            params={"name": "样本.png"},
            content=data,
            headers={"Content-Type": "image/png"},
        )
        assert uploaded.status_code == 201, uploaded.text
        image_id = uploaded.json()["id"]
        assert (uploaded.json()["width"], uploaded.json()["height"]) == (3, 2)
        for name, code in (("source", 200), ("other", 404)):
            read = await client.get(f"/api/v1/conversations/{name}/images/{image_id}")
            assert read.status_code == code
            if code == 200:
                assert read.content == data
                assert read.headers["x-content-type-options"] == "nosniff"
        bad = await client.post(
            "/api/v1/conversations/source/images",
            params={"name": "bad.jpg"},
            content=data,
            headers={"Content-Type": "image/jpeg"},
        )
        assert bad.status_code == 422
        message = {
            "id": "photo",
            "role": "user",
            "content": "请描述这张图片。",
            "imageAttachmentIds": [image_id],
        }
        denied = await client.post("/api/v1/conversations/other/messages", json=message)
        assert denied.status_code == 404
        stored = await client.post(
            "/api/v1/conversations/source/messages", json=message
        )
        assert stored.status_code in (200, 201), stored.text
        saved = await client.get("/api/v1/conversations/source/messages")
        assert saved.json()["messages"][0]["imageAttachmentIds"] == [image_id]
        branch = await client.post(
            "/api/v1/conversations/source/branches", json={"messageId": "photo"}
        )
        assert branch.status_code in (200, 201), branch.text
        branch_id = branch.json()["conversation"]["id"]
        inherited = await client.get(
            f"/api/v1/conversations/{branch_id}/images/{image_id}"
        )
        assert inherited.content == data


def git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.check_output(
        ["git", "-c", f"core.hooksPath={os.devnull}", *args],
        cwd=root,
        env=env,
        text=True,
    ).strip()


@pytest.mark.skipif(not shutil.which("git"), reason="系统缺少 Git")
async def test_git_workspace_lifecycle_and_fences(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.test")
    source = root / "例 子.txt"
    source.write_text("first\n", encoding="utf-8")
    await ChatHistoryService(local_store).create_conversation(
        ConversationCreateIn(id="conv", title="临时 Git 仓库")
    )
    await WorkspaceSettingsService(local_store).save_workspace(
        "conv", WorkspaceIn(workspacePath=str(root))
    )
    url = "/api/v1/conversations/conv/workspace/git"
    async with api_client as client:

        async def read() -> dict[str, Any]:
            result = await client.get(url)
            assert result.status_code == 200, result.text
            return result.json()

        async def mutation(
            state: dict[str, Any], action: str, **kwargs: str
        ) -> Response:
            return await client.post(
                url, json={"revision": state["revision"], "action": action, **kwargs}
            )

        initial = await read()
        assert initial["head"] is None and initial["files"][0]["working"] == "?"
        diff = await client.get(f"{url}/diff", params={"path": source.name})
        assert "+first" in diff.json()["text"]
        source.write_text("second\n", encoding="utf-8")
        assert (await mutation(initial, "stage", path=source.name)).status_code == 409
        first_stage = await mutation(await read(), "stage", path=source.name)
        assert first_stage.status_code == 200, first_stage.text
        assert first_stage.json()["files"][0]["staged"] == "A"
        unstaged = await mutation(first_stage.json(), "unstage", path=source.name)
        assert unstaged.status_code == 200, unstaged.text
        assert source.read_text() == "second\n"
        staged = (await mutation(unstaged.json(), "stage", path=source.name)).json()
        staged_diff = await client.get(
            f"{url}/diff", params={"path": source.name, "staged": "true"}
        )
        assert "+second" in staged_diff.json()["text"]
        hook = root / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o700)
        committed = await mutation(staged, "commit", message="隔离仓库的提交")
        assert committed.status_code == 200, committed.text
        assert git(root, "log", "-1", "--format=%s") == "隔离仓库的提交"
        git(root, "branch", "review")
        source.write_text("dirty\n", encoding="utf-8")
        assert (
            await mutation(await read(), "switch", branch="review")
        ).status_code == 409
        source.write_text("second\n", encoding="utf-8")
        switched = await mutation(await read(), "switch", branch="review")
        assert switched.status_code == 200, switched.text
        assert git(root, "branch", "--show-current") == "review"
        git(root, "switch", "-c", "overwrite-check")
        ignored = root / "ignored.txt"
        ignored.write_text("branch content\n", encoding="utf-8")
        git(root, "add", "--", ignored.name)
        git(root, "commit", "-m", "branch fixture")
        git(root, "switch", "review")
        (root / ".git/info/exclude").write_text("ignored.txt\n", encoding="utf-8")
        ignored.write_text("local ignored content\n", encoding="utf-8")
        clean = await read()
        assert clean["files"] == []
        assert (
            await mutation(clean, "switch", branch="overwrite-check")
        ).status_code == 409
        assert ignored.read_text() == "local ignored content\n"
        assert git(root, "branch", "--show-current") == "review"
        assert (
            await client.get(f"{url}/diff", params={"path": "../outside"})
        ).status_code == 409
        git(root, "config", "include.path", str(tmp_path / "outside"))
        blocked = await client.get(url)
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "git_repository_unsupported"
