from typing import cast
from uuid import uuid4

from app.errors import ApiError
from app.schemas.organizer import (
    OrganizerBinding,
    OrganizerBody,
    OrganizerFinishIn,
    OrganizerKind,
    OrganizerPlanIn,
    TodoIn,
    TodoOut,
    TodoPatch,
)
from app.services.calendar import EVENTS_INDEX, GROUPS_INDEX
from app.store import JsonObject, LocalStore, now_ms

TODO_INDEX = "todos/items.json"


class TodoService:
    def __init__(self, store: LocalStore) -> None:
        self.store = store

    def list(self) -> list[TodoOut]:
        items = [
            TodoOut.model_validate(row) for row in self.store.read_items(TODO_INDEX)
        ]
        return sorted(
            items,
            key=lambda item: (
                item.completed,
                item.due_at if item.due_at is not None else 2**63,
                -item.updated_at,
            ),
        )

    async def save(
        self, body: TodoIn | TodoPatch, todo_id: str | None = None
    ) -> TodoOut:
        async with self.store.transaction():
            rows = self.store.read_items(TODO_INDEX)
            row = next((row for row in rows if row["id"] == todo_id), None)
            if row is None:
                if todo_id is not None:
                    raise ApiError(404, "todo_not_found", "待办事项不存在。")
                row = {"id": "todo_" + uuid4().hex, "createdAt": now_ms()}
                rows.append(row)
            row.update(
                body.model_dump(
                    by_alias=True, exclude_unset=isinstance(body, TodoPatch)
                ),
                updatedAt=now_ms(),
            )
            saved = TodoOut.model_validate(row)
            self.store.write_items(TODO_INDEX, rows)
        return saved

    async def delete(self, todo_id: str) -> None:
        async with self.store.transaction():
            rows = self.store.read_items(TODO_INDEX)
            next_rows = [row for row in rows if row["id"] != todo_id]
            if len(rows) == len(next_rows):
                raise ApiError(404, "todo_not_found", "待办事项不存在。")
            self.store.write_items(TODO_INDEX, next_rows)


class OrganizerSync:
    def __init__(self, store: LocalStore, kind: OrganizerKind) -> None:
        self.store = store
        self.kind = kind
        self.path = f"organizer/{kind}.json"
        self.index = TODO_INDEX if kind == "reminders" else EVENTS_INDEX

    def binding(self) -> OrganizerBinding | None:
        config = self.store.read_json(self.path, {})
        value = config.get("binding")
        return OrganizerBinding.model_validate(value) if value else None

    async def configure(self, binding: OrganizerBinding | None) -> None:
        async with self.store.transaction():
            config = self.store.read_json(self.path, {})
            self._require_idle(config)
            if binding and self.kind == "calendar" and binding.group_id is not None:
                if not any(
                    row["id"] == binding.group_id
                    for row in self.store.read_items(GROUPS_INDEX)
                ):
                    raise ApiError(
                        404, "calendar_group_not_found", "应用内日程分组不存在。"
                    )
            config["binding"] = binding.model_dump(by_alias=True) if binding else None
            self.store.write_json(self.path, config)

    @staticmethod
    def _require_idle(config: JsonObject) -> None:
        pending = config.get("pending") or {}
        if pending.get("expiresAt", 0) > now_ms():
            raise ApiError(
                409, "organizer_sync_busy", "正在同步，请等本次同步结束后再试。"
            )

    def _body(self, row: JsonObject) -> JsonObject:
        keys = (
            ("title", "notes", "dueAt", "completed")
            if self.kind == "reminders"
            else ("title", "notes", "start", "end", "allDay")
        )
        return {key: row[key] for key in keys if row.get(key) is not None}

    @staticmethod
    def _repeats(row: JsonObject) -> bool:
        # 系统桥接只处理单次日程，重复日程和从中单独修改的那几次只留在应用内。
        return bool(row.get("recurrence") or row.get("seriesId"))

    def _apply(
        self, body: OrganizerBody, row: JsonObject, binding: OrganizerBinding
    ) -> None:
        if self.kind == "reminders":
            row.update(
                title=body.title,
                notes=body.notes,
                completed=bool(body.completed),
                dueAt=body.due_at,
            )
        elif body.start is not None and body.end is not None and body.end > body.start:
            row.update(
                title=body.title,
                notes=body.notes,
                start=body.start,
                end=body.end,
                allDay=bool(body.all_day),
                groupId=binding.group_id,
            )
        else:
            raise ApiError(400, "organizer_event_invalid", "系统日程的时间范围无效。")
        row["updatedAt"] = now_ms()

    async def prepare(self, request: OrganizerPlanIn) -> JsonObject:
        if (
            request.end <= request.start
            or request.end - request.start > 400 * 86400_000
        ):
            raise ApiError(400, "organizer_window_invalid", "同步日期范围无效。")
        remote = {item.id: item for item in request.items}
        if len(remote) != len(request.items):
            raise ApiError(
                400, "organizer_duplicate_items", "系统项目标识重复，请稍后重试。"
            )
        async with self.store.transaction():
            config = self.store.read_json(self.path, {})
            self._require_idle(config)
            binding = self.binding()
            if binding is None or binding.calendar_id != request.calendar_id:
                raise ApiError(409, "organizer_selection_changed", "同步目标已更改。")
            if (
                self.kind == "calendar"
                and binding.group_id is not None
                and not any(
                    row["id"] == binding.group_id
                    for row in self.store.read_items(GROUPS_INDEX)
                )
            ):
                raise ApiError(
                    409, "organizer_group_missing", "请选择仍存在的应用日程分组。"
                )
            all_pairs = cast(dict[str, JsonObject], config.setdefault("targets", {}))
            pairs = all_pairs.setdefault(request.calendar_id, {})
            other_linked = {
                local_id
                for target, table in all_pairs.items()
                if target != request.calendar_id
                for local_id in table
            }
            rows = self.store.read_items(self.index)
            local = {cast(str, row["id"]): row for row in rows}
            remote_linked = {pair["id"] for pair in pairs.values()}
            dirty = False
            result: JsonObject = {
                "ticket": uuid4().hex,
                "imported": 0,
                "conflicts": 0,
                "deferred": 0,
                "mutations": [],
            }
            planned: JsonObject = {}

            def queue(
                local_id: str,
                before: JsonObject | None,
                native_id: str | None,
                expected: str | None,
            ) -> None:
                if len(planned) >= 64:
                    result["deferred"] += 1
                    return
                mutation = {
                    "localId": local_id,
                    "nativeId": native_id,
                    "expected": expected,
                    "body": before,
                }
                result["mutations"].append(mutation)
                planned[local_id] = mutation

            for local_id, pair in list(pairs.items()):
                row = local.get(local_id)
                system = remote.get(pair["id"])
                local_body = self._body(row) if row is not None else None
                if (
                    self.kind == "calendar"
                    and row is not None
                    and (row.get("groupId") != binding.group_id or self._repeats(row))
                ):
                    continue
                if system is None:
                    # 局部时间范围和系统重建标识都可能暂时藏起日程。
                    if self.kind == "reminders" and row is not None:
                        result["conflicts"] += 1
                    if row is None:
                        pairs.pop(local_id, None)
                    continue
                remote_body = system.body.model_dump(by_alias=True, exclude_none=True)
                remote_changed = pair["revision"] != system.revision
                local_changed = pair["body"] != local_body
                if local_changed and remote_changed and local_body != remote_body:
                    result["conflicts"] += 1
                elif remote_changed and row is not None:
                    self._apply(system.body, row, binding)
                    pairs[local_id] = {
                        "id": system.id,
                        "revision": system.revision,
                        "body": self._body(row),
                    }
                    result["imported"] += 1
                    dirty = True
                elif local_changed:
                    queue(local_id, local_body, system.id, system.revision)

            for system in request.items:
                if system.id in remote_linked:
                    continue
                own = local.get(system.marker or "")
                if own is not None:
                    local_id = cast(str, own["id"])
                    current = self._body(own)
                    if (
                        local_id in pairs
                        or local_id in other_linked
                        or current
                        != system.body.model_dump(by_alias=True, exclude_none=True)
                    ):
                        result["conflicts"] += 1
                        continue
                else:
                    local_id = (
                        "todo_" if self.kind == "reminders" else "evt_"
                    ) + uuid4().hex
                    own = {"id": local_id, "createdAt": now_ms()}
                    self._apply(system.body, own, binding)
                    rows.append(own)
                    result["imported"] += 1
                    dirty = True
                pairs[local_id] = {
                    "id": system.id,
                    "revision": system.revision,
                    "body": self._body(own),
                }

            for local_id, row in local.items():
                if local_id in pairs or local_id in other_linked:
                    continue
                if self.kind == "calendar" and (
                    row.get("groupId") != binding.group_id
                    or self._repeats(row)
                    or int(row["start"]) >= request.end
                    or int(row["end"]) <= request.start
                ):
                    continue
                queue(local_id, self._body(row), None, None)

            config["pending"] = {
                "ticket": result["ticket"],
                "expiresAt": now_ms() + 90_000,
                "target": request.calendar_id,
                "planned": planned,
            }
            if dirty:
                self.store.write_items(self.index, rows)
            self.store.write_json(self.path, config)
        return result

    async def finish(self, request: OrganizerFinishIn) -> JsonObject:
        async with self.store.transaction():
            config = self.store.read_json(self.path, {})
            pending = config.get("pending") or {}
            if pending.get("ticket") != request.ticket:
                raise ApiError(
                    409, "organizer_sync_expired", "同步请求已结束，请重新同步。"
                )
            pairs = config["targets"][pending["target"]]
            current = {
                row["id"]: self._body(row) for row in self.store.read_items(self.index)
            }
            planned = pending["planned"]
            exported = conflicts = 0
            seen: set[str] = set()
            for result in request.results:
                local_id = result.local_id
                mutation = planned.get(local_id)
                if mutation is None or local_id in seen:
                    raise ApiError(400, "organizer_result_invalid", "同步回执不匹配。")
                seen.add(local_id)
                if result.conflict:
                    conflicts += 1
                    continue
                if result.item is None and mutation["body"] is None:
                    pairs.pop(local_id, None)
                    exported += 1
                elif result.item is not None and mutation["body"] is not None:
                    pairs[local_id] = {
                        "id": result.item.id,
                        "revision": result.item.revision,
                        "body": mutation["body"],
                    }
                    exported += 1
                if current.get(local_id) != mutation["body"]:
                    conflicts += 1
            config.pop("pending", None)
            self.store.write_json(self.path, config)
        return {
            "exported": exported,
            "conflicts": conflicts,
            "pending": len(planned) - len(seen),
        }
