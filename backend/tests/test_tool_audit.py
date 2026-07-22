import json
from pathlib import Path
from typing import Literal, cast
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient

from app.errors import ApiError
from app.schemas.agent_runtime import (
    ApprovalDecisionIn,
    ToolPermissionRuleCreateIn,
    WorkspaceIn,
)
from app.schemas.conversations import ConversationCreateIn
from app.services import agent_runtime as runtime_module
from app.services.agent_runtime import AgentRuntimeService, ToolAuditLedger
from app.services.chat_history import ChatHistoryService
from app.store import LocalStore, StoreTransactionCommitError

pytestmark = pytest.mark.anyio


async def create_conversation(
    store: LocalStore,
    conversation_id: str,
    workspace: Path | None = None,
) -> AgentRuntimeService:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id=conversation_id, title=conversation_id)
    )
    service = AgentRuntimeService(store)
    if workspace is not None:
        workspace.mkdir(parents=True, exist_ok=True)
        await service.save_workspace(
            conversation_id,
            WorkspaceIn(workspacePath=str(workspace)),
        )
    return service


def audit_fact(
    *,
    audit_id: str,
    conversation_id: str,
    created_at: int,
    tool_name: str = "read_file",
    relative_path: str | None = "src/item.txt",
    status: str = "succeeded",
    mode: str = "auto",
) -> dict[str, object]:
    return {
        "schema_version": 2,
        "id": audit_id,
        "record_type": "tool_execution",
        "event": "done",
        "run_id": str(uuid4()),
        "conversation_id": conversation_id,
        "workspace_id": None,
        "approval_id": None,
        "relative_path": relative_path,
        "tool_name": tool_name,
        "decision": "allow",
        "decision_scope": None,
        "mode": mode,
        "status": status,
        "error_code": None,
        "byte_count": 4,
        "content_sha256": "abcd",
        "created_at": created_at,
    }


async def append_facts(store: LocalStore, *facts: dict[str, object]) -> None:
    async with store.transaction():
        ledger = ToolAuditLedger(store)
        for fact in facts:
            ledger.append(fact)


async def request_approval(
    service: AgentRuntimeService,
    conversation_id: str,
    tool_name: str,
    subject: str,
) -> tuple[UUID, UUID]:
    run_id = await service.create_agent_run_record(conversation_id, model="model")
    approval_id = uuid4()
    await service.apply_ai_sse_event(
        "message",
        {
            "kind": "approval_requested",
            "runId": str(run_id),
            "conversationId": conversation_id,
            "approvalId": str(approval_id),
            "toolName": tool_name,
            "subject": subject,
        },
    )
    return run_id, approval_id


async def test_rule_public_projection_and_duplicate_is_atomic(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    service = await create_conversation(local_store, "conv", workspace)
    payload = {
        "scope": "workspace",
        "toolName": "write_file",
        "subject": "src/*.txt",
        "matchType": "glob",
        "decision": "allow",
    }

    async with api_client as client:
        created = await client.post(
            "/api/v1/conversations/conv/tool-permission-rules",
            json=payload,
        )
        duplicate = await client.post(
            "/api/v1/conversations/conv/tool-permission-rules",
            json=payload,
        )
        listed = await client.get("/api/v1/conversations/conv/tool-permission-rules")

    assert created.status_code == 200
    assert created.json()["workspaceId"].startswith("ws_")
    assert "workspacePath" not in created.json()
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "tool_permission_rule_exists"
    assert len(listed.json()["rules"]) == 1
    assert len(local_store.read_items("agent/tool-permission-rules.json")) == 1
    internal = await service.runtime_permission_rules("conv")
    assert internal[0]["workspacePath"] == str(workspace.resolve())


async def test_rule_write_failures_are_structured(
    api_client: AsyncClient,
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = await create_conversation(local_store, "conv")
    payload = {
        "scope": "conversation",
        "toolName": "read_file",
        "subject": "src/item.txt",
        "matchType": "literal",
        "decision": "allow",
    }

    def fail_commit(_: dict[str, bytes | None]) -> None:
        raise OSError("模拟本地存储不可用")

    async with api_client as client:
        with monkeypatch.context() as context:
            context.setattr(local_store, "_commit_batch", fail_commit)
            create_failed = await client.post(
                "/api/v1/conversations/conv/tool-permission-rules",
                json=payload,
            )
        rule = await service.create_tool_permission_rule(
            "conv",
            ToolPermissionRuleCreateIn.model_validate(payload),
        )
        with monkeypatch.context() as context:
            context.setattr(local_store, "_commit_batch", fail_commit)
            delete_failed = await client.delete(
                f"/api/v1/tool-permission-rules/{rule.id}"
            )

    for response in (create_failed, delete_failed):
        assert response.status_code == 503
        assert response.json()["code"] == "local_store_unavailable"


async def test_conversation_rule_duplicate_without_workspace_returns_conflict(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await create_conversation(local_store, "conv")
    payload = {
        "scope": "conversation",
        "toolName": "write_file",
        "subject": "src/*.txt",
        "matchType": "glob",
        "decision": "ask",
    }

    async with api_client as client:
        created = await client.post(
            "/api/v1/conversations/conv/tool-permission-rules",
            json=payload,
        )
        duplicate = await client.post(
            "/api/v1/conversations/conv/tool-permission-rules",
            json=payload,
        )
        listed = await client.get("/api/v1/conversations/conv/tool-permission-rules")

    assert created.status_code == 200
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "tool_permission_rule_exists"
    assert len(listed.json()["rules"]) == 1


async def test_approval_scopes_write_safe_audit_and_only_persistent_rules(
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    service = await create_conversation(local_store, "conv", tmp_path / "workspace")
    cases = [
        ("approved", "once", "read_file", "src/once.txt"),
        ("approved", "conversation", "write_file", "src/conversation.txt"),
        ("approved", "workspace", "edit_file", "src/workspace.txt"),
        ("denied", "once", "bash", "opaque"),
    ]
    for decision, scope, tool_name, subject in cases:
        run_id, approval_id = await request_approval(
            service, "conv", tool_name, subject
        )
        await service.resolve_approval(
            run_id,
            approval_id,
            ApprovalDecisionIn(
                decision=cast(Literal["approved", "denied"], decision),
                decisionScope=cast(Literal["once", "conversation", "workspace"], scope),
            ),
        )

    rules = local_store.read_items("agent/tool-permission-rules.json")
    assert [item["scope"] for item in rules] == ["conversation", "workspace"]
    assert all(item["created_from"] == "approval" for item in rules)
    audit = local_store.read_jsonl("agent/tool-audit.jsonl")
    approval_audit = [
        item for item in audit if item.get("record_type") == "approval_decision"
    ]
    assert [item["decision_scope"] for item in approval_audit] == [
        "once",
        "conversation",
        "workspace",
        "once",
    ]
    assert [item["status"] for item in approval_audit] == [
        "approved",
        "approved",
        "approved",
        "denied",
    ]
    forbidden = {"subject", "reason", "command", "workspace_path"}
    assert all(forbidden.isdisjoint(item) for item in approval_audit)
    assert approval_audit[-1]["relative_path"] is None


async def test_audit_http_filters_stable_cursor_and_errors(
    api_client: AsyncClient,
    local_store: LocalStore,
) -> None:
    await create_conversation(local_store, "conv-a")
    await create_conversation(local_store, "conv-b")
    await append_facts(
        local_store,
        audit_fact(audit_id="c", conversation_id="conv-a", created_at=30),
        audit_fact(
            audit_id="b",
            conversation_id="conv-a",
            created_at=20,
            relative_path="src/nested/item.txt",
            status="failed",
            mode="ask",
        ),
        audit_fact(audit_id="a", conversation_id="conv-a", created_at=20),
        audit_fact(audit_id="foreign", conversation_id="conv-b", created_at=40),
    )

    async with api_client as client:
        first = await client.get(
            "/api/v1/tool-audit-events",
            params={"conversationId": "conv-a", "limit": 2},
        )
        second = await client.get(
            "/api/v1/tool-audit-events",
            params={
                "conversationId": "conv-a",
                "limit": 2,
                "cursor": first.json()["nextCursor"],
            },
        )
        prefix = await client.get(
            "/api/v1/tool-audit-events",
            params={"relativePath": "src", "status": "failed", "mode": "ask"},
        )
        mismatched = await client.get(
            "/api/v1/tool-audit-events",
            params={"conversationId": "conv-b", "cursor": first.json()["nextCursor"]},
        )
        malformed = await client.get(
            "/api/v1/tool-audit-events", params={"cursor": "not-base64"}
        )
        missing = await client.get(
            "/api/v1/tool-audit-events", params={"conversationId": "missing"}
        )
        invalid_filter = await client.get(
            "/api/v1/tool-audit-events", params={"relativePath": "../outside"}
        )
        invalid_range = await client.get(
            "/api/v1/tool-audit-events", params={"createdFrom": 20, "createdTo": 10}
        )
        invalid_limit = await client.get(
            "/api/v1/tool-audit-events", params={"limit": 101}
        )
        invalid_type = await client.get(
            "/api/v1/tool-audit-events", params={"createdFrom": "later"}
        )

    assert first.status_code == 200
    assert [item["id"] for item in first.json()["items"]] == ["c", "b"]
    assert [item["id"] for item in second.json()["items"]] == ["a"]
    assert prefix.json()["items"][0]["id"] == "b"
    for response in (mismatched, malformed):
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_tool_audit_cursor"
    assert missing.status_code == 404
    assert missing.json()["code"] == "conversation_not_found"
    for response in (invalid_filter, invalid_range, invalid_limit):
        assert response.status_code == 400
        assert response.json()["code"] == "invalid_tool_audit_filter"
    assert invalid_type.status_code == 422


async def test_openapi_uses_minimal_aliases(api_client: AsyncClient) -> None:
    async with api_client as client:
        schema = (await client.get("/openapi.json")).json()

    rule = schema["components"]["schemas"]["ToolPermissionRuleOut"]["properties"]
    audit = schema["components"]["schemas"]["ToolAuditEventOut"]["properties"]
    assert "workspaceId" in rule
    assert "workspacePath" not in rule
    assert set(audit) == {
        "id",
        "recordType",
        "event",
        "runId",
        "conversationId",
        "workspaceId",
        "approvalId",
        "relativePath",
        "toolName",
        "decision",
        "decisionScope",
        "mode",
        "status",
        "errorCode",
        "byteCount",
        "contentSha256",
        "createdAt",
    }
    assert "/api/v1/tool-audit-events" in schema["paths"]


async def test_index_rebuild_legacy_tail_repair_duplicate_and_restart(
    local_store: LocalStore,
) -> None:
    legacy = audit_fact(audit_id="legacy", conversation_id="conv", created_at=10)
    legacy.pop("schema_version")
    duplicate = dict(legacy)
    valid_line = json.dumps(legacy, separators=(",", ":")).encode() + b"\n"
    duplicate_line = json.dumps(duplicate, separators=(",", ":")).encode() + b"\n"
    async with local_store.transaction():
        local_store.write_bytes(
            "agent/tool-audit.jsonl",
            valid_line + duplicate_line + b'{"partial":',
        )
        local_store.write_text("agent/tool-audit-index.json", "invalid")

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    service = AgentRuntimeService(restarted)
    result = await service.list_tool_audit_events(
        conversation_id=None,
        tool_name=None,
        relative_path=None,
        status=None,
        mode=None,
        created_from=None,
        created_to=None,
        cursor=None,
        limit=50,
    )

    assert [item.id for item in result.items] == ["legacy"]
    assert result.items[0].record_type == "tool_execution"
    assert list(restarted.path("repair").glob("*.bad.jsonl"))
    index = restarted.read_json("agent/tool-audit-index.json")
    assert index["source"]["eventCount"] == 1


async def test_archive_rotation_remains_queryable(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(runtime_module, "TOOL_AUDIT_ARCHIVE_LINES", 2)
    await append_facts(
        local_store,
        audit_fact(audit_id="one", conversation_id="conv", created_at=1),
    )
    await append_facts(
        local_store,
        audit_fact(audit_id="two", conversation_id="conv", created_at=2),
    )

    archives = list(local_store.path("agent/tool-audit-archive").glob("*.jsonl.gz"))
    assert len(archives) == 1
    assert local_store.read_bytes("agent/tool-audit.jsonl") == b""

    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    restarted.delete("agent/tool-audit-index.json")
    result = await AgentRuntimeService(restarted).list_tool_audit_events(
        conversation_id=None,
        tool_name=None,
        relative_path=None,
        status=None,
        mode=None,
        created_from=None,
        created_to=None,
        cursor=None,
        limit=50,
    )
    assert [item.id for item in result.items] == ["two", "one"]


async def test_audit_fact_and_index_share_transaction_journal(
    local_store: LocalStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    targets: set[str] = set()

    def fail_before_commit(transaction_dir: Path) -> None:
        journal = json.loads(
            (transaction_dir / "journal.json").read_text(encoding="utf-8")
        )
        targets.update(item["target"] for item in journal["entries"])
        raise OSError("模拟审计事务提交前中断")

    with monkeypatch.context() as context:
        context.setattr(local_store, "_mark_transaction_committed", fail_before_commit)
        with pytest.raises(StoreTransactionCommitError) as captured:
            await append_facts(
                local_store,
                audit_fact(
                    audit_id="interrupted", conversation_id="conv", created_at=1
                ),
            )
        assert captured.value.committed is False

    assert {
        "agent/tool-audit.jsonl",
        "agent/tool-audit-index.json",
    }.issubset(targets)
    restarted = LocalStore(local_store.data_dir)
    await restarted.initialize()
    assert restarted.read_jsonl("agent/tool-audit.jsonl") == []
    assert list(restarted.path(".transactions").iterdir()) == []


async def test_corrupt_archive_returns_stable_unavailable_error(
    local_store: LocalStore,
) -> None:
    async with local_store.transaction():
        local_store.write_bytes(
            "agent/tool-audit-archive/1-2.jsonl.gz",
            b"invalid-gzip",
        )
        local_store.write_text("agent/tool-audit-index.json", "invalid")

    with pytest.raises(ApiError) as raised:
        await AgentRuntimeService(local_store).list_tool_audit_events(
            conversation_id=None,
            tool_name=None,
            relative_path=None,
            status=None,
            mode=None,
            created_from=None,
            created_to=None,
            cursor=None,
            limit=50,
        )
    assert raised.value.status_code == 503
    assert raised.value.code == "tool_audit_unavailable"
