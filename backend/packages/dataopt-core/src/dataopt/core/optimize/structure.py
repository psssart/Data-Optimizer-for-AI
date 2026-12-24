"""Find the parts of Markdown that formatting must never touch.

Code (fenced or indented), mathematics (display and inline), HTML blocks and inline
code are content: every character, whitespace included, is kept. Pipe tables are found
too (GFM: a header row, a delimiter row with as many cells, body rows), and their inline
spans are looked for cell by cell, as GFM splits a row into cells first. Detection errs on
the side of protecting too much (an unclosed fence protects the rest of the file, a
``$`` used as a currency sign may protect the text up to the next one): protecting
too much only means less is formatted.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum


class LineKind(StrEnum):
    TEXT = "text"
    BLANK = "blank"
    """Empty or whitespace only, outside protected regions."""
    HEADING = "heading"
    """An ATX heading (``# Title``) outside protected regions."""
    CODE = "code"
    """Fenced code, fences included."""
    MATH = "math"
    """Display mathematics: ``$$``, ``\\[ \\]`` or a LaTeX environment."""
    HTML = "html"


PROTECTED_KINDS = frozenset({LineKind.CODE, LineKind.MATH, LineKind.HTML})


@dataclass(frozen=True)
class Fence:
    """A fenced code block, by line index (0-based)."""

    start: int
    end: int
    """The closing fence, or the last line of the file when the fence is never closed."""
    closed: bool
    flush: bool
    """Both fences start at column 0: the block is not inside a list item or quote."""


@dataclass(frozen=True)
class Table:
    """A pipe table, by line index (0-based): every row starts and ends with ``|``."""

    header: int
    end: int
    """The last row."""

    @property
    def delimiter(self) -> int:
        return self.header + 1

    @property
    def rows(self) -> range:
        return range(self.header, self.end + 1)


@dataclass
class Structure:
    lines: list[str]
    """The Markdown split at ``\\n`` (line endings already normalized); a final newline
    does not add an empty last line."""
    kinds: list[LineKind]
    keep_trailing: list[bool]
    """Trailing whitespace that is content: inside an inline code or math span that
    continues on the next line, or on a line that may belong to indented code."""
    code_gap: list[bool]
    """Blank lines between two lines that may be indented code: kept as they are."""
    fences: list[Fence] = field(default_factory=list)
    protected: list[str] = field(default_factory=list)
    """Text of every protected region and inline span, in order (for verification)."""
    tables: list[Table] = field(default_factory=list)

    def is_protected(self, index: int) -> bool:
        return self.kinds[index] in PROTECTED_KINDS


_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^( {0,3})(#{1,6})([ \t]+)(\S.*)$")
_HTML_START = re.compile(
    r"^ {0,3}<(?:!--|[A-Za-z][A-Za-z0-9-]*(?=[\s/>]|$)|/[A-Za-z][A-Za-z0-9-]*\s*>)"
)
_HTML_RAW = re.compile(r"^ {0,3}<(pre|script|style|textarea)(?=[\s>]|$)", re.IGNORECASE)
_MATH_ENV = re.compile(r"^\s*\\begin\{([A-Za-z]+\*?)\}")
_INDENTED = re.compile(r"^(?: {4}|\t)")
_DELIMITER_CELL = re.compile(r"[ \t]*(:?)-+(:?)[ \t]*")


def is_heading(line: str) -> re.Match[str] | None:
    return _HEADING.match(line)


def may_be_indented_code(line: str) -> bool:
    return bool(line.strip()) and bool(_INDENTED.match(line))


def split_cells(line: str) -> list[str] | None:
    """The cells of a table row that starts and ends with ``|``, padding included;
    ``None`` for any other line. A backslash escapes the next character (``\\|`` is
    text, as in GFM)."""
    if not line.startswith("|"):
        return None
    cells: list[str] = []
    start, index, size = 1, 1, len(line)
    while index < size:
        char = line[index]
        if char == "\\":
            index += 2
            continue
        if char == "|":
            cells.append(line[start:index])
            start = index + 1
        index += 1
    if not cells or line[start:].strip(" \t"):
        return None
    return cells


def delimiter_alignment(line: str) -> list[tuple[bool, bool]] | None:
    """The alignment (colon on the left, on the right) of each cell of a table delimiter
    row (``|:---|---:|``); ``None`` when ``line`` is not one."""
    cells = split_cells(line)
    if cells is None:
        return None
    matches = [_DELIMITER_CELL.fullmatch(cell) for cell in cells]
    if not all(matches):
        return None
    return [(bool(m[1]), bool(m[2])) for m in matches if m is not None]


def split_lines(markdown: str) -> list[str]:
    lines = markdown.split("\n")
    if markdown.endswith("\n"):
        lines.pop()
    return lines if markdown else []


def analyse(markdown: str) -> Structure:
    """Classify every line of ``markdown`` (``\\n`` line endings)."""
    lines = split_lines(markdown)
    count = len(lines)
    kinds = [LineKind.TEXT] * count
    fences: list[Fence] = []
    regions: list[tuple[int, int]] = []

    index = 0
    while index < count:
        line = lines[index]
        end, kind = _block_end(lines, index)
        if kind is not None:
            for i in range(index, end + 1):
                kinds[i] = kind
            regions.append((index, end))
            if kind is LineKind.CODE:
                closed = end > index and _closes_fence(lines[index], lines[end])
                fences.append(
                    Fence(
                        start=index,
                        end=end,
                        closed=closed,
                        flush=not line[:1].isspace()
                        and (not closed or not lines[end][:1].isspace()),
                    )
                )
            index = end + 1
            continue
        if not line.strip():
            kinds[index] = LineKind.BLANK
        elif _HEADING.match(line):
            kinds[index] = LineKind.HEADING
        index += 1

    keep_trailing = [
        kinds[i] is LineKind.TEXT and may_be_indented_code(lines[i]) for i in range(count)
    ]
    code_gap = _code_gaps(lines, kinds)
    tables = _tables(lines, kinds)
    protected = ["\n".join(lines[start : end + 1]) for start, end in regions]
    protected += _inline_spans(lines, kinds, keep_trailing, tables)
    return Structure(lines, kinds, keep_trailing, code_gap, fences, protected, tables)


def _tables(lines: list[str], kinds: list[LineKind]) -> list[Table]:
    """Pipe tables: a header row, a delimiter row with as many cells, then the rows that
    follow up to the first line that is not a row. GFM also counts a line without pipes
    as a row; such a line is left out here, so it is treated as plain text."""
    tables: list[Table] = []
    index = 1
    while index < len(lines):
        header = index - 1
        if kinds[header] is LineKind.TEXT and kinds[index] is LineKind.TEXT:
            cells, alignment = split_cells(lines[header]), delimiter_alignment(lines[index])
            if cells is not None and alignment is not None and len(cells) == len(alignment):
                end = index
                while (
                    end + 1 < len(lines)
                    and kinds[end + 1] is LineKind.TEXT
                    and split_cells(lines[end + 1]) is not None
                ):
                    end += 1
                tables.append(Table(header, end))
                index = end + 2
                continue
        index += 1
    return tables


# --- blocks ---------------------------------------------------------------------------


def _fence_open(line: str) -> re.Match[str] | None:
    match = _FENCE.match(line)
    if match is None or (match[2][0] == "`" and "`" in match[3]):
        return None
    return match


def _closes_fence(opening: str, line: str) -> bool:
    match = _fence_open(opening)
    assert match is not None
    char, size = match[2][0], len(match[2])
    return re.fullmatch(rf"\s*{re.escape(char)}{{{size},}}\s*", line) is not None


def _find(lines: list[str], start: int, test: Callable[[str], bool]) -> int:
    """The first line from ``start`` on that passes ``test``; the last line if none."""
    for i in range(start, len(lines)):
        if test(lines[i]):
            return i
    return len(lines) - 1


def _block_end(lines: list[str], index: int) -> tuple[int, LineKind | None]:
    """Where a protected block starting at ``index`` ends, and its kind."""
    line = lines[index]
    if _fence_open(line):
        return _find(lines, index + 1, lambda text: _closes_fence(line, text)), LineKind.CODE

    stripped = line.lstrip()
    if stripped.startswith("$$"):
        if "$$" in stripped[2:]:
            return index, LineKind.MATH
        return _find(lines, index + 1, lambda text: "$$" in text), LineKind.MATH
    if stripped.startswith("\\["):
        if "\\]" in stripped[2:]:
            return index, LineKind.MATH
        return _find(lines, index + 1, lambda text: "\\]" in text), LineKind.MATH
    env = _MATH_ENV.match(line)
    if env:
        closing = f"\\end{{{env[1]}}}"
        if closing in line[env.end() :]:
            return index, LineKind.MATH
        return _find(lines, index + 1, lambda text: closing in text), LineKind.MATH

    if _HTML_START.match(line):
        raw = _HTML_RAW.match(line)
        if raw:
            closing = f"</{raw[1].lower()}>"
            if closing in line.lower():
                return index, LineKind.HTML
            return _find(lines, index + 1, lambda text: closing in text.lower()), LineKind.HTML
        if stripped.startswith("<!--"):
            if "-->" in stripped[4:]:
                return index, LineKind.HTML
            return _find(lines, index + 1, lambda text: "-->" in text), LineKind.HTML
        end = index
        while end + 1 < len(lines) and lines[end + 1].strip():
            end += 1
        return end, LineKind.HTML
    return index, None


def _code_gaps(lines: list[str], kinds: list[LineKind]) -> list[bool]:
    gaps = [False] * len(lines)
    index = 0
    while index < len(lines):
        if kinds[index] is not LineKind.BLANK:
            index += 1
            continue
        end = index
        while end + 1 < len(lines) and kinds[end + 1] is LineKind.BLANK:
            end += 1
        before = index > 0 and kinds[index - 1] is LineKind.TEXT
        after = end + 1 < len(lines) and kinds[end + 1] is LineKind.TEXT
        if (
            before
            and after
            and may_be_indented_code(lines[index - 1])
            and may_be_indented_code(lines[end + 1])
        ):
            for i in range(index, end + 1):
                gaps[i] = True
        index = end + 1
    return gaps


# --- inline spans ---------------------------------------------------------------------


def _inline_spans(
    lines: list[str], kinds: list[LineKind], keep_trailing: list[bool], tables: list[Table]
) -> list[str]:
    """Inline code and math spans of every paragraph and table cell, in order.

    A paragraph is a run of text lines that are not table rows; a heading is a
    paragraph of its own. Lines whose end falls inside a span get ``keep_trailing``.
    """
    rows = {row for table in tables for row in table.rows}
    spans: list[str] = []
    index = 0
    while index < len(lines):
        if index in rows:
            for cell in split_cells(lines[index]) or []:
                spans += [cell[start:stop] for start, stop in find_inline_spans(cell)]
            index += 1
            continue
        if kinds[index] not in (LineKind.TEXT, LineKind.HEADING):
            index += 1
            continue
        end = index
        if kinds[index] is LineKind.TEXT:
            while end + 1 < len(lines) and kinds[end + 1] is LineKind.TEXT and end + 1 not in rows:
                end += 1
        paragraph = lines[index : end + 1]
        text = "\n".join(paragraph)
        line_ends: list[int] = []
        offset = 0
        for line in paragraph:
            offset += len(line)
            line_ends.append(offset)
            offset += 1
        for start, stop in find_inline_spans(text):
            spans.append(text[start:stop])
            for number, line_end in enumerate(line_ends):
                if start <= line_end < stop:
                    keep_trailing[index + number] = True
        index = end + 1
    return spans


def find_inline_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of inline code (`` `x` ``) and math (``$x$``, ``$$x$$``, ``\\(x\\)``)."""
    spans: list[tuple[int, int]] = []
    size = len(text)
    i = 0
    while i < size:
        char = text[i]
        if char == "\\":
            if text.startswith("\\(", i):
                close = text.find("\\)", i + 2)
                if close >= 0:
                    spans.append((i, close + 2))
                    i = close + 2
                    continue
            i += 2
            continue
        if char == "`":
            run = i
            while run < size and text[run] == "`":
                run += 1
            length = run - i
            close = _closing_backticks(text, run, length)
            if close >= 0:
                spans.append((i, close + length))
                i = close + length
            else:
                i = run
            continue
        if char == "$":
            if text.startswith("$$", i):
                close = text.find("$$", i + 2)
                if close >= 0:
                    spans.append((i, close + 2))
                    i = close + 2
                    continue
                i += 2
                continue
            close = _closing_dollar(text, i + 1)
            if close >= 0:
                spans.append((i, close + 1))
                i = close + 1
                continue
        i += 1
    return spans


def _closing_backticks(text: str, start: int, length: int) -> int:
    i = start
    while True:
        i = text.find("`" * length, i)
        if i < 0:
            return -1
        end = i + length
        if (i == 0 or text[i - 1] != "`") and (end >= len(text) or text[end] != "`"):
            return i
        while end < len(text) and text[end] == "`":
            end += 1
        i = end


def _closing_dollar(text: str, start: int) -> int:
    if start >= len(text) or text[start].isspace():
        return -1
    i = start
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if char == "$" and not text[i - 1].isspace():
            return i
        i += 1
    return -1
