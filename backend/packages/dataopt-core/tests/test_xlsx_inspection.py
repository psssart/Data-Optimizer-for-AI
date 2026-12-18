from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest

from dataopt.core.inspection import BaselineSource, InspectionStatus, SheetInfo, TextLayer
from dataopt.core.pipeline.stages import formulas_without_value_warning
from dataopt.core.testing import Cell, Sheet, build_xlsx
from dataopt.core.testing_xlsx import Value
from dataopt.core.xlsx_inspection import WorkbookUnreadable, inspect_xlsx, read_sheet_grids

BOOK = [
    Sheet(
        "Sales",
        rows=[
            ["Item", "Share", "Price", "Day"],
            ["Tea", Cell(0.125, "0.00%"), Cell(1234.5, 7), date(2024, 12, 14)],
            ["Coffee", Cell(0.5, 9), Cell(-20, "#,##0.00;(#,##0.00)"), datetime(2024, 1, 2, 9, 30)],
        ],
    ),
    Sheet("Notes", rows=[["Spare sheet"]], state="hidden"),
    Sheet("Empty"),
]


def _write(tmp_path: Path, data: bytes, name: str = "book.xlsx") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def _inspect(tmp_path: Path, sheets: list[Sheet], *, date1904: bool = False) -> list[str]:
    result = inspect_xlsx(_write(tmp_path, build_xlsx(sheets, date1904=date1904)))
    assert result.baseline_text is not None
    return [page.text for page in result.baseline_text]


def _sheet(tmp_path: Path, sheet: Sheet) -> SheetInfo:
    result = inspect_xlsx(_write(tmp_path, build_xlsx([sheet])))
    info = result.properties.pages[0].sheet
    assert info is not None
    return info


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


def _raw_sheet(data: str) -> bytes:
    return (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{data}</sheetData></worksheet>"
    ).encode()


def test_properties_and_baseline(tmp_path: Path) -> None:
    data = build_xlsx(BOOK, title="Budget", author="Ann")
    path = _write(tmp_path, data)
    result = inspect_xlsx(path)
    props = result.properties

    assert props.status is InspectionStatus.OK
    assert props.size_bytes == len(data)
    assert props.sha256 == hashlib.sha256(data).hexdigest()
    assert props.page_count == 3
    assert props.text_layer is TextLayer.PARTIAL
    assert props.pages_without_text == [3]
    assert [p.hidden for p in props.pages] == [False, True, False]
    assert [p.sheet.name for p in props.pages if p.sheet] == ["Sales", "Notes", "Empty"]
    assert props.metadata["Title"] == "Budget"
    assert props.metadata["Author"] == "Ann"
    assert result.baseline_source is BaselineSource.XLSX_TEXT
    assert result.pages_text_unknown == []

    assert result.baseline_text is not None
    sales, notes, empty = (page.text for page in result.baseline_text)
    assert sales == (
        "Item\tShare\tPrice\tDay\n"
        "Tea\t12.50%\t$1,234.50\t2024-12-14\n"
        "Coffee\t50%\t(20.00)\t2024-01-02 9:30"
    )
    assert notes == "Spare sheet"
    assert empty == ""
    assert result.baseline_text[0].monospace is None
    assert props.pages[0].char_count == len(
        sales.replace("\t", "").replace("\n", "").replace(" ", "")
    )
    assert props.pages[0].sheet == SheetInfo(name="Sales", cells=12)


def test_xlsm_is_read_like_xlsx(tmp_path: Path) -> None:
    data = build_xlsx([Sheet("Macro", rows=[["run"]])], macros=True)
    result = inspect_xlsx(_write(tmp_path, data, "tool.xlsm"))
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "run"


def test_rows_start_at_the_first_used_column(tmp_path: Path) -> None:
    rows: list[list[str | None]] = [
        [],
        [None, None, "Name", None, "Total", None],
        [],
        [None, None, None, "x"],
        [None, "far left"],
    ]
    (text,) = _inspect(tmp_path, [Sheet("S", rows=rows)])
    assert text == "\tName\t\tTotal\n\t\tx\nfar left"


def test_values_by_type(tmp_path: Path) -> None:
    row: list[Value | Cell] = [
        True,
        False,
        Cell("#DIV/0!", error=True, format="0.00"),
        Cell("total", formula='"to"&"tal"'),
        Cell(3, formula="1+2", format="0.0"),
        1234567.891,
        Cell("Ann", format='"Name: "@'),
    ]
    (text,) = _inspect(tmp_path, [Sheet("S", rows=[row])])
    assert text == "TRUE\tFALSE\t#DIV/0!\ttotal\t3.0\t1234567.891\tName: Ann"


def test_dates_in_the_1904_system(tmp_path: Path) -> None:
    (text,) = _inspect(tmp_path, [Sheet("S", rows=[[date(2024, 12, 14)]])], date1904=True)
    assert text == "2024-12-14"


def test_iso_date_cells(tmp_path: Path) -> None:
    sheet = _raw_sheet(
        '<row r="1"><c r="A1" t="d"><v>2024-12-14T00:00:00</v></c>'
        '<c r="B1" t="d"><v>not a date</v></c></row>'
    )
    data = _rezip(build_xlsx([Sheet("S")]), {"xl/worksheets/sheet1.xml": sheet})
    result = inspect_xlsx(_write(tmp_path, data))
    assert result.baseline_text is not None
    # General on a date shows its serial number, as Excel does.
    assert result.baseline_text[0].text == "45640\tnot a date"


def test_strings_rich_inline_and_escaped(tmp_path: Path) -> None:
    row: list[Value | Cell] = [
        Cell(runs=["Bold", " plain"]),
        Cell("東京", phonetic="トウキョウ"),
        Cell("two\nlines", inline=True),
        "tab\there",
        "a_x000D_b",
    ]
    (text,) = _inspect(tmp_path, [Sheet("S", rows=[row])])
    assert text.split("\t") == ["Bold plain", "東京", "two lines", "tab here", "a b"]


def test_shared_strings_are_reused(tmp_path: Path) -> None:
    (text,) = _inspect(tmp_path, [Sheet("S", rows=[["same", "same"], ["same"]])])
    assert text == "same\tsame\nsame"


def test_hidden_rows_and_columns_are_content_and_counted(tmp_path: Path) -> None:
    sheet = Sheet(
        "S",
        rows=[["a", "b", "c"], ["d", None, "f"], [None, None, None]],
        hidden_rows=[2, 3],
        hidden_columns=[2, 4],
    )
    info = _sheet(tmp_path, sheet)
    assert (info.hidden_rows, info.hidden_columns) == (1, 1)
    (text,) = _inspect(tmp_path, [sheet])
    assert text == "a\tb\tc\nd\t\tf"


def test_rounded_and_hidden_values_are_counted(tmp_path: Path) -> None:
    sheet = Sheet("S", rows=[[Cell(1.2345, "0.00"), Cell(42, ";;;"), Cell(2, "0.00")]])
    info = _sheet(tmp_path, sheet)
    assert (info.cells, info.rounded_values, info.hidden_values) == (3, 1, 1)
    (text,) = _inspect(tmp_path, [sheet])
    assert text == "1.23\t\t2.00"


def test_formulas_without_value_are_counted_and_warned(tmp_path: Path) -> None:
    book = [
        Sheet("Plan", rows=[["Sum", Cell(None, formula="SUM(A1:A3)")], [Cell(None, formula="1")]]),
        Sheet("Ok", rows=[[Cell(2, formula="1+1")]]),
    ]
    result = inspect_xlsx(_write(tmp_path, build_xlsx(book)))
    infos = [p.sheet for p in result.properties.pages]
    assert [i.formulas_without_value for i in infos if i] == [2, 0]
    assert [i.cells for i in infos if i] == [3, 1]
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "Sum"

    warning = formulas_without_value_warning(result.properties)
    assert warning is not None
    assert warning.code == "formulas_without_value"
    assert "2 formulas in the workbook (sheet Plan)" in warning.message
    ok = inspect_xlsx(_write(tmp_path, build_xlsx(book[1:]), "ok.xlsx"))
    assert formulas_without_value_warning(ok.properties) is None


def test_empty_stored_value_is_no_value(tmp_path: Path) -> None:
    # openpyxl saves a formula it never calculated as <f>...</f><v></v>.
    book = [
        Sheet("Plan", rows=[["Sum", Cell(None, formula="SUM(A1:A3)"), Cell(None, formula="A1")]])
    ]
    source = io.BytesIO(build_xlsx(book))
    target = io.BytesIO()
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for item in old.infolist():
            data = old.read(item)
            if item.filename.endswith("sheet1.xml"):
                text = data.decode().replace("</f></c>", "</f><v></v></c>", 1)
                # A formula whose text result is empty: a value, shown as nothing.
                data = (
                    text.replace("<f>A1</f></c>", "<f>A1</f><v></v></c>")
                    .replace('"C1">', '"C1" t="str">')
                    .encode()
                )
            new.writestr(item, data)
    result = inspect_xlsx(_write(tmp_path, target.getvalue()))
    assert result.properties.status is InspectionStatus.OK
    info = result.properties.pages[0].sheet
    assert info is not None
    assert (info.cells, info.formulas_without_value) == (3, 1)
    assert result.baseline_text is not None and result.baseline_text[0].text == "Sum"


def test_merged_cells_count_once(tmp_path: Path) -> None:
    sheet = Sheet("S", rows=[["Title", None, None], [1, 2, 3]], merged=["A1:C1"])
    (text,) = _inspect(tmp_path, [sheet])
    assert text == "Title\n1\t2\t3"


def test_cells_without_references_follow_each_other(tmp_path: Path) -> None:
    sheet = _raw_sheet(
        '<row><c t="inlineStr"><is><t>a</t></is></c><c><v>1</v></c></row>'
        '<row r="4"><c r="B4"><v>2</v></c><c><v>3</v></c></row>'
    )
    data = _rezip(build_xlsx([Sheet("S")]), {"xl/worksheets/sheet1.xml": sheet})
    result = inspect_xlsx(_write(tmp_path, data))
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "a\t1\n\t2\t3"


def test_style_without_number_format_is_general(tmp_path: Path) -> None:
    sheet = _raw_sheet('<row r="1"><c r="A1" s="99"><v>0.5</v></c></row>')
    data = _rezip(build_xlsx([Sheet("S")]), {"xl/worksheets/sheet1.xml": sheet})
    result = inspect_xlsx(_write(tmp_path, data))
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "0.5"


def test_chart_sheet_is_an_empty_sheet(tmp_path: Path) -> None:
    data = build_xlsx([Sheet("Data", rows=[["x"]]), Sheet("Chart", rows=[["not read"]])])
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        rels = package.read("xl/_rels/workbook.xml.rels").decode()
    rels = rels.replace(
        'relationships/worksheet" Target="worksheets/sheet2.xml"',
        'relationships/chartsheet" Target="worksheets/sheet2.xml"',
    )
    data = _rezip(data, {"xl/_rels/workbook.xml.rels": rels.encode()})
    result = inspect_xlsx(_write(tmp_path, data))
    assert result.baseline_text is not None
    assert [p.text for p in result.baseline_text] == ["x", ""]
    assert result.properties.pages[1].sheet == SheetInfo(name="Chart")


def test_sheets_follow_the_workbook_order(tmp_path: Path) -> None:
    data = build_xlsx([Sheet("First", rows=[["1"]]), Sheet("Second", rows=[["2"]])])
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        workbook = package.read("xl/workbook.xml").decode()
    first = '<sheet name="First" sheetId="1" r:id="rId3"/>'
    second = '<sheet name="Second" sheetId="2" r:id="rId4"/>'
    workbook = workbook.replace(first + second, second + first)
    data = _rezip(data, {"xl/workbook.xml": workbook.encode()})
    texts = [p.text for p in inspect_xlsx(_write(tmp_path, data)).baseline_text or []]
    assert texts == ["2", "1"]


def test_without_text_extraction(tmp_path: Path) -> None:
    result = inspect_xlsx(_write(tmp_path, build_xlsx(BOOK)), extract_text=False)
    assert result.baseline_text is None
    assert result.baseline_source is BaselineSource.XLSX_TEXT
    assert result.properties.pages[0].char_count > 0


def test_workbook_without_sheets(tmp_path: Path) -> None:
    result = inspect_xlsx(_write(tmp_path, build_xlsx([])))
    assert result.properties.status is InspectionStatus.OK
    assert result.properties.page_count == 0
    assert result.properties.text_layer is None


def test_zip_without_workbook_is_invalid(tmp_path: Path) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("hello.txt", "hi")
    result = inspect_xlsx(_write(tmp_path, out.getvalue()))
    assert result.properties.status is InspectionStatus.INVALID
    assert result.properties.error == "Not a valid Excel workbook: no workbook part"


@pytest.mark.parametrize(
    "change, message",
    [
        ({"xl/worksheets/sheet1.xml": None}, "sheet 1 is missing"),
        ({"xl/worksheets/sheet1.xml": b"<worksheet"}, "Not a valid Excel workbook"),
        (
            {"xl/worksheets/sheet1.xml": _raw_sheet('<row><c t="s"><v>7</v></c></row>')},
            "shared string 7 is missing",
        ),
        (
            {"xl/worksheets/sheet1.xml": _raw_sheet('<row><c r="1A"><v>1</v></c></row>')},
            "bad cell reference",
        ),
        (
            {"xl/worksheets/sheet1.xml": b'<!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'},
            "DTD",
        ),
    ],
)
def test_damaged_workbooks_are_invalid(
    tmp_path: Path, change: dict[str, bytes | None], message: str
) -> None:
    data = _rezip(build_xlsx([Sheet("S", rows=[["a"]])]), change)
    result = inspect_xlsx(_write(tmp_path, data))
    assert result.properties.status is InspectionStatus.INVALID
    assert message in (result.properties.error or "")


@pytest.mark.parametrize(
    "payload, status, message",
    [
        (
            "EncryptionInfo".encode("utf-16-le"),
            InspectionStatus.PASSWORD_PROTECTED,
            "remove the password in Excel",
        ),
        ("Workbook".encode("utf-16-le"), InspectionStatus.INVALID, "a legacy binary .xls"),
    ],
)
def test_ole_containers(
    tmp_path: Path, payload: bytes, status: InspectionStatus, message: str
) -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504 + payload
    result = inspect_xlsx(_write(tmp_path, ole))
    assert result.properties.status is status
    assert message in (result.properties.error or "")


def test_missing_file_is_unreadable(tmp_path: Path) -> None:
    result = inspect_xlsx(tmp_path / "gone.xlsx")
    assert result.properties.status is InspectionStatus.UNREADABLE


def test_sheet_grids_show_cells_as_the_baseline(tmp_path: Path) -> None:
    grids = read_sheet_grids(_write(tmp_path, build_xlsx(BOOK)))
    assert [(g.number, g.name, g.hidden, g.chart) for g in grids] == [
        (1, "Sales", False, False),
        (2, "Notes", True, False),
        (3, "Empty", False, False),
    ]
    sales = grids[0]
    assert (sales.first_column, sales.column_count, sales.total_rows) == (1, 4, 3)
    assert sales.rows[1].cells == ["Tea", "12.50%", "$1,234.50", "2024-12-14"]
    empty = grids[2]
    assert (empty.rows, empty.column_count, empty.total_columns) == ([], 0, 0)


def test_sheet_grids_keep_row_numbers_hidden_marks_and_caps(tmp_path: Path) -> None:
    sheet = Sheet(
        "Data",
        rows=[[None, "a", "b", "c"], [], [None, "x", None, "z"], [None, "last"]],
        hidden_rows=[3],
        hidden_columns=[4],
    )
    [grid] = read_sheet_grids(_write(tmp_path, build_xlsx([sheet])), max_rows=2, max_columns=2)
    assert (grid.first_column, grid.column_count, grid.total_columns) == (2, 2, 3)
    assert [(r.number, r.cells, r.hidden) for r in grid.rows] == [
        (1, ["a", "b"], False),
        (3, ["x"], True),
    ]
    assert grid.total_rows == 3 and grid.hidden_columns == []
    [full] = read_sheet_grids(_write(tmp_path, build_xlsx([sheet])))
    assert full.hidden_columns == [4] and full.rows[1].cells == ["x", "", "z"]


def test_sheet_grids_of_a_broken_workbook(tmp_path: Path) -> None:
    with pytest.raises(WorkbookUnreadable, match="Not a readable Excel workbook"):
        read_sheet_grids(_write(tmp_path, b"not a zip"))
