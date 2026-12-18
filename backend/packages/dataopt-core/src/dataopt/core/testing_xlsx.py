"""``build_xlsx``: small but complete Excel workbooks from plain Python data.

The workbooks open in Excel, openpyxl and the conversion engines, so tests in every package
can define spreadsheets in code instead of shipping binary fixtures. Import it from
``dataopt.core.testing``.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from xml.sax.saxutils import escape, quoteattr

from dataopt.core.testing_pptx import _core, _rels

_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS = (
    f'xmlns="{_MAIN}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
)
_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_FIRST_CUSTOM_FORMAT = 164
"""Ids below are built-in number formats."""

Value = str | int | float | bool | date | datetime | None


@dataclass(frozen=True)
class Cell:
    """A cell with more than a plain value."""

    value: Value = None
    """The stored value; a formula's computed result. ``None`` leaves it out."""
    format: str | int | None = None
    """A number format: a format code (``0.00%``) or a built-in ``numFmtId`` (14)."""
    formula: str | None = None
    """A formula, without ``=``. With ``value=None`` it is saved without a value."""
    error: bool = False
    """The value is an error (``#DIV/0!``)."""
    inline: bool = False
    """The string is stored in the cell (``inlineStr``), not in the shared strings."""
    runs: Sequence[str] = ()
    """Rich text: the string as separate runs (``value`` is ignored)."""
    phonetic: str | None = None
    """A phonetic reading (``rPh``) after the string, as East Asian Excel writes."""


@dataclass(frozen=True)
class Sheet:
    name: str
    rows: Sequence[Sequence[Value | Cell]] = ()
    """Rows from A1, cells from column A; ``None`` is an empty cell."""
    state: Literal["visible", "hidden", "veryHidden"] = "visible"
    hidden_rows: Sequence[int] = ()
    """1-based rows marked hidden."""
    hidden_columns: Sequence[int] = ()
    """1-based columns marked hidden."""
    merged: Sequence[str] = ()
    """Merged ranges, such as ``A1:C1``."""


def build_xlsx(
    sheets: Sequence[Sheet],
    *,
    date1904: bool = False,
    macros: bool = False,
    title: str | None = None,
    author: str | None = None,
) -> bytes:
    """Return the bytes of a workbook with one worksheet per entry of ``sheets``.

    ``macros`` gives the main part the content type of a .xlsm (no macros are written).
    """
    strings = _Strings()
    styles = _Styles()
    parts: dict[str, str] = {
        "_rels/.rels": _rels(
            [
                ("officeDocument", "xl/workbook.xml"),
                (
                    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/"
                    "core-properties",
                    "docProps/core.xml",
                ),
            ]
        ),
        "docProps/core.xml": _core(title, author),
    }
    main_type = (
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml"
        if macros
        else f"{_CT}.sheet.main+xml"
    )
    overrides = {
        "/xl/workbook.xml": main_type,
        "/xl/styles.xml": f"{_CT}.styles+xml",
        "/xl/sharedStrings.xml": f"{_CT}.sharedStrings+xml",
        "/docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
    }
    workbook_rels = [("styles", "styles.xml"), ("sharedStrings", "sharedStrings.xml")]
    entries = []
    for number, sheet in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{number}.xml"] = _worksheet(sheet, strings, styles, date1904)
        overrides[f"/xl/worksheets/sheet{number}.xml"] = f"{_CT}.worksheet+xml"
        workbook_rels.append(("worksheet", f"worksheets/sheet{number}.xml"))
        state = f' state="{sheet.state}"' if sheet.state != "visible" else ""
        entries.append(
            f'<sheet name={quoteattr(sheet.name)} sheetId="{number}"{state} '
            f'r:id="rId{len(workbook_rels)}"/>'
        )
    properties = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    parts["xl/workbook.xml"] = (
        f"{_XML}<workbook {_NS}>{properties}"
        "<bookViews><workbookView/></bookViews>"
        f"<sheets>{''.join(entries)}</sheets></workbook>"
    )
    parts["xl/_rels/workbook.xml.rels"] = _rels(workbook_rels)
    parts["xl/styles.xml"] = styles.xml()
    parts["xl/sharedStrings.xml"] = strings.xml()
    parts["[Content_Types].xml"] = (
        f"{_XML}<Types "
        'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(
            f'<Override PartName="{name}" ContentType="{kind}"/>'
            for name, kind in overrides.items()
        )
        + "</Types>"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", parts.pop("[Content_Types].xml"))
        for name, text in parts.items():
            archive.writestr(name, text)
    return out.getvalue()


def column_letters(number: int) -> str:
    """``1`` → ``A``, ``28`` → ``AB``."""
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def _worksheet(sheet: Sheet, strings: _Strings, styles: _Styles, date1904: bool) -> str:
    cols = "".join(
        f'<col min="{c}" max="{c}" width="0" hidden="1" customWidth="1"/>'
        for c in sorted(sheet.hidden_columns)
    )
    rows = []
    for row_number, row in enumerate(sheet.rows, start=1):
        cells = "".join(
            _cell(f"{column_letters(column)}{row_number}", item, strings, styles, date1904)
            for column, item in enumerate(row, start=1)
            if item is not None
        )
        hidden = ' hidden="1"' if row_number in sheet.hidden_rows else ""
        rows.append(f'<row r="{row_number}"{hidden}>{cells}</row>')
    merged = "".join(f'<mergeCell ref="{ref}"/>' for ref in sheet.merged)
    if cols:
        cols = f"<cols>{cols}</cols>"
    if merged:
        merged = f'<mergeCells count="{len(sheet.merged)}">{merged}</mergeCells>'
    data = "".join(rows)
    return (
        f'{_XML}<worksheet {_NS}><sheetFormatPr defaultRowHeight="15"/>'
        f"{cols}<sheetData>{data}</sheetData>{merged}</worksheet>"
    )


def _cell(ref: str, item: Value | Cell, strings: _Strings, styles: _Styles, date1904: bool) -> str:
    cell = item if isinstance(item, Cell) else Cell(value=item)
    value = cell.value
    fmt = cell.format
    if isinstance(value, date) and fmt is None:
        fmt = 22 if isinstance(value, datetime) else 14
    style = styles.index(fmt)
    attrs = f'r="{ref}"' + (f' s="{style}"' if style else "")
    formula = f"<f>{escape(cell.formula)}</f>" if cell.formula is not None else ""

    if cell.runs or (isinstance(value, str) and not cell.error and cell.formula is None):
        runs = list(cell.runs) or [str(value)]
        if cell.inline:
            return f'<c {attrs} t="inlineStr"><is>{_string(runs, cell.phonetic)}</is></c>'
        index = strings.add(_string(runs, cell.phonetic))
        return f'<c {attrs} t="s"><v>{index}</v></c>'
    if value is None:
        return f"<c {attrs}>{formula}</c>"
    if cell.error:
        return f'<c {attrs} t="e">{formula}<v>{escape(str(value))}</v></c>'
    if isinstance(value, bool):
        return f'<c {attrs} t="b">{formula}<v>{int(value)}</v></c>'
    if isinstance(value, str):
        return f'<c {attrs} t="str">{formula}<v>{escape(value)}</v></c>'
    if isinstance(value, date):
        value = _serial(value, date1904)
    return f"<c {attrs}>{formula}<v>{value!r}</v></c>"


def _serial(value: date, date1904: bool) -> float:
    """A date as Excel stores it: days since the epoch (1900 dates from March 1900 on)."""
    epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
    moment = value if isinstance(value, datetime) else datetime(value.year, value.month, value.day)
    days = (moment - epoch).total_seconds() / 86400
    return int(days) if days.is_integer() else days


def _string(runs: Sequence[str], phonetic: str | None) -> str:
    if len(runs) == 1:
        body = _t(runs[0])
    else:
        body = "".join(f"<r><rPr><b/></rPr>{_t(text)}</r>" for text in runs)
    if phonetic is not None:
        body += f'<rPh sb="0" eb="{len("".join(runs))}"><t>{escape(phonetic)}</t></rPh>'
    return body


def _t(text: str) -> str:
    keep = ' xml:space="preserve"' if text != text.strip() or "\n" in text else ""
    return f"<t{keep}>{escape(text)}</t>"


class _Strings:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, body: str) -> int:
        if body not in self.items:
            self.items.append(body)
        return self.items.index(body)

    def xml(self) -> str:
        items = "".join(f"<si>{body}</si>" for body in self.items)
        return f'{_XML}<sst xmlns="{_MAIN}" uniqueCount="{len(self.items)}">{items}</sst>'


class _Styles:
    """Cell styles (``cellXfs``), one per number format used; style 0 is General."""

    def __init__(self) -> None:
        self.formats: list[int] = [0]
        self.custom: dict[str, int] = {}

    def index(self, fmt: str | int | None) -> int:
        if fmt is None:
            return 0
        if isinstance(fmt, str):
            fmt = self.custom.setdefault(fmt, _FIRST_CUSTOM_FORMAT + len(self.custom))
        if fmt not in self.formats:
            self.formats.append(fmt)
        return self.formats.index(fmt)

    def xml(self) -> str:
        custom = "".join(
            f"<numFmt numFmtId={quoteattr(str(fmt_id))} formatCode={quoteattr(code)}/>"
            for code, fmt_id in self.custom.items()
        )
        apply = ' applyNumberFormat="1"'
        xfs = "".join(
            f'<xf numFmtId="{fmt_id}" fontId="0" fillId="0" borderId="0" xfId="0"'
            f"{apply if fmt_id else ''}/>"
            for fmt_id in self.formats
        )
        if custom:
            custom = f'<numFmts count="{len(self.custom)}">{custom}</numFmts>'
        return (
            f'{_XML}<styleSheet xmlns="{_MAIN}">{custom}'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill>'
            '<fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border>'
            "</borders>"
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
            "</cellStyleXfs>"
            f'<cellXfs count="{len(self.formats)}">{xfs}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
            "</styleSheet>"
        )
