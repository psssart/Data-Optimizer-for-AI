"""Lossless formatting: whitespace, line endings, heading markers and table delimiters.

Rules (each change is recorded with its line):

- ``byte_order_mark``: a leading byte order mark is removed.
- ``line_endings``: CRLF and CR become LF.
- ``heading_spacing``: exactly one space between ``#`` markers and the heading text.
- ``trailing_whitespace``: removed at line ends, except a hard line break (two or
  more spaces before the next line of the same paragraph), and except where it may be
  content (indented code, an inline code or math span that continues on the next line).
- ``table_padding``: the spaces and tabs around each cell of a pipe table row are removed
  (``|  Tea | 3 |`` → ``|Tea|3|``); a cell that ends in an unescaped backslash keeps
  one space, so the backslash does not escape the pipe. Text inside a cell is untouched.
  One change per table, counting the rows changed.
- ``table_delimiter``: a table's delimiter row becomes three dashes per cell, its
  alignment colons kept (``|:-------|------:|`` → ``|:---|---:|``). The only rule that
  changes non-whitespace characters; verification checks it (``table_delimiter``
  effect). Three dashes rather than one, as some Markdown readers need them.
- ``blank_lines``: runs of blank lines become one blank line.
- ``block_spacing``: a blank line before and after headings and fenced code blocks
  that start at column 0. These blocks end a paragraph anyway, so this does not change
  how the Markdown renders.
- ``edge_blank_lines`` and ``final_newline``: no blank lines at the start or end, and
  the file ends with one newline.

Never touched: code (fenced and indented), mathematics, HTML blocks, inline code and
math spans (``dataopt.core.optimize.structure``), any non-whitespace character, list
markers (changing a bullet character can join or split lists), tables and text.
"""

from __future__ import annotations

from dataopt.core.optimize.models import (
    Change,
    ChangeEffect,
    OptimizationMode,
    OptimizeInput,
    OptimizeResult,
)
from dataopt.core.optimize.structure import (
    LineKind,
    Structure,
    analyse,
    delimiter_alignment,
    is_heading,
    split_cells,
)

RULES: dict[str, str] = {
    "byte_order_mark": "Byte order mark removed",
    "line_endings": "Line endings converted to LF",
    "heading_spacing": "One space after heading markers",
    "trailing_whitespace": "Trailing whitespace removed",
    "table_padding": "Padding removed from table cells",
    "table_delimiter": "Table delimiter rows shortened",
    "blank_lines": "Repeated blank lines reduced to one",
    "block_spacing": "Blank line around headings and code blocks",
    "edge_blank_lines": "Blank lines at the start or end removed",
    "final_newline": "Newline added at the end",
}
"""Rule ids and their titles, in the order they are applied."""


def _change(rule: str, line: int, message: str, **fields: object) -> Change:
    return Change.model_validate(
        {"rule": rule, "line": line, "page": None, "message": message, **fields}
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class LosslessFormatter:
    """Formatting that keeps every non-whitespace character and every protected part."""

    mode = OptimizationMode.LOSSLESS
    version = 2

    def optimize(self, data: OptimizeInput) -> OptimizeResult:
        return OptimizeResult(*self.format(data.markdown))

    def format(self, markdown: str) -> tuple[str, list[Change]]:
        """The formatted Markdown and every change, by line of ``markdown``."""
        changes: list[Change] = []
        text = normalize_endings(markdown, changes)
        return format_normalized(text, changes)


def normalize_endings(markdown: str, changes: list[Change]) -> str:
    """Remove a byte order mark and convert line endings to LF, recording both."""
    text = markdown
    if text.startswith("﻿"):
        text = text[1:]
        changes.append(_change("byte_order_mark", 1, "Removed the byte order mark."))
    first_cr = text.find("\r")
    if first_cr >= 0:
        count = text.count("\r\n") + text.replace("\r\n", "").count("\r")
        changes.append(
            _change(
                "line_endings",
                text.count("\n", 0, first_cr) + 1,
                f"Converted {_plural(count, 'line ending')} (CRLF or CR) to LF.",
                count=count,
            )
        )
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def compact_row(line: str) -> str:
    """A table row without the padding around its cells (``line`` must be a row)."""
    cells = split_cells(line)
    assert cells is not None
    parts: list[str] = []
    for cell in cells:
        text = cell.strip(" \t")
        backslashes = len(text) - len(text.rstrip("\\"))
        parts.append(f"{text} " if backslashes % 2 else text)
    return f"|{'|'.join(parts)}|"


def compact_delimiter(line: str) -> str:
    """A delimiter row with three dashes per cell, its alignment kept."""
    alignment = delimiter_alignment(line)
    assert alignment is not None
    cells = [f"{':' if left else ''}---{':' if right else ''}" for left, right in alignment]
    return f"|{'|'.join(cells)}|"


def _compact_tables(structure: Structure, changes: list[Change]) -> dict[int, str]:
    """The new text of every table row that changes, by line index, recording the changes."""
    lines = structure.lines
    rows: dict[int, str] = {}
    for table in structure.tables:
        padded = removed = 0
        for index in table.rows:
            line = lines[index]
            if index == table.delimiter:
                new = compact_delimiter(line)
                if new != line:
                    changes.append(
                        _change(
                            "table_delimiter",
                            index + 1,
                            "Shortened the table's delimiter row (same cells and alignment).",
                            before=line,
                            after=new,
                            effect=ChangeEffect.TABLE_DELIMITER,
                        )
                    )
                    rows[index] = new
                continue
            new = compact_row(line)
            if new != line:
                padded += 1
                removed += len(line) - len(new)
                rows[index] = new
        if padded:
            changes.append(
                _change(
                    "table_padding",
                    table.header + 1,
                    f"Removed {_plural(removed, 'padding character')} from "
                    f"{_plural(padded, 'table row')}.",
                    count=padded,
                )
            )
    return rows


def format_normalized(text: str, changes: list[Change]) -> tuple[str, list[Change]]:
    """Apply the formatting rules to Markdown with LF line endings and no byte order mark."""
    structure = analyse(text)
    lines, kinds = structure.lines, structure.kinds
    table_rows = _compact_tables(structure, changes)
    fence_starts = {f.start for f in structure.fences if f.flush}
    fence_ends = {f.end for f in structure.fences if f.flush and f.closed}

    out: list[str] = []
    removable: list[bool] = []
    """Blank lines this formatter added or kept, which may be dropped at the end."""
    removed: list[int] = [0, 0]  # first line number, count

    origins: list[int] = []
    """Line number each output line comes from (or is added at)."""

    def emit(line: str, number: int, blank: bool = False) -> None:
        out.append(line)
        removable.append(blank)
        origins.append(number)

    def flush_removed() -> None:
        first, count = removed
        if count:
            rule = "blank_lines" if out else "edge_blank_lines"
            changes.append(
                _change(rule, first, f"Removed {_plural(count, 'blank line')}.", count=count)
            )
        removed[:] = [0, 0]

    for index, line in enumerate(lines):
        number = index + 1
        kind = kinds[index]
        if kind is LineKind.BLANK and not structure.code_gap[index]:
            if not out or (removable[-1] and out[-1] == ""):
                if not removed[1]:
                    removed[0] = number
                removed[1] += 1
                continue
            flush_removed()
            emit("", number, blank=True)
            if line:
                changes.append(
                    _change(
                        "trailing_whitespace",
                        number,
                        f"Removed {_plural(len(line), 'whitespace character')} from a blank line.",
                        before=line,
                        after="",
                    )
                )
            continue
        flush_removed()

        new = line
        if kind is LineKind.HEADING:
            match = is_heading(line)
            assert match is not None
            if match[3] != " ":
                new = f"{match[1]}{match[2]} {match[4]}"
                changes.append(
                    _change(
                        "heading_spacing",
                        number,
                        "One space after the heading marker.",
                        before=line,
                        after=new,
                    )
                )
        if index in table_rows:
            new = table_rows[index]
        elif kind in (LineKind.TEXT, LineKind.HEADING) and not structure.keep_trailing[index]:
            stripped = new.rstrip(" \t")
            hard_break = (
                kind is LineKind.TEXT
                and new.endswith("  ")
                and index + 1 < len(lines)
                and kinds[index + 1] is LineKind.TEXT
            )
            if stripped != new and not hard_break:
                changes.append(
                    _change(
                        "trailing_whitespace",
                        number,
                        f"Removed {_plural(len(new) - len(stripped), 'trailing space')}.",
                        before=new,
                        after=stripped,
                    )
                )
                new = stripped

        flush = kind is LineKind.HEADING and not line[:1].isspace()
        what = "heading" if kind is LineKind.HEADING else "code block"
        if (flush or index in fence_starts) and out and out[-1].strip():
            emit("", number, blank=True)
            changes.append(
                _change("block_spacing", number, f"Added a blank line before the {what}.")
            )
        emit(new, number)
        if (flush or index in fence_ends) and index + 1 < len(lines) and lines[index + 1].strip():
            emit("", number, blank=True)
            changes.append(
                _change("block_spacing", number, f"Added a blank line after the {what}.")
            )

    # Blank lines at the very end: the run not yet recorded and the one blank kept.
    first, count = removed
    while out and removable[-1] and out[-1] == "":
        out.pop()
        removable.pop()
        first = origins.pop()
        count += 1
    if count:
        changes.append(
            _change(
                "edge_blank_lines",
                first,
                f"Removed {_plural(count, 'blank line')} at the end.",
                count=count,
            )
        )
    if out and not text.endswith("\n"):
        changes.append(_change("final_newline", len(lines), "Added a newline at the end."))
    changes.sort(key=lambda c: (c.line, list(RULES).index(c.rule)))
    return ("\n".join(out) + "\n") if out else "", changes
