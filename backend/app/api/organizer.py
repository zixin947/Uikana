import os
from hmac import compare_digest

from fastapi import APIRouter, Body, Depends, Request

from app.dependencies import get_store
from app.errors import ApiError
from app.schemas.conversations import DeleteOut
from app.schemas.organizer import (
    OrganizerBinding,
    OrganizerFinishIn,
    OrganizerKind,
    OrganizerPlanIn,
    TodoIn,
    TodoOut,
)
from app.services.organizer import OrganizerSync, TodoService
from app.store import JsonObject, LocalStore

router = APIRouter(prefix="/api/v1/todos", tags=["todos"])


def trusted_organizer_host(request: Request) -> None:
    expected = os.environ.get("UIKANA_ORGANIZER_HOST_TOKEN", "")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if (
        not expected
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or "origin" in request.headers
        or scheme.lower() != "bearer"
        or not compare_digest(expected.encode(), token.encode())
    ):
        raise ApiError(403, "organizer_host_required", "请通过桌面窗口连接系统日程。")


internal = APIRouter(
    prefix="/internal/v1/organizer",
    include_in_schema=False,
    dependencies=[Depends(trusted_organizer_host)],
)


@router.get("", response_model=list[TodoOut])
async def list_todos(store: LocalStore = Depends(get_store)) -> list[TodoOut]:
    return TodoService(store).list()


@router.post("", response_model=TodoOut)
async def create_todo(body: TodoIn, store: LocalStore = Depends(get_store)) -> TodoOut:
    return await TodoService(store).save(body)


@router.put("/{todo_id}", response_model=TodoOut)
async def update_todo(
    todo_id: str, body: TodoIn, store: LocalStore = Depends(get_store)
) -> TodoOut:
    return await TodoService(store).save(body, todo_id)


@router.delete("/{todo_id}", response_model=DeleteOut)
async def delete_todo(
    todo_id: str, store: LocalStore = Depends(get_store)
) -> DeleteOut:
    await TodoService(store).delete(todo_id)
    return DeleteOut()


@internal.get("/{kind}/binding", response_model=OrganizerBinding | None)
async def get_binding(
    kind: OrganizerKind, store: LocalStore = Depends(get_store)
) -> OrganizerBinding | None:
    return OrganizerSync(store, kind).binding()


@internal.post("/{kind}/binding", response_model=OrganizerBinding | None)
async def bind(
    kind: OrganizerKind,
    binding: OrganizerBinding | None = Body(default=None),
    store: LocalStore = Depends(get_store),
) -> OrganizerBinding | None:
    await OrganizerSync(store, kind).configure(binding)
    return binding


@internal.post("/{kind}/prepare")
async def prepare(
    kind: OrganizerKind, body: OrganizerPlanIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await OrganizerSync(store, kind).prepare(body)


@internal.post("/{kind}/finish")
async def finish(
    kind: OrganizerKind, body: OrganizerFinishIn, store: LocalStore = Depends(get_store)
) -> JsonObject:
    return await OrganizerSync(store, kind).finish(body)
