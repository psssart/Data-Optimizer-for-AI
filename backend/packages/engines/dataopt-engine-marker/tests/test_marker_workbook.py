"""Workbooks: opening them needs openpyxl, drawing sheets into a PDF also Marker and WeasyPrint
(Marker's environment); converting them also needs models (see test_marker_conversion)."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from dataopt.engine_sdk import (
    Block,
    BlockType,
    ConversionContext,
    ConversionProfile,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    PageRange,
)
from dataopt.engines.marker.engine import MarkerEngine
from dataopt.engines.marker.presentation import PageOrigin
from dataopt.engines.marker.workbook import (
    TooManyCells,
    _merges,
    _sheet_rows,
    _table,
    cell_text,
    draw_sheets,
    open_workbook,
)

MODELS = os.environ.get("DATAOPT_MARKER_TEST_MODELS")
needs_models = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_MARKER_TEST_MODELS to a prepared models directory"
)


def _book(path: Path) -> Path:
    """A visible sheet with formatted numbers, an empty sheet, a hidden sheet, a chart sheet
    and a sheet with one far-away cell."""
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference

    book = Workbook()
    plan = book.active
    plan.title = "Plan"
    plan.append(["Item", "Share", "Price", "Due"])
    plan.append(["Tea", 0.125, 1234.5, date(2024, 12, 14)])
    plan.append(["Milk", 0.5, 99.99, date(2024, 12, 15)])
    for row in (2, 3):
        plan.cell(row, 2).number_format = "0.00%"
        plan.cell(row, 3).number_format = '"$"#,##0.00'
        plan.cell(row, 4).number_format = "mm-dd-yy"  # built-in format 14
    book.create_sheet("Empty")
    old = book.create_sheet("Old")
    old.append(["Year", "Revenue"])
    old.append([2023, 980])
    old.sheet_state = "hidden"
    chart = BarChart()
    chart.add_data(Reference(plan, min_col=3, min_row=1, max_row=3), titles_from_data=True)
    book.create_chartsheet("Chart").add_chart(chart)
    book.create_sheet("Single")["C3"] = "Lonely"
    book.save(path)
    return path


def test_missing_encrypted_and_broken_files(tmp_path: Path) -> None:
    with pytest.raises(EngineError) as caught:
        open_workbook(tmp_path / "missing.xlsx")
    assert caught.value.code == ErrorCode.INVALID_REQUEST
    for content, message in (
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504), "encrypted or a legacy .xls"),
        (b"not a workbook", "not an XLSX package"),
    ):
        broken = tmp_path / "broken.xlsx"
        broken.write_bytes(content)
        with pytest.raises(EngineError, match=message) as caught:
            open_workbook(broken)
        assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def test_cells_as_displayed(tmp_path: Path) -> None:
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont

    book = Workbook()
    sheet = book.active
    sheet["A1"] = 0.125
    sheet["A1"].number_format = "0.00%"
    sheet["A2"] = "#DIV/0!"  # an error value
    sheet["A3"] = CellRichText([TextBlock(InlineFont(b=True), "Rich "), "text"])
    sheet["A4"] = "Line one\nLine two\tend"
    sheet["A5"] = "=SUM(1,2)"  # a formula Excel never calculated: no stored value
    book.save(tmp_path / "cells.xlsx")
    sheet = open_workbook(tmp_path / "cells.xlsx").active
    assert [cell_text(sheet[f"A{row}"], False) for row in range(1, 5)] == [
        "12.50%",
        "#DIV/0!",
        "Rich text",
        "Line one Line two end",
    ]
    assert sheet["A5"].value is None


def test_tables_keep_columns_and_leave_out_empty_rows(tmp_path: Path) -> None:
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet["B2"] = "Name"
    sheet["D2"] = "Total"
    sheet["B5"] = "Merged note"
    sheet.merge_cells("B5:D6")
    sheet["C7"] = "<b>&"
    rows = _sheet_rows(sheet, False)
    assert sorted(rows) == [2, 5, 7]
    merges = _merges(sheet)
    assert merges == {(5, 2): 3}
    assert _table(rows, merges) == (
        "<table>"
        "<tr><td>Name</td><td></td><td>Total</td></tr>"
        '<tr><td colspan="3">Merged note</td></tr>'
        "<tr><td></td><td>&lt;b&gt;&amp;</td><td></td></tr>"
        "</table>"
    )


def _drawable() -> None:
    pytest.importorskip("marker")
    pytest.importorskip("weasyprint")


def _page_texts(pdf: Path) -> list[str]:
    import pypdfium2

    document = pypdfium2.PdfDocument(pdf)
    try:
        return [document[i].get_textpage().get_text_range() for i in range(len(document))]
    finally:
        document.close()


def test_a_page_per_sheet(tmp_path: Path) -> None:
    _drawable()
    book = open_workbook(_book(tmp_path / "book.xlsx"))
    sheets = draw_sheets(book, tmp_path / "sheets.pdf", max_cells=100)
    assert sheets.sheet_count == 5 and sheets.cells == 17
    # The empty and the chart sheet keep their pages, so Marker reports them empty.
    assert sheets.pages == [
        PageOrigin(unit=1),
        PageOrigin(unit=2),
        PageOrigin(unit=3, hidden=True),
        PageOrigin(unit=4),
        PageOrigin(unit=5),
    ]
    texts = _page_texts(sheets.pdf)
    plan = texts[0]
    for shown in ("Plan", "12.50%", "$1,234.50", "2024-12-14", "$99.99"):
        assert shown in plan, plan
    assert texts[1].strip() == "" and texts[3].strip() == ""
    assert "980" in texts[2] and "Lonely" in texts[4]


def test_selected_sheets_and_the_cell_cap(tmp_path: Path) -> None:
    _drawable()
    book = open_workbook(_book(tmp_path / "book.xlsx"))
    sheets = draw_sheets(book, tmp_path / "sheets.pdf", [3, 5], max_cells=100)
    assert sheets.sheet_count == 5 and sheets.cells == 5
    assert sheets.pages == [PageOrigin(unit=3, hidden=True), PageOrigin(unit=5)]
    with pytest.raises(TooManyCells) as caught:
        draw_sheets(book, tmp_path / "capped.pdf", max_cells=16)
    assert (caught.value.cells, caught.value.limit) == (17, 16)
    assert not (tmp_path / "capped.pdf").exists()  # counted before drawing


def test_long_sheet_continues_on_pages_of_the_same_sheet(tmp_path: Path) -> None:
    _drawable()
    from openpyxl import Workbook

    book = Workbook()
    for number in range(80):
        book.active.append([f"Row {number}", number])
    book.create_sheet("Next")["A1"] = "After"
    book.save(tmp_path / "long.xlsx")
    sheets = draw_sheets(open_workbook(tmp_path / "long.xlsx"), tmp_path / "s.pdf", max_cells=999)
    assert len(sheets.pages) > 2
    assert {origin.unit for origin in sheets.pages[:-1]} == {1}
    assert sheets.pages[-1] == PageOrigin(unit=2)


@pytest.fixture(scope="module")
def engine() -> MarkerEngine:
    pytest.importorskip("marker")
    os.environ["DATAOPT_ENGINE_MODELS_DIR"] = str(MODELS)
    return MarkerEngine()


def _book_request(path: Path, tmp_path: Path, **options: Any) -> ConvertRequest:
    return ConvertRequest(
        input_path=path,
        workdir=tmp_path,
        options=ConvertOptions.model_validate(
            {"device": "cpu", "profile": ConversionProfile.FAST, **options}
        ),
        source_format="xlsx",
    )


@needs_models
def test_workbook_with_hidden_empty_and_chart_sheets(engine: MarkerEngine, tmp_path: Path) -> None:
    stages: list[str] = []
    document = engine.convert(
        _book_request(_book(tmp_path / "book.xlsx"), tmp_path),
        ConversionContext(
            workdir=tmp_path, report_progress=lambda _c, _t, m: stages.append(m or "")
        ),
    )
    assert document.page_count == 5
    markdown = document.markdown
    for shown in ("12.50%", "1,234.50", "2024-12-14", "980", "Lonely"):
        assert shown in markdown, markdown

    def block(text: str) -> Block:
        return next(b for b in document.blocks if text in b.text)

    assert block("Tea").type is BlockType.TABLE and block("Tea").page == 1
    assert "content_layer" not in block("Tea").metadata
    assert block("980").page == 3 and block("980").metadata["content_layer"] == "invisible"
    assert block("Lonely").page == 5
    assert all(b.bbox is None for b in document.blocks)
    assert [(w.code, w.page) for w in document.warnings] == [("empty_sheet", 2), ("empty_sheet", 4)]
    assert "drawing sheets" in stages
    assert document.effective_options["cells_as_displayed"] is True


@needs_models
def test_workbook_sheet_range_and_cap(engine: MarkerEngine, tmp_path: Path) -> None:
    path = _book(tmp_path / "book.xlsx")
    document = engine.convert(
        _book_request(path, tmp_path, pages=PageRange(first=3, last=3)),
        ConversionContext(workdir=tmp_path),
    )
    assert "Tea" not in document.markdown and "980" in document.markdown
    assert {block.page for block in document.blocks} == {3}
    assert document.page_count == 5 and document.warnings == []
    with pytest.raises(EngineError, match="17 cells") as caught:
        engine.convert(
            _book_request(path, tmp_path, engine_options={"max_cells": 10}),
            ConversionContext(workdir=tmp_path),
        )
    assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT
