"""在已提交回合与工作区实际写入之间建立持久顺序。"""

import hashlib
import json
from pathlib import Path

from app.errors import ApiError
from app.schemas.agent_runtime import TurnEndOut
from app.schemas.file_changes import FileChangeIndexRecord, StoredFileSnapshotMeta
from app.store import FILE_CHANGES_INDEX, JsonObject, LocalStore

RUNS = "agent/runs/index.json"
CONVERSATIONS = "conversations/index.json"
RESTORES = "agent/turn-restores/index.json"
REWIND_HISTORY_MODES = frozenset({"rewind", "rewind_both"})


def events_path(store: LocalStore, workspace_id: str) -> str:
    return f"agent/workspace-changes/{store.opaque_component(workspace_id)}.jsonl"


def workspace_identity(path: object) -> str | None:
    if not isinstance(path, str) or not path:
        return None
    try:
        directory = Path(path).resolve(strict=True)
        info = directory.stat()
        if not directory.is_dir():
            return None
        return hashlib.sha256(
            f"{directory}\0{info.st_dev}\0{info.st_ino}".encode()
        ).hexdigest()
    except (OSError, RuntimeError):
        return None


def append_workspace_change(
    store: LocalStore,
    record: FileChangeIndexRecord,
    event_id: str,
    before: StoredFileSnapshotMeta,
    after: StoredFileSnapshotMeta,
    *,
    conversation: str | None = None,
) -> None:
    if (before.exists, before.sha256) == (after.exists, after.sha256):
        return
    path = events_path(store, record.workspace_id)
    try:
        previous = workspace_changes(store, record.workspace_id)
    except ApiError:
        # 账本原字节保留用于核对。已发生的文件写入仍由原文件事务结算。
        return
    if any(event["event_id"] == event_id for event in previous):
        return
    store.append_jsonl(
        path,
        {
            "sequence": len(previous) + 1,
            "event_id": event_id,
            "run_id": str(record.run_id),
            "change_id": str(record.id),
            "conversation_id": conversation or record.conversation_id,
            "relative_path": record.relative_path,
            "before": before.model_dump(mode="json"),
            "after": after.model_dump(mode="json"),
        },
    )


def workspace_changes(store: LocalStore, workspace_id: str) -> list[JsonObject]:
    content = store.read_bytes(events_path(store, workspace_id)) or b""
    try:
        # 恢复链遇到损坏时保留原字节。通用 JSONL 修复会删除坏行，不能用于此处。
        rows = [json.loads(line) for line in content.splitlines()]
        if (content and not content.endswith(b"\n")) or any(
            not isinstance(row, dict)
            or type(row.get("sequence")) is not int
            or row["sequence"] != position
            or not all(
                isinstance(row.get(key), str)
                for key in (
                    "event_id",
                    "run_id",
                    "change_id",
                    "conversation_id",
                    "relative_path",
                )
            )
            or not all(isinstance(row.get(key), dict) for key in ("before", "after"))
            for position, row in enumerate(rows, start=1)
        ):
            raise ValueError
    except (UnicodeDecodeError, ValueError):
        raise ApiError(
            409, "turn_restore_journal_conflict", "工作区历史顺序无法核对。"
        ) from None
    return rows


def _workspace_anchor(
    store: LocalStore, run: JsonObject, rows: list[JsonObject]
) -> JsonObject:
    conversation_id = run["conversation_id"]
    conversation = next(
        (
            row
            for row in store.read_items(CONVERSATIONS)
            if row["id"] == conversation_id
        ),
        None,
    )
    workspace_id = (conversation or {}).get("workspace_id")
    workspace = workspace_identity(run.get("workspace_path"))
    waterline = None
    if isinstance(workspace_id, str) and workspace is not None:
        entries = store.read_json(FILE_CHANGES_INDEX, {}).get("items", [])
        incomplete = any(
            entry.get("workspace_id") == workspace_id
            and entry.get("ingest_state") != "complete"
            for entry in entries
        )
        incomplete |= any(
            isinstance(journal, dict) and journal.get("workspace_id") == workspace_id
            for file in store.path("agent/file-changes/decisions").glob("*.json")
            if (journal := store.read_json(file.relative_to(store.root).as_posix()))
            is not None
        )
        overlapping = any(
            row["id"] != run["id"]
            and row.get("workspace_path") == run.get("workspace_path")
            and row.get("finished_at") is None
            and not row.get("parent_run_id")
            for row in rows
        )
        restoring = any(
            item.get("workspace_id") == workspace_id and item["state"] != "completed"
            for item in store.read_items(RESTORES)
        )
        if not incomplete and not overlapping and not restoring:
            try:
                waterline = len(workspace_changes(store, workspace_id))
            except ApiError:
                pass
    return {
        "workspace_id": workspace_id,
        "workspace": workspace,
        "waterline": waterline,
    }


def anchor_start(
    store: LocalStore,
    run: JsonObject,
    rows: list[JsonObject],
    message_id: str,
    text: str,
) -> None:
    if any(
        row["conversation_id"] == run["conversation_id"]
        and row.get("turn_start", {}).get("message_id") == message_id
        for row in rows
    ):
        return
    run["turn_start"] = {
        **_workspace_anchor(store, run, rows),
        "message_id": message_id,
        "digest": hashlib.sha256(text.encode()).hexdigest(),
    }


def anchor_run(
    store: LocalStore, run: JsonObject, rows: list[JsonObject], text: str
) -> None:
    if not text.strip() or run.get("parent_run_id") or run.get("turn_anchor"):
        return
    conversation_id = run["conversation_id"]
    ordinal = (
        max(
            (
                row.get("turn_anchor", {}).get("ordinal", 0)
                for row in rows
                if row["conversation_id"] == conversation_id
            ),
            default=0,
        )
        + 1
    )
    run["turn_anchor"] = {
        "ordinal": ordinal,
        "digest": hashlib.sha256(text.encode()).hexdigest(),
        **_workspace_anchor(store, run, rows),
    }


def bind_turn_message(
    store: LocalStore, conversation_id: str, run_id: str, message: JsonObject
) -> None:
    runs = store.read_items(RUNS)
    row = next(
        (
            run
            for run in runs
            if run["id"] == run_id and run["conversation_id"] == conversation_id
        ),
        None,
    )
    anchor = (row or {}).get("turn_anchor")
    if (
        not row
        or row.get("status") != "completed"
        or not anchor
        or row.get("parent_run_id")
    ):
        raise ApiError(409, "turn_anchor_unavailable", "无法将消息绑定到已完成回合。")
    if (
        message["role"] != "assistant"
        or hashlib.sha256(message["content"].encode()).hexdigest() != anchor["digest"]
    ):
        raise ApiError(409, "turn_anchor_conflict", "助手消息与已提交回合不符。")
    bound = anchor.get("message_id")
    if bound and bound != message["id"]:
        raise ApiError(409, "turn_anchor_conflict", "回合已经绑定另一条助手消息。")
    if not bound:
        anchor["message_id"] = message["id"]
        store.write_items(RUNS, runs)


def turn_end(row: JsonObject) -> TurnEndOut | None:
    anchor = row.get("turn_anchor")
    if not anchor or not anchor.get("message_id"):
        return None
    return TurnEndOut(messageId=anchor["message_id"], ordinal=anchor["ordinal"])
