from pathlib import Path

import pytest
from docx import Document
from httpx import AsyncClient
from PIL import Image
from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

from app.schemas.agent_runtime import WorkspaceIn
from app.schemas.conversations import ConversationCreateIn
from app.services.chat_history import ChatHistoryService
from app.services.workspace_settings import WorkspaceSettingsService
from app.store import LocalStore

pytestmark = pytest.mark.anyio


async def bind_workspace(store: LocalStore, workspace: Path) -> None:
    await ChatHistoryService(store).create_conversation(
        ConversationCreateIn(id="pptx-conv", title="PPTX 画布")
    )
    await WorkspaceSettingsService(store).save_workspace(
        "pptx-conv", WorkspaceIn(workspacePath=str(workspace))
    )


def build_canvas_pptx(path: Path, image_path: Path) -> None:
    presentation = Presentation()
    presentation.slide_width = Inches(13.333333)
    presentation.slide_height = Inches(7.5)
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    background = slide.background.fill
    background.solid()
    background.fore_color.rgb = RGBColor(0x12, 0x23, 0x34)

    rectangle = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(1.333333),
        Inches(0.75),
        Inches(4),
        Inches(1.5),
    )
    rectangle.fill.solid()
    rectangle.fill.fore_color.rgb = RGBColor(0x11, 0x22, 0x33)
    rectangle.line.color.rgb = RGBColor(0xAA, 0xBB, 0xCC)
    rectangle.line.width = Pt(2)
    paragraph = rectangle.text_frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.CENTER
    run = paragraph.add_run()
    run.text = "<画布文字>"
    run.font.size = Pt(24)
    run.font.color.rgb = RGBColor(0xFE, 0xDC, 0xBA)
    run.font.bold = True
    run.font.italic = True
    run.hyperlink.address = "https://external.invalid/private"

    table = slide.shapes.add_table(
        1,
        2,
        Inches(6),
        Inches(3),
        Inches(5),
        Inches(1),
    ).table
    table.cell(0, 0).text = "表格 A"
    table.cell(0, 1).text = "表格 B"
    slide.shapes.add_picture(
        str(image_path),
        Inches(10),
        Inches(0.5),
        width=Inches(2),
        height=Inches(1.5),
    )

    second = presentation.slides.add_slide(presentation.slide_layouts[6])
    text_box = second.shapes.add_textbox(Inches(2), Inches(2), Inches(5), Inches(1))
    text_box.text = "第二页"
    chart_data = ChartData()
    chart_data.categories = ["A", "B"]
    chart_data.add_series("系列", (1, 2))
    second.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(1),
        Inches(3),
        Inches(5),
        Inches(3),
        chart_data,
    )
    presentation.save(path)


def build_standard_pptx(path: Path) -> None:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text = (
        "标准比例"
    )
    presentation.save(path)


async def test_pptx_canvas_preserves_ratio_geometry_styles_table_and_image(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "canvas"
    workspace.mkdir()
    image_path = workspace / "embedded.png"
    Image.new("RGB", (20, 10), "red").save(image_path)
    build_canvas_pptx(workspace / "wide.pptx", image_path)
    build_standard_pptx(workspace / "standard.pptx")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        wide = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "wide.pptx", "slide": 1},
            headers={"Origin": "http://localhost:5173"},
        )
        standard = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "standard.pptx", "slide": 1},
        )

    assert wide.status_code == standard.status_code == 200
    assert wide.headers["x-uikana-slide-index"] == "1"
    assert wide.headers["x-uikana-slide-count"] == "2"
    assert wide.headers["x-uikana-preview-degraded"] == "false"
    assert wide.headers["x-uikana-preview-warnings"] == ""
    exposed_headers = wide.headers["access-control-expose-headers"].casefold()
    assert "x-uikana-slide-index" in exposed_headers
    assert "x-uikana-preview-warnings" in exposed_headers
    assert "aspect-ratio:16/9" in wide.text
    assert "aspect-ratio:4/3" in standard.text
    assert "left:10%" in wide.text
    assert "top:10%" in wide.text
    assert "width:30%" in wide.text
    assert "height:20%" in wide.text
    assert "z-index:1" in wide.text
    assert "background:#112233" in wide.text
    assert "border:2px solid #aabbcc" in wide.text
    assert "font-size:24pt" in wide.text
    assert "font-weight:700" in wide.text
    assert "font-style:italic" in wide.text
    assert "text-align:center" in wide.text
    assert "&lt;画布文字&gt;" in wide.text
    assert "表格 A" in wide.text and "表格 B" in wide.text
    assert 'src="data:image/png;base64,' in wide.text
    lowered = wide.text.lower()
    assert "<script" not in lowered
    assert " onerror=" not in lowered
    assert " onclick=" not in lowered
    assert "https://" not in lowered
    assert "http://" not in lowered
    assert " href=" not in lowered


async def test_pptx_all_slides_single_slide_and_degraded_headers(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "slides"
    workspace.mkdir()
    image_path = workspace / "embedded.png"
    Image.new("RGB", (4, 4), "blue").save(image_path)
    build_canvas_pptx(workspace / "deck.pptx", image_path)
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        all_slides = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "deck.pptx"},
        )
        second = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "deck.pptx", "slide": 2},
        )
        out_of_range = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "deck.pptx", "slide": 3},
        )

    assert all_slides.status_code == second.status_code == 200
    assert all_slides.headers["x-uikana-slide-index"] == "all"
    assert all_slides.headers["x-uikana-slide-count"] == "2"
    assert "<画布文字>" not in all_slides.text
    assert "第二页" in all_slides.text
    assert second.headers["x-uikana-slide-index"] == "2"
    assert second.headers["x-uikana-slide-count"] == "2"
    assert second.headers["x-uikana-preview-degraded"] == "true"
    assert "chart" in second.headers["x-uikana-preview-warnings"]
    assert "uikana-pptx-placeholder" in second.text
    assert "第二页" in second.text
    assert "画布文字" not in second.text
    assert out_of_range.status_code == 400
    assert out_of_range.json()["code"] == "workspace_preview_slide_out_of_range"


@pytest.mark.parametrize(
    ("name", "create"),
    [
        ("document.docx", "docx"),
        ("plain.txt", "text"),
        ("image.png", "image"),
        ("document.pdf", "pdf"),
    ],
)
async def test_slide_query_is_rejected_for_non_pptx(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    name: str,
    create: str,
) -> None:
    workspace = tmp_path / "non-pptx"
    workspace.mkdir()
    if create == "docx":
        document = Document()
        document.add_paragraph("DOCX")
        document.save(workspace / name)
    elif create == "image":
        Image.new("RGB", (4, 4), "red").save(workspace / name)
    elif create == "pdf":
        (workspace / name).write_bytes(b"%PDF-1.4\n%%EOF")
    else:
        (workspace / name).write_text("text", encoding="utf-8")
    await bind_workspace(local_store, workspace)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": name, "slide": 1},
        )

    assert response.status_code == 400
    assert response.json()["code"] == "workspace_preview_slide_unsupported"


async def test_pptx_embedded_image_dimension_budget_is_enforced(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import workspace_preview as workspace_preview_module

    workspace = tmp_path / "image-budget"
    workspace.mkdir()
    image_path = workspace / "large.png"
    Image.new("RGB", (20, 10), "red").save(image_path)
    build_canvas_pptx(workspace / "deck.pptx", image_path)
    await bind_workspace(local_store, workspace)
    monkeypatch.setattr(workspace_preview_module, "PPTX_IMAGE_PIXEL_LIMIT", 100)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "deck.pptx", "slide": 1},
        )

    assert response.status_code == 422
    assert response.json()["code"] == "workspace_preview_limit_exceeded"


async def test_pptx_embedded_images_use_cumulative_decoded_pixel_budget(
    api_client: AsyncClient,
    local_store: LocalStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import workspace_preview as workspace_preview_module

    workspace = tmp_path / "decoded-budget"
    workspace.mkdir()
    image_path = workspace / "image.png"
    Image.new("RGB", (20, 10), "blue").save(image_path)
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    slide.shapes.add_picture(str(image_path), Inches(1), Inches(1))
    slide.shapes.add_picture(str(image_path), Inches(4), Inches(1))
    presentation.save(workspace / "deck.pptx")
    await bind_workspace(local_store, workspace)
    monkeypatch.setattr(workspace_preview_module, "PPTX_TOTAL_DECODED_PIXEL_LIMIT", 300)

    async with api_client as client:
        response = await client.get(
            "/api/v1/conversations/pptx-conv/workspace/files/render",
            params={"path": "deck.pptx", "slide": 1},
        )

    assert response.status_code == 422
    assert response.json()["code"] == "workspace_preview_limit_exceeded"
