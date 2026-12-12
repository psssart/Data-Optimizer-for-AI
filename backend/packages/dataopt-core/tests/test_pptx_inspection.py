from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from dataopt.core.inspection import BaselineSource, InspectionStatus, TextLayer
from dataopt.core.pptx_inspection import inspect_pptx
from dataopt.core.testing import Slide, build_pptx

DECK = [
    Slide(
        title="Limits",
        body=["Let f(x) = x^2 + 3x - 7.", "Line one\nline two"],
        notes="Remind: f(2) = 3.\nSecond note.",
    ),
    Slide(title="Data", table=[["Year", "Value"], ["2024", "12.5"]]),
    Slide(title="Backup", body=["Spare slide"], hidden=True),
    Slide(),
]


def _write(tmp_path: Path, data: bytes, name: str = "talk.pptx") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _rezip(data: bytes, change: dict[str, bytes | None]) -> bytes:
    """Copy a package, replacing members (``None`` drops one)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            if info.filename in change:
                replacement = change[info.filename]
                if replacement is not None:
                    dst.writestr(info.filename, replacement)
            else:
                dst.writestr(info, src.read(info))
    return out.getvalue()


def test_properties_and_baseline(tmp_path: Path) -> None:
    path = _write(tmp_path, build_pptx(DECK, title="Calculus", author="A. Lecturer"))
    result = inspect_pptx(path)
    props = result.properties

    assert props.status is InspectionStatus.OK
    assert props.page_count == 4
    assert props.size_bytes == path.stat().st_size
    assert props.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (props.pages[0].width_pt, props.pages[0].height_pt) == (960.0, 540.0)
    assert [p.hidden for p in props.pages] == [False, False, True, False]
    assert props.pages_without_text == [4]
    assert props.text_layer is TextLayer.PARTIAL
    assert props.metadata["Title"] == "Calculus"
    assert props.metadata["Author"] == "A. Lecturer"
    assert props.metadata["CreationDate"] == "2026-01-05T09:00:00Z"

    assert result.baseline_text is not None
    texts = [p.text for p in result.baseline_text]
    assert [p.number for p in result.baseline_text] == [1, 2, 3, 4]
    assert texts[0] == (
        "Limits\n\nLet f(x) = x^2 + 3x - 7.\nLine one\nline two\n\nRemind: f(2) = 3.\nSecond note."
    )
    assert texts[1] == "Data\n\nYear\n\nValue\n\n2024\n\n12.5"
    assert texts[2] == "Backup\n\nSpare slide"
    assert texts[3] == ""
    assert props.pages[0].char_count == sum(not ch.isspace() for ch in texts[0])


def test_slide_text_is_an_exact_baseline(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, build_pptx(DECK)))
    assert result.baseline_source is BaselineSource.PPTX_TEXT
    assert result.properties.pages_without_text == [4]
    assert result.pages_text_unknown == []  # the empty slide is known to be empty


def test_monospace_lines_with_their_indentation(tmp_path: Path) -> None:
    code = ["def f(x):", "    return x"]
    deck = [Slide(title="Code", body=["A listing:"], code=code, notes="Mind the indent.")]
    result = inspect_pptx(_write(tmp_path, build_pptx(deck)))
    assert result.baseline_text is not None
    page = result.baseline_text[0]
    lines = page.text.split("\n")
    assert lines == ["Code", "", "A listing:", "", *code, "", "Mind the indent."]
    assert page.monospace is not None
    assert [(m.line, m.x, m.advance) for m in page.monospace] == [(4, 0.0, 1.0), (5, 4.0, 1.0)]


def test_theme_fonts_are_not_monospace(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, build_pptx(DECK)))
    assert result.baseline_text is not None
    assert all(page.monospace == [] for page in result.baseline_text)


def test_notes_page_number_is_not_notes(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, build_pptx([Slide(title="T", notes="Speak")])))
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "T\n\nSpeak"


def test_short_slide_text_still_counts(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, build_pptx([Slide(title="Hi")])))
    assert result.properties.text_layer is TextLayer.FULL
    assert result.properties.pages[0].has_text


def test_without_text_extraction(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, build_pptx(DECK)), extract_text=False)
    assert result.baseline_text is None
    assert result.properties.page_count == 4


def test_empty_presentation(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, build_pptx([])))
    assert result.properties.status is InspectionStatus.OK
    assert result.properties.page_count == 0
    assert result.properties.text_layer is None


def test_slides_follow_the_slide_list_not_part_names(tmp_path: Path) -> None:
    data = build_pptx([Slide(title="First"), Slide(title="Second")])
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        presentation = package.read("ppt/presentation.xml")
    swapped = presentation.replace(b'r:id="rId4"', b'r:id="TMP"').replace(
        b'r:id="rId5"', b'r:id="rId4"'
    )
    swapped = swapped.replace(b'r:id="TMP"', b'r:id="rId5"')
    result = inspect_pptx(_write(tmp_path, _rezip(data, {"ppt/presentation.xml": swapped})))
    assert result.baseline_text is not None
    assert [p.text for p in result.baseline_text] == ["Second", "First"]


def test_alternate_content_is_read_once(tmp_path: Path) -> None:
    data = build_pptx([Slide(body=["Placeholder"])])
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        slide = package.read("ppt/slides/slide1.xml").decode()
    start = slide.index('<p:sp><p:nvSpPr><p:cNvPr id="3"')
    end = slide.index("</p:sp>", start) + len("</p:sp>")
    shape = slide[start:end]
    wrapped = (
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        f'<mc:Choice Requires="p14">{shape.replace("Placeholder", "New form")}</mc:Choice>'
        f"<mc:Fallback>{shape.replace('Placeholder', 'Old form')}</mc:Fallback>"
        "</mc:AlternateContent>"
    )
    changed = slide[:start] + wrapped + slide[end:]
    result = inspect_pptx(
        _write(tmp_path, _rezip(data, {"ppt/slides/slide1.xml": changed.encode()}))
    )
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "New form"


def test_not_a_zip_is_invalid(tmp_path: Path) -> None:
    result = inspect_pptx(_write(tmp_path, b"PK this is not really a zip"))
    assert result.properties.status is InspectionStatus.INVALID
    assert result.properties.size_bytes is not None


def test_zip_without_presentation_is_invalid(tmp_path: Path) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("hello.txt", "hi")
    result = inspect_pptx(_write(tmp_path, out.getvalue()))
    assert result.properties.status is InspectionStatus.INVALID
    assert "no presentation part" in (result.properties.error or "")


def test_missing_slide_part_is_invalid(tmp_path: Path) -> None:
    data = _rezip(build_pptx([Slide(title="A"), Slide(title="B")]), {"ppt/slides/slide2.xml": None})
    result = inspect_pptx(_write(tmp_path, data))
    assert result.properties.status is InspectionStatus.INVALID
    assert "slide 2" in (result.properties.error or "")


def test_broken_xml_is_invalid(tmp_path: Path) -> None:
    data = _rezip(build_pptx([Slide(title="A")]), {"ppt/slides/slide1.xml": b"<p:sld"})
    result = inspect_pptx(_write(tmp_path, data))
    assert result.properties.status is InspectionStatus.INVALID


def test_dtd_is_refused(tmp_path: Path) -> None:
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
    data = _rezip(build_pptx([Slide(title="A")]), {"ppt/slides/slide1.xml": bomb})
    result = inspect_pptx(_write(tmp_path, data))
    assert result.properties.status is InspectionStatus.INVALID
    assert "DTD" in (result.properties.error or "")


@pytest.mark.parametrize(
    "payload, status",
    [
        (b"EncryptionInfo".decode().encode("utf-16-le"), InspectionStatus.PASSWORD_PROTECTED),
        (b"PowerPoint Document".decode().encode("utf-16-le"), InspectionStatus.INVALID),
    ],
)
def test_ole_containers(tmp_path: Path, payload: bytes, status: InspectionStatus) -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504 + payload
    result = inspect_pptx(_write(tmp_path, ole))
    assert result.properties.status is status
    assert result.properties.error


def test_missing_file_is_unreadable(tmp_path: Path) -> None:
    result = inspect_pptx(tmp_path / "gone.pptx")
    assert result.properties.status is InspectionStatus.UNREADABLE
