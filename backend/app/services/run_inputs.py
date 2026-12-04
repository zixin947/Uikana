"""运行中补充的受理、投递和回执。子任务输入留在所属子回合。"""

from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from app.errors import ApiError
from app.schemas.agent_runtime import RunInputIn, RunInputReceiptOut
from app.schemas.chat import ChatMessageIn
from app.schemas.conversations import MessageCreateIn
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.chat_history import ChatHistoryService
from app.store import JsonObject, LocalStore, now_ms

State = Literal["queued", "consumed", "follow_up", "unconfirmed"]


async def filter_chat_inputs(
    store: LocalStore, conversation_id: str, messages: list[ChatMessageIn]
) -> tuple[list[ChatMessageIn], str | None]:
    """历史可以展示所有文字，只有已消费文字和显式选择的后续消息可入模。"""
    if not any(message.id for message in messages):
        return messages, None
    trigger = next((m for m in reversed(messages) if m.role == "user"), None)
    selected: str | None = None
    result = []
    async with store.transaction():
        bound = ChatHistoryService(store).run_input_messages(conversation_id)
        journals: dict[str, InputJournal] = {}
        for message in messages:
            record = bound.get(message.id or "")
            if record is None:
                result.append(message)
                continue
            origin = record["run_input"]
            run_id = origin["run_id"]
            if run_id not in journals:
                journals[run_id] = InputJournal(store, run_id, conversation_id).load()
            journal = journals[run_id]
            receipt = journal.receipts.get(origin["input_id"])
            if message is trigger:
                if (
                    not receipt
                    or receipt.state != "follow_up"
                    or message.content != record.get("content")
                ):
                    raise _conflict()
                original = RunInputIn(
                    conversationId=conversation_id,
                    inputId=receipt.input_id,
                    text=message.content,
                    replyToCheckpointId=receipt.reply_to_checkpoint_id,
                )
                if (
                    _fingerprint(run_id, original)
                    != journal.hashes[str(receipt.input_id)]
                ):
                    raise _conflict()
                selected = receipt.message_id
                result.append(message)
            elif receipt and receipt.state == "consumed" and message.role == "user":
                result.append(message)
    return result, selected


async def recover_inputs(store: LocalStore, client: AiServiceClient) -> None:
    from app.services.agent_runtime import RUNS_INDEX

    async with store.transaction():
        runs = [r for r in store.read_items(RUNS_INDEX) if r.get("input_protocol") == 1]
    for row in runs:
        inputs = RunInputs(store, row["id"])
        async with store.transaction():
            run = inputs._run()
            journal = inputs.journal(run)
            messages = ChatHistoryService(store).run_input_messages(
                run["conversation_id"]
            )
            for message in messages.values():
                meta = message["run_input"]
                key = meta["input_id"]
                if meta["run_id"] != inputs.run_id or key in journal.receipts:
                    continue
                original = RunInputIn(
                    conversationId=run["conversation_id"],
                    inputId=key,
                    text=message["content"],
                    replyToCheckpointId=meta.get("reply_to_checkpoint_id"),
                )
                journal.append(
                    "accepted",
                    input_id=key,
                    message_id=message["id"],
                    sequence=meta["sequence"],
                    reply_to_checkpoint_id=meta.get("reply_to_checkpoint_id"),
                    request_hash=_fingerprint(inputs.run_id, original),
                    state="unconfirmed",
                )
        await inputs.deliver(client)


def _fingerprint(run_id: str, item: RunInputIn) -> str:
    value = [
        run_id,
        item.conversation_id,
        str(item.input_id),
        item.text,
        str(item.reply_to_checkpoint_id),
    ]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _conflict() -> ApiError:
    return ApiError(409, "agent_input_conflict", "输入身份、内容或状态不匹配。")


@dataclass
class InputJournal:
    store: LocalStore
    run_id: str
    conversation: str
    receipts: dict[str, RunInputReceiptOut] = field(default_factory=dict)
    hashes: dict[str, str] = field(default_factory=dict)
    private_texts: dict[str, str] = field(default_factory=dict, repr=False)
    offered: set[str] = field(default_factory=set)
    sealed: set[str] | None = None

    @property
    def path(self) -> str:
        return f"agent/runs/{UUID(self.run_id)}/inputs.jsonl"

    def load(self) -> InputJournal:
        for entry in self.store.read_jsonl(self.path):
            kind = entry["event"]
            if kind == "damaged":
                for key, receipt in list(self.receipts.items()):
                    if receipt.state == "queued":
                        self.receipts[key] = receipt.model_copy(
                            update={
                                "state": "unconfirmed",
                                "revision": receipt.revision + 1,
                            }
                        )
                continue
            if kind == "sealed":
                self.sealed = set(entry["consumed_input_ids"])
                continue
            key = entry["input_id"]
            if kind == "accepted":
                self.hashes[key] = entry["request_hash"]
                if isinstance(entry.get("private_text"), str):
                    self.private_texts[key] = entry["private_text"]
                self.receipts[key] = RunInputReceiptOut.model_validate(
                    {
                        "conversationId": self.conversation,
                        "runId": self.run_id,
                        "inputId": key,
                        "messageId": entry["message_id"],
                        "sequence": entry["sequence"],
                        "replyToCheckpointId": entry["reply_to_checkpoint_id"],
                        "revision": 1,
                        "state": entry["state"],
                    }
                )
            elif kind == "offered":
                self.offered.add(key)
            elif key in self.receipts:
                self.receipts[key] = self.receipts[key].model_copy(
                    update={"state": kind, "revision": entry["revision"]}
                )
        return self

    def append(self, event: str, **data: Any) -> None:
        self.store.append_jsonl(
            self.path, {"v": 1, "at": now_ms(), "event": event, **data}
        )

    def transition(self, key: str, state: State) -> RunInputReceiptOut | None:
        receipt = self.receipts[key]
        if receipt.state == state:
            return None
        if receipt.state != "queued":
            raise _conflict()
        new = receipt.model_copy(
            update={"revision": receipt.revision + 1, "state": state}
        )
        self.append(state, input_id=key, revision=new.revision)
        self.receipts[key] = new
        if state == "consumed":
            version = self.store.agent_fact_version_path(self.run_id)
            self.store.write_json(version, int(self.store.read_json(version, 0)) + 1)
        return new

    def settle_terminal(self) -> None:
        for key, receipt in self.receipts.items():
            if receipt.state == "queued":
                if self.sealed is not None:
                    state: State = "consumed" if key in self.sealed else "follow_up"
                else:
                    state = "unconfirmed" if key in self.offered else "follow_up"
                self.transition(key, state)


class RunInputs:
    def __init__(self, store: LocalStore, run_id: str) -> None:
        self.store = store
        self.run_id = str(UUID(run_id))

    def _run(self, conversation: str | None = None) -> JsonObject:
        from app.services.agent_runtime import RUNS_INDEX

        row = next(
            (r for r in self.store.read_items(RUNS_INDEX) if r["id"] == self.run_id),
            None,
        )
        if row is None or (
            conversation is not None and row["conversation_id"] != conversation
        ):
            raise ApiError(404, "agent_run_not_found", "运行不存在。")
        if row.get("input_protocol") != 1:
            raise ApiError(409, "agent_input_unsupported", "当前运行不支持补充消息。")
        return row

    def journal(self, run: JsonObject) -> InputJournal:
        return InputJournal(self.store, self.run_id, run["conversation_id"]).load()

    async def accept(self, item: RunInputIn) -> tuple[RunInputReceiptOut, bool]:
        key = str(item.input_id)
        fingerprint = _fingerprint(self.run_id, item)
        async with self.store.transaction():
            run = self._run(item.conversation_id)
            journal = self.journal(run)
            previous = journal.receipts.get(key)
            if previous:
                if journal.hashes[key] != fingerprint:
                    raise _conflict()
                return previous, False
            if len(journal.receipts) >= 32:
                raise ApiError(429, "agent_input_limit", "本轮补充次数已达上限。")
            seq = len(journal.receipts) + 1
            reply = (
                str(item.reply_to_checkpoint_id)
                if item.reply_to_checkpoint_id
                else None
            )
            child = bool(run.get("parent_run_id"))
            if child and reply:
                raise _conflict()
            loop = run.get("loop") or {}
            late = bool(
                run.get("finished_at") is not None
                or journal.sealed is not None
                or (
                    reply
                    and (
                        loop.get("code") != "agent_clarification_required"
                        or reply != loop.get("checkpointId")
                    )
                )
            )
            state = "follow_up" if late else "queued"
            message_id = f"msg_{uuid4().hex}"
            if not child:
                ChatHistoryService(self.store).append_message_in_transaction(
                    item.conversation_id,
                    MessageCreateIn(id=message_id, role="user", content=item.text),
                    run_input={
                        "run_id": self.run_id,
                        "input_id": key,
                        "sequence": seq,
                        "reply_to_checkpoint_id": reply,
                    },
                )
            journal.append(
                "accepted",
                input_id=key,
                message_id=message_id,
                sequence=seq,
                reply_to_checkpoint_id=reply,
                request_hash=fingerprint,
                state=state,
                **({"private_text": item.text} if child else {}),
            )
            return (
                RunInputReceiptOut.model_validate(
                    {
                        "conversationId": item.conversation_id,
                        "runId": self.run_id,
                        "inputId": key,
                        "messageId": message_id,
                        "sequence": seq,
                        "revision": 1,
                        "state": state,
                        "replyToCheckpointId": reply,
                    }
                ),
                True,
            )

    async def observe(self, event: dict[str, Any]) -> list[RunInputReceiptOut]:
        ids = event.get("inputIds")
        if (
            not isinstance(ids, list)
            or len(ids) > 32
            or not all(isinstance(i, str) for i in ids)
            or len(set(ids)) != len(ids)
        ):
            raise _conflict()
        async with self.store.transaction():
            run = self._run(event.get("conversationId"))
            if (
                event.get("runId"),
                event.get("conversationId"),
                event.get("runtimeInstanceId"),
                event.get("runtimeEpoch"),
            ) != (
                self.run_id,
                run["conversation_id"],
                run.get("runtime_instance_id"),
                run.get("runtime_epoch"),
            ):
                raise _conflict()
            journal = self.journal(run)
            if not set(ids).issubset(journal.offered):
                raise _conflict()
            changes: list[RunInputReceiptOut] = []
            state = event.get("state")
            if state == "sealed":
                consumed = set(ids)
                if journal.sealed is not None and journal.sealed != consumed:
                    raise _conflict()
                if journal.sealed is None:
                    journal.append(
                        "sealed",
                        runtime_instance_id=event["runtimeInstanceId"],
                        runtime_epoch=event["runtimeEpoch"],
                        consumed_input_ids=ids,
                    )
                for key in journal.receipts:
                    new = journal.transition(
                        key, "consumed" if key in consumed else "follow_up"
                    )
                    if new:
                        changes.append(new)
            elif state in {"consumed", "follow_up"}:
                for key in ids:
                    new = journal.transition(key, cast(State, state))
                    if new:
                        changes.append(new)
            else:
                raise _conflict()
            return changes

    async def deliver(
        self, client: AiServiceClient, *, confirmed: set[str] | None = None
    ) -> list[RunInputReceiptOut]:
        changes: list[RunInputReceiptOut] = []
        async with self.store.run_input_lock(self.run_id):
            async with self.store.transaction():
                keys = [
                    k
                    for k, r in self.journal(self._run()).receipts.items()
                    if r.state == "queued"
                ]
            for key in keys:
                payload = await self._prepare_offer(key)
                if payload is None:
                    continue
                for attempt in range(3):
                    try:
                        async with asyncio.timeout(2):
                            reply = await client.register_run_input(
                                self.run_id, payload
                            )
                    except (AiServiceError, TimeoutError) as exc:
                        if isinstance(exc, AiServiceError) and exc.status_code in {
                            404,
                            409,
                            410,
                            422,
                        }:
                            return changes
                        if attempt == 2:
                            return changes
                        continue
                    if reply["state"] in {"late", "consumed"}:
                        event = {
                            **payload,
                            "runId": self.run_id,
                            "inputIds": [key],
                            "state": (
                                "follow_up" if reply["state"] == "late" else "consumed"
                            ),
                        }
                        changes.extend(await self.observe(event))
                    if confirmed is not None and reply["state"] in {
                        "buffered",
                        "consumed",
                    }:
                        confirmed.add(key)
                    break
        return changes

    async def receipt(self, input_id: UUID) -> RunInputReceiptOut:
        async with self.store.transaction():
            return self.journal(self._run()).receipts[str(input_id)]

    async def updates(self, seen: dict[str, int]) -> list[dict[str, Any]]:
        async with self.store.transaction():
            receipts = self.journal(self._run()).receipts
        result = []
        for key, receipt in receipts.items():
            if seen.get(key, 0) < receipt.revision:
                seen[key] = receipt.revision
                result.append(
                    {
                        "kind": "agent_input_status",
                        **receipt.model_dump(mode="json", by_alias=True),
                    }
                )
        return result

    async def require_clarification_delivery(
        self, checkpoint: str, client: AiServiceClient
    ) -> None:
        async with self.store.transaction():
            journal = self.journal(self._run())
            replies = {
                k
                for k, r in journal.receipts.items()
                if (
                    r.state in {"queued", "consumed"}
                    and str(r.reply_to_checkpoint_id) == checkpoint
                )
            }
        confirmed: set[str] = {
            k for k in replies if journal.receipts[k].state == "consumed"
        }
        if replies:
            await self.deliver(client, confirmed=confirmed)
        if not replies.intersection(confirmed):
            raise ApiError(
                409,
                "agent_input_delivery_pending",
                "请先回答当前问题，等待补充送达后再继续。",
            )

    async def _prepare_offer(self, key: str) -> dict[str, Any] | None:
        async with self.store.transaction():
            run = self._run()
            journal = self.journal(run)
            receipt = journal.receipts[key]
            if receipt.state != "queued":
                return None
            if run.get("finished_at") is not None:
                journal.transition(
                    key, "unconfirmed" if key in journal.offered else "follow_up"
                )
                return None
            if not run.get("runtime_instance_id") or not run.get("runtime_epoch"):
                return None
            if run.get("parent_run_id"):
                text = journal.private_texts.get(key)
            else:
                message = (
                    ChatHistoryService(self.store)
                    .run_input_messages(run["conversation_id"])
                    .get(receipt.message_id)
                )
                text = message["content"] if message else None
            if text is None:
                journal.transition(key, "unconfirmed")
                return None
            item = RunInputIn(
                conversationId=receipt.conversation_id,
                inputId=receipt.input_id,
                text=text,
                replyToCheckpointId=receipt.reply_to_checkpoint_id,
            )
            if _fingerprint(self.run_id, item) != journal.hashes[key]:
                journal.transition(key, "unconfirmed")
                return None
            if key not in journal.offered:
                journal.append(
                    "offered",
                    input_id=key,
                    runtime_instance_id=run["runtime_instance_id"],
                    runtime_epoch=run["runtime_epoch"],
                )
            return {
                "conversationId": run["conversation_id"],
                "inputId": key,
                "sequence": receipt.sequence,
                "text": item.text,
                "replyToCheckpointId": (
                    str(receipt.reply_to_checkpoint_id)
                    if receipt.reply_to_checkpoint_id
                    else None
                ),
                "runtimeInstanceId": run["runtime_instance_id"],
                "runtimeEpoch": run["runtime_epoch"],
            }
