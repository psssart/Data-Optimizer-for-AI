from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from dataopt.core.testing import (
    Cell,
    Chapter,
    Para,
    Raw,
    Sheet,
    Slide,
    Table,
    TextBox,
    build_docx,
    build_epub,
    build_pdf,
    build_pptx,
    build_xlsx,
)
from dataopt.engine_sdk import (
    BlockType,
    ConversionCancelled,
    ConversionContext,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    PageRange,
    TaskContext,
)
from dataopt.engines.fake import AltFakeEngine, FakeEngine


def _request(tmp_path: Path, content: list[list[str] | None], **options: object) -> ConvertRequest:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(build_pdf(content))
    workdir = tmp_path / "work"
    workdir.mkdir()
    return ConvertRequest(
        input_path=pdf, workdir=workdir, options=ConvertOptions.model_validate(options)
    )


def test_converts_lines_to_blocks_with_pages(tmp_path: Path) -> None:
    request = _request(tmp_path, [["# Title", "First line"], None, ["Last"]])
    progress: list[tuple[int, int | None]] = []
    context = ConversionContext(
        workdir=request.workdir, report_progress=lambda c, t, _m: progress.append((c, t))
    )
    document = FakeEngine().convert(request, context)

    assert document.engine_id == "fake" and document.page_count == 3
    assert [(b.type, b.page, b.text) for b in document.blocks] == [
        (BlockType.HEADING, 1, "# Title"),
        (BlockType.PARAGRAPH, 1, "First line"),
        (BlockType.PARAGRAPH, 3, "Last"),
    ]
    assert document.blocks[0].level == 1
    assert document.markdown == "# Title\n\nFirst line\n\nLast\n"
    assert [(w.code, w.page) for w in document.warnings] == [("no_text_layer", 2)]
    assert progress == [(1, 3), (2, 3), (3, 3)]


def test_page_range(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"], ["b"], ["c"]], pages=PageRange(first=2, last=2))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert document.markdown == "b\n"


def test_failure_switches(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"]], engine_options={"fail_engines": ["fake"]})
    context = ConversionContext(workdir=request.workdir)
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, context)
    assert failed.value.code == ErrorCode.CONVERSION_FAILED
    assert AltFakeEngine().convert(request, context).engine_id == "fake-alt"

    bad = request.model_copy(
        update={"options": ConvertOptions(engine_options={"no_such_option": 1})}
    )
    with pytest.raises(EngineError) as invalid:
        FakeEngine().convert(bad, context)
    assert invalid.value.code == ErrorCode.INVALID_OPTIONS


def test_cancellation(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"], ["b"]])
    context = ConversionContext(workdir=request.workdir, is_cancelled=lambda: True)
    with pytest.raises(ConversionCancelled):
        FakeEngine().convert(request, context)


def test_asset(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"]], engine_options={"emit_asset": True})
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert [a.path for a in document.assets] == ["assets/fake.png"]
    assert (request.workdir / "assets" / "fake.png").is_file()


def test_not_a_pdf(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"]])
    request.input_path.write_bytes(b"not a pdf")
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert failed.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def _deck_request(tmp_path: Path, slides: list[Slide], **options: object) -> ConvertRequest:
    deck = tmp_path / "deck.pptx"
    deck.write_bytes(build_pptx(slides))
    workdir = tmp_path / "work"
    workdir.mkdir()
    return ConvertRequest(
        input_path=deck,
        workdir=workdir,
        options=ConvertOptions.model_validate(options),
        source_format="pptx",
    )


DECK = [
    Slide(title="Intro", body=["Line one\nLine two", "Point"], notes="Note A\nNote B"),
    Slide(),
    Slide(title="Data", table=[["Year", "Value"], ["2025", "7"]], hidden=True),
]


def test_converts_slides_with_notes(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK)
    progress: list[tuple[int, int | None]] = []
    context = ConversionContext(
        workdir=request.workdir, report_progress=lambda c, t, _m: progress.append((c, t))
    )
    document = FakeEngine().convert(request, context)

    assert document.page_count == 3
    assert [(b.type, b.page, b.text) for b in document.blocks] == [
        (BlockType.HEADING, 1, "# Intro"),
        (BlockType.PARAGRAPH, 1, "Line one"),
        (BlockType.PARAGRAPH, 1, "Line two"),
        (BlockType.PARAGRAPH, 1, "Point"),
        (BlockType.PARAGRAPH, 1, "Note A"),
        (BlockType.PARAGRAPH, 1, "Note B"),
        (BlockType.HEADING, 3, "# Data"),
        (BlockType.PARAGRAPH, 3, "Year"),
        (BlockType.PARAGRAPH, 3, "Value"),
        (BlockType.PARAGRAPH, 3, "2025"),
        (BlockType.PARAGRAPH, 3, "7"),
    ]
    assert [b.id for b in document.blocks] == [f"b{i}" for i in range(11)]
    assert [(w.code, w.page) for w in document.warnings] == [("empty_slide", 2)]
    assert progress == [(1, 3), (2, 3), (3, 3)]


def test_slide_range(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK, pages=PageRange(first=3, last=3))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert document.markdown.startswith("# Data\n\nYear")


def test_format_it_cannot_read(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK)
    context = ConversionContext(workdir=request.workdir)
    with pytest.raises(EngineError) as failed:
        AltFakeEngine().convert(request, context)
    assert failed.value.code == ErrorCode.UNSUPPORTED_FORMAT
    other = request.model_copy(update={"source_format": "odt"})
    with pytest.raises(EngineError) as unknown:
        FakeEngine().convert(other, context)
    assert unknown.value.code == ErrorCode.UNSUPPORTED_FORMAT


def test_not_a_presentation(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK)
    request.input_path.write_bytes(b"PK not really")
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert failed.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def test_converts_a_book_section_by_section(tmp_path: Path) -> None:
    path = tmp_path / "book.epub"
    path.write_bytes(
        build_epub(["<h1>One</h1><p>a</p>", Chapter("", in_archive=False), "<p>b</p>"])
    )
    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(input_path=path, workdir=workdir, source_format="epub")
    context = ConversionContext(workdir=workdir, report_progress=lambda c, t, m: None)
    document = FakeEngine().convert(request, context)
    assert document.page_count == 3
    assert [(b.page, b.text) for b in document.blocks] == [(1, "# One"), (1, "a"), (3, "b")]
    assert [(w.code, w.page) for w in document.warnings] == [("empty_section", 2)]


def test_converts_a_web_page_as_one_page(tmp_path: Path) -> None:
    path = tmp_path / "page.html"
    path.write_text(
        "<nav>Menu</nav><h2>Head</h2><ul><li>a<br>b</ul><pre>x\n  y</pre>"
        "<table><tr><th>k<th>v<tr><td>1<td>2|3</table>",
        encoding="utf-8",
    )
    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(input_path=path, workdir=workdir, source_format="html")
    context = ConversionContext(workdir=workdir, report_progress=lambda c, t, m: None)
    document = FakeEngine().convert(request, context)
    assert [(b.type, b.page, b.text, b.level) for b in document.blocks] == [
        (BlockType.HEADING, 1, "## Head", 2),
        (BlockType.LIST, 1, "- a\n  b", None),
        (BlockType.CODE, 1, "```\nx\n  y\n```", None),
        (BlockType.TABLE, 1, "| k | v |\n| --- | --- |\n| 1 | 2\\|3 |", None),
    ]

    path.write_text("", encoding="utf-8")
    assert [w.code for w in FakeEngine().convert(request, context).warnings] == ["empty_document"]


def _docx_request(tmp_path: Path, data: bytes, **options: object) -> ConvertRequest:
    path = tmp_path / "report.docx"
    path.write_bytes(data)
    workdir = tmp_path / "work"
    workdir.mkdir()
    return ConvertRequest(
        input_path=path,
        workdir=workdir,
        options=ConvertOptions.model_validate(options),
        source_format="docx",
    )


_CHANGE = 'w:id="{}" w:author="A" w:date="2026-01-05T00:00:00Z"'


def test_converts_a_word_document_as_one_page(tmp_path: Path) -> None:
    nested = (
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>inner</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:tc></w:tr></w:tbl>"
    )
    tracked = (
        f'<w:p><w:r><w:t xml:space="preserve">Kept </w:t></w:r>'
        f"<w:ins {_CHANGE.format(1)}><w:r><w:t>added</w:t></w:r></w:ins>"
        f"<w:del {_CHANGE.format(2)}><w:r><w:delText>gone</w:delText></w:r></w:del></w:p>"
    )
    data = build_docx(
        [
            Para("Report", style="Title"),
            Para("Method", style="Heading2"),
            Para("First line\nsecond line", footnote="A footnote."),
            Table([["Year", "Value"], ["2024", "1|2"]]),
            Raw(nested),
            Para("Anchor"),
            TextBox("Boxed"),
            Raw(tracked),
        ],
        endnotes=["An endnote."],
    )
    request = _docx_request(tmp_path, data)
    progress: list[tuple[int, int | None]] = []
    context = ConversionContext(
        workdir=request.workdir, report_progress=lambda c, t, _m: progress.append((c, t))
    )
    document = FakeEngine().convert(request, context)

    assert document.page_count == 1
    assert [(b.type, b.page, b.text, b.level) for b in document.blocks] == [
        (BlockType.HEADING, 1, "# Report", 1),
        (BlockType.HEADING, 1, "## Method", 2),
        (BlockType.PARAGRAPH, 1, "First line", None),
        (BlockType.PARAGRAPH, 1, "second line", None),
        (BlockType.TABLE, 1, "| Year | Value |\n| --- | --- |\n| 2024 | 1\\|2 |", None),
        (BlockType.TABLE, 1, "| a inner |\n| --- |", None),
        (BlockType.PARAGRAPH, 1, "Anchor", None),
        (BlockType.PARAGRAPH, 1, "Boxed", None),
        (BlockType.PARAGRAPH, 1, "Kept added", None),
        (BlockType.FOOTNOTE, 1, "A footnote.", None),
        (BlockType.FOOTNOTE, 1, "An endnote.", None),
    ]
    assert document.markdown.count("Boxed") == 1  # the VML fallback is not read again
    assert document.warnings == []
    assert progress == [(1, 1)]


def test_empty_word_document(tmp_path: Path) -> None:
    request = _docx_request(tmp_path, build_docx([Para("")]))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert document.blocks == []
    assert [(w.code, w.page) for w in document.warnings] == [("empty_document", 1)]


@pytest.mark.parametrize("data", [b"PK not really", build_pptx([Slide(title="x")])])
def test_not_a_word_document(tmp_path: Path, data: bytes) -> None:
    request = _docx_request(tmp_path, data)
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert failed.value.code == ErrorCode.UNSUPPORTED_DOCUMENT
    assert "Not a readable Word document" in failed.value.message


def _xlsx_request(tmp_path: Path, data: bytes, **options: object) -> ConvertRequest:
    path = tmp_path / "budget.xlsx"
    path.write_bytes(data)
    workdir = tmp_path / "work"
    workdir.mkdir()
    return ConvertRequest(
        input_path=path,
        workdir=workdir,
        options=ConvertOptions.model_validate(options),
        source_format="xlsx",
    )


def test_converts_a_workbook_sheet_by_sheet(tmp_path: Path) -> None:
    plan = Sheet(
        "Plan",
        [
            [None, "Item", "Share", "Price"],
            [None, Cell(runs=["T", "ea"]), Cell(0.125, format="0.00%"), Cell(1234.5, format=7)],
            [],
            [None, "Total\nall", None, Cell(1234.5, formula="SUM(D2)", format="0.0")],
            [None, Cell("#DIV/0!", error=True), "a|b", Cell(formula="D4*2")],
        ],
    )
    sheets = [
        plan,
        Sheet("Old", [[date(2024, 12, 14), True]], state="hidden"),
        Sheet("Empty", []),
    ]
    request = _xlsx_request(tmp_path, build_xlsx(sheets))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))

    assert document.page_count == 3
    assert [(b.type, b.page, b.text) for b in document.blocks] == [
        (BlockType.HEADING, 1, "## Plan"),
        (
            BlockType.TABLE,
            1,
            "| Item | Share | Price |\n| --- | --- | --- |\n| Tea | 12.50% | $1,234.50 |\n"
            "| Total all |  | 1234.5 |\n| #DIV/0! | a\\|b |  |",
        ),
        (BlockType.HEADING, 2, "## Old"),
        (BlockType.TABLE, 2, "| 2024-12-14 | TRUE |\n| --- | --- |"),
    ]
    assert [(w.code, w.page) for w in document.warnings] == [("empty_sheet", 3)]


def test_sheet_range(tmp_path: Path) -> None:
    data = build_xlsx([Sheet("A", [["a"]]), Sheet("B", [["b"]])])
    request = _xlsx_request(tmp_path, data, pages=PageRange(first=2, last=2))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert {b.page for b in document.blocks} == {2}


@pytest.mark.parametrize("data", [b"PK not really", build_docx([Para("x")])])
def test_not_a_workbook(tmp_path: Path, data: bytes) -> None:
    request = _xlsx_request(tmp_path, data)
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert failed.value.code == ErrorCode.UNSUPPORTED_DOCUMENT
    assert "Not a readable Excel workbook" in failed.value.message


def test_info() -> None:
    info = FakeEngine().get_info()
    assert info.id == "fake" and info.available
    assert info.capabilities.formats == ("pdf", "pptx", "docx", "xlsx", "html", "epub")
    alt = AltFakeEngine().get_info()
    assert alt.id == "fake-alt" and alt.capabilities.formats == ("pdf",)


def test_prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path / "models"))
    progress: list[int] = []
    FakeEngine().prepare(TaskContext(report_progress=lambda c, _t, _m: progress.append(c)))
    assert progress == [1, 2, 3]
    assert (tmp_path / "models" / "fake-model.txt").is_file()

    with pytest.raises(ConversionCancelled):
        FakeEngine().prepare(TaskContext(is_cancelled=lambda: True))

    monkeypatch.setenv("DATAOPT_FAKE_PREPARE_FAIL", "1")
    with pytest.raises(EngineError, match="download failed"):
        FakeEngine().prepare(TaskContext())
