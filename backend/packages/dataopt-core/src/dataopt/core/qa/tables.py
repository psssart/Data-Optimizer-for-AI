"""Tables: are they real tables, well formed, and holding all the rows of the PDF?

Tables are read from the Markdown (pipe tables and HTML ``<table>``) and from table blocks
the engine wrote as pictures or as preformatted text. Two kinds of problems are reported.

- Structure. Engines read formulas, diagrams and slide layouts as tables: a few cells of
  math fragments, mostly empty grids, the header separator repeated as a row. Such a
  "table" carries its content in a shape a language model will misread. Real tables can
  also come out with rows of the wrong length, or with values shifted into columns that
  are otherwise empty (``table_stray_cells``).
- Rows. Each row (its cells' letters and digits in order) is looked for in the page's text
  layer, in table order. The stretch of PDF text from the first to the last row found is
  the table's source: its lines that are not in the Markdown are rows the table lost, and
  so are lines right before or after it (a lost header or last row). A line counts as in
  the Markdown when it occurs there at least as often as in the PDF text, so a repeated
  row (``T T T``) that lost one copy is still seen.

A workbook's sheets are tables by nature, and sparse ones are normal (a form, a block of
notes beside the data), so for a workbook only malformed tables are reported for structure.
Its rows are compared by their letters alone: some engines write a cell's stored value
(``569108.1000000001``) where the sheet shows ``569,108.10``, and numbers are the numbers
check's job. Rows of numbers only are not compared there.

Limits: a table whose text layer runs column by column cannot be located and is not
compared; changed cell values are left to the text coverage and numbers checks; a line
next to a table that the engine dropped for another reason (a lost heading) is reported
as a possible lost row.

An HTML page says itself what its tables are: one whose rows are rows of a table in the page is
not judged by its look either, so one with a single row or many empty cells is fine.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa.framework import QaInput, page_list_text
from dataopt.core.qa.latex import GREEK, mask_code, outside_code
from dataopt.core.qa.markdown import HTML_TAG, IMAGE, LINK
from dataopt.core.qa.models import CheckResult, CheckStatus, Finding, PageCheck, worst
from dataopt.engine_sdk.models import BlockType

SPARSE_MIN_EMPTY = 0.5
"""A table with more than this share of empty cells reads as a layout, not a table ..."""
SPARSE_MIN_CELLS = 8
"""... when it has at least this many cells."""
MATH_MIN_EMPTY = 0.3
"""A table with math whose cells are more than this share empty is a formula; real tables
of formulas are filled."""
STRAY_MAX_FILL = 0.25
"""A column filled in at most this share of the rows holds stray cells ..."""
STRAY_MIN_ROWS = 4
"""... in a table with at least this many body rows."""
MIN_ROW_CHARS = 3
"""Rows and PDF lines with fewer letters and digits are not compared."""
LOCATE_MIN_SHARE = 0.5
"""A table is compared when at least this share of its rows is found in the PDF text."""
EDGE_MAX_LINES = 3
"""Lines lost right before or after a table that are reported, at most."""
FAIL_MIN_LINES = 3
"""A page fails when a table lost at least this many lines ..."""
FAIL_MIN_SHARE = 0.25
"""... that are more than this share of its rows."""
RUNNING_MIN_PAGES = 3
"""A line found, digits aside, on at least this many pages ..."""
RUNNING_MIN_SHARE = 0.5
"""... and on at least this share of the checked pages is a running header or footer."""
MAX_FINDINGS_PER_PAGE = 5
MAX_FINDINGS = 100
EXCERPT_CHARS = 200

_DELIMITER_CELL = re.compile(r"^:?-+:?$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_HTML_TABLE = re.compile(r"<table\b.*?</table\s*>", re.DOTALL | re.IGNORECASE)
_LATEX_COMMAND = re.compile(r"\\[A-Za-z]+")
_IMAGE_ONLY = re.compile(r"^(?:\s|<[^>]*>|!\[[^\]]*\]\([^)]*\))*$")
_FENCED = re.compile(r"^\s*(`{3,}|~{3,})[^\n]*\n(.*?)\n\s*\1\s*$", re.DOTALL)
_MATH_MARK = re.compile(r"\$|\\\(|\\\[|\\[a-z]+\b|[∑∏∫√⎛-⎿︀-️]")
"""Math in a cell: LaTeX, or pieces of large symbols and stretched brackets (``∑︂``,
``⎧``) that text layers give for typeset formulas."""


@dataclass
class _Table:
    page: int | None
    kind: str
    """``pipe``, ``html``, ``text`` (preformatted) or ``picture``."""
    rows: list[list[str]]
    header: bool
    excerpt: str
    repeated_separators: int = 0
    ragged_rows: int = 0
    problem: str | None = None
    """Structural finding code, if any."""
    problem_message: str = ""
    lost_before: list[str] = field(default_factory=list)
    lost_inside: list[str] = field(default_factory=list)
    lost_after: list[str] = field(default_factory=list)
    compared: bool = False
    unlocated: bool = False

    @property
    def body(self) -> list[list[str]]:
        return self.rows[1:] if self.header else self.rows

    @property
    def lost(self) -> int:
        return len(self.lost_before) + len(self.lost_inside) + len(self.lost_after)


@dataclass
class _PageText:
    stream: str
    line_spans: list[tuple[int, int]]
    lines: list[str]
    """Each line's letters and digits."""
    raw: list[str]


@dataclass
class _Page:
    number: int | None
    tables: list[_Table] = field(default_factory=list)
    status: CheckStatus = CheckStatus.PASS


class TableCheck:
    id = "tables"
    title = "Tables"

    def run(self, data: QaInput) -> CheckResult:
        sheets = data.source is BaselineSource.XLSX_TEXT
        key = letters if sheets else alnum
        to_check = set(data.pages_to_check())
        texts = {
            n: _page_text(t, key)
            for n, t in data.baseline.items()
            if n in to_check and n not in data.pages_without_text
        }
        markdown_counts = _Occurrences(key(_printed(data.markdown)))
        baseline_lines = Counter(
            line for page in texts.values() for line in page.lines if len(line) >= MIN_ROW_CHARS
        )
        source_rows = (
            {
                alnum(line)
                for text in data.baseline.values()
                for line in text.split("\n")
                if "\t" in line
            }
            if data.source in (BaselineSource.HTML_TEXT, BaselineSource.EPUB_TEXT)
            else set()
        ) - {""}
        hidden = {key(b.text) for b in data.hidden_blocks}
        running = _running_lines(texts)

        pages: dict[int | None, _Page] = {}
        for segment in data.segments:
            for table in markdown_tables(segment.markdown):
                table.page = segment.page
                pages.setdefault(segment.page, _Page(segment.page)).tables.append(table)
        for block in data.blocks:
            if block.type is not BlockType.TABLE or block.metadata.get("in_markdown") is False:
                continue
            block_table = _block_table(block.text, block.page)
            if block_table is not None:
                pages.setdefault(block.page, _Page(block.page)).tables.append(block_table)

        for page in pages.values():
            text = texts.get(page.number) if page.number is not None else None
            cursor = 0
            for table in page.tables:
                known = sheets or (text is not None and _rows_in_source(table, source_rows))
                _judge_structure(table, known=known)
                if (
                    text is not None
                    and table.kind != "picture"
                    and table.problem not in _NOT_TABLES
                ):
                    cursor = _compare_rows(
                        table, text, cursor, markdown_counts, baseline_lines, hidden | running, key
                    )

        ordered = sorted(pages.values(), key=lambda p: (p.number is not None, p.number or 0))
        findings: list[Finding] = []
        for page in ordered:
            page.status = _page_status(page, page.number in texts)
            findings.extend(_page_findings(page, data.source))
        truncated = max(0, len(findings) - MAX_FINDINGS)

        tables = [t for p in ordered for t in p.tables]
        statuses = [p.status for p in ordered]
        return CheckResult(
            id=self.id,
            title=self.title,
            status=worst(statuses) if statuses else CheckStatus.PASS,
            summary=_summary(tables, data.source),
            metrics={
                "tables": len(tables),
                "tables_compared": sum(1 for t in tables if t.compared),
                "tables_not_located": sum(1 for t in tables if t.unlocated),
                "tables_misread": sum(1 for t in tables if t.problem in _NOT_TABLES),
                "tables_malformed": sum(
                    1 for t in tables if t.problem and t.problem not in _NOT_TABLES
                ),
                "tables_losing_rows": sum(1 for t in tables if t.lost),
                "table_lines_missing": sum(t.lost for t in tables),
                "table_pictures": sum(1 for t in tables if t.kind == "picture"),
                "tables_as_text": sum(1 for t in tables if t.kind == "text"),
            },
            pages=[
                PageCheck(
                    page=p.number,
                    status=p.status,
                    metrics={
                        "tables": len(p.tables),
                        "table_lines_missing": sum(t.lost for t in p.tables),
                    },
                )
                for p in ordered
                if p.number is not None
            ],
            findings=findings[:MAX_FINDINGS],
            findings_truncated=truncated,
        )


# Reading tables -------------------------------------------------------------------------


def markdown_tables(markdown: str) -> list[_Table]:
    """Pipe tables and HTML tables in ``markdown``, outside code, in document order."""
    masked = mask_code(markdown)
    found: list[tuple[int, _Table]] = []
    for match in _HTML_TABLE.finditer(masked):
        table = _html_table(markdown[match.start() : match.end()])
        if table is not None:
            found.append((match.start(), table))
    masked = _HTML_TABLE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), masked)
    lines = masked.split("\n")
    sources = markdown.split("\n")
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    index = 0
    while index + 1 < len(lines):
        header = lines[index]
        if "|" not in header or not _is_delimiter(lines[index + 1]):
            index += 1
            continue
        header_cells = _split_row(header, sources[index])
        if len(header_cells) != len(_split_row(lines[index + 1])):
            index += 1
            continue
        table = _Table(None, "pipe", [header_cells], header=True, excerpt=sources[index].strip())
        index += 2
        while index < len(lines) and lines[index].strip() and "|" in lines[index]:
            if _is_delimiter(lines[index]):
                table.repeated_separators += 1
            else:
                cells = _split_row(lines[index], sources[index])
                if len(cells) != len(header_cells):
                    table.ragged_rows += 1
                table.rows.append(cells)
            index += 1
        found.append((offsets[index - 1], table))
    return [table for _, table in sorted(found, key=lambda item: item[0])]


def _split_row(line: str, source: str | None = None) -> list[str]:
    """The row's cells. ``line`` may have its code blanked out, so a ``|`` in code splits
    nothing; the cells are then taken from ``source``, the same line as written."""
    source = line if source is None else source
    start, end = len(line) - len(line.lstrip()), len(line.rstrip())
    if line.startswith("|", start):
        start += 1
    if end > start and line[end - 1] == "|" and line[end - 2] != "\\":
        end -= 1
    cells = []
    for match in _CELL_SPLIT.finditer(line, start, end):
        cells.append(source[start : match.start()].strip())
        start = match.end()
    return [*cells, source[start:end].strip()]


def _is_delimiter(line: str) -> bool:
    if "-" not in line:
        return False
    cells = _split_row(line)
    return all(_DELIMITER_CELL.match(cell) for cell in cells)


class _HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, int, int, bool]]] = []
        self._cell: list[str] | None = None
        self._span = (1, 1)
        self._header_cell = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.rows.append([])
        elif tag in {"td", "th"}:
            if not self.rows:
                self.rows.append([])
            values = dict(attrs)
            self._span = (_span(values.get("colspan")), _span(values.get("rowspan")))
            self._header_cell = tag == "th"
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None:
            text = " ".join("".join(self._cell).split())
            self.rows[-1].append((text, *self._span, self._header_cell))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _span(value: str | None) -> int:
    try:
        return max(1, min(50, int(value or 1)))
    except ValueError:
        return 1


def _html_table(source: str) -> _Table | None:
    parser = _HtmlTableParser()
    parser.feed(source)
    if not parser.rows:
        return None
    # Lay cells out on a grid; a spanned position repeats the cell's text marker so it does
    # not count as empty, while the row's text keeps the cell once.
    grid: list[list[str]] = []
    pending: dict[tuple[int, int], str] = {}
    for r, row in enumerate(parser.rows):
        out: list[str] = []
        column = 0
        for text, colspan, rowspan, _ in row:
            while (r, column) in pending:
                out.append(pending.pop((r, column)))
                column += 1
            out.append(text)
            for extra in range(colspan):
                for down in range(rowspan):
                    if extra or down:
                        pending[(r + down, column + extra)] = "\x00"
            column += 1
            for _ in range(colspan - 1):
                out.append(pending.pop((r, column)))
                column += 1
        while (r, column) in pending:
            out.append(pending.pop((r, column)))
            column += 1
        grid.append(out)
    width = max(len(row) for row in grid)
    ragged = sum(1 for row in grid if len(row) != width)
    header = bool(parser.rows[0]) and all(cell[3] for cell in parser.rows[0])
    excerpt = " | ".join(cell for cell in grid[0] if cell != "\x00")
    return _Table(None, "html", grid, header=header, excerpt=excerpt, ragged_rows=ragged)


def _block_table(text: str, page: int | None) -> _Table | None:
    """A table block the engine wrote as a picture or as preformatted text."""
    if IMAGE.search(text) and _IMAGE_ONLY.match(text):
        return _Table(page, "picture", [], header=False, excerpt="")
    fenced = _FENCED.match(text)
    if fenced is None:
        return None
    lines = [line for line in fenced.group(2).split("\n") if line.strip()]
    rows = [[line.strip()] for line in lines]
    return _Table(page, "text", rows, header=False, excerpt=lines[0].strip() if lines else "")


# Structure ------------------------------------------------------------------------------

_NOT_TABLES = frozenset({"table_from_formula", "table_empty", "table_sparse"})


def _filled(cell: str) -> bool:
    return bool(cell) and cell != "-"


def _rows_in_source(table: _Table, source_rows: set[str]) -> bool:
    """Most of the table's rows are rows of a table in the source. A cell that spans rows is in
    the source's first one only, so a row may have more cells at its start."""
    rows = [[alnum(_printed(cell)) for cell in row] for row in table.rows]
    rows = [row for row in rows if any(row)]
    known = sum(any("".join(row[i:]) in source_rows for i in range(len(row))) for row in rows)
    return bool(rows) and known >= LOCATE_MIN_SHARE * len(rows)


def _judge_structure(table: _Table, *, known: bool = False) -> None:
    """With ``known`` (a workbook's sheet, or rows of a table in a web page): only malformed
    tables."""
    if table.kind in {"picture", "text"}:
        return
    body = table.body
    cells = [cell for row in body for cell in row]
    empty = sum(1 for cell in cells if not _filled(cell))
    empty_share = empty / len(cells) if cells else 1.0
    math = any(_MATH_MARK.search(cell) for row in table.rows for cell in row)
    malformed = table.repeated_separators or table.ragged_rows
    sparse = len(cells) >= SPARSE_MIN_CELLS and empty_share > SPARSE_MIN_EMPTY
    if known:
        math = sparse = False
        if not malformed:
            return
    if math and (empty_share > MATH_MIN_EMPTY or malformed or len(body) <= 3):
        table.problem = "table_from_formula"
        table.problem_message = (
            "A formula seems to have been read as a table: its symbols are split over "
            "cells, so it cannot be read as a formula."
        )
    elif not known and (not cells or empty == len(cells)):
        table.problem = "table_empty"
        table.problem_message = (
            "The table has no content below its first row: probably a formula, diagram or "
            "layout read as a table."
        )
    elif sparse:
        table.problem = "table_sparse"
        table.problem_message = (
            f"{round(empty_share * 100)}% of the table's cells are empty: it may be a "
            "diagram or layout read as a table, or its cells may be out of place."
        )
    elif malformed:
        parts = []
        if table.ragged_rows:
            parts.append(
                f"{table.ragged_rows} row{'s have' if table.ragged_rows > 1 else ' has'} "
                "a different number of cells than the header"
            )
        if table.repeated_separators:
            parts.append("the header separator line is repeated inside the table")
        table.problem = "table_malformed"
        table.problem_message = f"The table is malformed: {'; '.join(parts)}."
    else:
        stray = _stray_rows(table)
        if stray:
            table.problem = "table_stray_cells"
            table.problem_message = (
                f"{len(stray)} row{'s have' if len(stray) > 1 else ' has'} a value in a "
                "column that is otherwise empty (row "
                f"{', '.join(str(r) for r in stray[:8])}"
                f"{', …' if len(stray) > 8 else ''}): values may have shifted columns."
            )


def _stray_rows(table: _Table) -> list[int]:
    """Body rows (1-based) with a value in a column filled in only a few rows."""
    body = table.body
    if len(body) < STRAY_MIN_ROWS:
        return []
    width = max(len(row) for row in body)
    rows: set[int] = set()
    for column in range(width):
        filled = [r for r, row in enumerate(body, 1) if column < len(row) and _filled(row[column])]
        if filled and len(filled) <= STRAY_MAX_FILL * len(body):
            rows.update(filled)
    return sorted(rows)


# Rows against the text layer ------------------------------------------------------------


def alnum(text: str) -> str:
    """Letters and digits of ``text``, NFKC and casefolded: what a row "says"."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def letters(text: str) -> str:
    """Letters of ``text``, NFKC and casefolded: a sheet row without its numbers."""
    return _no_digits(alnum(text))


def _printed(markdown: str) -> str:
    return outside_code(markdown, _printed_text)


def _printed_text(markdown: str) -> str:
    text = IMAGE.sub(" ", markdown)
    text = LINK.sub(r"\1", text)
    text = HTML_TAG.sub(" ", text)
    text = _LATEX_COMMAND.sub(lambda m: GREEK.get(m.group()[1:], " "), text)
    return html.unescape(text)


def _page_text(text: str, key: Callable[[str], str] = alnum) -> _PageText:
    stream: list[str] = []
    spans: list[tuple[int, int]] = []
    lines: list[str] = []
    length = 0
    for line in text.split("\n"):
        line_key = key(line)
        stream.append(line_key)
        spans.append((length, length + len(line_key)))
        lines.append(line_key)
        length += len(line_key)
    return _PageText("".join(stream), spans, lines, text.split("\n"))


def _running_lines(texts: dict[int, _PageText]) -> set[str]:
    """Lines that repeat on many pages apart from their digits (a running header or footer
    with the page number): the engine may drop them without a trace, which is no loss."""
    if len(texts) < RUNNING_MIN_PAGES:
        return set()
    pages_with: Counter[str] = Counter()
    for page in texts.values():
        pages_with.update({_no_digits(line) for line in page.lines if len(line) >= MIN_ROW_CHARS})
    minimum = max(RUNNING_MIN_PAGES, RUNNING_MIN_SHARE * len(texts))
    common = {key for key, count in pages_with.items() if key and count >= minimum}
    return {
        line
        for page in texts.values()
        for line in page.lines
        if len(line) >= MIN_ROW_CHARS and _no_digits(line) in common
    }


def _no_digits(key: str) -> str:
    return "".join(c for c in key if not c.isdigit())


class _Occurrences:
    """How often a line's letters and digits occur in the Markdown, counted once each."""

    def __init__(self, stream: str) -> None:
        self.stream = stream
        self._cache: dict[str, int] = {}

    def count(self, key: str) -> int:
        if key not in self._cache:
            self._cache[key] = self.stream.count(key)
        return self._cache[key]


def _compare_rows(
    table: _Table,
    text: _PageText,
    cursor: int,
    markdown: _Occurrences,
    baseline_lines: Counter[str],
    skipped: set[str],
    row_key: Callable[[str], str] = alnum,
) -> int:
    keys = [row_key(_printed(" ".join(c for c in row if c != "\x00"))) for row in table.rows]
    keys = [k for k in keys if len(k) >= MIN_ROW_CHARS]
    if not keys:
        return cursor
    found: list[tuple[int, int]] = []
    first_found = last_found = False
    for position, key in enumerate(keys):
        start = text.stream.find(key, cursor)
        if start < 0:
            continue
        found.append((start, start + len(key)))
        cursor = start + len(key)
        first_found |= position == 0
        last_found = position == len(keys) - 1
    if len(found) < max(1, LOCATE_MIN_SHARE * len(keys)):
        table.unlocated = True
        return cursor
    table.compared = True

    def lost(index: int) -> bool:
        key = text.lines[index]
        if len(key) < MIN_ROW_CHARS or key in skipped or any(key in h for h in skipped):
            return False
        return markdown.count(key) < baseline_lines[key]

    def line_of(offset: int) -> int:
        for index, (start, end) in enumerate(text.line_spans):
            if start <= offset < end:
                return index
        return len(text.line_spans) - 1

    first_line = line_of(found[0][0])
    last_line = line_of(found[-1][1] - 1)
    for index in range(first_line + 1, last_line):
        start, end = text.line_spans[index]
        covered = sum(max(0, min(end, e) - max(start, s)) for s, e in found)
        if covered * 2 < end - start and lost(index):
            table.lost_inside.append(_line_excerpt(text, index))
    if first_found:
        index = first_line - 1
        while index >= 0 and len(table.lost_before) < EDGE_MAX_LINES and lost(index):
            table.lost_before.insert(0, _line_excerpt(text, index))
            index -= 1
    if last_found:
        index = last_line + 1
        while index < len(text.lines) and len(table.lost_after) < EDGE_MAX_LINES and lost(index):
            table.lost_after.append(_line_excerpt(text, index))
            index += 1
    return cursor


def _line_excerpt(text: _PageText, index: int) -> str:
    return " ".join(text.raw[index].split())


# Reporting ------------------------------------------------------------------------------


def _page_status(page: _Page, has_text: bool) -> CheckStatus:
    for table in page.tables:
        rows = max(1, len(table.rows))
        if table.lost >= FAIL_MIN_LINES and table.lost > FAIL_MIN_SHARE * rows:
            return CheckStatus.FAIL
    if any(t.problem or t.lost or t.kind == "picture" for t in page.tables):
        return CheckStatus.WARN
    if not has_text and any(t.kind != "picture" for t in page.tables):
        return CheckStatus.UNVERIFIABLE
    return CheckStatus.PASS


def _page_findings(page: _Page, source: BaselineSource) -> list[Finding]:
    findings: list[Finding] = []
    notes: list[Finding] = []
    lost_status = CheckStatus.FAIL if page.status is CheckStatus.FAIL else CheckStatus.WARN

    def add(code: str, message: str, table: _Table, status: CheckStatus) -> None:
        findings.append(
            Finding(
                code=code,
                status=status,
                page=page.number,
                message=message,
                excerpt=_shorten(table.excerpt) or None,
            )
        )

    pictures = sum(1 for t in page.tables if t.kind == "picture")
    if pictures:
        findings.append(
            Finding(
                code="table_picture",
                status=CheckStatus.WARN,
                page=page.number,
                message=(
                    f"{pictures} tables are pictures in the Markdown: a language model "
                    "cannot read them."
                    if pictures > 1
                    else "1 table is a picture in the Markdown: a language model cannot read it."
                ),
            )
        )
    for table in page.tables:
        if table.kind == "text":
            notes.append(
                Finding(
                    code="table_as_text",
                    status=CheckStatus.PASS,
                    page=page.number,
                    message="A table is kept as preformatted text, not as a Markdown table: "
                    "its content is readable, its columns are only spacing.",
                    excerpt=_shorten(table.excerpt) or None,
                )
            )
        if table.problem:
            add(table.problem, table.problem_message, table, CheckStatus.WARN)
        if table.lost_before:
            add(
                "table_lines_missing_before",
                f"{_lines(len(table.lost_before))} of {source.text} right before the table "
                f"{'are' if len(table.lost_before) > 1 else 'is'} not in the Markdown: the "
                "table may have lost its header. Missing: "
                f"“{_shorten(' / '.join(table.lost_before))}”",
                table,
                lost_status,
            )
        if table.lost_inside:
            add(
                "table_rows_missing",
                f"{_lines(len(table.lost_inside))} of {source.text} inside the table "
                f"{'are' if len(table.lost_inside) > 1 else 'is'} not in the Markdown: "
                f"rows may be missing. Missing: “{_shorten(' / '.join(table.lost_inside))}”",
                table,
                lost_status,
            )
        if table.lost_after:
            add(
                "table_lines_missing_after",
                f"{_lines(len(table.lost_after))} of {source.text} right after the table "
                f"{'are' if len(table.lost_after) > 1 else 'is'} not in the Markdown: the "
                "table may have lost its last rows. Missing: "
                f"“{_shorten(' / '.join(table.lost_after))}”",
                table,
                lost_status,
            )
        if table.unlocated:
            notes.append(
                Finding(
                    code="table_not_in_text_layer",
                    status=CheckStatus.UNVERIFIABLE,
                    page=page.number,
                    message=f"Most of the table's rows were not found in the {source.text}, so "
                    "its rows were not compared.",
                    excerpt=_shorten(table.excerpt) or None,
                )
            )
    shown = findings[:MAX_FINDINGS_PER_PAGE]
    if len(findings) > MAX_FINDINGS_PER_PAGE:
        shown.append(
            Finding(
                code="more_table_findings",
                status=page.status if page.status is CheckStatus.FAIL else CheckStatus.WARN,
                page=page.number,
                message=f"{len(findings) - MAX_FINDINGS_PER_PAGE} more table findings on this "
                f"{source.unit} are not listed.",
            )
        )
    return shown + notes


def _lines(count: int) -> str:
    return "1 line" if count == 1 else f"{count} lines"


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT_CHARS else text[: EXCERPT_CHARS - 1] + "…"


def _summary(tables: list[_Table], source: BaselineSource) -> str:
    if not tables:
        return "No tables in the Markdown."
    parts: list[str] = []
    misread = [t for t in tables if t.problem in _NOT_TABLES]
    malformed = [t for t in tables if t.problem and t.problem not in _NOT_TABLES]
    losing = [t for t in tables if t.lost]
    pictures = [t for t in tables if t.kind == "picture"]
    unlocated = [t for t in tables if t.unlocated]
    parts.append(f"{len(tables)} table{'s' if len(tables) > 1 else ''}")
    if losing:
        parts.append(f"{len(losing)} may have lost rows")
    if malformed:
        parts.append(f"{len(malformed)} malformed")
    if misread:
        numbers = sorted({t.page for t in misread if t.page is not None})
        where = page_list_text(numbers, source.unit) if numbers else ""
        parts.append(
            f"{len(misread)} look like formulas or layouts read as tables"
            + (f" ({where[0].lower()}{where[1:]})" if where else "")
        )
    if pictures:
        parts.append(f"{len(pictures)} are pictures")
    if unlocated:
        parts.append(f"{len(unlocated)} could not be compared with the {source.text}")
    if len(parts) == 1:
        compared = sum(1 for t in tables if t.compared)
        parts.append(
            f"rows of {compared} compared with the {source.text}, none missing"
            if compared
            else f"none compared with the {source.text}"
        )
    return ", ".join(parts[:1]) + ": " + "; ".join(parts[1:]) + "."
