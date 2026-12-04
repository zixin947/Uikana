"""子会话历史只包含已完成的任务、已确认消费的补充和答复。"""

from uuid import UUID

from app.errors import ApiError
from app.store import JsonObject, LocalStore


def path(session_id: str) -> str:
    return f"agent/team-sessions/{UUID(session_id)}.json"


def require_session(
    store: LocalStore, session_id: str, conversation: str
) -> JsonObject:
    record = store.read_json(path(session_id))
    if not isinstance(record, dict) or record.get("conversation_id") != conversation:
        raise ApiError(
            404, "agent_team_session_not_found", "该子会话在当前会话中不可续接。"
        )
    return record
