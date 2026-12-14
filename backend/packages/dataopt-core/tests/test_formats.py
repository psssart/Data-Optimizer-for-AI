from __future__ import annotations

from pathlib import Path

import pytest

from dataopt.core.formats import (
    DOCX,
    FORMATS,
    PDF,
    PPTX,
    PageUnit,
    format_of,
    inspect_document,
    supported_extensions,
)
from dataopt.core.inspection import InspectionStatus
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.testing import Slide, build_docx, build_pdf, build_pptx


def test_registry_is_consistent() -> None:
    assert FORMATS["pdf"] is PDF
    assert FORMATS["pptx"] is PPTX
    assert FORMATS["docx"] is DOCX
    seen: set[str] = set()
    for fmt in FORMATS.values():
        assert fmt.extensions, fmt.id
        for ext in fmt.extensions:
            assert ext.startswith(".") and ext == ext.lower(), ext
            assert ext not in seen, f"{ext} registered twice"
            seen.add(ext)
    assert supported_extensions() == frozenset(seen)
    assert PDF.unit is PageUnit.PAGE
    assert PPTX.unit is PageUnit.SLIDE
    assert not PPTX.previewable
    assert DOCX.unit is PageUnit.DOCUMENT
    assert not DOCX.previewable


def test_only_a_whole_document_unit_is_not_numbered() -> None:
    assert [unit for unit in PageUnit if not unit.numbered] == [PageUnit.DOCUMENT]


@pytest.mark.parametrize(
    "name, expected",
    [
        ("a.pdf", "pdf"),
        ("A.PDF", "pdf"),
        ("dir/x.y.Pdf", "pdf"),
        (".pdf", None),
        ("a.txt", None),
        ("deck.pptx", "pptx"),
        ("Deck.PPTX", "pptx"),
        ("old.ppt", None),
        ("a.pptx.bak", None),
        ("Thesis.DOCX", "docx"),
        ("old.doc", None),
    ],
)
def test_format_of(name: str, expected: str | None) -> None:
    fmt = format_of(name)
    assert (fmt.id if fmt else None) == expected


def test_inspect_document_dispatches_and_records_format(tmp_path: Path) -> None:
    path = tmp_path / "doc.PDF"
    path.write_bytes(build_pdf([["Hello world, this is page one."]]))
    result = inspect_document(path)
    assert result.properties.status is InspectionStatus.OK
    assert result.properties.format == "pdf"
    assert result.properties.page_count == 1


def test_inspect_document_reads_presentations(tmp_path: Path) -> None:
    path = tmp_path / "talk.pptx"
    path.write_bytes(build_pptx([Slide(title="Hello"), Slide(body=["World"])]))
    result = inspect_document(path)
    assert result.properties.status is InspectionStatus.OK
    assert result.properties.format == "pptx"
    assert result.properties.page_count == 2


def test_inspect_document_reads_word_documents(tmp_path: Path) -> None:
    path = tmp_path / "report.docx"
    path.write_bytes(build_docx(["Hello", "World"]))
    result = inspect_document(path)
    assert result.properties.status is InspectionStatus.OK
    assert result.properties.format == "docx"
    assert result.properties.page_count == 1


def test_inspect_document_reports_unknown_format(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    result = inspect_document(path)
    assert result.properties.status is InspectionStatus.UNSUPPORTED
    assert result.properties.format is None
    assert "notes.txt" in (result.properties.error or "")


def test_scan_collects_every_supported_format_by_default(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    for ext in sorted(supported_extensions()):
        (src / f"doc{ext}").write_bytes(b"")
    (src / "ignored.txt").write_bytes(b"")
    manifest = scan_directory(src, tmp_path / "out")
    assert {e.relative_path for e in manifest.entries} == {
        f"doc{ext}" for ext in supported_extensions()
    }


def test_scan_can_be_narrowed(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    (src / "a.pdf").write_bytes(b"")
    (src / "b.pptx").write_bytes(b"")
    manifest = scan_directory(src, tmp_path / "out", ScanOptions(extensions=frozenset({"pdf"})))
    assert [e.relative_path for e in manifest.entries] == ["a.pdf"]
