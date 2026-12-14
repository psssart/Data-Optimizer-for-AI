"""Text of a .docx, read with the standard library only.

Good enough for tests, not a real reader. The body is read in order:

- each paragraph becomes a line, or several lines if it has line breaks. Heading and title
  styles become headings;
- each table becomes a Markdown table whose first row is the header;
- the text of a text box follows the paragraph it is anchored in;
- footnotes and endnotes come last.

Tracked changes are read as accepted. Headers, footers and comments are not read. A table
of contents is read like any other text (the core leaves it out of its baseline, and real
engines differ on it).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from dataopt.engine_sdk import BlockType
from dataopt.engines.fake import ooxml
from dataopt.engines.fake.ooxml import PackageError

_SKIPPED = {"del", "moveFrom", "Fallback"}
"""Deleted text, the old place of moved text, and the VML copy of a DrawingML shape."""
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_HEADING = re.compile(r"heading\s*(\d)", re.IGNORECASE)


@dataclass(frozen=True)
class TextBlock:
    type: BlockType
    text: str
    level: int | None = None


def read_document(path: Path) -> list[TextBlock]:
    try:
        with zipfile.ZipFile(path) as package:
            main = ooxml.target(package, "", "/officeDocument")
            if main is None:
                raise PackageError("no document part")
            body = next((e for e in ooxml.xml(package, main) if ooxml.local(e.tag) == "body"), None)
            if body is None:
                raise PackageError("the document has no body")
            blocks = list(_blocks(body))
            for kind in ("footnotes", "endnotes"):
                part = ooxml.target(package, main, f"/{kind}")
                if part is not None:
                    blocks.extend(_notes(ooxml.xml(package, part)))
            return blocks
    except ooxml.READ_ERRORS as exc:
        raise PackageError(f"{type(exc).__name__}: {exc}") from exc


def _blocks(container: ET.Element) -> Iterator[TextBlock]:
    for element in container:
        name = ooxml.local(element.tag)
        if name in _SKIPPED:
            continue
        if name == "p":
            yield from _paragraph(element)
        elif name == "tbl":
            table = _table(element)
            if table is not None:
                yield TextBlock(BlockType.TABLE, table)
        else:  # content controls, insertions, custom XML: their content is in the body
            yield from _blocks(element)


def _paragraph(paragraph: ET.Element) -> Iterator[TextBlock]:
    level = _heading_level(paragraph)
    for line in _text(paragraph).split("\n"):
        if line.strip():
            if level is None:
                yield TextBlock(BlockType.PARAGRAPH, line.strip())
            else:
                yield TextBlock(BlockType.HEADING, f"{'#' * level} {line.strip()}", level)
    for box in _outermost(paragraph, "txbxContent"):
        yield from _blocks(box)


def _heading_level(paragraph: ET.Element) -> int | None:
    properties = _child(paragraph, "pPr")
    style = None if properties is None else _child(properties, "pStyle")
    value = "" if style is None else style.get(_W + "val", "")
    if value.lower() == "title":
        return 1
    match = _HEADING.fullmatch(value)
    return int(match.group(1)) if match else None


def _text(element: ET.Element) -> str:
    """Text of a paragraph without its text boxes: tabs and line breaks kept."""
    parts: list[str] = []
    for child in element:
        name = ooxml.local(child.tag)
        if name in _SKIPPED or name in {"txbxContent", "instrText", "delText"}:
            continue
        if name == "t":
            parts.append(child.text or "")
        elif name == "tab":
            parts.append("\t")
        elif name in {"br", "cr"}:
            parts.append("\n")
        else:
            parts.append(_text(child))
    return "".join(parts)


def _table(table: ET.Element) -> str | None:
    rows = [
        [
            # A cell's paragraphs, those of tables nested in it included, joined.
            " ".join(" ".join(_text(p).split()) for p in _outermost(cell, "p"))
            .strip()
            .replace("|", "\\|")
            for cell in _outermost(row, "tc")
        ]
        for row in _outermost(table, "tr")
        if not _deleted_row(row)
    ]
    width = max((len(row) for row in rows), default=0)
    if not width:
        return None
    lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
    lines.insert(1, "|" + " --- |" * width)
    return "\n".join(lines)


def _deleted_row(row: ET.Element) -> bool:
    properties = _child(row, "trPr")
    return properties is not None and any(ooxml.local(e.tag) == "del" for e in properties)


def _notes(root: ET.Element) -> Iterator[TextBlock]:
    for note in root:
        if note.get(_W + "type", "normal") != "normal":
            continue  # separators
        for block in _blocks(note):
            yield TextBlock(BlockType.FOOTNOTE, block.text)


def _outermost(element: ET.Element, name: str) -> Iterator[ET.Element]:
    """Descendants called ``name`` that are not inside another one, leaving out deleted
    content and fallbacks."""
    for child in element:
        local = ooxml.local(child.tag)
        if local == name:
            yield child
        elif local not in _SKIPPED:
            yield from _outermost(child, name)


def _child(element: ET.Element, name: str) -> ET.Element | None:
    return next((e for e in element if ooxml.local(e.tag) == name), None)
