from __future__ import annotations

from uuid import UUID

from app.errors import ApiError
from app.schemas.agent_operations import (
    AgentOperationOut,
    AgentOperationPrivateIn,
    AgentOperationsOut,
    AgentOperationStatus,
)
from app.services.context_compression import record_context_stage_change
from app.store import JsonObject, LocalStore, now_ms

INDEX = "agent/operations/index.json"
EVENTS = "agent/operations/events.jsonl"
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "interrupted"}


class AgentOperationService:
    """Business API 侧的 Agent 宿主事务账本。"""

    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def recover(self) -> None:
        """进程重启后不盲目重放无法确认结果的副作用事务。"""
        async with self._store.transaction():
            records = self._records()
            changed = False
            for record in records:
                if record.get("status") not in {
                    "requested",
                    "waiting_host",
                    "running",
                }:
                    continue
                timestamp = now_ms()
                previous_status = record.get("status")
                record.update(
                    {
                        "status": "interrupted",
                        "errorCode": "host_operation_interrupted",
                        "publicSummary": "宿主事务因服务重启而中断，请重新执行。",
                        "requiresUserAction": True,
                        "updatedAt": timestamp,
                        "finishedAt": timestamp,
                    }
                )
                self._append_event(record)
                self._record_stage(record, previous_status)
                changed = True
            if changed:
                self._write(records)

    async def request(self, request: AgentOperationPrivateIn) -> AgentOperationOut:
        operation, _ = await self.claim(request)
        return operation

    async def claim(
        self,
        request: AgentOperationPrivateIn,
    ) -> tuple[AgentOperationOut, bool]:
        async with self._store.transaction():
            return self.claim_in_transaction(request)

    def claim_in_transaction(
        self,
        request: AgentOperationPrivateIn,
        *,
        child_id: str | None = None,
        team_ids: list[str] | None = None,
    ) -> tuple[AgentOperationOut, bool]:
        records = self._records()
        existing = next(
            (
                item
                for item in records
                if item.get("idempotencyKey") == request.idempotency_key
            ),
            None,
        )
        if existing is not None:
            return self._public(existing), False
        now = now_ms()
        record: JsonObject = {
            "id": str(request.operation_id),
            "runId": str(request.run_id),
            "conversationId": request.conversation_id,
            "operationType": request.operation_type,
            "executor": "business_api",
            "status": "requested",
            "subjectType": (
                "agent_run_group"
                if team_ids
                else "agent_run" if child_id else "tool_call"
            ),
            "subjectId": child_id or request.tool_call_id,
            "approvalId": None,
            "publicSummary": self._summary(request.operation_type),
            "errorCode": None,
            "requiresUserAction": False,
            "createdAt": now,
            "updatedAt": now,
            "finishedAt": None,
            "idempotencyKey": request.idempotency_key,
            **({"childRunIds": team_ids} if team_ids else {}),
        }
        records.append(record)
        self._write(records)
        self._append_event(record)
        return self._public(record), True

    async def transition(
        self,
        operation_id: UUID,
        status: AgentOperationStatus,
        *,
        error_code: str | None = None,
        public_summary: str | None = None,
        requires_user_action: bool | None = None,
    ) -> AgentOperationOut:
        async with self._store.transaction():
            records = self._records()
            record = self._find(records, operation_id)
            current_status = str(record.get("status") or "requested")
            if current_status in TERMINAL_STATUSES and status != current_status:
                if not (
                    current_status == "interrupted"
                    and status in {"succeeded", "failed"}
                ):
                    raise ApiError(
                        409,
                        "agent_operation_terminal",
                        "Agent 事务已经结束，不能回退状态。",
                    )
            record["status"] = status
            record["updatedAt"] = now_ms()
            if error_code is not None:
                record["errorCode"] = error_code
            if public_summary is not None:
                record["publicSummary"] = public_summary[:512]
            if requires_user_action is not None:
                record["requiresUserAction"] = requires_user_action
            if status in {"succeeded", "failed", "cancelled", "interrupted"}:
                record["finishedAt"] = record["updatedAt"]
            self._write(records)
            self._append_event(record)
            self._record_stage(record, current_status)
            return self._public(record)

    def _record_stage(self, record: JsonObject, previous_status: object) -> None:
        record_context_stage_change(
            self._store,
            str(record["conversationId"]),
            source=f"operation:{record['id']}",
            previous=previous_status,
            current=record.get("status"),
            reason="long_task_finished",
            qualifies=(
                previous_status not in TERMINAL_STATUSES
                and record.get("status") in TERMINAL_STATUSES
                and int(record.get("finishedAt") or 0) - int(record["createdAt"])
                >= 30_000
            ),
            terminal=record.get("status") in TERMINAL_STATUSES,
        )

    async def save_resolution(
        self,
        operation_id: UUID,
        *,
        status: str,
        result: dict[str, object],
        error_code: str | None,
    ) -> None:
        async with self._store.transaction():
            self._find(self._records(), operation_id)
            self._store.write_json(
                self._resolution_relative(operation_id),
                {
                    "status": status,
                    "result": self._sanitize_private(result),
                    "errorCode": error_code,
                },
            )

    async def load_resolution(
        self,
        operation_id: UUID,
    ) -> dict[str, object] | None:
        async with self._store.transaction():
            self._find(self._records(), operation_id)
            payload = self._store.read_json(
                self._resolution_relative(operation_id),
                None,
            )
        return dict(payload) if isinstance(payload, dict) else None

    async def get(self, operation_id: UUID) -> AgentOperationOut:
        async with self._store.transaction():
            return self._public(self._find(self._records(), operation_id))

    async def list_for_conversation(self, conversation_id: str) -> AgentOperationsOut:
        async with self._store.transaction():
            items = [
                self._public(item)
                for item in self._records()
                if item.get("conversationId") == conversation_id
            ]
        items.sort(key=lambda item: item.updated_at)
        return AgentOperationsOut(
            conversationId=conversation_id,
            items=items,
        )

    def _records(self) -> list[JsonObject]:
        return self._store.read_items(INDEX)

    def _write(self, records: list[JsonObject]) -> None:
        self._store.write_items(INDEX, records)

    def _append_event(self, record: JsonObject) -> None:
        self._store.append_jsonl(
            EVENTS,
            {
                "operationId": record["id"],
                "status": record["status"],
                "updatedAt": record["updatedAt"],
            },
        )

    @staticmethod
    def _resolution_relative(operation_id: UUID) -> str:
        return f"agent/operations/private/{operation_id}.json"

    @classmethod
    def _sanitize_private(cls, value: object) -> object:
        if isinstance(value, dict):
            safe: dict[str, object] = {}
            for key, item in value.items():
                normalized = key.lower().replace("_", "").replace("-", "")
                if any(
                    marker in normalized
                    for marker in (
                        "apikey",
                        "token",
                        "password",
                        "secret",
                        "authorization",
                        "cookie",
                    )
                ):
                    continue
                safe[str(key)] = cls._sanitize_private(item)
            return safe
        if isinstance(value, list):
            return [cls._sanitize_private(item) for item in value]
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return str(value)

    @staticmethod
    def _find(records: list[JsonObject], operation_id: UUID) -> JsonObject:
        for record in records:
            if record.get("id") == str(operation_id):
                return record
        raise ApiError(404, "agent_operation_not_found", "Agent 事务不存在。")

    @staticmethod
    def _public(record: JsonObject) -> AgentOperationOut:
        return AgentOperationOut.model_validate(
            {key: value for key, value in record.items() if key != "idempotencyKey"}
        )

    @staticmethod
    def _summary(operation_type: str) -> str:
        labels = {
            "readonly_subtask": "委派只读子任务",
            "delegate_tasks": "正在执行并行子任务",
            "skill_install_local": "正在导入 Skill",
            "skill_install_url": "正在下载并校验 Skill",
            "mcp_register": "正在注册 MCP 服务",
        }
        return labels.get(operation_type, "正在执行宿主事务")
