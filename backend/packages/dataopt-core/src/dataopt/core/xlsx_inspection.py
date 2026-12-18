"""Inspection and baseline text of Excel workbooks (.xlsx, .xlsm).

A workbook is a zip of XML parts (Office Open XML), read with the standard library only.
Sheets are numbered in the workbook's order, as on its tabs; hidden sheets keep their
number and are marked ``hidden``. Macros (.xlsm) are never read.

The baseline of a sheet is its cells as Excel shows them: the stored value with the cell's
number format applied by ``dataopt.engine_sdk.numfmt`` (``12.50%``, ``$1,234.50``, ISO
dates), the same code the engine adapters use. Each row with a value is one line, its cells
separated by tabs from the sheet's first used column, empty cells at the end left out. A
line break or tab inside a cell becomes a space, so a row stays one line. Formulas give
their stored value; a formula saved without one is counted. Comments, charts, pictures,
headers and footers are not in the baseline; a chart sheet is an empty sheet.

Hidden rows and columns are content: they are in the baseline and counted in the sheet's
``SheetInfo``, as are values a format hides (``;;;``) or rounds. Worksheets are parsed as
a stream, so a large sheet is never held as one XML tree.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    BaselineSource,
    DocumentProperties,
    InspectionResult,
    InspectionStatus,
    PageInfo,
    PageText,
    SheetInfo,
)
from dataopt.core.ooxml import (
    DamagedPackage,
    PackageKind,
    child,
    children,
    inspect_package,
    local,
    main_part,
    metadata,
    namespaced_id,
    parse,
    read_part,
    related_part,
    relationships,
    text_layer,
)
from dataopt.engine_sdk.numfmt import CellValue, display, format_code

XLSX_KIND = PackageKind(
    noun="workbook", application="Excel", extension=".xlsx", legacy_extension=".xls"
)
_REL_WORKSHEET = "/worksheet"
_REL_SHARED_STRINGS = "/sharedStrings"
_REL_STYLES = "/styles"
_HIDDEN_STATES = ("hidden", "veryHidden")
_TRUE = ("1", "true")
_CELL_REF = re.compile(r"([A-Za-z]{1,3})(\d+)")
_ESCAPED = re.compile(r"_x([0-9A-Fa-f]{4})_")
_LINE_BREAKS = str.maketrans({"\r": " ", "\n": " ", "\t": " "})


def inspect_xlsx(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Read properties and, optionally, the baseline text of a .xlsx or .xlsm.

    ``min_chars_per_page`` does not apply (cell text is exact) and ``password`` is not
    supported: encrypted workbooks are reported as ``password_protected``.
    """
    del min_chars_per_page, password

    def read(package: zipfile.ZipFile, size: int, sha256: str) -> InspectionResult:
        return _inspect_package(package, size, sha256, extract_text=extract_text)

    return inspect_package(path, XLSX_KIND, read)


@dataclass(frozen=True)
class _Workbook:
    """What every sheet's cells need from the workbook."""

    shared_strings: list[str]
    cell_formats: list[str]
    """The format code of each cell style (``cellXfs``), by the cells' ``s`` index."""
    date1904: bool


def _inspect_package(
    package: zipfile.ZipFile, size: int, sha256: str, *, extract_text: bool
) -> InspectionResult:
    main = main_part(package, XLSX_KIND)
    workbook_xml = parse(package, main)
    targets = relationships(package, main)
    properties = child(workbook_xml, "workbookPr")
    workbook = _Workbook(
        shared_strings=_shared_strings(package, main),
        cell_formats=_cell_formats(package, main),
        date1904=properties is not None and properties.get("date1904", "") in _TRUE,
    )

    pages: list[PageInfo] = []
    texts: list[PageText] = []
    for number, entry in enumerate(children(child(workbook_xml, "sheets"), "sheet"), start=1):
        rel_id = namespaced_id(entry)
        target = targets.get(rel_id) if rel_id else None
        if target is None or target[1] not in package.NameToInfo:
            raise DamagedPackage(f"sheet {number} is missing from the package")
        kind, part = target
        sheet = _Sheet(name=entry.get("name", f"Sheet{number}"))
        if kind.endswith(_REL_WORKSHEET):
            _read_cells(read_part(package, part), workbook, sheet)
        text = sheet.text()
        char_count = sum(1 for ch in text if not ch.isspace())
        pages.append(
            PageInfo(
                number=number,
                width_pt=0.0,
                height_pt=0.0,
                char_count=char_count,
                has_text=char_count > 0,
                hidden=entry.get("state", "visible") in _HIDDEN_STATES,
                sheet=sheet.info(),
            )
        )
        if extract_text:
            texts.append(PageText(number=number, text=text))

    result = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=size,
        sha256=sha256,
        page_count=len(pages),
        text_layer=text_layer(pages),
        pages=pages,
        metadata=metadata(package),
    )
    return InspectionResult(
        properties=result,
        baseline_text=texts if extract_text else None,
        baseline_source=BaselineSource.XLSX_TEXT,
    )


# --- workbook parts ----------------------------------------------------------------


def _shared_strings(package: zipfile.ZipFile, main: str) -> list[str]:
    part = related_part(package, main, _REL_SHARED_STRINGS)
    if part is None:
        return []
    return [_rich_text(item) for item in children(parse(package, part), "si")]


def _rich_text(element: ET.Element) -> str:
    """The text of a string item (``si`` or an inline ``is``): its ``t``, or the ``t`` of
    its runs. Phonetic runs (``rPh``, the reading of East Asian text) are not text."""
    pieces = []
    for item in element:
        name = local(item.tag)
        if name == "t":
            pieces.append(item.text or "")
        elif name == "r":
            pieces.extend(t.text or "" for t in children(item, "t"))
    return _unescape("".join(pieces))


def _unescape(text: str) -> str:
    """Characters XML can't hold are written ``_xHHHH_`` (``_x000D_`` for a carriage
    return, ``_x005F_`` for the underscore itself)."""
    return _ESCAPED.sub(lambda m: chr(int(m.group(1), 16)), text)


def _cell_formats(package: zipfile.ZipFile, main: str) -> list[str]:
    part = related_part(package, main, _REL_STYLES)
    if part is None:
        return []
    styles = parse(package, part)
    custom: dict[int, str] = {}
    for item in children(child(styles, "numFmts"), "numFmt"):
        fmt_id, code = item.get("numFmtId"), item.get("formatCode")
        if fmt_id is not None and code is not None:
            custom[int(fmt_id)] = code
    return [
        format_code(int(xf.get("numFmtId", "0")), custom)
        for xf in children(child(styles, "cellXfs"), "xf")
    ]


# --- cells -------------------------------------------------------------------------


@dataclass
class _Sheet:
    name: str
    rows: dict[int, dict[int, str]] = field(default_factory=dict)
    """Displayed text by row and column number (1-based), cells with text only."""
    cells: int = 0
    hidden_rows: set[int] = field(default_factory=set)
    hidden_columns: set[int] = field(default_factory=set)
    hidden_values: int = 0
    rounded_values: int = 0
    formulas_without_value: int = 0

    def text(self) -> str:
        if not self.rows:
            return ""
        first = min(column for row in self.rows.values() for column in row)
        lines = []
        for number in sorted(self.rows):
            row = self.rows[number]
            cells = [row.get(column, "") for column in range(first, max(row) + 1)]
            lines.append("\t".join(cells))
        return "\n".join(lines)

    def info(self) -> SheetInfo:
        return SheetInfo(
            name=self.name,
            cells=self.cells,
            hidden_rows=len(self.hidden_rows),
            hidden_columns=len(self.hidden_columns),
            hidden_values=self.hidden_values,
            rounded_values=self.rounded_values,
            formulas_without_value=self.formulas_without_value,
        )


def _read_cells(data: bytes, workbook: _Workbook, sheet: _Sheet) -> None:
    """Read a worksheet's cells into ``sheet``, one row at a time."""
    hidden_columns: list[tuple[int, int]] = []
    sheet_data: ET.Element | None = None
    row_number = 0
    row_hidden = False
    column = 0
    for event, element in ET.iterparse(io.BytesIO(data), events=("start", "end")):
        name = local(element.tag)
        if event == "start":
            if name == "sheetData":
                sheet_data = element
            elif name == "row":
                reference = element.get("r")
                row_number = int(reference) if reference else row_number + 1
                row_hidden = element.get("hidden", "") in _TRUE
                column = 0
            continue
        if name == "col" and element.get("hidden", "") in _TRUE:
            hidden_columns.append((int(element.get("min", "1")), int(element.get("max", "1"))))
        elif name == "c":
            column = _column(element.get("r"), column)
            if not _read_cell(element, workbook, sheet, row_number, column):
                continue
            if row_hidden:
                sheet.hidden_rows.add(row_number)
            if any(low <= column <= high for low, high in hidden_columns):
                sheet.hidden_columns.add(column)
        elif name == "row" and sheet_data is not None:
            sheet_data.clear()  # The row is read: keep memory flat on large sheets.


def _column(reference: str | None, previous: int) -> int:
    """A cell's 1-based column: from its reference (``B3``), else the next one."""
    if not reference:
        return previous + 1
    match = _CELL_REF.fullmatch(reference)
    if match is None:
        raise DamagedPackage(f"bad cell reference {reference!r}")
    number = 0
    for letter in match.group(1).upper():
        number = number * 26 + ord(letter) - ord("A") + 1
    return number


def _read_cell(cell: ET.Element, workbook: _Workbook, sheet: _Sheet, row: int, column: int) -> bool:
    """Add one cell's displayed text to ``sheet``; ``False`` when it holds nothing."""
    kind = cell.get("t", "n")
    stored = child(cell, "v")
    if kind == "inlineStr":
        inline = child(cell, "is")
        value: CellValue = _rich_text(inline) if inline is not None else None
    elif stored is None or (kind != "str" and not (stored.text or "").strip()):
        # openpyxl saves a formula it never calculated with an empty <v>.
        value = None
    else:
        value = _value(kind, stored.text or "", workbook)
    if value is None:
        if child(cell, "f") is None:
            return False
        sheet.cells += 1
        sheet.formulas_without_value += 1
        return True

    sheet.cells += 1
    if kind == "e":
        text = str(value)  # An error value (#DIV/0!) is shown as is, whatever the format.
    else:
        style = int(cell.get("s", "0"))
        formats = workbook.cell_formats
        code = formats[style] if style < len(formats) else "General"
        shown = display(value, code, date1904=workbook.date1904)
        sheet.hidden_values += shown.hidden
        sheet.rounded_values += shown.rounded
        text = shown.text
    text = text.translate(_LINE_BREAKS)
    if text:
        sheet.rows.setdefault(row, {})[column] = text
    return True


def _value(kind: str, stored: str, workbook: _Workbook) -> CellValue:
    """A cell's stored value by its type: shared string, boolean, error, ISO date, string
    from a formula, or (the default) a number."""
    if kind == "s":
        index = int(stored)
        if index >= len(workbook.shared_strings):
            raise DamagedPackage(f"shared string {index} is missing")
        return workbook.shared_strings[index]
    if kind == "b":
        return stored.strip() in _TRUE
    if kind in ("e", "str"):
        return _unescape(stored)
    if kind == "d":
        return _iso_date(stored)
    return float(stored)


def _iso_date(stored: str) -> CellValue:
    """A ``t="d"`` cell: an ISO 8601 date, date-time or time; anything else is text."""
    for parse_iso in (datetime.fromisoformat, time.fromisoformat):
        try:
            return parse_iso(stored)
        except ValueError:
            continue
    return stored
