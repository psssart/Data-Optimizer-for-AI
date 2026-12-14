"""Inspection and baseline text of Word documents (.docx).

A .docx is a zip of XML parts (Office Open XML), read with the standard library only.
A word-processor document stores no pages: page breaks exist only once an application
lays the text out, and engines don't agree on them. The whole document is therefore one
unit (``PageUnit.DOCUMENT``, page 1), with the page size of its last section.

The baseline is the text of the body in reading order: paragraphs (one line each, a line
break starts a new one), tables (one line per row, cells separated by a tab), list items
(without their generated numbers or bullets), equations (their characters, as written in
the equation) and the text of text boxes and shapes, after the paragraph they are
anchored in. Footnotes and endnotes follow the body, a blank line apart. Headers,
footers and comments are not in the baseline. Text inside charts, SmartArt diagrams and
embedded objects lives in other parts and is not in it either.

- Tracked changes are read as if all were accepted: insertions are kept, deletions and
  the old place of moved text are left out. The document is flagged
  (``DocumentProperties.tracked_changes``), as engines may read them differently.
- Fields keep their shown (cached) result, e.g. a date or a cross-reference, except a
  table of contents: it repeats the headings, so it is left out (a ``TOC`` field, or a
  content control Word marks as a table of contents).
- A text box saved twice (a DrawingML shape with a VML fallback) is read once.
- Lines whose characters are mostly in a monospace typeface (Consolas, Courier New, ...)
  are monospace, so code can be checked. The typeface comes from the run, its character
  style, its paragraph style (with the styles they are based on) or the document
  defaults; a theme font counts as proportional.
- Hidden text (``w:vanish``) is kept: it is in the file, and engines differ on it.
- Symbols inserted from a symbol font (``w:sym``) have no text and are left out.

The package is opened and read with ``dataopt.core.ooxml``, which reports encrypted
documents (password protected) and legacy .doc files renamed to .docx.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    MONOSPACE_MIN_SHARE,
    MONOSPACE_NAME,
    BaselineSource,
    DocumentProperties,
    InspectionResult,
    InspectionStatus,
    PageInfo,
)
from dataopt.core.ooxml import (
    DamagedPackage,
    Line,
    PackageKind,
    child,
    children,
    inspect_package,
    join_bodies,
    local,
    main_part,
    metadata,
    page_text,
    parse,
    related_part,
    text_layer,
)

TWIPS_PER_PT = 20
LETTER_TWIPS = (12240, 15840)
"""Word's page size when a section names none (US Letter)."""
DOCX_KIND = PackageKind(
    noun="document", application="Word", extension=".docx", legacy_extension=".doc"
)
_TRACKED = frozenset({"ins", "del", "moveFrom", "moveTo"})
_REMOVED = frozenset({"del", "moveFrom"})
_TOC_GALLERY = "Table of Contents"


def inspect_docx(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Read properties and, optionally, the baseline text of a .docx.

    ``min_chars_per_page`` does not apply (document text is exact) and ``password`` is
    not supported: encrypted documents are reported as ``password_protected``.
    """
    del min_chars_per_page, password

    def read(package: zipfile.ZipFile, size: int, sha256: str) -> InspectionResult:
        return _inspect_package(package, size, sha256, extract_text=extract_text)

    return inspect_package(path, DOCX_KIND, read)


def _inspect_package(
    package: zipfile.ZipFile, size: int, sha256: str, *, extract_text: bool
) -> InspectionResult:
    main = main_part(package, DOCX_KIND)
    body = child(parse(package, main), "body")
    if body is None:
        raise DamagedPackage("the document has no body")
    styles_part = related_part(package, main, "/styles")
    reader = _Reader(_Styles(parse(package, styles_part) if styles_part else None))

    notes = []
    for kind in ("footnote", "endnote"):
        part = related_part(package, main, f"/{kind}s")
        if part is not None:
            notes.append(reader.notes(parse(package, part), kind))
    lines = join_bodies([reader.part(body), *notes])

    text = page_text(1, lines)
    char_count = sum(1 for ch in text.text if not ch.isspace())
    width, height = _page_size(body)
    pages = [
        PageInfo(
            number=1,
            width_pt=round(width / TWIPS_PER_PT, 2),
            height_pt=round(height / TWIPS_PER_PT, 2),
            char_count=char_count,
            has_text=char_count > 0,
        )
    ]
    properties = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=size,
        sha256=sha256,
        page_count=1,
        text_layer=text_layer(pages),
        pages=pages,
        metadata=metadata(package),
        tracked_changes=reader.tracked,
    )
    return InspectionResult(
        properties=properties,
        baseline_text=[text] if extract_text else None,
        baseline_source=BaselineSource.DOCX_TEXT,
    )


def _page_size(body: ET.Element) -> tuple[int, int]:
    """The page size of the last section (in twips): the one at the end of the body."""
    size = child(child(body, "sectPr"), "pgSz")
    if size is None:
        return LETTER_TWIPS
    try:
        return int(_attr(size, "w") or 0), int(_attr(size, "h") or 0)
    except ValueError:
        return LETTER_TWIPS


def _attr(element: ET.Element | None, name: str) -> str | None:
    """An attribute by its local name (Word's attributes are namespaced)."""
    if element is None:
        return None
    return next((value for key, value in element.attrib.items() if local(key) == name), None)


def _value(element: ET.Element | None, name: str) -> str | None:
    """``w:val`` of the child ``name``."""
    return _attr(child(element, name), "val")


# --- typefaces ---------------------------------------------------------------------


def _font(properties: ET.Element | None) -> str | None:
    """The Latin typeface run properties name: a name, ``""`` for a theme font (taken as
    proportional) or ``None`` when they leave it to the style."""
    fonts = child(properties, "rFonts")
    if fonts is None:
        return None
    named = _attr(fonts, "ascii")
    if named is not None:
        return named
    return "" if _attr(fonts, "asciiTheme") is not None else None


class _Styles:
    """Typefaces of the document's styles, resolved through ``basedOn``."""

    def __init__(self, root: ET.Element | None) -> None:
        self._font: dict[str, str | None] = {}
        self._based_on: dict[str, str] = {}
        self.default_paragraph: str | None = None
        self.default_font = ""
        for style in children(root, "style"):
            style_id = _attr(style, "styleId")
            if not style_id:
                continue
            self._font[style_id] = _font(child(style, "rPr"))
            parent = _value(style, "basedOn")
            if parent:
                self._based_on[style_id] = parent
            if _attr(style, "type") == "paragraph" and _attr(style, "default") in ("1", "true"):
                self.default_paragraph = style_id
        defaults = child(child(child(root, "docDefaults"), "rPrDefault"), "rPr")
        self.default_font = _font(defaults) or ""

    def font(self, style_id: str | None) -> str | None:
        seen: set[str] = set()
        while style_id and style_id not in seen:
            seen.add(style_id)
            found = self._font.get(style_id)
            if found is not None:
                return found
            style_id = self._based_on.get(style_id)
        return None

    def monospace(self, run: ET.Element, paragraph_style: str | None) -> bool:
        properties = child(run, "rPr")
        font = _font(properties)
        if font is None:
            font = self.font(_value(properties, "rStyle"))
        if font is None:
            font = self.font(paragraph_style or self.default_paragraph)
        if font is None:
            font = self.default_font
        return bool(font) and bool(MONOSPACE_NAME.search(font.replace(" ", "")))


# --- text --------------------------------------------------------------------------


@dataclass
class _Field:
    instruction: str = ""
    showing_result: bool = False

    @property
    def toc(self) -> bool:
        return self.instruction.strip().upper().startswith("TOC")


@dataclass
class _Paragraph:
    style: str | None
    lines: list[list[tuple[str, bool]]] = field(default_factory=lambda: [[]])
    boxes: list[Line] = field(default_factory=list)

    def add(self, text: str, monospace: bool) -> None:
        self.lines[-1].append((text, monospace))

    def result(self) -> list[Line]:
        found = []
        for pieces in self.lines:
            chars = sum(len(text) - text.count(" ") for text, _ in pieces)
            mono = sum(len(text) - text.count(" ") for text, flag in pieces if flag)
            text = "".join(text for text, _ in pieces)
            monospace = chars > 0 and mono >= MONOSPACE_MIN_SHARE * chars
            # Code keeps its indentation; prose loses the spaces around it (Word puts
            # one after a note's reference mark).
            found.append(Line(text if monospace else text.strip(), monospace))
        if not any(line.text.strip() for line in found):
            found = []
        return found + self.boxes


class _Reader:
    """Reads text in document order. Complex fields span runs and paragraphs, so their
    state is kept while one part is read."""

    def __init__(self, styles: _Styles) -> None:
        self.styles = styles
        self.tracked = False
        self._fields: list[_Field] = []

    def part(self, container: ET.Element) -> list[Line]:
        self._fields = []
        return self._blocks(container)

    def notes(self, root: ET.Element, kind: str) -> list[Line]:
        """Footnotes or endnotes, a blank line apart; the separator lines Word keeps
        among them are not notes."""
        self._fields = []
        return join_bodies(
            self._blocks(note)
            for note in children(root, kind)
            if _attr(note, "type") in (None, "normal")
        )

    @property
    def _hidden(self) -> bool:
        """Inside a field's instructions or inside a table of contents."""
        return any(f.toc or not f.showing_result for f in self._fields)

    def _blocks(self, container: ET.Element) -> list[Line]:
        lines: list[Line] = []
        for item in container:
            name = local(item.tag)
            if name == "p":
                lines.extend(self._paragraph(item))
            elif name == "tbl":
                lines.extend(self._table(item))
            elif name == "sdt":
                if not _is_toc(item):
                    lines.extend(self._blocks(_content(item)))
            elif name in _REMOVED:
                self.tracked = True
            elif name in _TRACKED:
                self.tracked = True
                lines.extend(self._blocks(item))
            elif name == "customXml":
                lines.extend(self._blocks(item))
            elif name == "AlternateContent":
                choice = child(item, "Choice")
                if choice is not None:
                    lines.extend(self._blocks(choice))
        return lines

    def _paragraph(self, element: ET.Element) -> list[Line]:
        properties = child(element, "pPr")
        if _changed_mark(properties):
            self.tracked = True
        paragraph = _Paragraph(style=_value(properties, "pStyle"))
        self._inline(element, paragraph)
        return paragraph.result()

    def _inline(self, element: ET.Element, paragraph: _Paragraph) -> None:
        for item in element:
            name = local(item.tag)
            if name.endswith("Pr") or name.endswith("PrChange"):
                continue
            if name == "r":
                self._run(item, paragraph, self.styles.monospace(item, paragraph.style))
            elif name in _REMOVED:
                self.tracked = True
            elif name in _TRACKED:
                self.tracked = True
                self._inline(item, paragraph)
            elif name == "fldSimple":
                if not _Field(_attr(item, "instr") or "").toc:
                    self._inline(item, paragraph)
            elif name == "sdt":
                if not _is_toc(item):
                    self._inline(_content(item), paragraph)
            elif name == "AlternateContent":
                choice = child(item, "Choice")
                if choice is not None:
                    self._inline(choice, paragraph)
            elif name in ("oMath", "oMathPara"):
                if not self._hidden:
                    math = "".join(e.text or "" for e in item.iter() if local(e.tag) == "t")
                    paragraph.add(math, False)
            else:
                self._inline(item, paragraph)

    def _run(self, run: ET.Element, paragraph: _Paragraph, monospace: bool) -> None:
        for item in run:
            name = local(item.tag)
            if name == "fldChar":
                kind = _attr(item, "fldCharType")
                if kind == "begin":
                    self._fields.append(_Field())
                elif kind == "separate" and self._fields:
                    self._fields[-1].showing_result = True
                elif kind == "end" and self._fields:
                    self._fields.pop()
            elif name == "instrText":
                if self._fields and not self._fields[-1].showing_result:
                    self._fields[-1].instruction += item.text or ""
            elif name == "AlternateContent":
                choice = child(item, "Choice")
                if choice is not None:
                    self._run(choice, paragraph, monospace)
            elif self._hidden:
                continue
            elif name == "t":
                paragraph.add(item.text or "", monospace)
            elif name == "tab":
                paragraph.add("\t", monospace)
            elif name in ("br", "cr"):
                paragraph.lines.append([])
            elif name == "noBreakHyphen":
                paragraph.add("-", monospace)
            elif name in ("drawing", "pict", "object"):
                for box in _text_boxes(item):
                    fields, self._fields = self._fields, []
                    paragraph.boxes.extend(self._blocks(box))
                    self._fields = fields

    def _table(self, table: ET.Element) -> list[Line]:
        lines = []
        for row in _rows(table):
            properties = child(row, "trPr")
            if child(properties, "del") is not None:
                self.tracked = True
                continue
            if child(properties, "ins") is not None:
                self.tracked = True
            cells = [
                " ".join(line.text.strip() for line in self._blocks(cell) if line.text.strip())
                for cell in _cells(row)
            ]
            if any(cells):
                lines.append(Line("\t".join(cells)))
        return lines


def _rows(table: ET.Element) -> list[ET.Element]:
    """The table's rows, also those inside content controls and custom XML."""
    return _wrapped(table, "tr")


def _cells(row: ET.Element) -> list[ET.Element]:
    return _wrapped(row, "tc")


def _wrapped(element: ET.Element, name: str) -> list[ET.Element]:
    found = []
    for item in element:
        tag = local(item.tag)
        if tag == name:
            found.append(item)
        elif tag == "sdt":
            found.extend(_wrapped(_content(item), name))
        elif tag == "customXml":
            found.extend(_wrapped(item, name))
    return found


def _content(sdt: ET.Element) -> ET.Element:
    """A content control's content (an empty element when it has none)."""
    content = child(sdt, "sdtContent")
    return content if content is not None else ET.Element("sdtContent")


def _is_toc(sdt: ET.Element) -> bool:
    """A content control Word marks as a table of contents."""
    gallery = child(child(child(sdt, "sdtPr"), "docPartObj"), "docPartGallery")
    return _attr(gallery, "val") == _TOC_GALLERY


def _changed_mark(properties: ET.Element | None) -> bool:
    """A tracked change to the paragraph mark itself (an inserted or deleted break)."""
    marks = child(properties, "rPr")
    return any(child(marks, name) is not None for name in _TRACKED)


def _text_boxes(element: ET.Element) -> list[ET.Element]:
    """The outermost text box contents in a drawing; of alternative content only the
    first choice, so a box saved twice is read once."""
    found = []
    for item in element:
        name = local(item.tag)
        if name == "txbxContent":
            found.append(item)
        elif name == "AlternateContent":
            choice = child(item, "Choice")
            if choice is not None:
                found.extend(_text_boxes(choice))
        else:
            found.extend(_text_boxes(item))
    return found
