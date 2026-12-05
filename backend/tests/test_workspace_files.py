import asyncio
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from httpx import AsyncClient
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pypdf import PdfWriter

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services import workspace_files as workspace_files_module
from app.services.chat_history import ChatHistoryService
from app.services.workspace_files import PREVIEW_LIMIT
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def bind_workspace(store: LocalStore, workspace: Path) -> None:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id="conv", title="文件工作区")
    )
    await WorkspaceSettingsService(store).save_workspace(
        "conv", WorkspaceIn(workspacePath=str(workspace))
    )


async def create_unbound_conversation(store: LocalStore) -> None:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id="conv", title="未绑定工作区")
    )


async def test_tree_search_hidden_depth_and_relative_paths(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "code"
    (workspace / "src" / "nested").mkdir(parents=True)
    (workspace / "src" / "main.py").write_text("print('ok')", encoding="utf-8")
    (workspace / "src" / "nested" / "deep.py").write_text("pass", encoding="utf-8")
    (workspace / ".hidden.txt").write_text("hidden", encoding="utf-8")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        shallow = await client.get(
            "/api/v1/conversations/conv/workspace/tree", params={"depth": 1}
        )
        hidden = await client.get(
            "/api/v1/conversations/conv/workspace/tree",
            params={"depth": 1, "includeHidden": True},
        )
        search = await client.get(
            "/api/v1/conversations/conv/workspace/search",
            params={"q": "main", "kind": "file", "limit": 10},
        )

    assert shallow.status_code == 200
    assert shallow.json()["root"] == ""
    assert [entry["path"] for entry in shallow.json()["entries"]] == ["src"]
    assert hidden.status_code == 200
    assert {entry["path"] for entry in hidden.json()["entries"]} == {
        ".hidden.txt",
        "src",
    }
    assert search.status_code == 200
    assert search.json()["items"] == [
        {
            "path": "src/main.py",
            "name": "main.py",
            "kind": "file",
            "size": len("print('ok')"),
            "updatedAt": search.json()["items"][0]["updatedAt"],
        }
    ]
    assert str(workspace.resolve()) not in str(shallow.json())
    assert str(workspace.resolve()) not in str(search.json())


async def test_preview_text_binary_and_truncated_content(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "preview"
    workspace.mkdir()
    (workspace / "hello.txt").write_text("你好，Uikana", encoding="utf-8")
    (workspace / "binary.dat").write_bytes(b"abc\x00def")
    (workspace / "large.txt").write_text("x" * (PREVIEW_LIMIT + 17), encoding="utf-8")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        text_response = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "hello.txt"},
        )
        binary_response = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "binary.dat"},
        )
        large_response = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "large.txt"},
        )

    assert text_response.status_code == 200
    assert text_response.json() == {
        "path": "hello.txt",
        "name": "hello.txt",
        "kind": "file",
        "size": len("你好，Uikana".encode()),
        "updatedAt": text_response.json()["updatedAt"],
        "encoding": "utf-8",
        "content": "你好，Uikana",
        "binary": False,
        "truncated": False,
        "previewKind": "text",
        "mimeType": "text/plain;charset=utf-8",
        "mediaAvailable": False,
        "renderAvailable": False,
        "editable": True,
        "itemCount": None,
        "itemCountKind": None,
    }
    assert binary_response.status_code == 200
    assert binary_response.json()["binary"] is True
    assert binary_response.json()["content"] is None
    assert binary_response.json()["encoding"] is None
    assert large_response.status_code == 200
    assert large_response.json()["binary"] is False
    assert large_response.json()["truncated"] is True
    assert len(large_response.json()["content"]) == PREVIEW_LIMIT


async def test_media_and_office_preview_contract(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "rich-preview"
    workspace.mkdir()
    Image.new("RGB", (32, 24), "#d5b468").save(workspace / "sample.png")

    pdf_writer = PdfWriter()
    pdf_writer.add_blank_page(width=120, height=80)
    with (workspace / "sample.pdf").open("wb") as handle:
        pdf_writer.write(handle)

    document = Document()
    document.add_heading("文档标题", level=1)
    document.add_paragraph("<script>alert('x')</script>")
    document.save(workspace / "sample.docx")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "数据"
    sheet.append(["名称", "数值"])
    sheet.append(["Uikana", 7])
    workbook.save(workspace / "sample.xlsx")

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "演示标题"
    presentation.save(workspace / "sample.pptx")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        image_preview = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "sample.png"},
        )
        image_media = await client.get(
            "/api/v1/conversations/conv/workspace/files/media",
            params={"path": "sample.png"},
        )
        image_range = await client.get(
            "/api/v1/conversations/conv/workspace/files/media",
            params={"path": "sample.png"},
            headers={"Range": "bytes=0-7"},
        )
        pdf_preview = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "sample.pdf"},
        )
        docx_render = await client.get(
            "/api/v1/conversations/conv/workspace/files/render",
            params={"path": "sample.docx"},
        )
        xlsx_render = await client.get(
            "/api/v1/conversations/conv/workspace/files/render",
            params={"path": "sample.xlsx"},
        )
        pptx_render = await client.get(
            "/api/v1/conversations/conv/workspace/files/render",
            params={"path": "sample.pptx"},
        )

    assert image_preview.status_code == 200
    assert image_preview.json()["previewKind"] == "image"
    assert image_preview.json()["mediaAvailable"] is True
    assert image_preview.json()["editable"] is False
    assert image_media.status_code == 200
    assert image_media.headers["content-type"] == "image/png"
    assert image_media.headers["cache-control"] == "no-store"
    assert image_range.status_code == 206
    assert image_range.content == image_media.content[:8]
    assert image_range.headers["content-range"].startswith("bytes 0-7/")
    assert pdf_preview.json()["previewKind"] == "pdf"
    assert pdf_preview.json()["itemCount"] == 1
    assert pdf_preview.json()["itemCountKind"] == "pages"

    for response, marker in (
        (docx_render, "文档标题"),
        (xlsx_render, "Uikana"),
        (pptx_render, "演示标题"),
    ):
        assert response.status_code == 200
        assert marker in response.text
        assert "<script" not in response.text.casefold()
        assert "&lt;script&gt;" in docx_render.text or response is not docx_render
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-security-policy"].startswith(
            "default-src 'none'"
        )


async def test_preview_rejects_spoofed_and_unsupported_files(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "invalid-preview"
    workspace.mkdir()
    (workspace / "fake.png").write_text("not an image", encoding="utf-8")
    (workspace / "vector.svg").write_text("<svg/>", encoding="utf-8")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        spoofed = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "fake.png"},
        )
        unsupported = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "vector.svg"},
        )
        unsupported_media = await client.get(
            "/api/v1/conversations/conv/workspace/files/media",
            params={"path": "vector.svg"},
        )

    assert spoofed.status_code == 422
    assert spoofed.json()["code"] == "workspace_preview_invalid"
    assert unsupported.status_code == 200
    assert unsupported.json()["previewKind"] == "unsupported"
    assert unsupported_media.status_code == 415
    assert unsupported_media.json()["code"] == "workspace_preview_unsupported"


async def test_create_update_rename_delete_and_no_store_body(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "operations"
    workspace.mkdir()
    await bind_workspace(local_store, workspace)
    original = "only-in-workspace-body"

    async with api_client as client:
        directory = await client.post(
            "/api/v1/conversations/conv/workspace/files",
            json={"path": "notes", "kind": "directory"},
        )
        created = await client.post(
            "/api/v1/conversations/conv/workspace/files",
            json={"path": "notes/a.txt", "kind": "file", "content": original},
        )
        await client.post(
            "/api/v1/conversations/conv/workspace/files",
            json={
                "path": "notes/existing.txt",
                "kind": "file",
                "content": "existing",
            },
        )
        duplicate = await client.post(
            "/api/v1/conversations/conv/workspace/files",
            json={"path": "notes/a.txt", "kind": "file"},
        )
        rename_conflict = await client.patch(
            "/api/v1/conversations/conv/workspace/files",
            json={
                "path": "notes/a.txt",
                "content": "must-not-be-written",
                "newPath": "notes/existing.txt",
                "expectedSha256": hashlib.sha256(original.encode()).hexdigest(),
            },
        )
        sha_conflict = await client.patch(
            "/api/v1/conversations/conv/workspace/files",
            json={
                "path": "notes/a.txt",
                "content": "must-not-be-written",
                "expectedSha256": "0" * 64,
            },
        )
        updated = await client.patch(
            "/api/v1/conversations/conv/workspace/files",
            json={
                "path": "notes/a.txt",
                "newPath": "notes/b.txt",
                "content": "updated",
                "expectedSha256": hashlib.sha256(original.encode()).hexdigest(),
            },
        )
        unconfirmed = await client.delete(
            "/api/v1/conversations/conv/workspace/files",
            params={"path": "notes/b.txt", "confirm": False},
        )
        deleted = await client.delete(
            "/api/v1/conversations/conv/workspace/files",
            params={"path": "notes/b.txt", "confirm": True},
        )
        await client.delete(
            "/api/v1/conversations/conv/workspace/files",
            params={"path": "notes/existing.txt", "confirm": True},
        )
        deleted_directory = await client.delete(
            "/api/v1/conversations/conv/workspace/files",
            params={"path": "notes", "confirm": True},
        )

    assert directory.status_code == 200
    assert directory.json()["kind"] == "directory"
    assert created.status_code == 200
    assert created.json()["path"] == "notes/a.txt"
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "workspace_file_exists"
    assert rename_conflict.status_code == 409
    assert rename_conflict.json()["code"] == "workspace_file_exists"
    assert sha_conflict.status_code == 409
    assert sha_conflict.json()["code"] == "workspace_file_conflict"
    assert updated.status_code == 200
    assert updated.json()["path"] == "notes/b.txt"
    assert not (workspace / "notes" / "a.txt").exists()
    assert unconfirmed.status_code == 400
    assert unconfirmed.json()["code"] == "workspace_delete_confirmation_required"
    assert deleted.json() == {"ok": True}
    assert deleted_directory.json() == {"ok": True}
    assert not any(workspace.rglob("*.tmp"))
    for stored_file in local_store.root.rglob("*"):
        if stored_file.is_file():
            assert original.encode() not in stored_file.read_bytes()


async def test_overwrite_uses_atomic_replace(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "atomic"
    workspace.mkdir()
    target = workspace / "value.txt"
    target.write_text("old", encoding="utf-8")
    await bind_workspace(local_store, workspace)
    real_replace = os.replace
    replacements: list[tuple[Path, Path]] = []

    def tracked_replace(
        source: str | os.PathLike[str],
        dest: str | os.PathLike[str],
    ) -> None:
        replacements.append((Path(source), Path(dest)))
        real_replace(source, dest)

    monkeypatch.setattr(os, "replace", tracked_replace)
    async with api_client as client:
        response = await client.post(
            "/api/v1/conversations/conv/workspace/files",
            json={
                "path": "value.txt",
                "kind": "file",
                "content": "new",
                "overwrite": True,
            },
        )

    assert response.status_code == 200
    assert target.read_text(encoding="utf-8") == "new"
    assert replacements[-1][1] == target


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("../outside.txt", "path_escape_denied"),
        ("/tmp/outside.txt", "path_escape_denied"),
        (".git/hooks/pre-commit", "protected_path_denied"),
        (".ssh/config", "protected_path_denied"),
        (".gnupg/private-keys-v1.d/key", "protected_path_denied"),
    ],
)
async def test_path_traversal_absolute_and_protected_paths_are_rejected(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    path: str,
    code: str,
) -> None:
    workspace = tmp_path / "secure"
    workspace.mkdir()
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": path},
        )

    assert response.status_code == 403
    assert response.json()["code"] == code
    assert str(workspace.resolve()) not in str(response.json())


async def test_parent_and_target_symlink_escape_are_rejected(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "symlink-workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    (workspace / "linked-dir").symlink_to(outside, target_is_directory=True)
    (workspace / "linked-file").symlink_to(outside / "secret.txt")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        parent_escape = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "linked-dir/secret.txt"},
        )
        target_escape = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": "linked-file"},
        )

    assert parent_escape.status_code == 403
    assert parent_escape.json()["code"] == "path_symlink_denied"
    assert target_escape.status_code == 403
    assert target_escape.json()["code"] == "path_symlink_denied"
    assert "secret" not in str(parent_escape.json())
    assert "secret" not in str(target_escape.json())


async def test_data_dir_is_protected_even_when_inside_workspace(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    await bind_workspace(local_store, tmp_path)
    protected = local_store.root.relative_to(tmp_path) / "manifest.json"

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/conv/workspace/files/preview",
            params={"path": protected.as_posix()},
        )

    assert response.status_code == 403
    assert response.json()["code"] == "protected_path_denied"


async def test_missing_unbound_and_unknown_workspace_errors(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    await create_unbound_conversation(local_store)
    async with api_client as client:
        unbound = await client.get("/api/v1/conversations/conv/workspace/tree")
        unknown = await client.get("/api/v1/conversations/missing/workspace/tree")
        missing_workspace = tmp_path / "removed-workspace"
        missing_workspace.mkdir()
        await WorkspaceSettingsService(local_store).save_workspace(
            "conv", WorkspaceIn(workspacePath=str(missing_workspace))
        )
        missing_workspace.rmdir()
        missing = await client.get("/api/v1/conversations/conv/workspace/tree")

    assert unbound.status_code == 409
    assert unbound.json()["code"] == "workspace_not_bound"
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "conversation_not_found"
    assert missing.status_code == 404
    assert missing.json()["code"] == "workspace_missing"


async def test_tcc_permission_error_is_structured_and_io_uses_to_thread(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "Documents"
    workspace.mkdir()
    await bind_workspace(local_store, workspace)
    real_scandir = os.scandir
    real_to_thread = asyncio.to_thread
    thread_calls = 0

    def deny_documents(path: Any) -> Any:
        if Path(path) == workspace:
            raise PermissionError("operation not permitted")
        return real_scandir(path)

    async def tracked_to_thread(function: Any, /, *args: Any, **kwargs: Any) -> Any:
        nonlocal thread_calls
        thread_calls += 1
        return await real_to_thread(function, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", deny_documents)
    monkeypatch.setattr(asyncio, "to_thread", tracked_to_thread)
    async with api_client as client:
        response = await client.get("/api/v1/conversations/conv/workspace/tree")

    assert response.status_code == 403
    assert response.json() == {
        "code": "workspace_tcc_permission_denied",
        "message": "macOS 未授权访问该工作区，请在系统设置中允许访问后重试。",
        "detail": None,
    }
    assert thread_calls >= 1


async def test_tree_entry_limit_marks_response_truncated(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "large-directory"
    workspace.mkdir()
    for index in range(5):
        (workspace / f"file-{index}.txt").write_text("x", encoding="utf-8")
    await bind_workspace(local_store, workspace)
    monkeypatch.setattr(workspace_files_module, "TREE_ENTRY_LIMIT", 3)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/conv/workspace/tree", params={"depth": 1}
        )

    assert response.status_code == 200
    assert response.json()["truncated"] is True
    assert len(response.json()["entries"]) == 3


async def test_openapi_workspace_file_contract(api_client: AsyncClient) -> None:
    async with api_client as client:
        response = await client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    base = "/api/v1/conversations/{conversation_id}/workspace"
    assert set(paths[f"{base}/tree"]) == {"get"}
    assert set(paths[f"{base}/search"]) == {"get"}
    assert set(paths[f"{base}/files/preview"]) == {"get"}
    assert set(paths[f"{base}/files/media"]) == {"get"}
    assert set(paths[f"{base}/files/render"]) == {"get"}
    assert set(paths[f"{base}/files"]) == {"post", "patch", "delete"}
    tree_parameters = paths[f"{base}/tree"]["get"]["parameters"]
    assert {parameter["name"] for parameter in tree_parameters} == {
        "conversation_id",
        "path",
        "depth",
        "includeHidden",
    }
    schemas = response.json()["components"]["schemas"]
    assert set(schemas["WorkspaceFileCreateIn"]["properties"]) == {
        "path",
        "kind",
        "content",
        "overwrite",
    }
    assert set(schemas["WorkspaceFileUpdateIn"]["properties"]) == {
        "path",
        "newPath",
        "content",
        "expectedSha256",
    }
