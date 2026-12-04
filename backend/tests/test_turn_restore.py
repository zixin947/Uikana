"""用真实回合锚点、文件账本和 HTTP 路由验收恢复。"""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient

from app.services.agent_runtime import AgentRuntimeService
from app.services.file_changes import FileChangeService
from app.services.turn_anchors import RUNS, anchor_run
from app.store import LocalStore
from tests.test_file_changes_4b_decisions import (
    CONVERSATION_ID,
    digest,
    seed_complete_change,
    seed_run,
)

pytestmark = pytest.mark.anyio
CONVERSATION = f"/api/v1/conversations/{CONVERSATION_ID}"
RESTORES = f"{CONVERSATION}/turn-restores"


async def seed_turns(
    client: AsyncClient, store: LocalStore, workspace: Path
) -> tuple[Path, list[UUID]]:
    workspace.mkdir()
    target = workspace / "progress.txt"
    runtime = AgentRuntimeService(store)
    ids = [await seed_run(store, workspace)]
    for index, after in enumerate(("A", "B", "C")):
        user = {
            "id": f"prompt-{index}",
            "role": "user",
            "content": f"执行第 {index + 1} 轮",
        }
        assert (
            await client.post(f"{CONVERSATION}/messages", json=user)
        ).status_code == 200
        if index:
            ids.append(
                await runtime.create_agent_run_record(
                    CONVERSATION_ID,
                    model="test-model",
                    trigger_message_id=user["id"],
                    trigger_message_text=user["content"],
                )
            )
        target.write_text(after, encoding="utf-8")
        run_id = ids[-1]
        await seed_complete_change(
            store,
            run_id=run_id,
            change_id=uuid4(),
            relative_path=target.name,
            sequence=1,
            before=chr(ord(after) - 1) if index else None,
            after=after,
        )
        # 使用真实账本和终态事务准备回合，本夹具只验证恢复路由。
        raw = f"完成第 {index + 1} 轮"
        async with store.transaction():
            rows = store.read_items(RUNS)
            run = next(row for row in rows if row["id"] == str(run_id))
            anchor_run(store, run, rows, raw)
            store.write_items(RUNS, rows)
            runtime._finish_run(run_id, "completed", completion_verified=True)
        saved = await client.post(
            f"{CONVERSATION}/messages",
            json={
                "id": f"response-{index}",
                "role": "assistant",
                "content": raw,
                "completedRunId": str(run_id),
            },
        )
        assert saved.status_code in {200, 201}, saved.text
    return target, ids


@pytest.mark.parametrize("mode", ["conversation", "files", "both"])
async def test_restore_three_rounds(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path, mode: str
) -> None:
    target, runs = await seed_turns(api_client, local_store, tmp_path / "workspace")
    preview = await api_client.post(
        f"{RESTORES}/preview", json={"targetRunId": str(runs[0]), "mode": mode}
    )
    assert preview.status_code == 200 and preview.json()["blockers"] == [], preview.text
    assert target.read_text() == "C"
    assert [step["from"]["sha256"] for step in preview.json()["changes"]] == (
        [] if mode == "conversation" else [digest("C"), digest("B")]
    )
    apply_url = f"{RESTORES}/{uuid4()}"
    request = {
        "targetRunId": str(runs[0]),
        "mode": mode,
        "previewToken": preview.json()["previewToken"],
    }
    applied = await api_client.put(apply_url, json=request)
    assert applied.status_code == 200, applied.text
    assert applied.json()["state"] == "completed"
    assert (await api_client.put(apply_url, json=request)).json() == applied.json()
    assert (await api_client.get(apply_url)).json() == applied.json()
    branch = applied.json()["branchConversationId"]
    assert bool(branch) == (mode != "files")
    assert target.read_text() == ("C" if mode == "conversation" else "A")
    if mode != "conversation":
        for reverted in runs[1:]:
            listing = await api_client.get(
                f"/api/v1/agent-runs/{reverted}/file-changes"
            )
            assert listing.json()["items"][0]["status"] == "rejected"
    if branch:
        listing = await api_client.get("/api/v1/conversations")
        assert listing.json()["activeConversationId"] == CONVERSATION_ID
        history = (
            await api_client.get(f"/api/v1/conversations/{branch}/messages")
        ).json()
        assert [
            row["content"] for row in history["messages"] if row["role"] == "assistant"
        ] == ["完成第 1 轮"]
    original = (await api_client.get(f"{CONVERSATION}/messages")).json()
    assert sum(row["role"] == "assistant" for row in original["messages"]) == 3


@pytest.mark.parametrize("mode", ["rewind", "rewind_files", "rewind_both"])
async def test_restore_turn_start(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path, mode: str
) -> None:
    target, runs = await seed_turns(api_client, local_store, tmp_path / "workspace")
    req = {"targetRunId": str(runs[1]), "mode": mode}
    preview = (await api_client.post(f"{RESTORES}/preview", json=req)).json()
    assert preview["startMessageId"] == "prompt-1"
    assert preview["removedMessageCount"] == (0 if mode == "rewind_files" else 4)
    assert preview["blockers"] == []
    req["previewToken"] = preview["previewToken"]
    url = f"{RESTORES}/{uuid4()}"
    response = await api_client.put(url, json=req)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert (await api_client.put(url, json=req)).json() == receipt
    assert target.read_text() == ("C" if mode == "rewind" else "A")
    history = (await api_client.get(f"{CONVERSATION}/messages")).json()["messages"]
    if mode == "rewind_files":
        assert len(history) == 6
    else:
        assert [row["id"] for row in history] == ["prompt-0", "response-0"]
        assert receipt["draft"] == {"text": "执行第 2 轮"}
        archive = receipt["archivedConversationId"]
        assert (
            len(
                (
                    await api_client.get(f"/api/v1/conversations/{archive}/messages")
                ).json()["messages"]
            )
            == 6
        )


async def test_start_restore_does_not_apply_after_history_changes(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    target, runs = await seed_turns(api_client, local_store, tmp_path / "workspace")
    req = {"targetRunId": str(runs[1]), "mode": "rewind_both"}
    preview = (await api_client.post(f"{RESTORES}/preview", json=req)).json()
    added = await api_client.post(
        f"{CONVERSATION}/messages", json={"role": "user", "content": "更新后的历史"}
    )
    assert added.status_code == 200
    result = await api_client.put(
        f"{RESTORES}/{uuid4()}", json=req | {"previewToken": preview["previewToken"]}
    )
    assert result.status_code == 409, result.text
    assert target.read_text() == "C"


async def test_restore_preserves_edits_after_preview(
    api_client: AsyncClient, local_store: LocalStore, tmp_path: Path
) -> None:
    target, runs = await seed_turns(api_client, local_store, tmp_path / "workspace")
    request = {"targetRunId": str(runs[0]), "mode": "both"}
    preview = await api_client.post(f"{RESTORES}/preview", json=request)
    target.write_text("外部改动", encoding="utf-8")
    result = await api_client.put(
        f"{RESTORES}/{uuid4()}",
        json=request | {"previewToken": preview.json()["previewToken"]},
    )
    assert result.status_code == 409, result.text
    assert target.read_text() == "外部改动"
    assert local_store.read_items("agent/turn-restores/index.json") == []


async def test_restore_resumes_after_file_was_applied(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target, runs = await seed_turns(api_client, local_store, tmp_path / "workspace")
    request = {"targetRunId": str(runs[0]), "mode": "both"}
    preview = await api_client.post(f"{RESTORES}/preview", json=request)
    request["previewToken"] = preview.json()["previewToken"]
    url = f"{RESTORES}/{uuid4()}"
    original = FileChangeService._apply_restore_sync

    def stop_after_apply(service: FileChangeService, *args: object) -> None:
        original(service, *args)
        raise OSError("模拟文件已落盘，账本尚未更新")

    with monkeypatch.context() as patch:
        patch.setattr(FileChangeService, "_apply_restore_sync", stop_after_apply)
        failed = await api_client.put(url, json=request)
    assert failed.status_code == 409, failed.text
    assert failed.json()["state"] == "recovery_required"
    assert failed.json()["branchConversationId"] is None
    assert target.read_text() == "B"
    recovered = await api_client.put(url, json=request)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["appliedCount"] == 2
    assert target.read_text() == "A"
