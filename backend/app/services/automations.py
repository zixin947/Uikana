"""定时任务：本地存储、调度与无人值守运行。

一次运行在所选项目下新建结果会话，写入任务描述作为用户消息，经内核 运行时跑一轮，
再把回复与思考写回会话。调度器随 Business API 生命周期运行，应用未启动时不会触发。
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import uuid4

from app.errors import ApiError
from app.schemas.automations import (
    AutomationIn,
    AutomationOut,
    AutomationRunOut,
    AutomationRunsOut,
    AutomationSchedule,
    AutomationsOut,
    AutomationUpdateIn,
)
from app.schemas.conversations import ConversationCreateIn, MessageCreateIn
from app.services.automation_schedule import TASKS_INDEX, next_run
from app.services.chat_history import FOLDERS_INDEX, ChatHistoryService
from app.services.desktop_notices import DesktopNotice, get_desktop_notices
from app.services.model_channels import ModelChannels
from app.store import JsonObject, LocalStore, now_ms

logger = logging.getLogger(__name__)

RUN_HISTORY_LIMIT = 50
# 连续失败达到此次数后暂停任务，避免无人值守时反复消耗。
MAX_FAILURES = 5
TICK_SECONDS = 20.0
INTERRUPTED = "应用在运行期间退出，本次运行未完成。"
MARKDOWN_MARKS = re.compile(
    r"^\s*(?:(?:#{1,6}|>|[-*+])\s+)+|\*\*|`+|!?\[([^\]]*)\]\([^)]*\)", re.MULTILINE
)


def _runs_path(task_id: str) -> str:
    return f"automations/runs/{LocalStore.opaque_component(task_id)}.json"


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _plain_text(markdown: str) -> str:
    """系统通知不渲染 Markdown，去掉常见标记并合成一行。"""
    return " ".join(MARKDOWN_MARKS.sub(r"\1", markdown).split())


@dataclass
class TurnResult:
    content: str
    thinking: str
    status: str
    error: str | None = None


class AutomationTurnRunner(Protocol):
    async def __call__(
        self,
        conversation_id: str,
        user_message_id: str,
        assistant_message_id: str,
        prompt: str,
        *,
        task_id: str,
        channel_id: str | None,
    ) -> TurnResult: ...


class KernelTurnRunner:
    """直接驱动内核 运行时，并从 SSE 事件中收集回复。"""

    def __init__(self, store: LocalStore) -> None:
        self._store = store

    async def __call__(
        self,
        conversation_id: str,
        user_message_id: str,
        assistant_message_id: str,
        prompt: str,
        *,
        task_id: str,
        channel_id: str | None,
    ) -> TurnResult:
        from app.config import get_config
        from app.dependencies import (
            get_ai_service_client,
            get_mcp_service,
            get_rag_service,
            get_settings_service,
        )
        from app.schemas.chat import ChatMessageIn, ChatStreamIn
        from app.services.extension_snapshot import ExtensionSnapshotService
        from app.services.kernel_runtime import get_kernel_runtime
        from app.sse import iter_sse_events

        config = get_config()
        request = ChatStreamIn(
            messages=[ChatMessageIn(id=user_message_id, role="user", content=prompt)],
            conversationId=conversation_id,
            assistantMessageId=assistant_message_id,
        )
        response = await get_kernel_runtime(self._store).response(
            request,
            get_settings_service(),
            config.kernel_binary,
            ("127.0.0.1", config.business_port),
            ExtensionSnapshotService(self._store, get_mcp_service(self._store)),
            get_rag_service(self._store, get_ai_service_client()),
            allow_vault=False,
            channel_id=channel_id,
            automation_id=task_id,
        )
        content: list[str] = []
        thinking: list[str] = []
        status = "failed"
        error: str | None = "内核回合没有结束事件。"
        body: Any = response.body_iterator
        try:
            async for event, payload in iter_sse_events(body, skip_invalid=True):
                if event == "delta":
                    content.append(str(payload.get("delta", "")))
                elif event == "message" and payload.get("kind") == "thinking_delta":
                    thinking.append(str(payload.get("delta", "")))
                elif event == "done":
                    status, error = "completed", None
                elif event == "abort":
                    status, error = "cancelled", "运行已停止。"
                elif event == "error":
                    status = "failed"
                    error = str(payload.get("message") or payload.get("code"))
        finally:
            await body.aclose()
        return TurnResult("".join(content), "".join(thinking), status, error)


class AutomationService:
    def __init__(
        self,
        store: LocalStore,
        runner: AutomationTurnRunner | None = None,
        clock: Callable[[], datetime] = _local_now,
    ) -> None:
        self._store = store
        self._runner: AutomationTurnRunner = runner or KernelTurnRunner(store)
        self._clock = clock
        self._running: dict[str, asyncio.Task[None]] = {}

    # ---- 查询与编辑 ----

    async def list_tasks(self) -> AutomationsOut:
        items = self._store.read_items(TASKS_INDEX)
        items.sort(key=lambda item: int(item.get("createdAt", 0)), reverse=True)
        return AutomationsOut(items=[self._out(item) for item in items])

    async def get_task(self, task_id: str) -> AutomationOut:
        return self._out(self._find(self._store.read_items(TASKS_INDEX), task_id))

    async def create_task(self, request: AutomationIn) -> AutomationOut:
        async with self._store.transaction():
            self._check_folder(request.folder_id)
            self._check_channel(request.channel_id)
            now = now_ms()
            record: JsonObject = {
                "id": f"auto_{uuid4().hex}",
                "title": request.title.strip() or "定时任务",
                "prompt": request.prompt,
                "enabled": False,
                "schedule": request.schedule.model_dump(by_alias=True),
                "maxRuns": request.max_runs,
                "folderId": request.folder_id,
                "channelId": request.channel_id,
                "notify": request.notify,
                "runCount": 0,
                "failureCount": 0,
                "lastRunAt": None,
                "nextRunAt": None,
                "lastStatus": None,
                "createdAt": now,
                "updatedAt": now,
            }
            if request.enabled:
                self._enable(record)
            items = self._store.read_items(TASKS_INDEX)
            items.append(record)
            self._store.write_items(TASKS_INDEX, items)
        return self._out(record)

    async def update_task(
        self, task_id: str, request: AutomationUpdateIn
    ) -> AutomationOut:
        fields = request.model_fields_set
        async with self._store.transaction():
            items = self._store.read_items(TASKS_INDEX)
            record = self._find(items, task_id)
            if "title" in fields and request.title is not None:
                record["title"] = request.title.strip() or "定时任务"
            if "prompt" in fields and request.prompt is not None:
                record["prompt"] = request.prompt
            if "schedule" in fields and request.schedule is not None:
                record["schedule"] = request.schedule.model_dump(by_alias=True)
            if "max_runs" in fields:
                record["maxRuns"] = request.max_runs
            if "folder_id" in fields:
                self._check_folder(request.folder_id)
                record["folderId"] = request.folder_id
            if "channel_id" in fields:
                self._check_channel(request.channel_id)
                record["channelId"] = request.channel_id
            if "notify" in fields and request.notify is not None:
                record["notify"] = request.notify
            enable = (
                request.enabled
                if "enabled" in fields and request.enabled is not None
                else bool(record.get("enabled"))
            )
            if enable:
                self._enable(record)
            else:
                record["enabled"] = False
                record["nextRunAt"] = None
            record["updatedAt"] = now_ms()
            self._store.write_items(TASKS_INDEX, items)
        return self._out(record)

    async def delete_task(self, task_id: str) -> None:
        async with self._store.transaction():
            items = self._store.read_items(TASKS_INDEX)
            self._find(items, task_id)
            self._store.write_items(
                TASKS_INDEX, [item for item in items if item["id"] != task_id]
            )
            self._store.delete(_runs_path(task_id))
        task = self._running.pop(task_id, None)
        if task is not None:
            task.cancel()

    async def list_runs(self, task_id: str) -> AutomationRunsOut:
        self._find(self._store.read_items(TASKS_INDEX), task_id)
        runs = self._read_runs(task_id)
        return AutomationRunsOut(
            items=[AutomationRunOut.model_validate(item) for item in reversed(runs)]
        )

    # ---- 运行 ----

    async def run_now(self, task_id: str) -> AutomationRunOut:
        record = self._find(self._store.read_items(TASKS_INDEX), task_id)
        if not str(record.get("prompt", "")).strip():
            raise ApiError(400, "automation_prompt_required", "请先填写任务描述。")
        if task_id in self._running:
            raise ApiError(409, "automation_running", "该任务正在运行。")
        return await self._start(task_id, scheduled=False)

    async def tick(self) -> list[AutomationRunOut]:
        """启动所有到期任务，返回本次启动的运行。"""
        # 与计算 nextRunAt 用同一个时钟，避免两边时间基准不一致。
        now = int(self._clock().timestamp() * 1000)
        started: list[AutomationRunOut] = []
        for record in self._store.read_items(TASKS_INDEX):
            due = record.get("nextRunAt")
            if (
                record.get("enabled")
                and isinstance(due, int)
                and due <= now
                and record["id"] not in self._running
            ):
                try:
                    started.append(await self._start(record["id"], scheduled=True))
                except ApiError as error:
                    logger.warning("定时任务 %s 启动失败：%s", record["id"], error)
        return started

    async def wait_idle(self) -> None:
        while self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)

    async def recover(self) -> None:
        """把上次进程遗留的“运行中”收尾。须在开始接收请求和调度之前调用。"""
        for record in self._store.read_items(TASKS_INDEX):
            try:
                await self._recover_task(record["id"])
            except Exception:  # noqa: BLE001 - 单个任务的坏记录不阻止应用启动
                logger.exception("定时任务 %s 的遗留状态未能恢复", record.get("id"))

    async def _recover_task(self, task_id: str) -> None:
        stale = [
            run for run in self._read_runs(task_id) if run.get("status") == "running"
        ]
        for run in stale:
            await self._note_interrupted(run["conversationId"])
        async with self._store.transaction():
            runs = self._read_runs(task_id)
            if stale:
                for run in runs:
                    if run.get("status") == "running":
                        run.update(
                            status="cancelled", error=INTERRUPTED, finishedAt=now_ms()
                        )
                self._store.write_json(_runs_path(task_id), {"items": runs})
            items = self._store.read_items(TASKS_INDEX)
            record = self._find(items, task_id)
            if record.get("lastStatus") == "running":
                # 进程可能在写入任务状态后、写入运行记录前退出，此时没有对应的运行。
                latest = runs[-1] if runs else None
                record["lastStatus"] = (
                    latest["status"]
                    if latest and latest.get("startedAt") == record.get("lastRunAt")
                    else "cancelled"
                )
                self._store.write_items(TASKS_INDEX, items)

    async def _note_interrupted(self, conversation_id: str) -> None:
        history = ChatHistoryService(self._store)
        try:
            saved = await history.list_messages(conversation_id)
            if any(message.role == "assistant" for message in saved.messages):
                return
            await history.create_message(
                conversation_id,
                MessageCreateIn(
                    id=f"msg_{uuid4().hex}",
                    role="assistant",
                    content=f"定时任务未完成：{INTERRUPTED}",
                ),
            )
        except ApiError:
            logger.warning("定时任务的结果会话 %s 已不可写", conversation_id)

    async def close(self) -> None:
        """应用退出时停止运行中的任务，由 _execute 写入停止状态。"""
        tasks = list(self._running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _start(self, task_id: str, *, scheduled: bool) -> AutomationRunOut:
        started = now_ms()
        stamp = self._clock().strftime("%m/%d %H:%M")
        history = ChatHistoryService(self._store)
        async with self._store.transaction():
            items = self._store.read_items(TASKS_INDEX)
            record = self._find(items, task_id)
            folder_id = record.get("folderId")
            if folder_id is not None and not self._folder_active(folder_id):
                folder_id = None
            prompt = str(record["prompt"])
            channel_id = record.get("channelId")
            title = f"{record['title']} · {stamp}"
            record["runCount"] = int(record.get("runCount", 0)) + 1
            record["lastRunAt"] = started
            record["lastStatus"] = "running"
            limit = record.get("maxRuns")
            if isinstance(limit, int) and record["runCount"] >= limit:
                record["enabled"] = False
                record["nextRunAt"] = None
            elif record.get("enabled") or scheduled:
                record["nextRunAt"] = self._next(record)
                if record["nextRunAt"] is None:
                    record["enabled"] = False
            record["updatedAt"] = started
            self._store.write_items(TASKS_INDEX, items)
        conversation = await history.create_conversation(
            ConversationCreateIn(title=title, folderId=folder_id)
        )
        user_id = f"msg_{uuid4().hex}"
        await history.create_message(
            conversation.id,
            MessageCreateIn(id=user_id, role="user", content=prompt, createdAt=started),
        )
        run: JsonObject = {
            "id": f"run_{uuid4().hex}",
            "taskId": task_id,
            "conversationId": conversation.id,
            "status": "running",
            "error": None,
            "startedAt": started,
            "finishedAt": None,
        }
        await self._save_run(task_id, run)
        self._running[task_id] = asyncio.create_task(
            self._execute(task_id, run, user_id, prompt, channel_id)
        )
        return AutomationRunOut.model_validate(run)

    async def _execute(
        self,
        task_id: str,
        run: JsonObject,
        user_id: str,
        prompt: str,
        channel_id: str | None,
    ) -> None:
        assistant_id = f"msg_{uuid4().hex}"
        history = ChatHistoryService(self._store)
        try:
            result = await self._runner(
                run["conversationId"],
                user_id,
                assistant_id,
                prompt,
                task_id=task_id,
                channel_id=channel_id,
            )
        except asyncio.CancelledError:
            result = TurnResult("", "", "cancelled", "运行已停止。")
        except ApiError as error:
            result = TurnResult("", "", "failed", error.message)
        except Exception as error:  # noqa: BLE001 - 记录失败原因，不中断调度器
            logger.exception("定时任务 %s 运行异常", task_id)
            result = TurnResult("", "", "failed", f"运行异常：{error}")
        try:
            content = result.content.strip() or (
                f"定时任务未完成：{result.error}" if result.error else ""
            )
            if content:
                await history.create_message(
                    run["conversationId"],
                    MessageCreateIn(
                        id=assistant_id,
                        role="assistant",
                        content=content,
                        thinking=result.thinking or None,
                    ),
                )
        except ApiError:
            logger.warning("定时任务 %s 的结果会话已不可写", task_id)
        finally:
            run["status"] = result.status
            run["error"] = result.error
            run["finishedAt"] = now_ms()
            await self._save_run(task_id, run)
            await self._finish(task_id, run["conversationId"], result)
            self._running.pop(task_id, None)

    async def _finish(
        self, task_id: str, conversation_id: str, result: TurnResult
    ) -> None:
        paused = False
        async with self._store.transaction():
            items = self._store.read_items(TASKS_INDEX)
            record = next((item for item in items if item["id"] == task_id), None)
            if record is None:
                return
            record["lastStatus"] = result.status
            if result.status == "completed":
                record["failureCount"] = 0
            elif result.status == "failed":
                record["failureCount"] = int(record.get("failureCount", 0)) + 1
                if record["failureCount"] >= MAX_FAILURES and record.get("enabled"):
                    record.update(enabled=False, nextRunAt=None)
                    paused = True
            self._store.write_items(TASKS_INDEX, items)
        self._notify(record, conversation_id, result, paused)

    def _notify(
        self, record: JsonObject, conversation_id: str, result: TurnResult, paused: bool
    ) -> None:
        # 用户停止的运行不通知。
        wanted = {"completed": "success", "failed": "error"}.get(result.status)
        if wanted is None or record.get("notify", "always") not in {"always", wanted}:
            return
        succeeded = wanted == "success"
        body = _plain_text(result.content if succeeded else result.error or "")
        if len(body) > 160:
            body = body[:160] + "…"
        if paused:
            body = f"已连续失败 {MAX_FAILURES} 次，任务已暂停。{body}"
        get_desktop_notices(self._store).push(
            DesktopNotice(
                kind="automation",
                title=f"{record['title']} · {'已完成' if succeeded else '运行失败'}",
                body=body or "点按查看结果会话。",
                conversationId=conversation_id,
            )
        )

    async def _save_run(self, task_id: str, run: JsonObject) -> None:
        async with self._store.transaction():
            runs = [
                item for item in self._read_runs(task_id) if item["id"] != run["id"]
            ]
            runs.append(dict(run))
            self._store.write_json(
                _runs_path(task_id), {"items": runs[-RUN_HISTORY_LIMIT:]}
            )

    def _read_runs(self, task_id: str) -> list[JsonObject]:
        return self._store.read_items(_runs_path(task_id))

    # ---- 内部工具 ----

    def _enable(self, record: JsonObject) -> None:
        if (
            not str(record.get("title", "")).strip()
            or not str(record.get("prompt", "")).strip()
        ):
            raise ApiError(
                400, "automation_incomplete", "补全任务名称和任务描述后才能启用。"
            )
        limit = record.get("maxRuns")
        if isinstance(limit, int) and int(record.get("runCount", 0)) >= limit:
            raise ApiError(
                400, "automation_limit_reached", "已达到运行次数上限，请先调高上限。"
            )
        upcoming = self._next(record, base=self._clock())
        if upcoming is None:
            raise ApiError(400, "automation_no_next_run", "当前设置没有可执行的时间。")
        record["enabled"] = True
        record["nextRunAt"] = upcoming
        record["failureCount"] = 0

    def _next(self, record: JsonObject, base: datetime | None = None) -> int | None:
        schedule = AutomationSchedule.model_validate(record["schedule"])
        moment = next_run(
            schedule,
            base or self._clock(),
            run_count=int(record.get("runCount", 0)),
        )
        return int(moment.timestamp() * 1000) if moment else None

    def _check_folder(self, folder_id: str | None) -> None:
        if folder_id is not None and not self._folder_active(folder_id):
            raise ApiError(404, "folder_not_found", "项目不存在。")

    def _check_channel(self, channel_id: str | None) -> None:
        if channel_id is not None:
            ModelChannels(self._store).require(channel_id)

    def _folder_active(self, folder_id: str) -> bool:
        return any(
            item.get("id") == folder_id and item.get("deleted_at") is None
            for item in self._store.read_items(FOLDERS_INDEX)
        )

    @staticmethod
    def _find(items: list[JsonObject], task_id: str) -> JsonObject:
        for item in items:
            if item["id"] == task_id:
                return item
        raise ApiError(404, "automation_not_found", "定时任务不存在。")

    def _out(self, record: JsonObject) -> AutomationOut:
        return AutomationOut.model_validate(
            {**record, "running": record["id"] in self._running}
        )


_services: dict[int, AutomationService] = {}


def get_automation_service(store: LocalStore) -> AutomationService:
    service = _services.get(id(store))
    if service is None or service._store is not store:
        service = AutomationService(store)
        _services[id(store)] = service
    return service


async def run_scheduler(
    store: LocalStore,
    *,
    interval: float = TICK_SECONDS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    service = get_automation_service(store)
    while True:
        try:
            await service.tick()
        except Exception:  # noqa: BLE001 - 单次检查失败不终止调度循环
            logger.exception("定时任务调度检查失败")
        await sleep(interval)
