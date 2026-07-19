import os
from pathlib import Path

import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rag_extractors import (
    RagContentError,
    RagSourceDocument,
    chunk_document,
    discover_workspace_sources,
    extract_document,
    hash_document_source,
)
from schemas import ChunkerInternalIn, RagLimitsInternalIn


def limits(**overrides: int) -> RagLimitsInternalIn:
    values = {
        "maxFiles": 50_000,
        "maxChunks": 500_000,
        "maxTextBytes": 10 * 1024 * 1024,
        "maxDocumentBytes": 50 * 1024 * 1024,
    }
    values.update(overrides)
    return RagLimitsInternalIn.model_validate(values)


def source(path: Path, kind: str) -> RagSourceDocument:
    root_status = path.parent.stat(follow_symlinks=False)
    return RagSourceDocument(
        source_id="src_test",
        scope="workspace",
        display_name=path.name,
        relative_path=path.name,
        media_type="application/octet-stream",
        kind=kind,  # type: ignore[arg-type]
        path=path,
        canonical_root=path.parent,
        secure_relative_path=path.name,
        root_device=root_status.st_dev,
        root_inode=root_status.st_ino,
    )


def write_pdf(path: Path, text: str) -> None:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): writer._add_object(font)}
            )
        }
    )
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as output:
        writer.write(output)


def test_workspace_discovery_obeys_gitignore_and_forced_excludes(
    tmp_path: Path,
) -> None:
    (tmp_path / ".gitignore").write_text(
        "ignored.txt\nsub/*.py\n!sub/keep.py\n!.env\n",
        encoding="utf-8",
    )
    (tmp_path / "kept.md").write_text("可索引", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text("ignore", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=hidden", encoding="utf-8")
    (tmp_path / "private.pem").write_text("hidden", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "package.js").write_text("hidden", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "skip.py").write_text("skip", encoding="utf-8")
    (tmp_path / "sub" / "keep.py").write_text("keep", encoding="utf-8")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (tmp_path / "escape.txt").symlink_to(outside)

    found = discover_workspace_sources("ws_test", str(tmp_path), limits())

    assert [item.relative_path for item in found] == ["kept.md", "sub/keep.py"]
    assert all(not item.path.is_symlink() for item in found)


def test_workspace_discovery_rejects_root_symlink_and_scale_overflow(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "one.txt").write_text("one", encoding="utf-8")
    (root / "two.txt").write_text("two", encoding="utf-8")
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)

    with pytest.raises(RagContentError) as symlink_error:
        discover_workspace_sources("ws_test", str(alias), limits())
    assert symlink_error.value.code == "rag_workspace_out_of_bounds"

    with pytest.raises(RagContentError) as scale_error:
        discover_workspace_sources("ws_test", str(root), limits(maxFiles=1))
    assert scale_error.value.code == "rag_scale_limit_exceeded"


def test_text_markdown_and_code_extract_utf8_locations_and_stable_chunks(
    tmp_path: Path,
) -> None:
    chunker = ChunkerInternalIn()
    source_types = (
        ("note.txt", "text"),
        ("readme.md", "markdown"),
        ("main.py", "code"),
    )
    for name, kind in source_types:
        path = tmp_path / name
        path.write_text("第一行\n第二行\n\n第四行", encoding="utf-8-sig")
        extracted = extract_document(source(path, kind), limits())
        first = chunk_document(extracted, "gen_one", chunker)
        second = chunk_document(extracted, "gen_two", chunker)

        assert [(item.line_start, item.line_end) for item in extracted.sections] == [
            (1, 2),
            (4, 4),
        ]
        assert [item.chunk_id for item in first] == [item.chunk_id for item in second]
        assert all(item.content_sha256 == extracted.content_sha256 for item in first)


def test_pdf_and_docx_extract_page_and_section_locations(tmp_path: Path) -> None:
    pdf_path = tmp_path / "manual.pdf"
    write_pdf(pdf_path, "PDF knowledge")
    pdf = extract_document(source(pdf_path, "pdf"), limits())
    assert [(item.page, item.text) for item in pdf.sections] == [(1, "PDF knowledge")]

    docx_path = tmp_path / "manual.docx"
    document = Document()
    document.add_paragraph("DOCX paragraph")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "left"
    table.cell(0, 1).text = "right"
    document.save(str(docx_path))
    docx = extract_document(source(docx_path, "docx"), limits())

    assert [(item.section, item.text) for item in docx.sections] == [
        ("段落 1", "DOCX paragraph"),
        ("表格 1 行 1", "left\tright"),
    ]


def test_binary_invalid_utf8_and_oversized_text_are_rejected(tmp_path: Path) -> None:
    binary = tmp_path / "binary.txt"
    binary.write_bytes(b"abc\x00def")
    with pytest.raises(RagContentError) as binary_error:
        extract_document(source(binary, "text"), limits())
    assert binary_error.value.code == "rag_unsupported_source"

    invalid = tmp_path / "invalid.md"
    invalid.write_bytes(b"\xff\xfe")
    with pytest.raises(RagContentError) as invalid_error:
        extract_document(source(invalid, "markdown"), limits())
    assert invalid_error.value.code == "rag_unsupported_source"

    large = tmp_path / "large.py"
    large.write_text("12345", encoding="utf-8")
    with pytest.raises(RagContentError) as size_error:
        extract_document(source(large, "code"), limits(maxTextBytes=4))
    assert size_error.value.code == "rag_source_too_large"


def test_workspace_permission_error_is_structured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def denied(*_args: object, **_kwargs: object) -> object:
        raise PermissionError("private path detail")

    monkeypatch.setattr(os, "walk", denied)

    with pytest.raises(RagContentError) as caught:
        discover_workspace_sources("ws_test", str(tmp_path), limits())

    assert caught.value.code == "workspace_tcc_permission_denied"
    assert "private path detail" not in str(caught.value)


@pytest.mark.parametrize("operation", ["hash", "extract"])
def test_safe_read_rejects_target_symlink_swap_after_discovery(
    tmp_path: Path,
    operation: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "note.txt"
    target.write_text("safe", encoding="utf-8")
    outside = tmp_path / "outside-secret.txt"
    secret = "outside-target-secret"
    outside.write_text(secret, encoding="utf-8")
    discovered = discover_workspace_sources("ws_test", str(workspace), limits())
    target.unlink()
    target.symlink_to(outside)

    with pytest.raises(RagContentError) as caught:
        if operation == "hash":
            hash_document_source(discovered[0], limits())
        else:
            extract_document(discovered[0], limits())

    assert caught.value.code == "workspace_unavailable"
    assert secret not in str(caught.value)


@pytest.mark.parametrize("operation", ["hash", "extract"])
def test_safe_read_rejects_parent_symlink_swap_after_discovery(
    tmp_path: Path,
    operation: str,
) -> None:
    workspace = tmp_path / "workspace"
    parent = workspace / "docs"
    parent.mkdir(parents=True)
    (parent / "note.txt").write_text("safe", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = "outside-parent-secret"
    (outside / "note.txt").write_text(secret, encoding="utf-8")
    discovered = discover_workspace_sources("ws_test", str(workspace), limits())
    parent.rename(workspace / "docs-original")
    parent.symlink_to(outside, target_is_directory=True)

    with pytest.raises(RagContentError) as caught:
        if operation == "hash":
            hash_document_source(discovered[0], limits())
        else:
            extract_document(discovered[0], limits())

    assert caught.value.code == "workspace_unavailable"
    assert secret not in str(caught.value)
