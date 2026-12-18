"""Workbooks for Marker: sheets drawn into a PDF, and its pages traced back to sheets.

Marker reads an XLSX by writing its sheets out as HTML tables and laying them out as an A4
PDF with WeasyPrint, then running its PDF pipeline. Its own provider writes formulas instead
of their values and raw numbers instead of what Excel shows, and runs sheets together across
pages. The adapter draws the PDF itself: every sheet starts a page that carries the sheet's
anchor, so blocks get sheet numbers; cells are written as Excel shows them (the SDK's
``numfmt``, as in the inspector's baseline) from the values Excel stored. Hidden sheets, rows
and columns are included, hidden sheets flagged.

Every page of the drawn PDF goes through Marker's layout and OCR models, so a large workbook
takes very long: the number of cells with a value is capped.
"""

from __future__ import annotations

import html
import warnings
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dataopt.engine_sdk import EngineError, ErrorCode
from dataopt.engine_sdk.numfmt import display_cell
from dataopt.engines.marker.presentation import PageOrigin, load_weasyprint, page_origins

# Marker's landscape A4 page and table style; each sheet starts a page.
_CSS = """
@page { size: A4 landscape; margin: 1.5cm; }
section { break-before: page; }
section:first-child { break-before: auto; }
table { width: 100%; border-collapse: collapse; break-inside: auto; font-size: 10pt; }
tr { break-inside: avoid; page-break-inside: avoid; }
td { border: 0.75pt solid #000; padding: 6pt; }
"""

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
"""Encrypted Office files and legacy .xls workbooks are OLE compound files, not ZIP packages."""


@dataclass(frozen=True)
class Sheets:
    pdf: Path
    sheet_count: int
    pages: list[PageOrigin]
    """One per page of ``pdf``, in order."""
    cells: int
    """Cells with a value in the sheets drawn."""


class TooManyCells(Exception):
    def __init__(self, cells: int, limit: int) -> None:
        super().__init__(f"{cells} cells over {limit}")
        self.cells = cells
        self.limit = limit


def open_workbook(path: Path) -> Any:
    """The openpyxl workbook with Excel's stored values, or the engine error saying why not."""
    if not path.is_file():
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {path}")
    with path.open("rb") as file:
        magic = file.read(len(_OLE_MAGIC))
    if magic == _OLE_MAGIC:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT,
            "The workbook is encrypted or a legacy .xls file; Marker reads neither. Save it "
            "again as .xlsx, without a password.",
        )
    if not zipfile.is_zipfile(path):
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, "Cannot open the workbook: it is not an XLSX package."
        )
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE,
            "openpyxl is not installed in Marker's environment; reinstall the engine.",
        ) from exc
    try:
        with warnings.catch_warnings():
            # Files from other tools often lack a default style; openpyxl warns on stderr.
            warnings.simplefilter("ignore", UserWarning)
            # data_only: the values Excel stored for formulas, not the formulas' text.
            return load_workbook(path, data_only=True, rich_text=True)
    except Exception as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, f"Cannot open the workbook: {exc}"
        ) from exc


def draw_sheets(
    workbook: Any,
    target: Path,
    numbers: list[int] | None = None,
    *,
    max_cells: int,
) -> Sheets:
    """Write the sheets (1-based ``numbers``, or all) to ``target`` as a PDF.

    Raises ``TooManyCells`` before drawing when the sheets hold more than ``max_cells`` values.
    """
    wanted = set(numbers) if numbers is not None else None
    date1904 = workbook.epoch.year == 1904
    hidden: dict[int, bool] = {}
    parts: list[str] = []
    cells = 0
    for number, name in enumerate(workbook.sheetnames, start=1):
        if wanted is not None and number not in wanted:
            continue
        sheet = workbook[name]
        hidden[number] = sheet.sheet_state != "visible"
        rows = _sheet_rows(sheet, date1904)
        cells += sum(len(row) for row in rows.values())
        body = ""
        if rows:
            body = f"<h2>{html.escape(str(name))}</h2>{_table(rows, _merges(sheet))}"
        parts.append(f'<section id="sheet-{number}">{body}</section>')
    if cells > max_cells:
        raise TooManyCells(cells, max_cells)
    weasyprint = load_weasyprint()
    from marker.providers.utils import safe_weasyprint_url_fetcher

    document = weasyprint.HTML(
        string="\n".join(parts), url_fetcher=safe_weasyprint_url_fetcher
    ).render(stylesheets=[weasyprint.CSS(string=_CSS)])
    document.write_pdf(target)
    return Sheets(
        pdf=target,
        sheet_count=len(workbook.sheetnames),
        pages=page_origins(document.pages, hidden),
        cells=cells,
    )


def _sheet_rows(sheet: Any, date1904: bool) -> dict[int, dict[int, str]]:
    """The cells with a value, as text, by row and column; a chart sheet has none."""
    stored = getattr(sheet, "_cells", None)  # worksheets only; read without a full grid
    if not stored:
        return {}
    rows: dict[int, dict[int, str]] = {}
    for (row, column), cell in sorted(stored.items()):
        if cell.value is None:
            continue
        rows.setdefault(row, {})[column] = cell_text(cell, date1904)
    return rows


def cell_text(cell: Any, date1904: bool) -> str:
    """The cell as Excel shows it, on one line, as in the baseline."""
    shown = display_cell(cell, date1904=date1904)
    # Error values are written as stored; rich text gives its plain text.
    text = str(cell.value) if shown is None else shown.text
    return " ".join(text.replace("\t", " ").splitlines())


def _merges(sheet: Any) -> dict[tuple[int, int], int]:
    """Merged ranges by their first cell: the number of columns they span."""
    ranges = getattr(getattr(sheet, "merged_cells", None), "ranges", ())
    merges: dict[tuple[int, int], int] = {}
    for merged in ranges:
        min_col, min_row, max_col, _ = merged.bounds
        if max_col > min_col:
            merges[(min_row, min_col)] = max_col - min_col + 1
    return merges


def _table(rows: dict[int, dict[int, str]], merges: dict[tuple[int, int], int]) -> str:
    """Rows with a value, in order; columns from the first used to the last.

    Empty rows are left out, as in the baseline. A merged range spans its columns in its first
    row; its other rows keep empty cells, so every row has the same width.
    """
    first = min(min(row) for row in rows.values())
    last = max(max(row) for row in rows.values())
    lines = ["<table>"]
    for number in sorted(rows):
        values = rows[number]
        cells: list[str] = []
        column = first
        while column <= last:
            span = min(merges.get((number, column), 1), last - column + 1)
            text = html.escape(values.get(column, ""))
            cells.append(f'<td colspan="{span}">{text}</td>' if span > 1 else f"<td>{text}</td>")
            column += span
        lines.append(f"<tr>{''.join(cells)}</tr>")
    lines.append("</table>")
    return "".join(lines)
