"""Sheets of a .xlsx or .xlsm, read with the standard library only.

Good enough for tests, not a real reader: sheets in the workbook's order, hidden ones
included, each as its name and a Markdown table of its rows with a value. The table runs
from the sheet's first used column to its last, and its first row is the header. Values
are shown as Excel shows them, through the SDK's ``numfmt``, as the core's baseline is;
formulas give their stored value. A line break in a cell becomes a space.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from dataopt.engine_sdk.numfmt import CellValue, display, format_code
from dataopt.engines.fake import ooxml
from dataopt.engines.fake.ooxml import PackageError

_CELL_REF = re.compile(r"([A-Za-z]{1,3})\d+")


@dataclass
class SheetText:
    name: str
    rows: list[list[str]] = field(default_factory=list)
    """Rows with a value, each from the first used column to the last."""


def read_sheets(path: Path) -> list[SheetText]:
    try:
        with zipfile.ZipFile(path) as package:
            main = ooxml.target(package, "", "/officeDocument")
            if main is None:
                raise PackageError("no workbook part")
            workbook = ooxml.xml(package, main)
            if ooxml.local(workbook.tag) != "workbook":
                raise PackageError("the main part is not a workbook")
            rels = ooxml.rels(package, main)
            strings = _shared_strings(package, main)
            formats = _cell_formats(package, main)
            date1904 = any(
                ooxml.local(e.tag) == "workbookPr" and e.get("date1904") in ("1", "true")
                for e in workbook
            )
            sheets: list[SheetText] = []
            for entry in workbook.iter():
                if ooxml.local(entry.tag) != "sheet":
                    continue
                rel_id = next(
                    (v for k, v in entry.attrib.items() if k.startswith("{") and k.endswith("}id")),
                    None,
                )
                if rel_id not in rels:
                    raise PackageError(f"sheet relationship {rel_id!r} is missing")
                kind, part = rels[rel_id]
                sheet = SheetText(name=entry.get("name", ""))
                if kind.endswith("/worksheet"):
                    sheet.rows = _rows(ooxml.xml(package, part), strings, formats, date1904)
                sheets.append(sheet)
            return sheets
    except ooxml.READ_ERRORS as exc:
        raise PackageError(f"{type(exc).__name__}: {exc}") from exc


def _shared_strings(package: zipfile.ZipFile, main: str) -> list[str]:
    part = ooxml.target(package, main, "/sharedStrings")
    if part is None:
        return []
    return [_text(item) for item in ooxml.xml(package, part) if ooxml.local(item.tag) == "si"]


def _text(item: ET.Element) -> str:
    """A string item's text: its ``t``, or the ``t`` of its runs (not phonetic ``rPh``)."""
    pieces = []
    for element in item:
        name = ooxml.local(element.tag)
        if name == "t":
            pieces.append(element.text or "")
        elif name == "r":
            pieces.extend(t.text or "" for t in element if ooxml.local(t.tag) == "t")
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), "".join(pieces))


def _cell_formats(package: zipfile.ZipFile, main: str) -> list[str]:
    part = ooxml.target(package, main, "/styles")
    if part is None:
        return []
    styles = ooxml.xml(package, part)
    custom = {
        int(e.get("numFmtId", "0")): e.get("formatCode", "")
        for e in styles.iter()
        if ooxml.local(e.tag) == "numFmt"
    }
    cell_xfs = next((e for e in styles if ooxml.local(e.tag) == "cellXfs"), None)
    if cell_xfs is None:
        return []
    return [format_code(int(xf.get("numFmtId", "0")), custom) for xf in cell_xfs]


def _rows(
    worksheet: ET.Element, strings: list[str], formats: list[str], date1904: bool
) -> list[list[str]]:
    cells: dict[int, dict[int, str]] = {}
    for row_index, row in enumerate(
        (e for e in worksheet.iter() if ooxml.local(e.tag) == "row"), start=1
    ):
        number = int(row.get("r", row_index))
        column = 0
        for cell in row:
            if ooxml.local(cell.tag) != "c":
                continue
            match = _CELL_REF.fullmatch(cell.get("r", ""))
            column = _column(match.group(1)) if match else column + 1
            text = _cell(cell, strings, formats, date1904)
            if text:
                cells.setdefault(number, {})[column] = text
    if not cells:
        return []
    first = min(min(row) for row in cells.values())
    last = max(max(row) for row in cells.values())
    return [
        [cells[number].get(column, "") for column in range(first, last + 1)]
        for number in sorted(cells)
    ]


def _column(letters: str) -> int:
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - ord("A") + 1
    return number


def _cell(cell: ET.Element, strings: list[str], formats: list[str], date1904: bool) -> str:
    kind = cell.get("t", "n")
    parts = {ooxml.local(e.tag): e for e in cell}
    value: CellValue
    if kind == "inlineStr":
        value = _text(parts["is"]) if "is" in parts else ""
    elif "v" not in parts:
        return ""
    else:
        stored = parts["v"].text or ""
        if kind == "s":
            value = strings[int(stored)]
        elif kind == "b":
            value = stored.strip() in ("1", "true")
        elif kind == "e":
            return stored
        elif kind == "str":
            value = stored
        elif kind == "d":
            value = datetime.fromisoformat(stored)
        else:
            value = float(stored)
    style = int(cell.get("s", "0"))
    code = formats[style] if style < len(formats) else "General"
    return " ".join(display(value, code, date1904=date1904).text.split())
