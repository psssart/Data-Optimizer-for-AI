from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pikepdf
import pytest

from dataopt.core.inspection import BaselineSource, InspectionStatus, TextLayer, inspect_pdf
from dataopt.core.testing import Code

MakePdf = Callable[..., Path]

LOREM = [
    "Lecture 1: Limits and continuity.",
    "Let f(x) = x^2 + 3x - 7 for all real x.",
    "The value at x = 2 equals 3.",
]


def test_text_pdf_properties_and_baseline(make_pdf: MakePdf) -> None:
    path = make_pdf("lecture.pdf", [LOREM, ["Page two has enough text to count as text."]])
    result = inspect_pdf(path)
    props = result.properties

    assert props.status is InspectionStatus.OK
    assert props.page_count == 2
    assert props.text_layer is TextLayer.FULL
    assert props.pdf_version == "1.7"
    assert not props.encrypted
    assert props.size_bytes == path.stat().st_size
    assert props.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (props.pages[0].width_pt, props.pages[0].height_pt) == (612.0, 792.0)

    assert result.baseline_text is not None
    assert [p.number for p in result.baseline_text] == [1, 2]
    first = result.baseline_text[0].text
    assert "f(x) = x^2 + 3x - 7" in first
    assert "\r" not in first
    assert result.baseline_full_text is not None
    assert "Page two" in result.baseline_full_text


def test_scanned_like_pdf_has_no_text_layer(make_pdf: MakePdf) -> None:
    result = inspect_pdf(make_pdf("scan.pdf", [None, None]))
    assert result.properties.text_layer is TextLayer.NONE
    assert result.properties.pages_without_text == [1, 2]


def test_mixed_pdf_is_partial(make_pdf: MakePdf) -> None:
    result = inspect_pdf(make_pdf("mixed.pdf", [LOREM, None, ["7"], LOREM]))
    props = result.properties
    assert props.text_layer is TextLayer.PARTIAL
    # A lone page number is below the threshold and does not count as a text layer.
    assert props.pages_without_text == [2, 3]
    assert props.pages[2].char_count == 1


def test_text_extraction_can_be_skipped(make_pdf: MakePdf) -> None:
    result = inspect_pdf(make_pdf("a.pdf", [LOREM]), extract_text=False)
    assert result.baseline_text is None
    assert result.baseline_full_text is None
    assert result.properties.text_layer is TextLayer.FULL


def test_threshold_is_configurable(make_pdf: MakePdf) -> None:
    path = make_pdf("short.pdf", [["Hi"]])
    assert inspect_pdf(path).properties.text_layer is TextLayer.NONE
    assert inspect_pdf(path, min_chars_per_page=1).properties.text_layer is TextLayer.FULL


def test_inspection_does_not_modify_file(make_pdf: MakePdf) -> None:
    path = make_pdf("a.pdf", [LOREM])
    before = (path.stat().st_mtime_ns, path.read_bytes())
    inspect_pdf(path)
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before


def _encrypt(path: Path, user: str, owner: str) -> Path:
    target = path.with_name("enc_" + path.name)
    with pikepdf.open(path) as pdf:
        pdf.save(target, encryption=pikepdf.Encryption(user=user, owner=owner, R=6))
    return target


def test_password_protected_pdf_is_reported(make_pdf: MakePdf) -> None:
    path = _encrypt(make_pdf("a.pdf", [LOREM]), user="secret", owner="owner")
    result = inspect_pdf(path)
    assert result.properties.status is InspectionStatus.PASSWORD_PROTECTED
    assert result.properties.sha256 is not None
    assert result.baseline_text is None

    unlocked = inspect_pdf(path, password="secret")
    assert unlocked.properties.status is InspectionStatus.OK
    assert unlocked.properties.encrypted


def test_owner_password_only_opens_but_is_flagged(make_pdf: MakePdf) -> None:
    path = _encrypt(make_pdf("a.pdf", [LOREM]), user="", owner="owner")
    props = inspect_pdf(path).properties
    assert props.status is InspectionStatus.OK
    assert props.encrypted


@pytest.mark.parametrize("content", [b"", b"not a pdf at all", b"%PDF-1.7\ngarbage"])
def test_invalid_pdf_is_reported(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(content)
    result = inspect_pdf(path)
    assert result.properties.status is InspectionStatus.INVALID
    assert result.properties.error


def test_missing_file_is_reported(tmp_path: Path) -> None:
    result = inspect_pdf(tmp_path / "missing.pdf")
    assert result.properties.status is InspectionStatus.UNREADABLE


def test_monospace_lines_with_their_positions(make_pdf: MakePdf) -> None:
    lines = ["A listing:", Code("def f(x):"), Code("    return x"), "That was code."]
    result = inspect_pdf(make_pdf("code.pdf", [lines]))
    assert result.baseline_text is not None
    page = result.baseline_text[0]
    assert page.text.split("\n")[1:3] == ["def f(x):", "return x"]
    assert page.monospace is not None
    assert [(m.line, m.x, m.advance) for m in page.monospace] == [(1, 72.0, 6.0), (2, 96.0, 6.0)]


@pytest.mark.parametrize(
    "source, text, document, unit, exact, has_layout",
    [
        (BaselineSource.PDF_TEXT_LAYER, "PDF text", "PDF", "page", False, True),
        (BaselineSource.PPTX_TEXT, "slide text", "slides", "slide", True, False),
        (BaselineSource.DOCX_TEXT, "document text", "document", "document", True, False),
        (BaselineSource.HTML_TEXT, "page text", "page", "document", True, False),
    ],
)
def test_baseline_source_wording(
    source: BaselineSource, text: str, document: str, unit: str, exact: bool, has_layout: bool
) -> None:
    assert (source.text, source.document, source.unit) == (text, document, unit)
    assert (source.exact, source.has_layout) == (exact, has_layout)
