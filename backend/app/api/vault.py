import hmac
import time
from collections.abc import Callable
from uuid import UUID

from anyio import to_thread
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from app.config import get_config
from app.dependencies import get_store
from app.errors import ApiError
from app.schemas.vault import (
    VaultAccessOut,
    VaultDirectoryIn,
    VaultEntry,
    VaultLinkOut,
    VaultMediaOut,
    VaultNote,
    VaultNoteCreateIn,
    VaultRegisterIn,
    VaultRenameIn,
    VaultSaveIn,
    VaultSettingsIn,
    VaultSummary,
)
from app.services.vault import VaultService
from app.services.vault_files import IMAGE_LIMIT, VaultFiles
from app.store import LocalStore

_ACCESS_SECONDS = 10 * 60


def _digest(secret: str, expiry: str) -> str:
    return hmac.digest(
        secret.encode(), f"uikana-vault:{expiry}".encode(), "sha256"
    ).hex()


def _credential(request: Request) -> tuple[str, str]:
    secret = get_config().vault_host_token
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if (
        not secret
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or scheme.lower() != "bearer"
        or not token
    ):
        raise ApiError(
            401, "vault_access_required", "请通过 Uikana 桌面窗口打开笔记库。"
        )
    return secret, token


def _host_only(request: Request) -> None:
    secret, token = _credential(request)
    if "origin" in request.headers or not hmac.compare_digest(
        secret.encode(), token.encode()
    ):
        raise ApiError(403, "vault_host_required", "请使用应用的目录选择器。")


def _renderer_access(request: Request) -> None:
    secret, token = _credential(request)
    expires, _, signature = token.partition(".")
    if not (
        len(expires) <= 12
        and expires.isascii()
        and expires.isdecimal()
        and time.time() < int(expires) <= time.time() + _ACCESS_SECONDS
        and signature.isascii()
        and hmac.compare_digest(signature, _digest(secret, expires))
    ):
        raise ApiError(401, "vault_access_required", "笔记库会话已过期，请重试。")


def has_vault_access(request: Request) -> bool:
    try:
        _renderer_access(request)
    except ApiError:
        return False
    return True


router = APIRouter(prefix="/api/v1/vault", dependencies=[Depends(_renderer_access)])
internal = APIRouter(
    prefix="/internal/v1/vault",
    dependencies=[Depends(_host_only)],
    include_in_schema=False,
)


@internal.post("/access")
async def issue_access() -> VaultAccessOut:
    expiry = int(time.time()) + _ACCESS_SECONDS
    return VaultAccessOut(
        token=f"{expiry}.{_digest(get_config().vault_host_token, str(expiry))}",
        expiresAt=expiry * 1000,
    )


@internal.post("/register")
async def register_vault(
    request: VaultRegisterIn, store: LocalStore = Depends(get_store)
) -> VaultSummary:
    async with store.transaction():
        return VaultService(store).register(request.root_path)


@router.get("/config")
async def config(store: LocalStore = Depends(get_store)) -> VaultSummary | None:
    binding = VaultService(store).configured()
    return binding.summary if binding else None


@router.put("/config")
async def save_config(
    request: VaultSettingsIn, store: LocalStore = Depends(get_store)
) -> VaultSummary:
    async with store.transaction():
        return VaultService(store).update(request)


def _files(store: LocalStore, vault_id: UUID) -> VaultFiles:
    return VaultService(store).require(vault_id).files()


async def _mutate[T](
    store: LocalStore, vault_id: UUID, operation: Callable[[VaultFiles], T]
) -> T:
    async with store.transaction():
        return await to_thread.run_sync(operation, _files(store, vault_id))


@router.get("/{vault_id}/tree")
async def tree(
    vault_id: UUID,
    path: str = Query(default="", max_length=4096),
    store: LocalStore = Depends(get_store),
) -> list[VaultEntry]:
    return await to_thread.run_sync(_files(store, vault_id).tree, path)


@router.get("/{vault_id}/notes")
async def read_note(
    vault_id: UUID,
    path: str = Query(max_length=4096),
    store: LocalStore = Depends(get_store),
) -> VaultNote:
    return await to_thread.run_sync(_files(store, vault_id).read_note, path)


@router.post("/{vault_id}/notes", status_code=201)
async def create_note(
    vault_id: UUID,
    request: VaultNoteCreateIn,
    store: LocalStore = Depends(get_store),
) -> VaultNote:
    return await _mutate(
        store, vault_id, lambda files: files.create_note(request.directory)
    )


@router.put("/{vault_id}/notes")
async def save_note(
    vault_id: UUID,
    request: VaultSaveIn,
    path: str = Query(max_length=4096),
    store: LocalStore = Depends(get_store),
) -> VaultNote:
    return await _mutate(
        store,
        vault_id,
        lambda files: files.save_note(path, request.content, request.revision),
    )


@router.post("/{vault_id}/directories", status_code=204)
async def create_directory(
    vault_id: UUID,
    request: VaultDirectoryIn,
    store: LocalStore = Depends(get_store),
) -> None:
    await _mutate(store, vault_id, lambda files: files.create_directory(request.path))


@router.post("/{vault_id}/rename")
async def rename_note(
    vault_id: UUID,
    request: VaultRenameIn,
    store: LocalStore = Depends(get_store),
) -> VaultNote:
    return await _mutate(
        store,
        vault_id,
        lambda files: files.rename_note(request.path, request.name, request.revision),
    )


@router.delete("/{vault_id}/entries", status_code=204)
async def trash_entry(
    vault_id: UUID,
    path: str = Query(max_length=4096),
    revision: str = Query(pattern=r"^[0-9a-f]{64}$"),
    store: LocalStore = Depends(get_store),
) -> None:
    await _mutate(store, vault_id, lambda files: files.trash(path, revision))


@router.get("/{vault_id}/resolve-link")
async def resolve_link(
    vault_id: UUID,
    path: str = Query(max_length=4096),
    link: str = Query(max_length=4096),
    store: LocalStore = Depends(get_store),
) -> VaultLinkOut:
    return await to_thread.run_sync(_files(store, vault_id).resolve_link, path, link)


@router.get("/{vault_id}/media")
async def read_media(
    vault_id: UUID,
    path: str = Query(max_length=4096),
    source: str = Query(max_length=4096),
    store: LocalStore = Depends(get_store),
) -> Response:
    data, content_type = await to_thread.run_sync(
        _files(store, vault_id).read_media, path, source
    )
    return Response(
        data,
        media_type=content_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{vault_id}/media", status_code=201)
async def save_media(
    vault_id: UUID,
    request: Request,
    path: str = Query(max_length=4096),
    store: LocalStore = Depends(get_store),
) -> VaultMediaOut:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > IMAGE_LIMIT:
            raise ApiError(413, "vault_media_too_large", "粘贴图片最多 10 MiB。")
        data.extend(chunk)
    content = bytes(data)
    asset = await _mutate(
        store, vault_id, lambda files: files.save_media(path, content)
    )
    return VaultMediaOut(path=asset)
