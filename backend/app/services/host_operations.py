from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Literal
from uuid import UUID

from pydantic import ValidationError

from app.errors import ApiError
from app.schemas.agent_loop import ReadinessRequested
from app.schemas.agent_operations import AgentOperationOut, AgentOperationPrivateIn
from app.services.agent_operations import AgentOperationService
from app.services.agent_readiness import (
    MAX_CANDIDATE_BYTES,
    AgentReadiness,
    parse_loop,
    protocol_error,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.extension_installer import ExtensionInstallService
from app.services.extension_snapshot import ExtensionSnapshotService
from app.services.mcp import McpService
from app.sse import iter_sse_events
from app.store import LocalStore


def operation_status_payload(operation: AgentOperationOut) -> dict[str, object]:
    return {
        "kind": "agent_operation_status",
        "operation": operation.model_dump(mode="json", by_alias=True),
        "eventCursor": operation.updated_at,
    }


def _legacy_extension_payload(payload: dict[str, object]) -> dict[str, object]:
    operation_type = str(payload.get("operationType") or "")
    raw = payload.get("payload")
    args = dict(raw) if isinstance(raw, dict) else {}
    base: dict[str, object] = {
        "kind": "extension_install_requested",
        "schemaVersion": 1,
        "runId": payload.get("runId"),
        "conversationId": payload.get("conversationId"),
        "toolCallId": payload.get("toolCallId"),
    }
    if operation_type in {"skill_install_local", "skill_install_url"}:
        field_name = "path" if operation_type == "skill_install_local" else "url"
        return {
            **base,
            "extensionType": "skill",
            "sourceType": "local" if field_name == "path" else "url",
            field_name: args.get(field_name),
            "enabled": args.get("enabled", True),
        }
    if operation_type == "mcp_register":
        return {
            **base,
            "extensionType": "mcp",
            "registration": {
                "name": args.get("name"),
                "slug": args.get("slug"),
                "transport": args.get("transport"),
                "enabled": False,
                "stdio": args.get("stdio"),
                "http": args.get("http"),
                "secretValues": [],
            },
        }
    raise ApiError(
        400,
        "host_operation_unsupported",
        "当前宿主事务类型尚未注册执行器。",
    )


async def iter_ai_events_with_host_operations(
    initial_stream: AsyncIterator[bytes],
    *,
    ai_client: AiServiceClient,
    store: LocalStore,
    mcp_service: McpService,
    selected_skill_ids: list[str],
    readiness: AgentReadiness | None = None,
    manual_resume: bool = False,
) -> AsyncIterator[tuple[str, dict[str, object]]]:
    current_stream = initial_stream
    turns = 0
    while True:
        turns += 1
        if turns > 65:
            raise protocol_error()
        resume_run_id: UUID | None = None
        requested: ReadinessRequested | None = None
        waiting_done: dict[str, object] | None = None
        checkpoint: str | None = None
        candidate_done: dict[str, object] | None = None
        candidate = bytearray()
        terminal = False
        ticket = await readiness.ticket() if readiness is not None else None
        expect_final = bool(ticket and ticket["decision"]["decision"] == "ready")
        async for event, payload in iter_sse_events(current_stream):
            if terminal:
                continue
            if readiness is not None:
                readiness.scope(payload)
            kind = payload.get("kind") if event == "message" else None
            if (
                payload.get("kind") == "_agent_readiness_requested"
                and event != "message"
            ):
                raise protocol_error()
            if kind == "_agent_readiness_requested":
                if (
                    readiness is None
                    or requested is not None
                    or resume_run_id is not None
                ):
                    raise protocol_error()
                try:
                    requested = ReadinessRequested.model_validate(payload)
                except ValidationError:
                    raise protocol_error() from None
                continue
            if event == "delta" and "checkpointId" in payload:
                value = payload.get("checkpointId")
                delta = payload.get("delta")
                if (
                    readiness is None
                    or payload.get("runId") != readiness.run_id
                    or not isinstance(value, str)
                    or (checkpoint is not None and value != checkpoint)
                    or not isinstance(delta, str)
                ):
                    raise protocol_error()
                checkpoint = value
                chunk = delta.encode("utf-8")
                if len(candidate) + len(chunk) > MAX_CANDIDATE_BYTES:
                    raise protocol_error()
                candidate.extend(chunk)
                continue
            if event == "delta" and expect_final and checkpoint is None:
                continue
            if kind == "agent_loop_state":
                if readiness is None:
                    raise protocol_error()
                loop = parse_loop(payload.get("loop"))
                if loop.phase == "terminal":
                    continue
                safe_loop = await readiness.observe_loop(payload)
                if safe_loop is not None and not (
                    loop.checkpoint_id is not None
                    and loop.phase in {"waiting_host", "waiting_input"}
                ):
                    yield event, safe_loop
                continue
            if (
                kind in {"run_status", "agent_run_status"}
                and payload.get("status") == "completed"
            ):
                continue
            if requested is not None:
                if event != "done" or waiting_done is not None:
                    raise protocol_error()
                waiting_done = payload
                terminal = True
                continue
            if checkpoint is not None:
                if event != "done" or readiness is None:
                    raise protocol_error()
                candidate_done = payload
                terminal = True
                continue
            if (
                resume_run_id is not None
                and event == "done"
                and payload.get("status") == "waiting_host"
            ):
                terminal = True
                continue
            if event == "done" and readiness is not None:
                if "loop" in payload and payload["loop"] is not None:
                    summary = parse_loop(payload["loop"])
                    if (
                        payload.get("status") == "completed"
                        and summary.checkpoint_id is not None
                    ):
                        raise protocol_error()
                    payload = {
                        **payload,
                        "loop": summary.model_dump(mode="json", by_alias=True),
                    }
                    phase_by_status = {
                        "waiting_host": {"waiting_host", "waiting_input"},
                        "waiting_approval": {"waiting_approval"},
                        "completed": {"terminal"},
                        "plan_ready": {"terminal"},
                        "failed": {"terminal"},
                        "cancelled": {"terminal"},
                        "interrupted": {"terminal"},
                    }
                    status = str(payload.get("status"))
                    if summary.phase not in phase_by_status.get(status, set()):
                        raise protocol_error()
                    outcomes = {
                        "completed": {"completed"},
                        "plan_ready": {"completed"},
                        "failed": {"failed", "blocked", "budget_exhausted"},
                        "cancelled": {"cancelled"},
                        "interrupted": {"interrupted"},
                    }
                    if status in outcomes and summary.outcome not in outcomes[status]:
                        raise protocol_error()
                    await readiness.observe_loop(payload)
                if payload.get("status") in {"completed", "plan_ready"}:
                    await readiness.check_direct_completion(
                        commit=payload["status"] == "completed"
                    )
                if (
                    manual_resume
                    and turns == 1
                    and ticket
                    and ticket["decision"]["decision"] == "wait"
                    and not ticket["source_pending"]
                    and payload.get("status") == "waiting_host"
                    and isinstance(payload.get("loop"), dict)
                    and payload["loop"].get("checkpointId") == ticket["checkpoint_id"]
                    and payload["loop"].get("revision")
                    == ticket["decision"]["localRevision"] + 1
                ):
                    resume_run_id = UUID(readiness.run_id)
                    terminal = True
                    continue
                terminal = True
            elif event in {"error", "abort"}:
                terminal = True
            if event != "message" or payload.get("kind") != "host_operation_requested":
                yield event, payload
                continue

            try:
                operation_id = UUID(str(payload.get("operationId")))
                run_id = UUID(str(payload.get("runId")))
            except ValueError as error:
                raise ApiError(
                    502,
                    "host_operation_invalid",
                    "AI 编排服务返回了无效的宿主事务。",
                ) from error
            conversation_id = str(payload.get("conversationId") or "")
            tool_call_id = str(payload.get("toolCallId") or "")
            operation_type = str(payload.get("operationType") or "")
            idempotency_key = str(payload.get("idempotencyKey") or "")
            if not conversation_id or not tool_call_id or not idempotency_key:
                raise ApiError(
                    502,
                    "host_operation_invalid",
                    "AI 编排服务返回了不完整的宿主事务。",
                )

            service = AgentOperationService(store)
            private_payload = payload.get("payload")
            operation, claimed = await service.claim(
                AgentOperationPrivateIn(
                    operationId=operation_id,
                    idempotencyKey=idempotency_key,
                    operationType=operation_type,
                    runId=run_id,
                    conversationId=conversation_id,
                    toolCallId=tool_call_id,
                    payload=(
                        dict(private_payload)
                        if isinstance(private_payload, dict)
                        else {}
                    ),
                )
            )
            yield "message", operation_status_payload(operation)
            if not claimed:
                saved = await service.load_resolution(operation_id)
                if saved is None:
                    interrupted = await service.transition(
                        operation_id,
                        "interrupted",
                        error_code="host_operation_replay_unresolved",
                        public_summary=(
                            "检测到重复宿主事务，但缺少可安全重放的结果；"
                            "已阻止再次执行。"
                        ),
                        requires_user_action=True,
                    )
                    yield "message", operation_status_payload(interrupted)
                    resume_run_id = run_id
                    await ai_client.resolve_host_operation(
                        run_id=str(run_id),
                        operation_id=str(operation_id),
                        tool_call_id=tool_call_id,
                        status="interrupted",
                        result={
                            "ok": False,
                            "status": "interrupted",
                            "message": interrupted.public_summary,
                        },
                        error_code="host_operation_replay_unresolved",
                        extensions=None,
                    )
                    continue
                saved_status = str(saved.get("status") or "failed")
                raw_saved_result = saved.get("result")
                saved_result = (
                    dict(raw_saved_result)
                    if isinstance(raw_saved_result, dict)
                    else {
                        "ok": False,
                        "status": "failed",
                        "message": "宿主事务保存的结果无效。",
                    }
                )
                saved_error_code = (
                    str(saved["errorCode"])
                    if isinstance(saved.get("errorCode"), str)
                    else None
                )
                try:
                    replay_snapshot = await ExtensionSnapshotService(
                        store,
                        mcp_service,
                    ).build_snapshot(
                        conversation_id=conversation_id,
                        selected_skill_ids=selected_skill_ids,
                    )
                    replay_extensions = replay_snapshot.model_dump(
                        mode="json",
                        by_alias=True,
                    )
                except ApiError:
                    replay_extensions = None
                await ai_client.resolve_host_operation(
                    run_id=str(run_id),
                    operation_id=str(operation_id),
                    tool_call_id=tool_call_id,
                    status=saved_status,
                    result=saved_result,
                    error_code=saved_error_code,
                    extensions=replay_extensions,
                )
                if operation.status == "interrupted" and (
                    saved_status == "succeeded" or saved_status == "failed"
                ):
                    operation = await service.transition(
                        operation_id,
                        "succeeded" if saved_status == "succeeded" else "failed",
                        error_code=saved_error_code,
                        public_summary=str(
                            saved_result.get("message") or operation.public_summary
                        ),
                        requires_user_action=False,
                    )
                    yield "message", operation_status_payload(operation)
                resume_run_id = run_id
                continue

            operation = await service.transition(operation_id, "running")
            yield "message", operation_status_payload(operation)

            forwarded = await ExtensionInstallService(
                store,
                mcp_service,
            ).handle_ai_request(
                _legacy_extension_payload(payload),
                default_run_id=run_id,
                default_conversation_id=conversation_id,
            )
            terminal_payload = next(
                (
                    value
                    for forwarded_event, value in reversed(forwarded)
                    if forwarded_event == "message"
                    and value.get("kind")
                    in {"extension_install_succeeded", "extension_install_failed"}
                ),
                None,
            )
            if terminal_payload is None:
                terminal_payload = {
                    "kind": "extension_install_failed",
                    "code": "extension_install_failed",
                    "message": "宿主事务没有返回有效结果。",
                }
            succeeded = terminal_payload.get("kind") == "extension_install_succeeded"
            public_message = str(
                terminal_payload.get("message")
                or ("宿主事务已完成。" if succeeded else "宿主事务执行失败。")
            )
            error_code = (
                None
                if succeeded
                else str(terminal_payload.get("code") or "host_operation_failed")
            )
            for forwarded_event, forwarded_payload in forwarded:
                if forwarded_payload.get("kind") == "extension_install_started":
                    yield forwarded_event, forwarded_payload

            result: dict[str, object] = {
                "ok": succeeded,
                "status": "succeeded" if succeeded else "failed",
                "message": public_message,
            }
            if not succeeded:
                result["retryable"] = terminal_payload.get("retryable") is True
            for key in ("skill", "mcpServer"):
                if isinstance(terminal_payload.get(key), dict):
                    result[key] = terminal_payload[key]
            result_status: Literal["succeeded", "failed"] = (
                "succeeded" if succeeded else "failed"
            )
            await service.save_resolution(
                operation_id,
                status=result_status,
                result=result,
                error_code=error_code,
            )
            try:
                snapshot = await ExtensionSnapshotService(
                    store,
                    mcp_service,
                ).build_snapshot(
                    conversation_id=conversation_id,
                    selected_skill_ids=selected_skill_ids,
                )
                extensions = snapshot.model_dump(mode="json", by_alias=True)
            except ApiError:
                extensions = None
            try:
                await ai_client.resolve_host_operation(
                    run_id=str(run_id),
                    operation_id=str(operation_id),
                    tool_call_id=tool_call_id,
                    status=result_status,
                    result=result,
                    error_code=error_code,
                    extensions=extensions,
                )
            except AiServiceError:
                interrupted = await service.transition(
                    operation_id,
                    "interrupted",
                    error_code="host_operation_resolution_failed",
                    public_summary=(
                        "宿主事务已执行，但结果回灌失败；已阻止重复执行，"
                        "请使用恢复入口重试结果投递。"
                    ),
                    requires_user_action=True,
                )
                yield "message", operation_status_payload(interrupted)
                raise
            operation = await service.transition(
                operation_id,
                result_status,
                error_code=error_code,
                public_summary=public_message,
                requires_user_action=False,
            )
            for forwarded_event, forwarded_payload in forwarded:
                if forwarded_payload.get("kind") != "extension_install_started":
                    yield forwarded_event, forwarded_payload
            yield "message", operation_status_payload(operation)
            resume_run_id = run_id
        if candidate_done is not None:
            assert readiness is not None and checkpoint is not None
            # 耗尽内层流后 AI 已释放推进占用；持久提交退出后才发送确认。
            committed = await readiness.commit(checkpoint, candidate_done)
            if committed is None:
                if (await readiness.ticket() or {}).get("committed") is not True:
                    yield "done", await readiness.waiting("agent_completion_conflict")
            else:
                done, confirmation = committed
                await readiness.confirm_commit(ai_client, checkpoint, confirmation)
                yield "delta", {
                    "delta": candidate.decode("utf-8"),
                    "checkpointId": checkpoint,
                    "runId": readiness.run_id,
                }
                yield "done", done
            return
        if requested is not None:
            if readiness is None or waiting_done is None:
                raise protocol_error()
            decision = await readiness.prepare(requested, waiting_done)
            resolved = await readiness.resolve(ai_client)
            if not resolved or decision.decision == "wait":
                if not resolved:
                    yield "message", {
                        "kind": "agent_thinking",
                        "runId": readiness.run_id,
                        "content": "完成复核暂未确认，请稍后恢复同一运行。",
                    }
                yield "done", await readiness.waiting(
                    "agent_completion_conflict" if not resolved else None
                )
                return
            resume_run_id = requested.run_id
        elif checkpoint is not None and not terminal and readiness is not None:
            yield "done", await readiness.waiting("agent_completion_conflict")
            return
        if resume_run_id is None:
            if readiness is not None and not terminal:
                raise ApiError(409, "agent_run_interrupted", "AI 运行流未确认终态。")
            return
        current_stream = ai_client.resume_agent_run_stream(str(resume_run_id))
