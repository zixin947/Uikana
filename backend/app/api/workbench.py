import asyncio

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.dependencies import get_store
from app.services.agent_runtime import ACTIVE_RUN_STATUSES, APPROVALS_INDEX, RUNS_INDEX
from app.services.chat_history import CONVERSATIONS_INDEX, ChatHistoryService
from app.store import LocalStore

router = APIRouter(prefix="/api/v1/workbench", tags=["workbench"])


class MessageHitOut(BaseModel):
    conversationId: str
    messageId: str
    title: str
    excerpt: str


class ActivityOut(BaseModel):
    running: bool = False
    approvals: int = 0


@router.get("/activity", response_model=dict[str, ActivityOut])
async def activity(store: LocalStore = Depends(get_store)) -> dict[str, ActivityOut]:
    async with store.transaction():
        runs = {
            row["id"]: row
            for row in store.read_items(RUNS_INDEX)
            if row.get("status") in ACTIVE_RUN_STATUSES
        }
        result: dict[str, ActivityOut] = {}
        for row in runs.values():
            state = result.setdefault(row["conversation_id"], ActivityOut())
            state.running |= row.get("status") == "running"
        for approval in store.read_items(APPROVALS_INDEX):
            run = runs.get(approval.get("run_id"))
            if run and approval.get("status") == "pending":
                result[run["conversation_id"]].approvals += 1
        return result


@router.get("/search", response_model=list[MessageHitOut])
async def search(
    q: str = Query(min_length=1, max_length=160),
    store: LocalStore = Depends(get_store),
) -> list[MessageHitOut]:
    query = q.strip().casefold()
    if not query:
        return []
    async with store.transaction():
        return await asyncio.to_thread(_search, store, query)


def _search(store: LocalStore, query: str) -> list[MessageHitOut]:
    history = ChatHistoryService(store)
    conversations = sorted(
        (
            row
            for row in store.read_items(CONVERSATIONS_INDEX)
            if not row.get("deleted_at")
        ),
        key=lambda row: row["updated_at"],
        reverse=True,
    )
    hits = []
    for conversation in conversations:
        for message in reversed(history._current_messages(conversation["id"])):
            if message["role"] not in {"user", "assistant"}:
                continue
            content = " ".join(message["content"].split())
            match = content.casefold().find(query)
            if match >= 0:
                start = max(0, match - 45)
                excerpt = ("…" if start else "") + content[start : start + 160]
                hits.append(
                    MessageHitOut(
                        conversationId=conversation["id"],
                        messageId=message["id"],
                        title=conversation["title"],
                        excerpt=excerpt,
                    )
                )
                if len(hits) == 30:
                    return hits
    return hits
