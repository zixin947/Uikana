from __future__ import annotations

import base64
import html
import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal, NoReturn
from xml.etree import ElementTree

from docx import Document
from openpyxl import load_workbook  # type: ignore[import-untyped]
from PIL import Image, UnidentifiedImageError
from pptx import Presentation
from pptx.enum.text import PP_ALIGN
from pypdf import PdfReader

from app.errors import ApiError
from app.schemas.workspace_files import (
    WorkspacePreviewItemCountKind,
    WorkspacePreviewKind,
)

IMAGE_LIMIT = 20 * 1024 * 1024
PDF_LIMIT = 50 * 1024 * 1024
DOCX_LIMIT = 20 * 1024 * 1024
XLSX_LIMIT = 25 * 1024 * 1024
PPTX_LIMIT = 30 * 1024 * 1024
OOXML_ENTRY_LIMIT = 5_000
OOXML_UNCOMPRESSED_LIMIT = 100 * 1024 * 1024
OOXML_RATIO_LIMIT = 100
OOXML_CONTENT_TYPES_LIMIT = 1024 * 1024
RENDER_TEXT_LIMIT = 2 * 1024 * 1024
RENDER_HTML_LIMIT = 30 * 1024 * 1024
RENDER_NODE_LIMIT = 50_000
XLSX_RENDER_CELL_LIMIT = 50_000
PPTX_IMAGE_COUNT_LIMIT = 50
PPTX_SINGLE_IMAGE_LIMIT = 5 * 1024 * 1024
PPTX_TOTAL_IMAGE_LIMIT = 20 * 1024 * 1024
PPTX_IMAGE_DIMENSION_LIMIT = 20_000
PPTX_IMAGE_PIXEL_LIMIT = 40_000_000
PPTX_IMAGE_FRAME_LIMIT = 100
PPTX_IMAGE_DECODED_PIXEL_LIMIT = 40_000_000
PPTX_TOTAL_DECODED_PIXEL_LIMIT = 200_000_000

IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
OFFICE_MIME = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    ),
}
UNSUPPORTED_EXTENSIONS = {
    ".svg",
    ".heic",
    ".heif",
    ".doc",
    ".xls",
    ".ppt",
    ".docm",
    ".dotm",
    ".xlsm",
    ".xltm",
    ".pptm",
    ".potm",
    ".ppsm",
}
OOXML_MAIN_CONTENT_TYPES = {
    ".docx": (
        "application/vnd.openxmlformats-officedocument."
        "wordprocessingml.document.main+xml"
    ),
    ".xlsx": (
        "application/vnd.openxmlformats-officedocument." "spreadsheetml.sheet.main+xml"
    ),
    ".pptx": (
        "application/vnd.openxmlformats-officedocument."
        "presentationml.presentation.main+xml"
    ),
}


@dataclass(frozen=True)
class PreviewMetadata:
    kind: WorkspacePreviewKind
    mime_type: str | None
    media_available: bool = False
    render_available: bool = False
    item_count: int | None = None
    item_count_kind: WorkspacePreviewItemCountKind | None = None


@dataclass(frozen=True)
class OfficeRenderResult:
    content: str
    slide_index: int | None = None
    slide_count: int | None = None
    warnings: tuple[str, ...] = ()


@dataclass
class SafeHtmlBuilder:
    parts: list[str] = field(default_factory=list)
    text_chars: int = 0
    html_bytes: int = 0
    nodes: int = 0

    def add(self, fragment: str, *, text_chars: int = 0, nodes: int = 1) -> None:
        next_text = self.text_chars + text_chars
        next_bytes = self.html_bytes + len(fragment.encode("utf-8"))
        next_nodes = self.nodes + nodes
        if (
            next_text > RENDER_TEXT_LIMIT
            or next_bytes > RENDER_HTML_LIMIT
            or next_nodes > RENDER_NODE_LIMIT
        ):
            _fail(
                "workspace_preview_limit_exceeded",
                "Office 预览输出超过安全限制。",
            )
        self.parts.append(fragment)
        self.text_chars = next_text
        self.html_bytes = next_bytes
        self.nodes = next_nodes

    def render(self) -> str:
        return "".join(self.parts)


def preview_payload_limit(name: str) -> int | None:
    suffix = Path(name).suffix.casefold()
    return {
        **{extension: IMAGE_LIMIT for extension in IMAGE_MIME},
        ".pdf": PDF_LIMIT,
        ".docx": DOCX_LIMIT,
        ".xlsx": XLSX_LIMIT,
        ".pptx": PPTX_LIMIT,
        **{extension: 0 for extension in UNSUPPORTED_EXTENSIONS},
    }.get(suffix)


def inspect_supported_file(
    name: str, payload: bytes, size: int
) -> PreviewMetadata | None:
    suffix = Path(name).suffix.casefold()
    if suffix in IMAGE_MIME:
        return _inspect_image(payload, size, suffix)
    if suffix == ".pdf":
        return _inspect_pdf(payload, size)
    if suffix in OFFICE_MIME:
        return _inspect_office(payload, size, suffix)
    if suffix in UNSUPPORTED_EXTENSIONS:
        return PreviewMetadata("unsupported", None)
    if _recognized_signature(payload[:16]):
        _fail("workspace_preview_invalid", "文件扩展名与文件内容不一致。")
    return None


def read_media(name: str, payload: bytes, size: int) -> tuple[bytes, str]:
    metadata = inspect_supported_file(name, payload, size)
    if metadata is None or not metadata.media_available or metadata.mime_type is None:
        _fail("workspace_preview_unsupported", "该文件类型不支持媒体预览。", 415)
    return payload, metadata.mime_type


def render_office(
    name: str, payload: bytes, size: int, slide: int | None = None
) -> OfficeRenderResult:
    suffix = Path(name).suffix.casefold()
    if slide is not None and suffix != ".pptx":
        _fail(
            "workspace_preview_slide_unsupported",
            "只有 PPTX 预览支持选择幻灯片。",
            400,
        )
    metadata = inspect_supported_file(name, payload, size)
    if metadata is None or not metadata.render_available:
        _fail("workspace_preview_unsupported", "该文件类型不支持 Office 预览。", 415)
    try:
        if suffix == ".docx":
            body = _render_docx(name, payload)
        elif suffix == ".xlsx":
            body = _render_xlsx(payload)
        else:
            body, slide_index, slide_count, warnings = _render_pptx(payload, slide)
            return OfficeRenderResult(
                _html_document(name, body),
                slide_index=slide_index,
                slide_count=slide_count,
                warnings=tuple(sorted(warnings)),
            )
    except ApiError:
        raise
    except Exception as error:
        raise ApiError(
            422, "workspace_preview_invalid", "Office 文件已损坏或无法安全解析。"
        ) from error
    return OfficeRenderResult(_html_document(name, body))


def _inspect_image(payload: bytes, size: int, suffix: str) -> PreviewMetadata:
    _assert_size(size, IMAGE_LIMIT)
    signature = payload[:16]
    valid_signature = (
        suffix == ".png"
        and signature.startswith(b"\x89PNG\r\n\x1a\n")
        or suffix in {".jpg", ".jpeg"}
        and signature.startswith(b"\xff\xd8\xff")
        or suffix == ".gif"
        and signature.startswith((b"GIF87a", b"GIF89a"))
        or suffix == ".webp"
        and signature.startswith(b"RIFF")
        and signature[8:12] == b"WEBP"
    )
    if not valid_signature:
        _fail("workspace_preview_invalid", "图片扩展名与文件内容不一致。")
    try:
        with Image.open(io.BytesIO(payload)) as image:
            width, height = image.size
            frames = int(getattr(image, "n_frames", 1))
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ApiError(
            422, "workspace_preview_invalid", "图片已损坏或格式无效。"
        ) from error
    if width > 20_000 or height > 20_000 or width * height > 40_000_000:
        _fail("workspace_preview_limit_exceeded", "图片尺寸超过安全预览限制。")
    if suffix == ".gif" and frames > 100:
        _fail("workspace_preview_limit_exceeded", "GIF 帧数超过安全预览限制。")
    return PreviewMetadata("image", IMAGE_MIME[suffix], media_available=True)


def _inspect_pdf(payload: bytes, size: int) -> PreviewMetadata:
    _assert_size(size, PDF_LIMIT)
    if payload[:5] != b"%PDF-":
        _fail("workspace_preview_invalid", "PDF 扩展名与文件内容不一致。")
    try:
        reader = PdfReader(io.BytesIO(payload), strict=True)
        if reader.is_encrypted:
            _fail("workspace_preview_encrypted", "加密 PDF 暂不支持预览。")
        pages = len(reader.pages)
    except ApiError:
        raise
    except Exception as error:
        raise ApiError(
            422, "workspace_preview_invalid", "PDF 已损坏或格式无效。"
        ) from error
    if pages > 300:
        _fail("workspace_preview_limit_exceeded", "PDF 页数超过安全预览限制。")
    return PreviewMetadata(
        "pdf",
        "application/pdf",
        media_available=True,
        item_count=pages,
        item_count_kind="pages",
    )


def _inspect_office(payload: bytes, size: int, suffix: str) -> PreviewMetadata:
    size_limits = {".docx": DOCX_LIMIT, ".xlsx": XLSX_LIMIT, ".pptx": PPTX_LIMIT}
    _assert_size(size, size_limits[suffix])
    _validate_ooxml_archive(payload, suffix)
    try:
        source = io.BytesIO(payload)
        if suffix == ".docx":
            document = Document(source)
            cells = [
                cell
                for table in document.tables
                for row in table.rows
                for cell in row.cells
            ]
            paragraphs = len(document.paragraphs) + sum(
                len(cell.paragraphs) for cell in cells
            )
            if paragraphs > 20_000 or len(cells) > 50_000:
                _fail("workspace_preview_limit_exceeded", "DOCX 内容超过安全预览限制。")
            count = None
            count_kind: WorkspacePreviewItemCountKind | None = None
            kind: Literal["docx", "xlsx", "pptx"] = "docx"
        elif suffix == ".xlsx":
            workbook = load_workbook(
                source, read_only=True, data_only=True, keep_links=False
            )
            try:
                if len(workbook.worksheets) > 50:
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "XLSX 工作表数量超过安全预览限制。",
                    )
                non_empty = 0
                for sheet in workbook.worksheets:
                    for row in sheet.iter_rows():
                        for cell in row:
                            if cell.value is None:
                                continue
                            non_empty += 1
                            if len(str(cell.value)) > 10_000 or non_empty > 200_000:
                                _fail(
                                    "workspace_preview_limit_exceeded",
                                    "XLSX 内容超过安全预览限制。",
                                )
                count = len(workbook.worksheets)
            finally:
                workbook.close()
            count_kind = "sheets"
            kind = "xlsx"
        else:
            presentation = Presentation(source)
            shapes = sum(
                _shape_count(shape)
                for slide in presentation.slides
                for shape in slide.shapes
            )
            if len(presentation.slides) > 200 or shapes > 20_000:
                _fail("workspace_preview_limit_exceeded", "PPTX 内容超过安全预览限制。")
            count = len(presentation.slides)
            count_kind = "slides"
            kind = "pptx"
    except ApiError:
        raise
    except Exception as error:
        raise ApiError(
            422, "workspace_preview_invalid", "Office 文件已损坏或无法安全解析。"
        ) from error
    return PreviewMetadata(
        kind,
        OFFICE_MIME[suffix],
        render_available=True,
        item_count=count,
        item_count_kind=count_kind,
    )


def _validate_ooxml_archive(payload: bytes, suffix: str) -> None:
    expected_parts = {
        ".docx": "word/document.xml",
        ".xlsx": "xl/workbook.xml",
        ".pptx": "ppt/presentation.xml",
    }
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            infos = archive.infolist()
            if len(infos) > OOXML_ENTRY_LIMIT:
                _fail("workspace_preview_limit_exceeded", "Office 压缩包条目过多。")
            names = {info.filename for info in infos}
            if (
                "[Content_Types].xml" not in names
                or expected_parts[suffix] not in names
            ):
                _fail("workspace_preview_invalid", "Office 扩展名与文档类型不一致。")
            _validate_content_types(
                archive.read("[Content_Types].xml"),
                expected_parts[suffix],
                OOXML_MAIN_CONTENT_TYPES[suffix],
            )
            total = 0
            for info in infos:
                normalized_name = info.filename.replace("\\", "/")
                path = PurePosixPath(normalized_name)
                if (
                    not normalized_name
                    or "\x00" in normalized_name
                    or path.is_absolute()
                    or ".." in path.parts
                    or ":" in path.parts[0]
                ):
                    _fail("workspace_preview_invalid", "Office 压缩包包含不安全路径。")
                total += info.file_size
                if total > OOXML_UNCOMPRESSED_LIMIT:
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "Office 解压大小超过安全限制。",
                    )
                if info.file_size > 0 and info.compress_size == 0:
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "Office 压缩比超过安全限制。",
                    )
                if (
                    info.compress_size
                    and info.file_size / info.compress_size > OOXML_RATIO_LIMIT
                ):
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "Office 压缩比超过安全限制。",
                    )
                lowered = info.filename.casefold()
                if lowered.endswith("vbaproject.bin") or "/macros/" in lowered:
                    _fail(
                        "workspace_preview_unsupported",
                        "包含宏的 Office 文件不支持预览。",
                        415,
                    )
    except ApiError:
        raise
    except (zipfile.BadZipFile, OSError) as error:
        raise ApiError(
            422, "workspace_preview_invalid", "Office 文件不是有效的 OOXML 文档。"
        ) from error


def _validate_content_types(
    payload: bytes,
    expected_part: str,
    expected_content_type: str,
) -> None:
    if len(payload) > OOXML_CONTENT_TYPES_LIMIT:
        _fail("workspace_preview_limit_exceeded", "Office 类型清单超过安全限制。")
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as error:
        raise ApiError(
            422,
            "workspace_preview_invalid",
            "Office 类型清单格式无效。",
        ) from error
    expected_name = f"/{expected_part}"
    for node in root:
        if not node.tag.endswith("Override"):
            continue
        if (
            node.attrib.get("PartName") == expected_name
            and node.attrib.get("ContentType") == expected_content_type
        ):
            return
    _fail("workspace_preview_invalid", "Office 扩展名与内容类型不一致。")


def _recognized_signature(signature: bytes) -> bool:
    return bool(
        signature.startswith(b"\x89PNG\r\n\x1a\n")
        or signature.startswith(b"\xff\xd8\xff")
        or signature.startswith((b"GIF87a", b"GIF89a"))
        or signature.startswith(b"%PDF-")
        or (
            signature.startswith(b"RIFF")
            and len(signature) >= 12
            and signature[8:12] == b"WEBP"
        )
    )


def _render_docx(name: str, payload: bytes) -> str:
    document = Document(io.BytesIO(payload))
    builder = SafeHtmlBuilder()
    title = html.escape(name)
    builder.add(f"<h1>{title}</h1>", text_chars=len(name))
    for paragraph in document.paragraphs:
        text = paragraph.text
        builder.add(f"<p>{html.escape(text)}</p>", text_chars=len(text))
    for table in document.tables:
        builder.add("<table>")
        for row in table.rows:
            builder.add("<tr>")
            for cell in row.cells:
                text = cell.text
                builder.add(f"<td>{html.escape(text)}</td>", text_chars=len(text))
            builder.add("</tr>", nodes=0)
        builder.add("</table>", nodes=0)
    return builder.render()


def _render_xlsx(payload: bytes) -> str:
    workbook = load_workbook(
        io.BytesIO(payload), read_only=True, data_only=True, keep_links=False
    )
    try:
        builder = SafeHtmlBuilder()
        rendered_cells = 0
        for sheet in workbook.worksheets:
            title = html.escape(sheet.title)
            builder.add(
                f"<section><h2>{title}</h2><table>",
                text_chars=len(sheet.title),
                nodes=3,
            )
            for row in sheet.iter_rows():
                values = [cell.value for cell in row]
                last_non_empty = -1
                for index, value in enumerate(values):
                    if value is not None:
                        last_non_empty = index
                if last_non_empty < 0:
                    continue
                visible_values = values[: last_non_empty + 1]
                rendered_cells += len(visible_values)
                if rendered_cells > XLSX_RENDER_CELL_LIMIT:
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "XLSX 预览单元格数量超过安全限制。",
                    )
                builder.add("<tr>")
                for value in visible_values:
                    text = "" if value is None else str(value)
                    builder.add(f"<td>{html.escape(text)}</td>", text_chars=len(text))
                builder.add("</tr>", nodes=0)
            builder.add("</table></section>", nodes=0)
        return builder.render()
    finally:
        workbook.close()


def _render_pptx(
    payload: bytes, selected_slide: int | None
) -> tuple[str, int | None, int, set[str]]:
    presentation = Presentation(io.BytesIO(payload))
    slide_count = len(presentation.slides)
    if selected_slide is not None and not 1 <= selected_slide <= slide_count:
        _fail(
            "workspace_preview_slide_out_of_range",
            "幻灯片页码超出范围。",
            400,
        )
    slide_indexes = (
        [selected_slide - 1] if selected_slide is not None else list(range(slide_count))
    )
    builder = SafeHtmlBuilder()
    warnings: set[str] = set()
    embedded_image_bytes = 0
    embedded_image_count = 0
    embedded_decoded_pixels = 0
    slide_width = max(1, int(presentation.slide_width or 1))
    slide_height = max(1, int(presentation.slide_height or 1))
    ratio = _aspect_ratio(slide_width, slide_height)
    builder.add('<main class="ppt-deck">')
    for slide_index in slide_indexes:
        slide = presentation.slides[slide_index]
        title = f"幻灯片 {slide_index + 1}"
        background = _fill_color(getattr(slide.background, "fill", None)) or "#ffffff"
        builder.add(
            '<section class="ppt-page">'
            f'<div class="ppt-page-label">{title}</div>'
            '<div class="ppt-slide" '
            f'style="aspect-ratio:{ratio};background:{background}">',
            text_chars=len(title),
            nodes=3,
        )
        for z_index, shape in enumerate(slide.shapes, start=1):
            if getattr(shape, "has_table", False):
                _render_pptx_table(builder, shape, slide_width, slide_height, z_index)
                continue
            if getattr(shape, "has_chart", False):
                warnings.add("chart")
                _render_pptx_placeholder(
                    builder,
                    shape,
                    slide_width,
                    slide_height,
                    z_index,
                    "图表已简化",
                )
                continue

            shape_xml = str(
                getattr(getattr(shape, "_element", None), "xml", "")
            ).casefold()
            if "diagram" in shape_xml or "smartart" in shape_xml:
                warnings.add("smartart")
                _render_pptx_placeholder(
                    builder,
                    shape,
                    slide_width,
                    slide_height,
                    z_index,
                    "SmartArt 已简化",
                )
                continue

            image = getattr(shape, "image", None)
            if image is not None:
                blob = bytes(image.blob)
                embedded_image_count += 1
                embedded_image_bytes += len(blob)
                if (
                    embedded_image_count > PPTX_IMAGE_COUNT_LIMIT
                    or len(blob) > PPTX_SINGLE_IMAGE_LIMIT
                    or embedded_image_bytes > PPTX_TOTAL_IMAGE_LIMIT
                ):
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "PPTX 内嵌图片超过安全预览限制。",
                    )
                data_url, decoded_pixels = _safe_pptx_image_data_url(blob)
                embedded_decoded_pixels += decoded_pixels
                if embedded_decoded_pixels > PPTX_TOTAL_DECODED_PIXEL_LIMIT:
                    _fail(
                        "workspace_preview_limit_exceeded",
                        "PPTX 内嵌图片解码总量超过安全限制。",
                    )
                style = _shape_position_style(shape, slide_width, slide_height, z_index)
                builder.add(
                    '<img class="ppt-image" '
                    f'style="{style}" src="{data_url}" alt="" />',
                    nodes=1,
                )
                continue

            if getattr(shape, "has_text_frame", False):
                _render_pptx_text_shape(
                    builder,
                    shape,
                    slide_width,
                    slide_height,
                    z_index,
                    warnings,
                )
                continue

            if getattr(shape, "shape_type", None) is not None:
                warnings.add("unsupported-shape")
                _render_pptx_shape_box(
                    builder, shape, slide_width, slide_height, z_index
                )
        builder.add("</div></section>", nodes=0)
    builder.add("</main>", nodes=0)
    return builder.render(), selected_slide, slide_count, warnings


def _render_pptx_text_shape(
    builder: SafeHtmlBuilder,
    shape: object,
    slide_width: int,
    slide_height: int,
    z_index: int,
    warnings: set[str],
) -> None:
    style = _shape_position_style(shape, slide_width, slide_height, z_index)
    fill = _fill_color(getattr(shape, "fill", None))
    if fill:
        style += f"background:{fill};"
    style += _line_style(getattr(shape, "line", None))
    rotation = float(getattr(shape, "rotation", 0) or 0)
    if rotation:
        warnings.add("unsupported-shape")
    builder.add(f'<div class="ppt-shape" style="{style}">')
    text_frame = getattr(shape, "text_frame")
    for paragraph in text_frame.paragraphs:
        paragraph_style = _paragraph_style(paragraph)
        builder.add(f'<p style="{paragraph_style}">')
        if paragraph.runs:
            for run in paragraph.runs:
                text = run.text
                builder.add(
                    f'<span style="{_run_style(run)}">{html.escape(text)}</span>',
                    text_chars=len(text),
                )
        else:
            text = paragraph.text
            builder.add(html.escape(text), text_chars=len(text), nodes=0)
        builder.add("</p>", nodes=0)
    builder.add("</div>", nodes=0)


def _render_pptx_table(
    builder: SafeHtmlBuilder,
    shape: object,
    slide_width: int,
    slide_height: int,
    z_index: int,
) -> None:
    style = _shape_position_style(shape, slide_width, slide_height, z_index)
    builder.add(f'<div class="ppt-table-wrap" style="{style}"><table>')
    for row in getattr(shape, "table").rows:
        builder.add("<tr>")
        for cell in row.cells:
            text = cell.text
            fill = _fill_color(getattr(cell, "fill", None))
            cell_style = f"background:{fill};" if fill else ""
            builder.add(
                f'<td style="{cell_style}">{html.escape(text)}</td>',
                text_chars=len(text),
            )
        builder.add("</tr>", nodes=0)
    builder.add("</table></div>", nodes=0)


def _render_pptx_shape_box(
    builder: SafeHtmlBuilder,
    shape: object,
    slide_width: int,
    slide_height: int,
    z_index: int,
) -> None:
    style = _shape_position_style(shape, slide_width, slide_height, z_index)
    fill = _fill_color(getattr(shape, "fill", None))
    if fill:
        style += f"background:{fill};"
    style += _line_style(getattr(shape, "line", None))
    builder.add(f'<div class="ppt-shape" style="{style}"></div>')


def _render_pptx_placeholder(
    builder: SafeHtmlBuilder,
    shape: object,
    slide_width: int,
    slide_height: int,
    z_index: int,
    label: str,
) -> None:
    style = _shape_position_style(shape, slide_width, slide_height, z_index)
    builder.add(
        '<div class="ppt-placeholder uikana-pptx-placeholder" '
        f'style="{style}">{html.escape(label)}</div>',
        text_chars=len(label),
    )


def _shape_position_style(
    shape: object, slide_width: int, slide_height: int, z_index: int
) -> str:
    left = _percent(getattr(shape, "left", 0), slide_width)
    top = _percent(getattr(shape, "top", 0), slide_height)
    width = _percent(getattr(shape, "width", 0), slide_width)
    height = _percent(getattr(shape, "height", 0), slide_height)
    return (
        f"left:{left}%;top:{top}%;width:{width}%;height:{height}%;"
        f"z-index:{z_index};"
    )


def _percent(value: object, total: int) -> str:
    if isinstance(value, (int, float)):
        result = max(0.0, float(value)) / total * 100
    else:
        result = 0.0
    return f"{result:.4f}".rstrip("0").rstrip(".")


def _aspect_ratio(width: int, height: int) -> str:
    ratio = width / height
    if abs(ratio - 16 / 9) < 0.01:
        return "16/9"
    if abs(ratio - 4 / 3) < 0.01:
        return "4/3"
    return f"{width}/{height}"


def _fill_color(fill: object | None) -> str | None:
    if fill is None or getattr(fill, "type", None) is None:
        return None
    try:
        rgb = getattr(getattr(fill, "fore_color"), "rgb", None)
    except (AttributeError, TypeError, ValueError):
        return None
    return f"#{str(rgb).casefold()}" if rgb is not None else None


def _line_style(line: object | None) -> str:
    if line is None:
        return ""
    try:
        rgb = getattr(getattr(line, "color"), "rgb", None)
    except (AttributeError, TypeError, ValueError):
        rgb = None
    color = f"#{str(rgb).casefold()}" if rgb is not None else "transparent"
    try:
        width = max(0.0, float(getattr(line, "width").pt))
    except (AttributeError, TypeError, ValueError):
        width = 0.0
    width_text = f"{width:.2f}".rstrip("0").rstrip(".")
    return f"border:{width_text}px solid {color};"


def _paragraph_style(paragraph: object) -> str:
    alignment = getattr(paragraph, "alignment", None)
    alignment_names: dict[object, str] = {
        PP_ALIGN.CENTER: "center",
        PP_ALIGN.RIGHT: "right",
        PP_ALIGN.JUSTIFY: "justify",
    }
    text_align = alignment_names.get(alignment, "left")
    return f"text-align:{text_align};"


def _run_style(run: object) -> str:
    font = getattr(run, "font")
    styles: list[str] = []
    size = getattr(font, "size", None)
    if size is not None:
        size_value = max(1.0, min(200.0, float(size.pt)))
        size_text = f"{size_value:.2f}".rstrip("0").rstrip(".")
        styles.append(f"font-size:{size_text}pt")
    if getattr(font, "bold", False):
        styles.append("font-weight:700")
    if getattr(font, "italic", False):
        styles.append("font-style:italic")
    try:
        rgb = getattr(getattr(font, "color"), "rgb", None)
    except (AttributeError, TypeError, ValueError):
        rgb = None
    if rgb is not None:
        styles.append(f"color:#{str(rgb).casefold()}")
    return ";".join(styles)


def _safe_pptx_image_data_url(payload: bytes) -> tuple[str, int]:
    try:
        with Image.open(io.BytesIO(payload)) as image:
            image_format = (image.format or "").upper()
            width, height = image.size
            frames = int(getattr(image, "n_frames", 1))
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ApiError(
            422, "workspace_preview_invalid", "PPTX 内嵌图片已损坏或格式无效。"
        ) from error
    if (
        width > PPTX_IMAGE_DIMENSION_LIMIT
        or height > PPTX_IMAGE_DIMENSION_LIMIT
        or width * height > PPTX_IMAGE_PIXEL_LIMIT
    ):
        _fail("workspace_preview_limit_exceeded", "PPTX 内嵌图片尺寸超过安全限制。")
    if frames > PPTX_IMAGE_FRAME_LIMIT:
        _fail("workspace_preview_limit_exceeded", "PPTX 内嵌图片帧数超过安全限制。")
    decoded_pixels = width * height * frames
    if decoded_pixels > PPTX_IMAGE_DECODED_PIXEL_LIMIT:
        _fail(
            "workspace_preview_limit_exceeded",
            "PPTX 内嵌图片解码成本超过安全限制。",
        )
    mime_type = {
        "PNG": "image/png",
        "JPEG": "image/jpeg",
        "JPG": "image/jpeg",
        "GIF": "image/gif",
        "WEBP": "image/webp",
    }.get(image_format)
    if mime_type is None:
        _fail("workspace_preview_unsupported", "PPTX 包含不支持的图片格式。", 415)
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:{mime_type};base64,{encoded}", decoded_pixels


def _shape_count(shape: object) -> int:
    nested = getattr(shape, "shapes", None)
    if nested is None:
        return 1
    return 1 + sum(_shape_count(child) for child in nested)


def _html_document(title: str, body: str) -> str:
    safe_title = html.escape(title)
    document = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"<title>{safe_title}</title><style>"
        "html{color-scheme:dark}"
        "body{margin:0;padding:24px;background:#17191f;color:#e8e3d8;"
        "font:14px/1.65 -apple-system,BlinkMacSystemFont,sans-serif}"
        "h1,h2{color:#e0bd70}section{margin:0 0 24px}"
        ".slide{min-height:320px;padding:24px;border:1px solid #3b3427;"
        "border-radius:12px;background:#111318}"
        ".ppt-deck{display:grid;gap:24px}.ppt-page{margin:0}"
        ".ppt-page-label{margin:0 0 8px;color:#aaa49a;font-size:12px}"
        ".ppt-slide{position:relative;width:100%;overflow:hidden;"
        "box-shadow:0 14px 40px rgba(0,0,0,.35)}"
        ".ppt-shape,.ppt-image,.ppt-table-wrap,.ppt-placeholder{"
        "position:absolute;box-sizing:border-box}"
        ".ppt-shape{overflow:hidden;color:#111;font-family:Arial,sans-serif;"
        "white-space:pre-wrap;word-break:break-word}"
        ".ppt-shape p{margin:0}.ppt-image{object-fit:contain}"
        ".ppt-table-wrap{overflow:hidden}.ppt-table-wrap table{height:100%;"
        "margin:0;table-layout:fixed;background:#fff;color:#111}"
        ".ppt-table-wrap td{border:1px solid #777;padding:3px;overflow:hidden}"
        ".ppt-placeholder{display:grid;place-items:center;border:1px dashed #8b7652;"
        "background:#eee8dc;color:#675a43;font-size:12px}"
        "table{width:100%;border-collapse:collapse;margin:12px 0}"
        "td{border:1px solid #413b31;padding:6px 8px;vertical-align:top;"
        "white-space:pre-wrap}"
        "p{white-space:pre-wrap}</style></head><body>"
        f"{body}</body></html>"
    )
    if len(document.encode("utf-8")) > RENDER_HTML_LIMIT:
        _fail("workspace_preview_limit_exceeded", "Office 预览输出超过安全限制。")
    return document


def _assert_size(size: int, limit: int) -> None:
    if size > limit:
        _fail("workspace_preview_too_large", "文件超过安全预览大小限制。", 413)


def _fail(code: str, message: str, status: int = 422) -> NoReturn:
    raise ApiError(status, code, message)
