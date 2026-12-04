import fcntl
import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.store import LocalStore, StoreTransactionCommitError

pytestmark = pytest.mark.anyio


async def test_jsonl_bad_tail_is_repaired(tmp_path: Path) -> None:
    store = LocalStore(tmp_path)
    await store.initialize()
    relative = "conversations/c/messages.jsonl"
    store.append_jsonl(relative, {"id": "ok"})
    with store.path(relative).open("ab") as handle:
        handle.write(b'{"broken":')
    await store.initialize()
    assert store.read_jsonl(relative) == [{"id": "ok"}]
    assert list(store.path("repair").glob("*.bad.jsonl"))


async def test_atomic_json_and_root_containment(tmp_path: Path) -> None:
    store = LocalStore(tmp_path)
    await store.initialize()
    async with store.transaction():
        store.write_json("folders/index.json", {"items": [{"id": "one"}]})
    assert store.read_json("folders/index.json")["items"][0]["id"] == "one"
    try:
        store.path("../../outside.json")
    except ValueError:
        pass
    else:
        raise AssertionError("越界路径必须被拒绝")
    assert store.attachment_content_path(uuid4()).is_relative_to(store.root)


async def test_jsonl_readback_from_aliased_data_directory(tmp_path: Path) -> None:
    directory = tmp_path / "actual-data"
    directory.mkdir()
    alias = tmp_path / "data-alias"
    alias.symlink_to(directory, target_is_directory=True)
    store = LocalStore(alias)
    await store.initialize()
    relative = "agent/file-changes/fixture.jsonl"
    async with store.transaction():
        store.append_jsonl(relative, {"id": "file-event"})
    saved = next(store.path("agent/file-changes").glob("*.jsonl"))
    assert saved.relative_to(store.root).as_posix() == relative
    assert LocalStore(directory).read_jsonl(relative) == [{"id": "file-event"}]


async def test_transaction_uses_exclusive_file_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    original = fcntl.flock

    def record_lock(descriptor: int, operation: int) -> None:
        calls.append(operation)
        original(descriptor, operation)

    monkeypatch.setattr(fcntl, "flock", record_lock)
    store = LocalStore(tmp_path)
    await store.initialize()
    assert fcntl.LOCK_EX in calls
    assert fcntl.LOCK_UN in calls


def test_opaque_components_do_not_collide_after_path_normalization() -> None:
    assert LocalStore.opaque_component("a/b") != LocalStore.opaque_component("a_b")


async def test_uncommitted_staging_is_rolled_back_on_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalStore(tmp_path)
    await store.initialize()
    async with store.transaction():
        store.write_json("folders/index.json", {"items": [{"id": "old"}]})

    def fail_before_marker(_transaction_dir: Path) -> None:
        raise RuntimeError("模拟 commit marker 前崩溃")

    with monkeypatch.context() as context:
        context.setattr(store, "_mark_transaction_committed", fail_before_marker)
        with pytest.raises(StoreTransactionCommitError) as captured:
            async with store.transaction():
                store.write_json("folders/index.json", {"items": [{"id": "new"}]})
        assert captured.value.committed is False
        assert captured.value.write_set == ("folders/index.json",)

    restarted = LocalStore(tmp_path)
    await restarted.initialize()
    assert restarted.read_items("folders/index.json") == [{"id": "old"}]
    assert list(restarted.path(".transactions").iterdir()) == []


async def test_committed_partial_replace_finishes_on_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalStore(tmp_path)
    await store.initialize()
    async with store.transaction():
        store.write_json("folders/index.json", {"items": [{"id": "old-folder"}]})
        store.write_json("workspaces/index.json", {"items": [{"id": "old-workspace"}]})

    original_replace = os.replace
    target_replaces = 0

    def fail_second_target(source: str | Path, target: str | Path) -> None:
        nonlocal target_replaces
        if ".transactions" in Path(source).parts:
            target_replaces += 1
            if target_replaces == 2:
                raise OSError("模拟部分 replace 后崩溃")
        original_replace(source, target)

    with monkeypatch.context() as context:
        context.setattr(os, "replace", fail_second_target)
        with pytest.raises(StoreTransactionCommitError) as captured:
            async with store.transaction():
                store.write_json(
                    "folders/index.json", {"items": [{"id": "new-folder"}]}
                )
                store.write_json(
                    "workspaces/index.json",
                    {"items": [{"id": "new-workspace"}]},
                )
        assert captured.value.committed is True
        assert captured.value.write_set == (
            "folders/index.json",
            "workspaces/index.json",
        )

    restarted = LocalStore(tmp_path)
    await restarted.initialize()
    assert restarted.read_items("folders/index.json") == [{"id": "new-folder"}]
    assert restarted.read_items("workspaces/index.json") == [{"id": "new-workspace"}]
    assert list(restarted.path(".transactions").iterdir()) == []


async def test_committed_transaction_recovers_delete_and_write_together(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = LocalStore(tmp_path)
    await store.initialize()
    decision = "agent/file-changes/decisions/recover.json"
    async with store.transaction():
        store.write_json(decision, {"state": "file_applied"})
        store.write_json(
            "agent/file-changes/index.json",
            {"schema_version": 1, "updated_at": 1, "items": []},
        )

    original_replace = os.replace

    def fail_index_replace(source: str | Path, target: str | Path) -> None:
        if ".transactions" in Path(source).parts:
            raise OSError("模拟删除 journal 后 index replace 崩溃")
        original_replace(source, target)

    with monkeypatch.context() as context:
        context.setattr(os, "replace", fail_index_replace)
        with pytest.raises(StoreTransactionCommitError) as captured:
            async with store.transaction():
                store.delete(decision)
                store.write_json(
                    "agent/file-changes/index.json",
                    {"schema_version": 1, "updated_at": 2, "items": []},
                )
        assert captured.value.committed is True
        assert decision in captured.value.write_set

    restarted = LocalStore(tmp_path)
    await restarted.initialize()
    assert not restarted.path(decision).exists()
    assert restarted.read_json("agent/file-changes/index.json")["updated_at"] == 2
    assert list(restarted.path(".transactions").iterdir()) == []
