import zipfile
from pathlib import Path

import pytest
from docx import Document
from httpx import AsyncClient
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches
from pypdf import PdfWriter

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services import workspace_preview as workspace_preview_module
from app.services.chat_history import ChatHistoryService
from app.services.workspace_files import WorkspaceFileService
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def bind_workspace(store: LocalStore, workspace: Path) -> None:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id="media-conv", title="媒体工作区")
    )
    await WorkspaceSettingsService(store).save_workspace(
        "media-conv", WorkspaceIn(workspacePath=str(workspace))
    )


def create_pdf(path: Path, *, encrypted: bool = False) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    if encrypted:
        writer.encrypt("secret")
    with path.open("wb") as handle:
        writer.write(handle)


def create_docx(path: Path, text: str) -> None:
    document = Document()
    document.add_heading("标题", level=1)
    document.add_paragraph(text)
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "表格内容"
    document.save(path)


def create_xlsx(path: Path, text: str) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "数据"
    sheet["A1"] = text
    sheet["B1"] = "普通值"
    workbook.save(path)


def create_pptx(path: Path, text: str) -> None:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
    box.text = text
    presentation.save(path)


async def test_preview_media_render_and_legacy_text_contract(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "plain.txt").write_text("你好", encoding="utf-8")
    Image.new("RGB", (8, 6), "red").save(workspace / "image.png")
    create_pdf(workspace / "document.pdf")
    create_docx(workspace / "document.docx", "DOCX 正文")
    create_xlsx(workspace / "book.xlsx", "XLSX 单元格")
    create_pptx(workspace / "slides.pptx", "PPTX 文本")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        previews = {}
        for name in (
            "plain.txt",
            "image.png",
            "document.pdf",
            "document.docx",
            "book.xlsx",
            "slides.pptx",
        ):
            response = await client.get(
                "/api/v1/conversations/media-conv/workspace/files/preview",
                params={"path": name},
            )
            assert response.status_code == 200, response.text
            previews[name] = response.json()
        image = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "image.png"},
        )
        pdf = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "document.pdf"},
        )
        docx = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "document.docx"},
        )
        xlsx = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "book.xlsx"},
        )
        pptx = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "slides.pptx"},
        )

    text = previews["plain.txt"]
    assert text["content"] == "你好"
    assert text["previewKind"] == "text"
    assert text["mimeType"] == "text/plain;charset=utf-8"
    assert text["mediaAvailable"] is False
    assert text["renderAvailable"] is False
    assert text["editable"] is True
    assert text["itemCount"] is None
    assert text["itemCountKind"] is None

    expected = {
        "image.png": ("image", "image/png", True, False, None, None),
        "document.pdf": ("pdf", "application/pdf", True, False, 1, "pages"),
        "document.docx": (
            "docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            False,
            True,
            None,
            None,
        ),
        "book.xlsx": (
            "xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            False,
            True,
            1,
            "sheets",
        ),
        "slides.pptx": (
            "pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            False,
            True,
            1,
            "slides",
        ),
    }
    for name, values in expected.items():
        body = previews[name]
        assert (
            body["previewKind"],
            body["mimeType"],
            body["mediaAvailable"],
            body["renderAvailable"],
            body["itemCount"],
            body["itemCountKind"],
        ) == values
        assert body["binary"] is True
        assert body["content"] is None
        assert body["encoding"] is None
        assert body["editable"] is False

    assert image.content == (workspace / "image.png").read_bytes()
    assert image.headers["content-type"].startswith("image/png")
    assert pdf.content == (workspace / "document.pdf").read_bytes()
    for response, marker in (
        (docx, "DOCX 正文"),
        (xlsx, "XLSX 单元格"),
        (pptx, "PPTX 文本"),
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-security-policy"] == (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        )
        assert marker in response.text


async def test_media_supports_single_range_and_rejects_invalid_range(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "range"
    workspace.mkdir()
    Image.new("RGB", (4, 4), "blue").save(workspace / "range.webp", "WEBP")
    await bind_workspace(local_store, workspace)
    payload = (workspace / "range.webp").read_bytes()

    async with api_client as client:
        partial = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "range.webp"},
            headers={"Range": "bytes=2-8"},
        )
        suffix = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "range.webp"},
            headers={"Range": "bytes=-5"},
        )
        invalid = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "range.webp"},
            headers={"Range": "bytes=0-1,3-4"},
        )

    assert partial.status_code == 206
    assert partial.content == payload[2:9]
    assert partial.headers["content-range"] == f"bytes 2-8/{len(payload)}"
    assert partial.headers["accept-ranges"] == "bytes"
    assert suffix.status_code == 206
    assert suffix.content == payload[-5:]
    assert invalid.status_code == 416
    assert invalid.json()["code"] == "workspace_preview_invalid"


@pytest.mark.parametrize(
    ("name", "payload", "code"),
    [
        (
            "vector.svg",
            b"<svg><script>alert(1)</script></svg>",
            "workspace_preview_unsupported",
        ),
        ("legacy.doc", b"\xd0\xcf\x11\xe0legacy", "workspace_preview_unsupported"),
        ("macro.docm", b"PK\x03\x04macro", "workspace_preview_unsupported"),
        ("photo.heic", b"\x00\x00\x00\x18ftypheic", "workspace_preview_unsupported"),
        ("fake.png", b"not-a-png", "workspace_preview_invalid"),
        ("fake.pdf", b"not-a-pdf", "workspace_preview_invalid"),
    ],
)
async def test_unsupported_and_disguised_media_are_rejected(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    name: str,
    payload: bytes,
    code: str,
) -> None:
    workspace = tmp_path / "invalid"
    workspace.mkdir()
    (workspace / name).write_bytes(payload)
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/preview",
            params={"path": name},
        )

    if code == "workspace_preview_unsupported":
        assert response.status_code == 200
        assert response.json()["previewKind"] == "unsupported"
        assert response.json()["mediaAvailable"] is False
        assert response.json()["renderAvailable"] is False
    else:
        assert response.status_code in {400, 413, 415, 422}
        assert response.json()["code"] == code
    assert str(workspace) not in response.text


async def test_render_escapes_user_content_and_never_emits_active_content(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "escape"
    workspace.mkdir()
    hostile = '<script>alert(1)</script><img src="https://evil.test/x" onerror="x">'
    create_docx(workspace / "hostile.docx", hostile)
    create_xlsx(workspace / "hostile.xlsx", hostile)
    create_pptx(workspace / "hostile.pptx", hostile)
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        responses = [
            await client.get(
                "/api/v1/conversations/media-conv/workspace/files/render",
                params={"path": name},
            )
            for name in ("hostile.docx", "hostile.xlsx", "hostile.pptx")
        ]

    for response in responses:
        lowered = response.text.lower()
        assert response.status_code == 200
        assert "<script" not in lowered
        assert "<img" not in lowered
        assert ' onerror="' not in lowered
        assert ' src="' not in lowered
        assert ' href="' not in lowered
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text


async def test_encrypted_corrupt_zip_traversal_bomb_and_limits_are_rejected(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "limits"
    workspace.mkdir()
    create_pdf(workspace / "encrypted.pdf", encrypted=True)
    (workspace / "broken.docx").write_bytes(b"PK\x03\x04broken")
    with zipfile.ZipFile(workspace / "traversal.docx", "w") as archive:
        archive.writestr("../escape.xml", "x")
        archive.writestr("[Content_Types].xml", "<Types/>")
    with zipfile.ZipFile(
        workspace / "bomb.xlsx", "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types '
            'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.'
            'spreadsheetml.sheet.main+xml"/></Types>',
        )
        archive.writestr("xl/workbook.xml", "0" * 10000)
    Image.new("RGB", (5, 5), "green").save(workspace / "large.png")
    await bind_workspace(local_store, workspace)

    monkeypatch.setattr(workspace_preview_module, "IMAGE_LIMIT", 10)
    async with api_client as client:
        encrypted = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/preview",
            params={"path": "encrypted.pdf"},
        )
        broken = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/preview",
            params={"path": "broken.docx"},
        )
        traversal = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/preview",
            params={"path": "traversal.docx"},
        )
        bomb = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/preview",
            params={"path": "bomb.xlsx"},
        )
        too_large = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/preview",
            params={"path": "large.png"},
        )

    assert encrypted.json()["code"] == "workspace_preview_encrypted"
    assert broken.json()["code"] == "workspace_preview_invalid"
    assert traversal.json()["code"] == "workspace_preview_invalid"
    assert bomb.json()["code"] == "workspace_preview_limit_exceeded"
    assert too_large.json()["code"] == "workspace_preview_too_large"


async def test_media_and_render_repeat_path_and_symlink_checks(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "secure"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    Image.new("RGB", (3, 3), "black").save(outside / "secret.png")
    create_docx(outside / "secret.docx", "secret")
    (workspace / "image-link.png").symlink_to(outside / "secret.png")
    (workspace / "doc-link.docx").symlink_to(outside / "secret.docx")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        escaped = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "../outside/secret.png"},
        )
        image_link = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "image-link.png"},
        )
        doc_link = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "doc-link.docx"},
        )

    assert escaped.json()["code"] == "path_escape_denied"
    assert image_link.json()["code"] == "path_symlink_denied"
    assert doc_link.json()["code"] == "path_symlink_denied"


async def test_media_rejects_symlink_swapped_after_path_validation(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "race-workspace"
    outside = tmp_path / "race-outside"
    workspace.mkdir()
    outside.mkdir()
    Image.new("RGB", (3, 3), "green").save(workspace / "image.png")
    Image.new("RGB", (3, 3), "red").save(outside / "secret.png")
    await bind_workspace(local_store, workspace)
    original_resolve = WorkspaceFileService._resolve_path
    swapped = False

    def swap_after_validation(
        service: WorkspaceFileService,
        root: Path,
        value: str | None,
        *,
        allow_root: bool = False,
        for_create: bool = False,
    ) -> tuple[str, Path]:
        nonlocal swapped
        result = original_resolve(
            service,
            root,
            value,
            allow_root=allow_root,
            for_create=for_create,
        )
        if value == "image.png" and not swapped:
            swapped = True
            (workspace / "image.png").rename(workspace / "image-original.png")
            (workspace / "image.png").symlink_to(outside / "secret.png")
        return result

    monkeypatch.setattr(WorkspaceFileService, "_resolve_path", swap_after_validation)
    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/media",
            params={"path": "image.png"},
        )

    assert response.status_code == 403
    assert response.json()["code"] == "path_symlink_denied"
    assert (outside / "secret.png").read_bytes() not in response.content


async def test_office_render_rejects_large_dom_budget(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = tmp_path / "render-budget"
    workspace.mkdir()
    create_xlsx(workspace / "budget.xlsx", "first")
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["one", "two"])
    workbook.save(workspace / "budget.xlsx")
    await bind_workspace(local_store, workspace)
    monkeypatch.setattr(workspace_preview_module, "XLSX_RENDER_CELL_LIMIT", 1)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "budget.xlsx"},
        )

    assert response.status_code == 422
    assert response.json()["code"] == "workspace_preview_limit_exceeded"


async def test_pptx_visual_canvas_slide_query_and_degraded_headers(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "pptx-canvas"
    workspace.mkdir()
    image_path = workspace / "embedded.png"
    Image.new("RGB", (24, 16), "blue").save(image_path)

    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    first = presentation.slides.add_slide(presentation.slide_layouts[6])
    rectangle = first.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(1),
        Inches(1),
        Inches(4),
        Inches(1.5),
    )
    rectangle.fill.solid()
    rectangle.fill.fore_color.rgb = RGBColor(0x12, 0x34, 0x56)
    rectangle.line.color.rgb = RGBColor(0xAA, 0xBB, 0xCC)
    run = rectangle.text_frame.paragraphs[0].add_run()
    run.text = "视觉标题"
    run.font.bold = True
    run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    first.shapes.add_picture(
        str(image_path), Inches(7), Inches(1), Inches(2), Inches(1.5)
    )
    table = first.shapes.add_table(
        1, 2, Inches(1), Inches(4), Inches(5), Inches(1)
    ).table
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "状态"

    second = presentation.slides.add_slide(presentation.slide_layouts[6])
    chart_data = ChartData()
    chart_data.categories = ["A", "B"]
    chart_data.add_series("数量", (1, 2))
    second.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(1),
        Inches(1),
        Inches(6),
        Inches(4),
        chart_data,
    )
    presentation.save(workspace / "visual.pptx")
    create_docx(workspace / "document.docx", "正文")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        first_page = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "visual.pptx", "slide": 1},
        )
        second_page = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "visual.pptx", "slide": 2},
        )
        out_of_range = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "visual.pptx", "slide": 3},
        )
        unsupported = await client.get(
            "/api/v1/conversations/media-conv/workspace/files/render",
            params={"path": "document.docx", "slide": 1},
        )

    assert first_page.status_code == 200
    assert first_page.headers["x-uikana-slide-index"] == "1"
    assert first_page.headers["x-uikana-slide-count"] == "2"
    assert first_page.headers["x-uikana-preview-degraded"] == "false"
    assert "视觉标题" in first_page.text
    assert 'class="ppt-slide"' in first_page.text
    assert "aspect-ratio:" in first_page.text
    assert "left:7.5002%" in first_page.text
    assert "background:#123456" in first_page.text
    assert "data:image/png;base64," in first_page.text
    assert "项目" in first_page.text
    assert "<script" not in first_page.text.casefold()
    assert "https://" not in first_page.text.casefold()

    assert second_page.status_code == 200
    assert second_page.headers["x-uikana-slide-index"] == "2"
    assert second_page.headers["x-uikana-preview-degraded"] == "true"
    assert "chart" in second_page.headers["x-uikana-preview-warnings"]
    assert "图表已简化" in second_page.text

    assert out_of_range.status_code == 400
    assert out_of_range.json()["code"] == "workspace_preview_slide_out_of_range"
    assert unsupported.status_code == 400
    assert unsupported.json()["code"] == "workspace_preview_slide_unsupported"
