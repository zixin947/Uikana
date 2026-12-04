"""用同一宿主事务管理互相隔离的子任务与并行运行。"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated, Any, Literal, cast
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.errors import ApiError
from app.schemas.agent_operations import (
    AgentOperationOut,
    AgentOperationPrivateIn,
    AgentOperationStatus,
)
from app.services.agent_operations import AgentOperationService
from app.services.agent_readiness import AgentReadiness, parse_loop, protocol_error
from app.services.agent_runtime import (
    RUNS_INDEX,
    AgentRuntimeService,
    mark_run_terminal_in_store,
)
from app.services.ai_client import AiServiceClient, AiServiceError
from app.services.keychain import KeychainError
from app.services.run_inputs import RunInputs
from app.services.settings import SettingsService
from app.services.team_projects import verify_project
from app.services.team_sessions import path as session_path
from app.services.team_sessions import require_session
from app.services.turn_anchors import workspace_identity
from app.sse import iter_sse_events
from app.store import JsonObject, LocalStore, now_ms


class Delegation(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)

    task: str = Field(min_length=1, max_length=2048, repr=False)
    relativePaths: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        min_length=1,
        max_length=16,
        repr=False,
    )


class TeamDelegation(Delegation):
    profileId: str = Field(default="researcher", pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    writePaths: list[str] = Field(default_factory=list, max_length=4)
    projectId: str | None = Field(default=None, min_length=1, max_length=160)
    continueSessionId: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class TeamPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)
    tasks: list[TeamDelegation] = Field(min_length=1, max_length=4)


class Allowance(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    modelCalls: int = Field(ge=1, le=6)
    workSteps: int = Field(ge=0, le=8)
    waitMs: int = Field(ge=1, le=60000)
    activeMs: int = Field(ge=1, le=60000)


MAX_TEAM_DEPTH = 3


def _conflict() -> ApiError:
    return ApiError(409, "agent_subtask_conflict", "子任务与当前回合的授权或状态不符。")


async def _claim(
    store: LocalStore,
    request: AgentOperationPrivateIn,
    tasks: list[Delegation],
    models: list[str] | None,
    limits: Allowance,
    deadline: int,
) -> tuple[AgentOperationOut, list[JsonObject], bool]:
    parent_id = str(request.run_id)
    call = hashlib.sha256(request.tool_call_id.encode()).hexdigest()
    payload_hash = hashlib.sha256(
        json.dumps(
            [[task.model_dump() for task in tasks], models],
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    operations = AgentOperationService(store)
    runtime = AgentRuntimeService(store)
    async with store.transaction():
        rows = store.read_items(RUNS_INDEX)
        parent = next((row for row in rows if row["id"] == parent_id), None)
        if (
            not parent
            or parent["conversation_id"] != request.conversation_id
            or not (
                parent.get("team_mode")
                if models is not None
                else parent.get("read_only_subtasks")
            )
            or parent.get("finished_at") is not None
            or not parent.get("runtime_instance_id")
            or not parent.get("runtime_epoch")
        ):
            raise _conflict()
        depth = parent.get("subtask_depth", 0) + 1
        if depth > MAX_TEAM_DEPTH or (
            depth > 1 and (models is None or not parent.get("team_tree"))
        ):
            raise _conflict()
        if depth > 1 and (
            deadline > parent["subtask_deadline"]
            or any(
                not isinstance(task, TeamDelegation)
                or not set(task.relativePaths) <= set(parent["subtask_paths"])
                or not set(task.writePaths) <= set(parent["subtask_write_paths"])
                for task in tasks
            )
        ):
            raise _conflict()
        existing = [
            row
            for row in rows
            if row.get("parent_run_id") == parent_id and row.get("subtask_call") == call
        ]
        if existing:
            if len(existing) != len(tasks) or any(
                row["subtask_payload"] != payload_hash
                or row["operation_id"] != str(request.operation_id)
                or row["subtask_limits"] != limits.model_dump()
                or row["subtask_deadline"] != deadline
                for row in existing
            ):
                raise _conflict()
            saved_operation = operations._find(
                operations._records(), request.operation_id
            )
            return operations._public(saved_operation), existing, False
        if parent.get("current_tool_call_hash") != call or any(
            row.get("parent_run_id") == parent_id and row.get("finished_at") is None
            for row in rows
        ):
            raise _conflict()
        workspace = runtime._require_conversation(request.conversation_id)
        root_id = parent.get("root_run_id", parent_id)
        root = next((row for row in rows if row["id"] == root_id), None)
        identity = workspace_identity(parent.get("workspace_path"))
        timestamp = now_ms()
        if (
            not identity
            or not root
            or root.get("finished_at") is not None
            or workspace.get("workspace_path") != root.get("workspace_path")
            or workspace.get("tool_approval_mode", "ask") != root["tool_approval_mode"]
            or not timestamp < deadline <= timestamp + 60000
        ):
            raise _conflict()
        targets = {grant["projectId"]: grant for grant in root.get("team_projects", [])}
        session_ids = set()
        scopes: list[tuple[JsonObject | None, str | None]] = []
        for task in tasks:
            grant = parent.get("team_target")
            session_id = None
            if isinstance(task, TeamDelegation):
                if task.projectId is not None:
                    if depth != 1 or not parent.get("team_tree"):
                        raise _conflict()
                    grant = targets.get(task.projectId)
                    if grant is None:
                        raise _conflict()
                if task.writePaths and (
                    parent.get("team_mode") != "write"
                    or not set(task.writePaths) <= set(task.relativePaths)
                ):
                    raise _conflict()
                if parent.get("team_tree"):
                    session_id = str(uuid4())
                if task.continueSessionId:
                    if session_id is None:
                        raise _conflict()
                    session_id = str(UUID(task.continueSessionId))
                    previous = require_session(
                        store, session_id, request.conversation_id
                    )
                    if (
                        previous["profile"] != task.profileId
                        or previous["project_id"]
                        != (grant["projectId"] if grant else None)
                        or previous["workspace_identity"]
                        != (grant["workspaceIdentity"] if grant else identity)
                        or set(previous["paths"]) != set(task.relativePaths)
                        or set(previous["write_paths"]) != set(task.writePaths)
                        or session_id in session_ids
                        or any(
                            row.get("team_session_id") == session_id
                            and row.get("finished_at") is None
                            for row in rows
                        )
                    ):
                        raise _conflict()
                    session_ids.add(session_id)
            if grant:
                verify_project(store, grant)
            scopes.append((grant, session_id))
        if requested := root.get("continue_subtask_id"):
            if depth == 1 and not root.get("team_continuation_started"):
                if len(tasks) != 1 or requested not in session_ids:
                    raise _conflict()
                root["team_continuation_started"] = True
        child_ids = [str(uuid4()) for _ in tasks]
        operation, claimed = operations.claim_in_transaction(
            request,
            child_id=child_ids[0] if models is None else None,
            team_ids=child_ids if models is not None else None,
        )
        if not claimed:
            raise _conflict()
        common: JsonObject = {
            "parent_run_id": parent_id,
            "subtask_depth": depth,
            "root_run_id": parent.get("root_run_id", parent_id),
            "conversation_id": request.conversation_id,
            "workspace_path": parent["workspace_path"],
            "workspace_platform": parent["workspace_platform"],
            "workspace_identity": identity,
            "tool_approval_mode": parent["tool_approval_mode"],
            "model": parent["model"],
            "parent_model": parent.get("parent_model", parent["model"]),
            "runtime_instance_id": parent["runtime_instance_id"],
            "runtime_epoch": parent["runtime_epoch"],
            "status": "running",
            "finished_at": None,
            "created_at": timestamp,
            "updated_at": timestamp,
            "started_at": timestamp,
            "operation_id": str(operation.id),
            "subtask_call": call,
            "subtask_payload": payload_hash,
            "subtask_limits": limits.model_dump(),
            "subtask_deadline": deadline,
        }
        if models is not None and parent.get("team_tree"):
            common.update(
                team_tree=True,
                team_mode=parent["team_mode"],
                input_protocol=1,
            )
        parent.update(status="waiting_host", updated_at=timestamp)
        children = []
        for slot, (child_id, task, scope) in enumerate(
            zip(child_ids, tasks, scopes, strict=True)
        ):
            child = {**common, "id": child_id}
            grant, session_id = scope
            if grant:
                child.update(
                    workspace_path=grant["workspacePath"],
                    workspace_identity=grant["workspaceIdentity"],
                    team_target=grant,
                )
            if models is not None and isinstance(task, TeamDelegation):
                child.update(
                    model=models[slot],
                    team_slot=slot,
                    subtask_profile=task.profileId,
                    subtask_writable=bool(task.writePaths),
                    subtask_paths=task.relativePaths,
                    subtask_write_paths=task.writePaths,
                )
                if session_id:
                    child["team_session_id"] = session_id
                    child["team_session_continuation"] = bool(task.continueSessionId)
            children.append(child)
            runtime._append_run_event(child)
        rows.extend(children)
        store.write_items(RUNS_INDEX, rows)
        return operation, children, True


async def _run_child(
    store: LocalStore,
    client: AiServiceClient,
    settings_service: SettingsService,
    child: JsonObject,
    delegation: Delegation,
    progress: asyncio.Queue[JsonObject],
) -> JsonObject:
    from app.services.host_operations import iter_ai_events_with_host_operations

    child_id, parent_id = child["id"], child["parent_run_id"]
    conversation = child["conversation_id"]
    reserved = child["subtask_limits"]
    started = now_ms()
    usage = reserved.copy()
    text = bytearray()
    key = None
    status: Literal["completed", "failed", "cancelled", "interrupted"] = "interrupted"
    acknowledgement = False
    readback = AgentReadiness(store, child_id, conversation)
    runtime = AgentRuntimeService(store)
    inputs = RunInputs(store, child_id) if child.get("input_protocol") == 1 else None
    public_metadata = {
        "parentRunId": parent_id,
        "rootRunId": child["root_run_id"],
        "inputEnabled": inputs is not None,
    }
    if child.get("subtask_profile"):
        public_metadata.update(
            subtaskProfile=child["subtask_profile"],
            subtaskWritable=child["subtask_writable"],
        )
    if grant := child.get("team_target"):
        public_metadata.update(
            teamProjectId=grant["projectId"], teamProjectTitle=grant["title"]
        )
    history: list[JsonObject] = []
    try:
        async with asyncio.timeout(
            max(0, (child["subtask_deadline"] - now_ms()) / 1000)
        ):
            settings, key = await asyncio.gather(
                settings_service.load_file(), settings_service.get_api_key()
            )
            if (
                not key
                or settings.model != child["parent_model"]
                or child["workspace_identity"]
                != workspace_identity(child["workspace_path"])
            ):
                raise _conflict()
            async with store.transaction():
                if grant:
                    verify_project(store, grant)
                if child.get("team_session_continuation"):
                    history = require_session(
                        store, child["team_session_id"], conversation
                    )["messages"]
            payload = {
                "conversationId": conversation,
                "runId": child_id,
                "messages": [*history, {"role": "user", "content": delegation.task}],
                "apiKey": key,
                "baseUrl": settings.base_url,
                "model": child["model"],
                "temperature": settings.temperature,
                "workspacePath": child["workspace_path"],
                "workspacePlatform": child["workspace_platform"],
                "toolApprovalMode": child["tool_approval_mode"],
                "permissionRules": await runtime.runtime_permission_rules(conversation),
                **({"teamTree": True} if child.get("team_tree") else {}),
                **({"teamTarget": grant} if grant else {}),
                "subtask": {
                    "parentRunId": parent_id,
                    "operationId": child["operation_id"],
                    "depth": child["subtask_depth"],
                    "relativePaths": delegation.relativePaths,
                    "limits": reserved,
                    "deadlineAt": child["subtask_deadline"],
                    **(
                        {"sessionId": child["team_session_id"]}
                        if child.get("team_session_id")
                        else {}
                    ),
                    **(
                        {"teamSlot": child["team_slot"]} if "team_slot" in child else {}
                    ),
                },
            }
            terminal = None
            async with aclosing(
                client.stream_chat(payload, harness_inputs=True)
                if inputs
                else client.stream_chat(payload)
            ) as stream:
                events = (
                    iter_ai_events_with_host_operations(
                        stream,
                        ai_client=client,
                        store=store,
                        mcp_service=None,
                        selected_skill_ids=[],
                        settings_service=settings_service,
                        readiness=readback,
                        inputs=inputs,
                        child_run=child,
                    )
                    if inputs
                    else iter_sse_events(stream)
                )
                async for event, event_data in events:
                    kind = event_data.get("kind")
                    if inputs and kind == "agent_operation_status":
                        await progress.put(event_data)
                        continue
                    if inputs and "parentRunId" in event_data:
                        await progress.put(event_data)
                        continue
                    readback.scope(event_data)
                    if terminal is not None:
                        raise protocol_error()
                    if kind == "assistant_start":
                        acknowledgement = (
                            event_data.get("runtimeInstanceId"),
                            event_data.get("runtimeEpoch"),
                        ) == (child["runtime_instance_id"], child["runtime_epoch"])
                        if not acknowledgement:
                            raise protocol_error()
                    elif event == "message" and kind == "agent_loop_state":
                        if not acknowledgement:
                            raise protocol_error()
                        view = (
                            event_data
                            if inputs
                            else await readback.observe_loop(event_data)
                        )
                        if view is not None:
                            await progress.put({**view, **public_metadata})
                    elif inputs and kind == "agent_input_status":
                        await progress.put({**event_data, **public_metadata})
                    elif event == "delta":
                        delta = event_data.get("delta")
                        if not acknowledgement or not isinstance(delta, str):
                            raise protocol_error()
                        text.extend(delta.encode())
                        if len(text) > 32768:
                            raise protocol_error()
                    elif event == "done":
                        terminal = event_data
                    elif event in {"error", "abort"}:
                        break
                    elif (
                        kind == "tool_call_done"
                        and event_data.get("toolName") != "read_file"
                        and not (
                            child.get("subtask_writable")
                            and event_data.get("toolName") == "write_file"
                        )
                        and not (
                            inputs and event_data.get("toolName") == "delegate_tasks"
                        )
                    ):
                        raise protocol_error()
            if acknowledgement and terminal is not None:
                loop = parse_loop(terminal.get("loop"))
                values = loop.model_dump(by_alias=True)
                if any(values[k] > reserved[k] for k in reserved):
                    raise protocol_error()
                usage = {k: values[k] for k in reserved}
                if (
                    terminal.get("status") == "completed"
                    and loop.outcome == "completed"
                ):
                    status = "completed"
                elif terminal.get("status") == "failed" and loop.phase == "terminal":
                    status = "failed"
                else:
                    raise protocol_error()
                await readback.observe_loop(terminal)
    except asyncio.CancelledError:
        status = "cancelled"
    except (ApiError, AiServiceError, TimeoutError, KeychainError, ValueError):
        status = "interrupted"
    if inputs and status in {"cancelled", "interrupted"}:
        try:
            async with asyncio.timeout(2):
                await client.cancel_agent_run(
                    child_id,
                    {
                        "conversationId": conversation,
                        "runtimeInstanceId": child["runtime_instance_id"],
                        "runtimeEpoch": child["runtime_epoch"],
                    },
                )
        except (AiServiceError, TimeoutError):
            pass
    clean_text = text.decode().replace(key, "[已隐藏]") if key else ""
    session_id = await _finish_child(
        store, child, status, history, delegation.task, clean_text, key
    )
    async with store.transaction():
        saved_run = runtime._require_run(UUID(child_id))
    if saved_run.get("loop") and status not in {"cancelled", "interrupted"}:
        await progress.put(
            {
                "kind": "agent_loop_state",
                "runId": child_id,
                "conversationId": conversation,
                "loop": saved_run["loop"],
                **public_metadata,
                **({"teamSessionId": session_id} if session_id else {}),
            }
        )
    usage["waitMs"] = min(reserved["waitMs"], max(usage["waitMs"], now_ms() - started))
    return {
        "childRunId": child_id,
        "status": "succeeded" if status == "completed" else status,
        "summary": (
            clean_text[:2048]
            if status == "completed" and key
            else "子任务未提交可用的分析结果。"
        ),
        "evidenceIds": [],
        "usage": usage,
        **({"sessionId": session_id} if session_id else {}),
    }


async def _finish_child(
    store: LocalStore,
    child: JsonObject,
    status: str,
    history: list[JsonObject],
    task: str,
    text: str,
    key: str | None,
) -> str | None:
    runtime = AgentRuntimeService(store)
    run_id = UUID(child["id"])
    session_id: str | None = child.get("team_session_id")
    async with store.transaction():
        row = runtime._require_run(run_id)
        operations = AgentOperationService(store)
        open_operation = any(
            op["runId"] == child["id"] and op.get("finishedAt") is None
            for op in operations._records()
        )
        if row.get("finished_at") is not None or (
            status == "completed" and open_operation
        ):
            raise _conflict()
        runtime._finish_run(run_id, status, completion_verified=status == "completed")
        journal = (
            RunInputs(store, child["id"]).journal(child)
            if child.get("input_protocol") == 1
            else None
        )
        if journal is not None:
            journal.settle_terminal()
        if session_id is None or status != "completed" or not key or journal is None:
            return None
        consumed = [
            journal.private_texts[str(receipt.input_id)]
            for receipt in journal.receipts.values()
            if receipt.state == "consumed"
            and str(receipt.input_id) in journal.private_texts
        ]
        user_text = "\n".join([task, *consumed]).replace(key, "[已隐藏]")
        store.write_json(
            session_path(session_id),
            {
                "conversation_id": child["conversation_id"],
                "workspace_identity": child["workspace_identity"],
                "project_id": (child.get("team_target") or {}).get("projectId"),
                "profile": child["subtask_profile"],
                "paths": child["subtask_paths"],
                "write_paths": child["subtask_write_paths"],
                "last_run_id": child["id"],
                "messages": [
                    *history[-6:],
                    {
                        "role": "user",
                        "content": user_text[:2048] + user_text[2048:][-6144:],
                    },
                    {"role": "assistant", "content": text[:8192]},
                ],
            },
        )
        return session_id


async def run_subtask(
    store: LocalStore,
    client: AiServiceClient,
    settings: SettingsService,
    operation_request: AgentOperationPrivateIn,
    private_event: JsonObject,
) -> AsyncGenerator[tuple[str, JsonObject], None]:
    from app.services.host_operations import operation_status_payload

    grouped = operation_request.operation_type == "delegate_tasks"
    models = None
    try:
        if grouped:
            tasks: list[Delegation] = list(
                TeamPayload.model_validate(operation_request.payload).tasks
            )
            models = private_event.get("teamModels")
            if (
                not isinstance(models, list)
                or len(models) != len(tasks)
                or any(
                    not isinstance(model, str) or not model.strip() or len(model) > 160
                    for model in models
                )
            ):
                raise ValueError
        else:
            tasks = [Delegation.model_validate(operation_request.payload)]
        allowance = Allowance.model_validate(private_event.get("subtaskLimits"))
        deadline = private_event["subtaskDeadlineAt"]
        if (
            type(deadline) is not int
            or (not grouped and (allowance.modelCalls > 2 or allowance.workSteps > 4))
            or any(not task.task.strip() for task in tasks)
            or any(
                "\\" in path
                or any(ord(c) < 32 for c in path)
                or any(bit in {"", ".", ".."} for bit in path.split("/"))
                for task in tasks
                for path in task.relativePaths
            )
        ):
            raise ValueError
    except (KeyError, ValidationError, ValueError):
        raise protocol_error() from None
    service = AgentOperationService(store)
    operation, children, is_new = await _claim(
        store, operation_request, tasks, models, allowance, deadline
    )
    status: AgentOperationStatus
    result: JsonObject
    if is_new:
        queue: asyncio.Queue[JsonObject] = asyncio.Queue(maxsize=16)
        workers = [
            asyncio.create_task(_run_child(store, client, settings, child, task, queue))
            for child, task in zip(children, tasks, strict=True)
        ]
        for child, worker in zip(children, workers, strict=True):
            store.agent_stream_owners[child["id"]] = worker
            store.active_agent_streams.add(child["id"])
        group = asyncio.gather(*workers, return_exceptions=True)
        waiter = None
        try:
            yield "message", operation_status_payload(operation)
            operation = await service.transition(operation.id, "running")
            yield "message", operation_status_payload(operation)
            while not group.done():
                waiter = asyncio.create_task(queue.get())
                pending: set[asyncio.Future[Any]] = {group, waiter}
                await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                if waiter.done():
                    yield "message", waiter.result()
                else:
                    waiter.cancel()
                    await asyncio.gather(waiter, return_exceptions=True)
            while not queue.empty():
                yield "message", queue.get_nowait()
        finally:
            if waiter is not None and not waiter.done():
                waiter.cancel()
                await asyncio.gather(waiter, return_exceptions=True)
            for worker in workers:
                if not worker.done():
                    worker.cancel()
            receipts = []
            for child, outcome in zip(children, await group, strict=True):
                if isinstance(outcome, dict):
                    receipts.append(outcome)
                else:
                    child_status = (
                        "cancelled"
                        if isinstance(outcome, asyncio.CancelledError)
                        else "interrupted"
                    )
                    await mark_run_terminal_in_store(
                        store, UUID(child["id"]), child_status
                    )
                    receipts.append(
                        {
                            "childRunId": child["id"],
                            "status": child_status,
                            "summary": "子任务未提交可用的分析结果。",
                            "evidenceIds": [],
                            "usage": child["subtask_limits"],
                        }
                    )
            if grouped:
                statuses = {entry["status"] for entry in receipts}
                status = cast(
                    AgentOperationStatus,
                    next(
                        stage
                        for stage in ("cancelled", "interrupted", "failed", "succeeded")
                        if stage in statuses
                    ),
                )
                result = {
                    "retryable": True,
                    "children": [
                        {
                            key: value
                            for key, value in entry.items()
                            if key != "evidenceIds"
                        }
                        for entry in receipts
                    ],
                }
            else:
                result = receipts[0]
                status = result["status"]
            error = None if status == "succeeded" else "agent_subtask_" + status
            result["retryable"] = True
            try:
                await service.save_resolution(
                    operation.id,
                    status=status,
                    result=result,
                    error_code=error,
                )
                operation = await service.transition(
                    operation.id,
                    status,
                    error_code=error,
                    public_summary=(
                        "子任务已返回。" if error is None else "存在未完成的子任务。"
                    ),
                )
            finally:
                for child in children:
                    store.agent_stream_owners.pop(child["id"], None)
                    store.active_agent_streams.discard(child["id"])
        yield "message", operation_status_payload(operation)
    else:
        saved = await service.load_resolution(operation.id)
        if saved is None:
            raise _conflict()
        saved_status, saved_result, saved_error = (
            saved["status"],
            saved["result"],
            saved["errorCode"],
        )
        if saved_status not in {
            "succeeded",
            "failed",
            "cancelled",
            "interrupted",
        } or not isinstance(saved_result, dict):
            raise protocol_error()
        status = cast(AgentOperationStatus, saved_status)
        result = saved_result
        error = saved_error if isinstance(saved_error, str) else None
    await client.resolve_host_operation(
        run_id=str(operation.run_id),
        operation_id=str(operation.id),
        tool_call_id=operation_request.tool_call_id,
        status=status,
        result=result,
        error_code=error,
        extensions=None,
    )
