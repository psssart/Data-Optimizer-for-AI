from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from dataopt.core.docx_inspection import inspect_docx
from dataopt.core.formats import DOCX, PageUnit, format_of, inspect_document
from dataopt.core.inspection import BaselineSource, InspectionResult, InspectionStatus, TextLayer
from dataopt.core.testing import Para, Raw, Table, TextBox, build_docx
from dataopt.core.testing_docx import Block


def _write(tmp_path: Path, data: bytes, name: str = "report.docx") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _inspect(tmp_path: Path, blocks: list[Block], **kwargs: object) -> InspectionResult:
    return inspect_docx(_write(tmp_path, build_docx(blocks, **kwargs)))  # type: ignore[arg-type]


def _text(result: InspectionResult) -> str:
    assert result.baseline_text is not None
    assert len(result.baseline_text) == 1
    return result.baseline_text[0].text


def _rezip(data: bytes, changes: dict[str, bytes | None]) -> bytes:
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(out, "w") as target,
    ):
        for info in source.infolist():
            if info.filename in changes:
                replacement = changes.pop(info.filename)
                if replacement is not None:
                    target.writestr(info.filename, replacement)
            else:
                target.writestr(info, source.read(info))
        for name, content in changes.items():
            if content is not None:
                target.writestr(name, content)
    return out.getvalue()


def _run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def test_the_document_is_one_unit_with_its_properties(tmp_path: Path) -> None:
    path = _write(tmp_path, build_docx(["Hello"], size=(12240, 15840), title="T", author="A"))
    result = inspect_document(path)
    props = result.properties
    assert props.status is InspectionStatus.OK
    assert props.format == "docx"
    assert props.page_count == 1
    assert props.text_layer is TextLayer.FULL
    assert props.tracked_changes is False
    page = props.pages[0]
    assert (page.number, page.width_pt, page.height_pt) == (1, 612.0, 792.0)
    assert page.char_count == 5
    assert props.metadata["Title"] == "T"
    assert props.metadata["Author"] == "A"
    assert result.baseline_source is BaselineSource.DOCX_TEXT
    assert result.pages_text_unknown == []


def test_body_tables_lists_and_notes_in_reading_order(tmp_path: Path) -> None:
    result = _inspect(
        tmp_path,
        [
            Para("Report", style="Title"),
            Para("Intro", style="Heading1"),
            Para("First line\nsecond line", footnote="A footnote."),
            Para("item", bullet=True),
            Table([["Year", "Value"], ["2024", "12.5"], ["", ""]]),
            "",
            "After",
        ],
        endnotes=["An endnote."],
    )
    assert _text(result) == (
        "Report\nIntro\nFirst line\nsecond line\nitem\nYear\tValue\n2024\t12.5\nAfter"
        "\n\nA footnote.\n\nAn endnote."
    )


def test_text_is_read_without_extracting_it(tmp_path: Path) -> None:
    path = _write(tmp_path, build_docx(["Hello"]))
    result = inspect_docx(path, extract_text=False)
    assert result.baseline_text is None
    assert result.properties.pages[0].has_text


def test_an_empty_document_has_no_text(tmp_path: Path) -> None:
    result = _inspect(tmp_path, [""])
    assert result.properties.text_layer is TextLayer.NONE
    assert _text(result) == ""
    assert result.pages_text_unknown == []


def test_cells_with_several_paragraphs_and_nested_tables(tmp_path: Path) -> None:
    cell = "<w:tc><w:p>{}</w:p><w:p>{}</w:p></w:tc>".format(_run("a"), _run("b"))
    nested = f"<w:tc><w:tbl><w:tr><w:tc><w:p>{_run('inner')}</w:p></w:tc></w:tr></w:tbl></w:tc>"
    result = _inspect(tmp_path, [Raw(f"<w:tbl><w:tr>{cell}{nested}</w:tr></w:tbl>")])
    assert _text(result) == "a b\tinner"


def test_a_text_box_saved_twice_is_read_once(tmp_path: Path) -> None:
    result = _inspect(tmp_path, ["Before", TextBox("Boxed\ntext"), "After"])
    assert _text(result) == "Before\nBoxed\ntext\nAfter"


def test_text_box_follows_the_text_of_its_paragraph(tmp_path: Path) -> None:
    box = (
        "<w:r><w:pict><v:shape><v:textbox><w:txbxContent>"
        f"<w:p>{_run('in box')}</w:p></w:txbxContent></v:textbox></v:shape></w:pict></w:r>"
    )
    result = _inspect(tmp_path, [Raw(f"<w:p>{box}{_run('anchor text')}</w:p>")])
    assert _text(result) == "anchor text\nin box"


def test_monospace_from_runs_and_styles(tmp_path: Path) -> None:
    result = _inspect(
        tmp_path,
        [
            "Prose",
            Para("def f():\n    return 1", style="Code"),
            Para("x = 1", code=True),
        ],
    )
    assert result.baseline_text is not None
    page = result.baseline_text[0]
    assert page.text == "Prose\ndef f():\n    return 1\nx = 1"
    assert page.monospace is not None
    assert [(m.line, m.x) for m in page.monospace] == [(1, 0.0), (2, 4.0), (3, 0.0)]


def test_a_theme_font_is_proportional(tmp_path: Path) -> None:
    themed = (
        '<w:p><w:r><w:rPr><w:rFonts w:asciiTheme="majorHAnsi"/></w:rPr>'
        "<w:t>headline</w:t></w:r></w:p>"
    )
    result = _inspect(tmp_path, [Raw(themed)])
    assert result.baseline_text is not None
    assert result.baseline_text[0].monospace == []


def test_tracked_changes_read_as_accepted_and_flagged(tmp_path: Path) -> None:
    changed = (
        f"<w:p>{_run('Kept ')}"
        f'<w:ins w:id="1" w:author="A">{_run("added ")}</w:ins>'
        '<w:del w:id="2" w:author="A"><w:r><w:delText>removed </w:delText></w:r></w:del>'
        f'<w:moveFrom w:id="3" w:author="A">{_run("old place ")}</w:moveFrom>'
        f'<w:moveTo w:id="4" w:author="A">{_run("new place")}</w:moveTo></w:p>'
        "<w:tbl>"
        f"<w:tr><w:tc><w:p>{_run('row kept')}</w:p></w:tc></w:tr>"
        '<w:tr><w:trPr><w:del w:id="5" w:author="A"/></w:trPr>'
        f"<w:tc><w:p>{_run('row deleted')}</w:p></w:tc></w:tr>"
        "</w:tbl>"
    )
    result = _inspect(tmp_path, [Raw(changed)])
    assert _text(result) == "Kept added new place\nrow kept"
    assert result.properties.tracked_changes is True


def test_a_changed_paragraph_mark_is_flagged(tmp_path: Path) -> None:
    mark = f'<w:p><w:pPr><w:rPr><w:ins w:id="1" w:author="A"/></w:rPr></w:pPr>{_run("text")}</w:p>'
    assert _inspect(tmp_path, [Raw(mark)]).properties.tracked_changes is True


def _field(instruction: str, *result: str) -> str:
    """A complex field whose result spans paragraphs, as Word writes a table of contents."""
    first, *rest = result
    return (
        '<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve"> {instruction} </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>{_run(first)}</w:p>'
        + "".join(f"<w:p>{_run(text)}</w:p>" for text in rest)
        + '<w:p><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
    )


def test_a_table_of_contents_field_is_left_out(tmp_path: Path) -> None:
    toc = _field('TOC \\o "1-3" \\h', "Intro\t1", "Methods\t2")
    result = _inspect(tmp_path, [Raw(toc), Para("Intro", style="Heading1"), "Body"])
    assert _text(result) == "Intro\nBody"


def test_other_fields_keep_their_shown_result(tmp_path: Path) -> None:
    date = _field("DATE \\@ dd.MM.yyyy", "05.01.2026")
    simple = f'<w:p>{_run("Page ")}<w:fldSimple w:instr=" PAGE ">{_run("3")}</w:fldSimple></w:p>'
    toc_simple = f'<w:p><w:fldSimple w:instr="TOC \\o">{_run("Intro 1")}</w:fldSimple></w:p>'
    result = _inspect(tmp_path, [Raw(date + simple + toc_simple)])
    assert _text(result) == "05.01.2026\nPage 3"


def test_a_table_of_contents_content_control_is_left_out(tmp_path: Path) -> None:
    sdt = (
        "<w:sdt><w:sdtPr><w:docPartObj>"
        '<w:docPartGallery w:val="Table of Contents"/><w:docPartUnique/>'
        f"</w:docPartObj></w:sdtPr><w:sdtContent><w:p>{_run('Contents')}</w:p>"
        f"<w:p>{_run('Intro 1')}</w:p></w:sdtContent></w:sdt>"
        f"<w:sdt><w:sdtContent><w:p>{_run('Other control')}</w:p></w:sdtContent></w:sdt>"
    )
    assert _text(_inspect(tmp_path, [Raw(sdt)])) == "Other control"


def test_equations_keep_their_characters(tmp_path: Path) -> None:
    math = (
        f"<w:p>{_run('Let ')}<m:oMath><m:r><m:t>x</m:t></m:r>"
        "<m:sSup><m:e><m:r><m:t>y</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup>"
        "</m:sSup></m:oMath></w:p>"
    )
    assert _text(_inspect(tmp_path, [Raw(math)])) == "Let xy2"


def test_tabs_breaks_and_hyphens(tmp_path: Path) -> None:
    runs = (
        "<w:p><w:r><w:t>a</w:t><w:tab/><w:t>b</w:t><w:noBreakHyphen/><w:t>c</w:t>"
        "<w:softHyphen/><w:cr/><w:t>d</w:t></w:r></w:p>"
    )
    assert _text(_inspect(tmp_path, [Raw(runs)])) == "a\tb-c\nd"


def test_missing_page_size_is_letter(tmp_path: Path) -> None:
    data = build_docx(["Hello"])
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        document = package.read("word/document.xml").decode()
    start = document.index("<w:sectPr>")
    end = document.index("</w:sectPr>") + len("</w:sectPr>")
    changed = (document[:start] + document[end:]).encode()
    result = inspect_docx(_write(tmp_path, _rezip(data, {"word/document.xml": changed})))
    page = result.properties.pages[0]
    assert (page.width_pt, page.height_pt) == (612.0, 792.0)


def test_without_styles_or_notes_parts(tmp_path: Path) -> None:
    data = build_docx([Para("Body", footnote="Note")])
    data = _rezip(data, {"word/styles.xml": None, "word/footnotes.xml": None})
    result = inspect_docx(_write(tmp_path, data))
    assert _text(result) == "Body"


def test_registered_as_a_document_without_pages() -> None:
    assert format_of("Thesis.DOCX") is DOCX
    assert format_of("old.doc") is None
    assert DOCX.unit is PageUnit.DOCUMENT
    assert not DOCX.previewable


def test_zip_without_document_is_invalid(tmp_path: Path) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("hello.txt", "hi")
    result = inspect_docx(_write(tmp_path, out.getvalue()))
    assert result.properties.status is InspectionStatus.INVALID
    assert result.properties.error == "Not a valid Word document: no document part"


def test_document_without_body_is_invalid(tmp_path: Path) -> None:
    empty = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>'
    data = _rezip(build_docx(["A"]), {"word/document.xml": empty})
    result = inspect_docx(_write(tmp_path, data))
    assert result.properties.status is InspectionStatus.INVALID
    assert "no body" in (result.properties.error or "")


def test_dtd_is_refused(tmp_path: Path) -> None:
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
    data = _rezip(build_docx([Para("A", footnote="n")]), {"word/footnotes.xml": bomb})
    result = inspect_docx(_write(tmp_path, data))
    assert result.properties.status is InspectionStatus.INVALID
    assert "DTD" in (result.properties.error or "")


@pytest.mark.parametrize(
    "payload, status",
    [
        ("EncryptionInfo".encode("utf-16-le"), InspectionStatus.PASSWORD_PROTECTED),
        ("WordDocument".encode("utf-16-le"), InspectionStatus.INVALID),
    ],
)
def test_ole_containers(tmp_path: Path, payload: bytes, status: InspectionStatus) -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504 + payload
    result = inspect_docx(_write(tmp_path, ole))
    assert result.properties.status is status
    assert "Word" in (result.properties.error or "")
