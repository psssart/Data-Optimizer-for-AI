"""HTML pages: decoding, a tolerant tree, and the text a reader sees.

Shared by the core's HTML inspector, which reads the baseline from it, and the engine side.
Engines can't import the core, so the shared code lives in the SDK. Standard library only;
nothing is fetched and no script runs.

``decode`` finds a page's character encoding, ``parse`` builds the tree, ``mark_left_out``
marks what is not the page's content (menus, sidebars, page headers and footers, hidden text)
and ``read_blocks`` gives the text of the rest in reading order. The rules and their limits are
in docs/formats/html.md.
"""

from __future__ import annotations

import codecs
import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from html.parser import HTMLParser

MAX_DEPTH = 256
"""Elements nested deeper become siblings, so a crafted page can't exhaust the stack. Their
text is kept."""

# --- encoding ----------------------------------------------------------------------

_DECLARATION_BYTES = 4096
"""How far into the file an encoding declaration is looked for."""
_FALLBACK = "cp1252"
_COMMENT = re.compile(rb"<!--.*?-->", re.DOTALL)
_XML_ENCODING = re.compile(rb"^\s*<\?xml[^>]*?\bencoding\s*=\s*[\"']([\w.:-]+)", re.IGNORECASE)
_META_CHARSET = re.compile(rb"<meta\b[^>]*?\bcharset\s*=\s*[\"']?\s*([\w.:-]+)", re.IGNORECASE)
_BOMS = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
# What browsers read these labels as (the WHATWG Encoding Standard): the wider superset.
_SUPERSETS = {
    "ascii": "cp1252",
    "iso8859-1": "cp1252",
    "iso8859-9": "cp1254",
    "iso8859-11": "cp874",
    "tis-620": "cp874",
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "shift_jis": "cp932",
    "euc_kr": "cp949",
    "big5": "big5hkscs",
    # A declaration that could be read as ASCII can't be true of UTF-16.
    "utf-16": "utf-8",
    "utf-16-le": "utf-8",
    "utf-16-be": "utf-8",
}
_KNOWN_CODEC = re.compile(
    r"utf-8|iso8859-\d+|cp\d+|koi8-[ru]|gb18030|big5hkscs|euc_jp|iso2022_jp|mac-"
)


@dataclass(frozen=True)
class Decoded:
    text: str
    encoding: str
    """The Python codec the page was read with."""
    certain: bool
    """``False`` when the encoding is a guess, or some bytes did not fit it and were replaced."""


def decode(data: bytes) -> Decoded:
    """The page's text: by its byte order mark, its declaration, or as UTF-8. A page that is
    none of these is read as Windows-1252, as browsers do in most locales, and is not certain."""
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return _decode_as(data[len(bom) :], encoding)
    if data[:2] == b"<\0":
        return _decode_as(data, "utf-16-le")
    if data[:2] == b"\0<":
        return _decode_as(data, "utf-16-be")

    declared = _declared_encoding(data)
    for candidate in (declared, "utf-8"):
        if candidate is not None:
            try:
                return Decoded(_newlines(data.decode(candidate)), candidate, True)
            except UnicodeDecodeError:
                pass
    encoding = declared or _FALLBACK
    return Decoded(_newlines(data.decode(encoding, errors="replace")), encoding, False)


def _decode_as(data: bytes, encoding: str) -> Decoded:
    try:
        return Decoded(_newlines(data.decode(encoding)), encoding, True)
    except UnicodeDecodeError:
        return Decoded(_newlines(data.decode(encoding, errors="replace")), encoding, False)


def _declared_encoding(data: bytes) -> str | None:
    head = data[:_DECLARATION_BYTES]
    match = _XML_ENCODING.search(head) or _META_CHARSET.search(_COMMENT.sub(b"", head))
    if match is None:
        return None
    try:
        name = codecs.lookup(match.group(1).decode("ascii", errors="replace")).name
    except LookupError:
        return None
    name = _SUPERSETS.get(name, name)
    # Python also has codecs that are no character encoding of a page (``unicode_escape``).
    return name if _KNOWN_CODEC.match(name) else None


def _newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


# --- tree --------------------------------------------------------------------------


class LeftOut(StrEnum):
    """Why an element's text is not the page's content."""

    NAVIGATION = "navigation"
    SIDEBAR = "sidebar"
    HEADER = "header"
    FOOTER = "footer"
    HIDDEN = "hidden"
    DUPLICATE = "duplicate"
    """The picture of a formula whose MathML is next to it (KaTeX, MathJax, Wikipedia)."""
    CONTENTS = "contents"
    """A book's table of contents and other lists of places in it (``book``)."""
    PAGE_NUMBER = "page_number"
    """Where a page of the printed book began (``book``)."""


@dataclass(eq=False)
class Element:
    tag: str
    """Lower case, without a namespace prefix HTML, SVG or MathML elements may have."""
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Element | str] = field(default_factory=list)
    left_out: LeftOut | None = None
    """Set by ``mark_left_out``."""

    def elements(self) -> Iterator[Element]:
        """Every element below this one, in document order."""
        stack = [child for child in reversed(self.children) if isinstance(child, Element)]
        while stack:
            element = stack.pop()
            yield element
            stack.extend(c for c in reversed(element.children) if isinstance(c, Element))

    def text(self) -> str:
        """All text in it, as written."""
        parts = []
        stack: list[Element | str] = [self]
        while stack:
            node = stack.pop()
            if isinstance(node, str):
                parts.append(node)
            else:
                stack.extend(reversed(node.children))
        return "".join(parts)


def tags(names: str) -> frozenset[str]:
    """The names in a string, separated by spaces."""
    return frozenset(names.split())


VOID = tags(
    "area base basefont bgsound br col embed frame hr img input keygen link meta param "
    "source track wbr"
)
_HEAD = tags("base basefont bgsound link meta noframes noscript script style template title")
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
BLOCKS = _HEADINGS | tags(
    "address article aside blockquote caption center dd details dialog dir div dl dt "
    "fieldset figcaption figure footer form header hgroup hr legend li listing main menu "
    "nav ol p plaintext pre search section summary table tbody td text tfoot th thead tr "
    "ul xmp"
)
"""Elements browsers set on lines of their own (``text`` is SVG's)."""
_CLOSES_P = BLOCKS - tags("caption tbody td text tfoot th thead tr legend")
_CELL = frozenset({"td", "th", "caption"})
_TABLE_PARTS = frozenset({"thead", "tbody", "tfoot"})
_IN_TABLE = _CELL | _TABLE_PARTS | {"tr", "table"}
_P_SCOPE = _CELL | {"table", "button", "object"}

# Start tag: (open elements it closes, elements that search stops at).
_IMPLIED_END: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "li": (frozenset({"li"}), _CELL | {"ul", "ol", "menu", "dir", "table"}),
    "dt": (frozenset({"dt", "dd"}), _CELL | {"dl", "table"}),
    "dd": (frozenset({"dt", "dd"}), _CELL | {"dl", "table"}),
    "tr": (frozenset({"tr", "caption"}), frozenset({"table"})),
    "td": (_CELL, frozenset({"tr", "table"})),
    "th": (_CELL, frozenset({"tr", "table"})),
    **{part: (_TABLE_PARTS | {"tr", "caption"}, frozenset({"table"})) for part in _TABLE_PARTS},
    "option": (frozenset({"option"}), frozenset({"select", "datalist"})),
    "optgroup": (frozenset({"option", "optgroup"}), frozenset({"select"})),
}
_PREFIXES = frozenset({"h", "html", "xhtml", "svg", "m", "mml", "math"})


class _TreeBuilder(HTMLParser):
    def __init__(self, *, xml: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.xml = xml
        self.root = Element("#document")
        self.stack = [self.root]

    # Tags

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, closed=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # In HTML the slash of "<div/>" means nothing; in XML it closes the element.
        foreign = any(e.tag in ("svg", "math") for e in self.stack)
        self._start(tag, attrs, closed=self.xml or foreign or _name(tag) in ("svg", "math"))

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], *, closed: bool) -> None:
        name = _name(tag)
        values: dict[str, str] = {}
        for key, value in attrs:
            values.setdefault(key, value or "")
        if name in ("html", "body"):
            self._leave_head()
            for key, value in values.items():
                # Of <body>, only what says which part of a book the file is.
                if name == "html" or key in ("epub:type", "role"):
                    self.root.attrs.setdefault(key, value)
            return
        if name != "head" and name not in _HEAD and self.stack[-1].tag == "head":
            self._leave_head()
        if name in _CLOSES_P:
            self._close_open(frozenset({"p"}), _P_SCOPE)
        if name in _IMPLIED_END:
            self._close_open(*_IMPLIED_END[name])
        if name in ("td", "th") and self.stack[-1].tag in _TABLE_PARTS | {"table"}:
            self._push(Element("tr"))
        element = Element(name, values)
        if name in VOID or closed:
            self.stack[-1].children.append(element)
        else:
            self._push(element)

    def _push(self, element: Element) -> None:
        if len(self.stack) >= MAX_DEPTH:
            self.stack.pop()
        self.stack[-1].children.append(element)
        self.stack.append(element)

    def _leave_head(self) -> None:
        if len(self.stack) > 1 and self.stack[1].tag == "head":
            del self.stack[1:]

    def _close_open(self, tags: frozenset[str], stop: frozenset[str]) -> None:
        """Close the outermost open element of ``tags`` that is not beyond a ``stop`` one."""
        found = None
        for index in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[index].tag
            if tag in tags:
                found = index
            elif tag in stop:
                break
        if found is not None:
            del self.stack[found:]

    def handle_endtag(self, tag: str) -> None:
        name = _name(tag)
        if name == "br":  # "</br>" is a line break in browsers
            self.stack[-1].children.append(Element("br"))
            return
        for index in range(len(self.stack) - 1, 0, -1):
            open_tag = self.stack[index].tag
            if open_tag == name:
                del self.stack[index:]
                return
            # A stray end tag doesn't reach out of a table cell, nor an inline one out of a block.
            if open_tag == "table" or (open_tag in _CELL and name not in _IN_TABLE):
                return
            if open_tag in BLOCKS and name not in BLOCKS and not _custom(name):
                return

    # Text

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self.stack[-1].tag == "head" and data.strip():
            self._leave_head()
        self.stack[-1].children.append(data)

    def parse_html_declaration(self, i: int) -> int:
        # Python raises on some "<![...]" sections browsers skip, such as Word's "<![if ...]>".
        if not self.rawdata.startswith("<![", i):
            return super().parse_html_declaration(i)
        if self.rawdata.startswith("<![CDATA[", i) and (
            self.xml or any(e.tag in ("svg", "math") for e in self.stack)
        ):
            end = self.rawdata.find("]]>", i)
            if end < 0:
                end = len(self.rawdata)
            self.handle_data(self.rawdata[i + 9 : end])
            return min(end + 3, len(self.rawdata))
        end = self.rawdata.find(">", i)
        return len(self.rawdata) if end < 0 else end + 1


def _name(tag: str) -> str:
    prefix, colon, name = tag.partition(":")
    return name if colon and prefix in _PREFIXES else tag


def _custom(tag: str) -> bool:
    return "-" in tag and tag != "annotation-xml"


def parse(text: str, *, xml: bool = False) -> Element:
    """The page's tree. ``xml``: read as XHTML, where ``<div/>`` is an empty element. Tags
    browsers imply (``</p>``, ``</li>``, ``<tr>``) are, and wrongly nested ones lose no text."""
    builder = _TreeBuilder(xml=xml)
    builder.feed(text)
    builder.close()
    return builder.root


def write_out_ruby(root: Element) -> None:
    """Put the readings above East Asian characters (``<ruby>``) in brackets after them, as
    browsers without ruby do. In a line of text they would run into the word."""
    for element in root.elements():
        if element.tag == "rt":
            reading = " ".join(element.text().split())
            element.tag, element.children = "span", [f"({reading})"] if reading else []


def is_xml(text: str) -> bool:
    return text.lstrip("\ufeff \t\n")[:5].lower() == "<?xml"


def title(root: Element) -> str | None:
    """The page's ``<title>``; an SVG's own title is not it."""
    stack = [root]
    while stack:
        element = stack.pop()
        if element.tag == "title":
            return " ".join(element.text().split()) or None
        if element.tag != "svg":
            stack.extend(c for c in reversed(element.children) if isinstance(c, Element))
    return None


# --- what is not content -----------------------------------------------------------

NOT_SHOWN = tags(
    "annotation annotation-xml audio canvas datalist defs desc head iframe metadata "
    "noembed noframes noscript object rp script style symbol template title video"
)
"""Elements whose text browsers never show (or only in place of something they can't show)."""
_FORM_VALUES = frozenset({"select", "textarea"})
"""Values to choose or type, not text of the page."""
_SKIPPED = NOT_SHOWN | _FORM_VALUES

_SECTIONS = frozenset({"article", "main", "section"})
"""A header, footer or aside in one of these belongs to that part, not to the page."""
_BY_TAG = {
    "nav": LeftOut.NAVIGATION,
    "aside": LeftOut.SIDEBAR,
    "header": LeftOut.HEADER,
    "footer": LeftOut.FOOTER,
}
_BY_ROLE = {
    "navigation": LeftOut.NAVIGATION,
    "complementary": LeftOut.SIDEBAR,
    "banner": LeftOut.HEADER,
    "contentinfo": LeftOut.FOOTER,
}


@dataclass(frozen=True)
class Place:
    """What a ``Judge`` is told about an element besides the element itself."""

    in_section: bool
    """It is in an ``article``, ``main`` or ``section``."""
    holds_title: bool
    """It holds the page's title, an ``h1`` with text."""


Judge = Callable[[Element, Place], LeftOut | None]
"""Says why an element is not content, or ``None`` when it is."""


def mark_left_out(root: Element, judge: Judge | None = None) -> dict[LeftOut, int]:
    """Mark the elements that are not the page's content (``Element.left_out``) and count
    their non-whitespace characters.

    When nothing would be left (a page that is one big menu), only hidden text is left out.
    With a ``judge`` of its own (a book's sections), the caller's rules hold as they are."""
    _mark(root, judge or _judge_page, in_section=False)
    counts = _left_out_chars(root)
    if judge is not None:
        return counts
    if any(kind is not LeftOut.HIDDEN for kind in counts) and not _has_content(root):
        for element in root.elements():
            if element.left_out not in (LeftOut.HIDDEN, LeftOut.DUPLICATE):
                element.left_out = None
        counts = _left_out_chars(root)
    return counts


@dataclass(frozen=True)
class _Holds:
    """What is in an element, hidden parts left out."""

    text: bool = False
    title: bool = False
    """An ``h1`` with text outside menus: the page's title."""
    math: bool = False


def _mark(element: Element, judge: Judge, *, in_section: bool) -> _Holds:
    text = title = math = False
    with_math: list[Element] = []
    drawn: list[Element] = []
    for child in element.children:
        if isinstance(child, str):
            text = text or bool(child.strip())
            continue
        role = role_of(child)
        inside = in_section or child.tag in _SECTIONS or role in _SECTIONS
        holds = _mark(child, judge, in_section=inside)
        if holds.math:
            with_math.append(child)
        elif child.attrs.get("aria-hidden", "").strip().lower() == "true":
            drawn.append(child)
        child.left_out = judge(child, Place(in_section, holds.title))
        if child.left_out is LeftOut.HIDDEN:
            continue
        if child.tag not in _SKIPPED:
            text = text or holds.text
            title = title or (holds.title and child.tag != "nav")
            math = math or holds.math
    if with_math and drawn:
        # A formula saved twice: as MathML for screen readers, often hidden, and as drawn.
        math = text = True
        for child in with_math:
            child.left_out = None
        for child in drawn:
            child.left_out = LeftOut.DUPLICATE
    return _Holds(text, title or (element.tag == "h1" and text), math or element.tag == "math")


def role_of(element: Element) -> str:
    return next(iter(element.attrs.get("role", "").lower().split()), "")


def _judge_page(element: Element, place: Place) -> LeftOut | None:
    return LeftOut.HIDDEN if is_hidden(element) else _clutter(element, place)


def is_hidden(element: Element) -> bool:
    """The page itself hides it: the ``hidden`` attribute, an inline style, a closed dialog."""
    hidden = element.attrs.get("hidden")
    # "until-found" is collapsed text the browser's search opens, like <details>.
    if hidden is not None and hidden.strip().lower() != "until-found":
        return True
    if element.tag == "dialog" and "open" not in element.attrs:
        return True
    style: dict[str, str] = {}
    for declaration in element.attrs.get("style", "").lower().split(";"):
        name, _, value = declaration.partition(":")
        style[name.strip()] = value.replace("!important", "").strip()
    return style.get("display") == "none" or style.get("visibility") in ("hidden", "collapse")


def _clutter(element: Element, place: Place) -> LeftOut | None:
    role = role_of(element)
    kind = _BY_ROLE.get(role) or _BY_TAG.get(element.tag)
    if kind is None or kind is LeftOut.NAVIGATION:
        return kind
    if place.in_section:
        return None
    if kind is LeftOut.SIDEBAR and role and role not in _BY_ROLE:
        return None  # <aside role="note"> is a remark, not a sidebar
    if kind is LeftOut.HEADER and place.holds_title:
        return None
    return kind


def _left_out_chars(root: Element) -> dict[LeftOut, int]:
    counts: Counter[LeftOut] = Counter()
    stack: list[tuple[Element, LeftOut | None]] = [(root, None)]
    while stack:
        element, outer = stack.pop()
        for child in element.children:
            if isinstance(child, str):
                if outer is not None and (chars := visible_chars(child)):
                    counts[outer] += chars
            elif child.tag not in _SKIPPED and child.left_out is not LeftOut.DUPLICATE:
                # Hidden text in a menu is hidden; a menu in hidden text is hidden too.
                hidden = LeftOut.HIDDEN in (outer, child.left_out)
                stack.append((child, LeftOut.HIDDEN if hidden else outer or child.left_out))
    return {kind: counts[kind] for kind in LeftOut if kind in counts}


def _has_content(root: Element) -> bool:
    return any(block.text.strip() for block in read_blocks(root))


def visible_chars(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


# --- text --------------------------------------------------------------------------


class TextKind(StrEnum):
    PARAGRAPH = "paragraph"
    HEADING = "heading"
    LIST_ITEM = "list_item"
    CODE = "code"
    """Preformatted text: its spaces and line breaks are kept."""
    TABLE = "table"


@dataclass(frozen=True)
class TextBlock:
    kind: TextKind
    lines: list[str]
    """A table has a line per row, its cells separated by tabs."""
    level: int | None = None
    """A heading's, 1 to 6."""
    rows: list[list[str]] = field(default_factory=list)
    """A table's cells."""

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


_BOXES = _FORM_VALUES | {"img", "input"}
"""Boxes in a line: they have no text, but keep the words around them apart."""
_PRE = frozenset({"listing", "pre", "xmp"})
_MATH_TOKENS = frozenset({"mi", "mn", "mo", "ms", "mtext"})
_SPACES = re.compile(r"[ \t\n\f]+")
"""The spaces HTML collapses: not the no-break space."""


def read_blocks(root: Element) -> list[TextBlock]:
    """The text browsers show, in reading order, without what ``mark_left_out`` marked."""
    reader = _Reader()
    reader.read(root)
    reader.flush()
    return reader.blocks


class _Reader:
    def __init__(self) -> None:
        self.blocks: list[TextBlock] = []
        self._kind = TextKind.PARAGRAPH
        self._level: int | None = None
        self._lines: list[list[str]] = [[]]

    def read(self, element: Element) -> None:
        for child in element.children:
            if isinstance(child, str):
                self._text(child)
            elif child.left_out is None and child.tag in _BOXES:
                self._text(" ")
            elif child.left_out is None and child.tag not in _SKIPPED:
                self._element(child)

    def _element(self, element: Element) -> None:
        tag = element.tag
        if tag == "br":
            self._lines.append([])
        elif tag == "math":
            self._lines[-1].append(math_text(element))
        elif self._kind is TextKind.CODE:
            # Blocks in preformatted text (a <div> per line) only start lines.
            block = tag in BLOCKS
            if block and any(self._lines[-1]):
                self._lines.append([])
            self.read(element)
            if block and any(self._lines[-1]):
                self._lines.append([])
        elif tag == "table":
            self.flush()
            self._table(element)
        elif tag in BLOCKS or _custom(tag):
            self._block(element)
        elif tag == "button":
            self._text(" ")
            self.read(element)
            self._text(" ")
        else:
            self.read(element)

    def _block(self, element: Element) -> None:
        self.flush()
        outer = self._kind, self._level
        if element.tag in _HEADINGS:
            self._kind, self._level = TextKind.HEADING, int(element.tag[1])
        elif element.tag in _PRE:
            self._kind = TextKind.CODE
        elif element.tag == "li":
            self._kind = TextKind.LIST_ITEM
        self.read(element)
        self.flush()
        self._kind, self._level = outer

    def _text(self, text: str) -> None:
        if self._kind is not TextKind.CODE:
            self._lines[-1].append(_SPACES.sub(" ", text))
            return
        first, *rest = text.split("\n")
        self._lines[-1].append(first)
        self._lines.extend([line] for line in rest)

    def flush(self) -> None:
        """End the current block, if it has text."""
        lines = [self._line(pieces) for pieces in self._lines]
        self._lines = [[]]
        if self._kind is TextKind.CODE:
            while lines and not lines[0].strip():
                del lines[0]
            while lines and not lines[-1].strip():
                del lines[-1]
        else:
            lines = [line for line in lines if line]
        if lines:
            level = self._level if self._kind is TextKind.HEADING else None
            self.blocks.append(TextBlock(self._kind, lines, level))

    def _line(self, pieces: list[str]) -> str:
        text = "".join(pieces)
        return text.rstrip() if self._kind is TextKind.CODE else _SPACES.sub(" ", text).strip(" ")

    def _table(self, table: Element) -> None:
        """A data table's rows; a table that only arranges the page is read as blocks."""
        layout = arranges_page(table)
        rows: list[list[str]] = []
        for part in _shown(table):
            if isinstance(part, str):
                self._text(part)
                continue
            for row in _shown(part) if part.tag in _TABLE_PARTS else [part]:
                if isinstance(row, str):
                    self._text(row)
                elif row.tag != "tr" or layout:
                    self._block(row)
                else:
                    cells = [_cell(c) for c in _shown(row) if isinstance(c, Element)]
                    if any(cells):
                        rows.append(cells)
        self.flush()
        if rows:
            lines = ["\t".join(row) for row in rows]
            self.blocks.append(TextBlock(TextKind.TABLE, lines, rows=rows))


def _shown(element: Element) -> list[Element | str]:
    return [
        child
        for child in element.children
        if isinstance(child, str) or (child.left_out is None and child.tag not in _SKIPPED)
    ]


def _cell(cell: Element) -> str:
    reader = _Reader()
    reader.read(cell)
    reader.flush()
    return " ".join(
        " ".join(line.split()) for block in reader.blocks for line in block.lines if line
    )


def arranges_page(table: Element) -> bool:
    """The table places parts of the page: it says so, has a single cell, or holds headings,
    code or other tables."""
    if role_of(table) in ("none", "presentation"):
        return True
    cells = 0
    for element in table.elements():
        if element.tag in _HEADINGS or element.tag in _PRE or element.tag == "table":
            return True
        cells += element.tag in ("td", "th")
    return cells <= 1


def math_text(math: Element) -> str:
    """A formula's characters as written. Parts its layout sets apart (a fraction's, scripts,
    a table's cells, words) have a space between them, so ``2/15`` is not ``215``."""
    parts: list[str] = []
    stack: list[Element | str] = [math]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            parts.append(node)
        elif node.tag in _MATH_TOKENS:
            text = _SPACES.sub(" ", node.text()).strip(" ")
            word = node.tag in ("ms", "mtext") or (len(text) > 1 and text.isalpha())
            parts.append(f" {text} " if word else text)
        elif node.tag == "mspace":
            parts.append(" " if wide_space(node) else "")
        elif node.tag != "mphantom":
            children: list[Element | str] = [
                c for c in node.children if isinstance(c, Element) and c.tag not in NOT_SHOWN
            ]
            if node.tag == "mfenced":
                opening, closing, separators = fence(node)
                spaced: list[Element | str] = []
                for index, child in enumerate(children):
                    if index:
                        last = min(index, len(separators)) - 1
                        spaced.append(f"{separators[last]} " if separators else " ")
                    spaced.append(child)
                children = [opening, *spaced, closing]
            elif node.tag == "msqrt":
                children = [" ", *children, " "]
            elif node.tag in _SET_APART:
                children = [" ", *(part for child in children for part in (child, " "))]
            stack.extend(reversed(children))
    return _SPACES.sub(" ", "".join(parts)).strip(" ")


_SET_APART = tags(
    "mfrac mlabeledtr mmultiscripts mover mroot msub msubsup msup mtable mtr munder munderover"
)
"""Elements of a formula whose parts don't stand in a line."""
_WIDTH = re.compile(r"\s*(\d*\.?\d+)\s*em\s*")


def wide_space(space: Element) -> bool:
    """An ``mspace`` that separates, not one that only adjusts a formula's look."""
    width = _WIDTH.fullmatch(space.attrs.get("width", ""))
    return width is not None and float(width.group(1)) >= 0.5


def fence(element: Element) -> tuple[str, str, str]:
    """What an ``mfenced`` draws: before, after, and between its parts (one character each,
    the last one repeated)."""
    attrs = element.attrs
    separators = "".join(attrs.get("separators", ",").split())
    return attrs.get("open", "(").strip(), attrs.get("close", ")").strip(), separators
