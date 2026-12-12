"""Rule-based optimization: lossless formatting plus structural rules, each verified.

Rules, in the order they are applied (each change is recorded with its line):

- ``heading_levels``: a heading more than one level below the heading it belongs to is
  raised to close the gap (``#`` then ``###`` becomes ``#`` then ``##``, its subheadings
  follow). Top-level headings keep their level, so an engine that writes every heading
  as ``##`` is left alone. Only the ``#`` markers change.
- ``repeated_header_footer``: a line at the top or bottom of the Markdown of several
  pages is removed on each page where the PDF text layer has it at the top or bottom of
  the same page. The line repeats word for word, or differs only in a number that
  follows the page number ("Page 3 of 9", "- 12 -"); lines whose numbers change in any
  other way ("Exercise 1", "Exercise 2") are not furniture.
  Occurrences the PDF cannot confirm, and headings, are kept and flagged. Slide text
  has no layout (it is in drawing order, notes appended), so on slides every
  occurrence is kept and flagged.
- then every lossless formatting rule (``dataopt.core.optimize.lossless``).

Found and flagged, never changed: possible headers and footers that were kept
(``header_footer_kept``) and paragraphs that occur more than once
(``duplicate_paragraph``): which copy matters is for a person to decide.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from dataopt.core.optimize.lossless import RULES as LOSSLESS_RULES
from dataopt.core.optimize.lossless import format_normalized, normalize_endings
from dataopt.core.optimize.models import (
    Change,
    ChangeEffect,
    Flag,
    OptimizationMode,
    OptimizeInput,
    OptimizeResult,
)
from dataopt.core.optimize.structure import LineKind, Structure, analyse, is_heading

RULES: dict[str, str] = {
    "heading_levels": "Skipped heading levels closed",
    "repeated_header_footer": "Repeated page headers and footers removed",
    **LOSSLESS_RULES,
}
"""Rule ids and their titles, in the order they are applied."""

FLAGS: dict[str, str] = {
    "header_footer_kept": "Possible page header or footer, kept",
    "duplicate_paragraph": "Paragraph repeated",
}

EDGE_LINES = 2
"""Content lines at each end of a page's Markdown that may be a header or footer."""
PDF_EDGE_LINES = 3
"""Lines at each end of a page's PDF text layer that confirm a header or footer."""
MIN_PAGES = 3
MIN_PAGE_SHARE = 0.1
"""A header or footer repeats on at least ``MIN_PAGES`` pages and this share of them."""
MAX_HEADER_CHARS = 120
MIN_DUPLICATE_CHARS = 50
"""Shorter paragraphs ("Proof.", "Example 2") repeat by nature."""

_MARKUP = re.compile(r"[*_#>~]+")
_SPACE = re.compile(r"\s+")
_DIGITS = re.compile(r"\d+")
_INLINE = re.compile(r"`|\$|\\\(|<")
"""Inline code, mathematics or HTML: such lines are never removed."""


def _text(line: str) -> str:
    """A line compared as text: no emphasis or heading markers, one space, lower case."""
    return _SPACE.sub(" ", _MARKUP.sub(" ", line)).strip().casefold()


def _key(line: str) -> str:
    """A line compared across pages: digits ignored."""
    return _DIGITS.sub("#", _text(line))


def _excerpt(text: str, size: int = 100) -> str:
    text = _SPACE.sub(" ", text).strip()
    return text if len(text) <= size else text[: size - 1] + "…"


class RuleBasedOptimizer:
    """Lossless formatting plus verified header/footer removal and heading levels."""

    mode = OptimizationMode.RULES
    version = 1

    def optimize(self, data: OptimizeInput) -> OptimizeResult:
        changes: list[Change] = []
        text = normalize_endings(data.markdown, changes)
        structure = analyse(text)
        lines = structure.lines

        changes += _heading_levels(structure)
        removals, flags = _headers_and_footers(structure, data)
        changes += removals

        relevelled = {c.line - 1: c.after for c in changes if c.rule == "heading_levels"}
        removed = {c.line - 1 for c in removals}
        kept = [i for i in range(len(lines)) if i not in removed]
        body = [relevelled.get(i) or lines[i] for i in kept]
        joined = "".join(f"{line}\n" for line in body) if text.endswith("\n") else "\n".join(body)

        formatted, formatting = format_normalized(joined, [])
        for change in formatting:
            # Lines of the text without the removed lines → lines of the raw Markdown.
            index = change.line - 1
            change.line = kept[index] + 1 if index < len(kept) else len(lines)
        changes += formatting

        flags += _duplicates(structure, removed)
        items: list[Change | Flag] = [*changes, *flags]
        for item in items:
            item.page = data.page_of(item.line)
        order = list(RULES)
        changes.sort(key=lambda c: (c.line, order.index(c.rule)))
        flags.sort(key=lambda f: (f.line, f.rule))
        return OptimizeResult(formatted, changes, flags)


# --- heading levels -------------------------------------------------------------------


def _heading_levels(structure: Structure) -> list[Change]:
    changes: list[Change] = []
    stack: list[tuple[int, int]] = []  # (level in the Markdown, level after this rule)
    for index, kind in enumerate(structure.kinds):
        if kind is not LineKind.HEADING:
            continue
        line = structure.lines[index]
        match = is_heading(line)
        assert match is not None
        level = len(match[2])
        while stack and stack[-1][0] >= level:
            stack.pop()
        new = min(level, stack[-1][1] + 1) if stack else level
        stack.append((level, new))
        if new != level:
            after = f"{match[1]}{'#' * new}{match[3]}{match[4]}"
            changes.append(
                Change(
                    rule="heading_levels",
                    line=index + 1,
                    page=None,
                    message=f"Level {level} heading under a level {new - 1} heading: "
                    f"now level {new}.",
                    before=line,
                    after=after,
                    effect=ChangeEffect.HEADING_LEVEL,
                )
            )
    return changes


# --- headers and footers --------------------------------------------------------------


@dataclass(frozen=True)
class _Edge:
    index: int
    page: int
    top: bool


def _page_edges(structure: Structure, data: OptimizeInput) -> tuple[list[_Edge], int]:
    """Candidate lines at the top and bottom of each page's Markdown, and the page count."""
    runs: dict[int, list[int]] = {}
    for index, kind in enumerate(structure.kinds):
        page = data.page_of(index + 1)
        if page is not None and kind in (LineKind.TEXT, LineKind.HEADING):
            runs.setdefault(page, []).append(index)
    edges: list[_Edge] = []
    for page, indexes in runs.items():
        top = indexes[:EDGE_LINES]
        bottom = [i for i in indexes[-EDGE_LINES:] if i not in top]
        edges += [_Edge(i, page, True) for i in top] + [_Edge(i, page, False) for i in bottom]
    candidates = [e for e in edges if _may_be_furniture(structure, e.index)]
    return candidates, len(runs)


def _may_be_furniture(structure: Structure, index: int) -> bool:
    line = structure.lines[index]
    return (
        len(line.strip()) <= MAX_HEADER_CHARS
        and not structure.keep_trailing[index]
        and not line.lstrip().startswith("|")
        and not _INLINE.search(line)
        and any(c.isalnum() for c in _text(line))
    )


def _pdf_edge(baseline: str | None, text: str, top: bool) -> str | None:
    """Where the PDF text layer of the page has ``text`` at an end: "top", "bottom".

    Short texts ("3") must be a whole line; the end the Markdown has it at is tried first.
    """
    if not baseline:
        return None
    lines = [_text(line) for line in baseline.splitlines() if line.strip()]
    ends = [("top", lines[:PDF_EDGE_LINES]), ("bottom", lines[-PDF_EDGE_LINES:])]
    for where, part in ends if top else ends[::-1]:
        if any(text == line or (len(text) >= 4 and text in line) for line in part):
            return where
    return None


def _headers_and_footers(
    structure: Structure, data: OptimizeInput
) -> tuple[list[Change], list[Flag]]:
    edges, page_count = _page_edges(structure, data)
    if page_count < MIN_PAGES:
        return [], []
    needed = max(MIN_PAGES, math.ceil(MIN_PAGE_SHARE * page_count))
    groups = _repeated(structure, edges, needed)

    changes: list[Change] = []
    flags: list[Flag] = []
    for group in groups:
        pages = len({e.page for e in group})
        for edge in group:
            line = structure.lines[edge.index]
            what = "header" if edge.top else "footer"
            if structure.kinds[edge.index] is LineKind.HEADING:
                reason = "it is a heading, kept as structure"
            elif not data.source.has_layout:
                reason = f"the {data.source.text} has no page layout to confirm it"
            elif (where := _pdf_edge(data.baseline.get(edge.page), _text(line), edge.top)) is None:
                reason = (
                    f"page {edge.page} has no PDF text layer to confirm it"
                    if not data.baseline.get(edge.page)
                    else f"the PDF text layer does not have it at the top or bottom of page "
                    f"{edge.page}"
                )
            else:
                changes.append(
                    Change(
                        rule="repeated_header_footer",
                        line=edge.index + 1,
                        page=edge.page,
                        message=f"Removed a page {what} repeated on {pages} pages; the PDF "
                        f"text layer has it at the {where} of page {edge.page}.",
                        before=line,
                        effect=ChangeEffect.REMOVE_LINE,
                    )
                )
                continue
            flags.append(
                Flag(
                    rule="header_footer_kept",
                    line=edge.index + 1,
                    page=edge.page,
                    message=f"Possible page {what}, repeated on {pages} pages; kept: {reason}.",
                    text=_excerpt(line),
                )
            )
    return changes, flags


def _repeated(structure: Structure, edges: list[_Edge], needed: int) -> list[list[_Edge]]:
    """Edge lines that repeat on at least ``needed`` pages, grouped.

    Lines are grouped with their digits ignored. A group counts when its lines are
    the same text, or when every line has a number that is the page number plus one
    common offset (printed page numbers). Otherwise each text counts on its own.
    """
    by_key: dict[str, list[_Edge]] = {}
    for edge in edges:
        by_key.setdefault(_key(structure.lines[edge.index]), []).append(edge)
    groups: list[list[_Edge]] = []
    for group in by_key.values():
        texts = {_text(structure.lines[e.index]) for e in group}
        if len(texts) > 1 and not _follows_pages(structure, group):
            by_text: dict[str, list[_Edge]] = {}
            for edge in group:
                by_text.setdefault(_text(structure.lines[edge.index]), []).append(edge)
            candidates = list(by_text.values())
        else:
            candidates = [group]
        groups += [g for g in candidates if len({e.page for e in g}) >= needed]
    return groups


def _follows_pages(structure: Structure, group: list[_Edge]) -> bool:
    offsets: set[int] | None = None
    for edge in group:
        numbers = {int(n) - edge.page for n in _DIGITS.findall(structure.lines[edge.index])}
        offsets = numbers if offsets is None else offsets & numbers
        if not offsets:
            return False
    return True


# --- duplicates -----------------------------------------------------------------------


def _duplicates(structure: Structure, removed: set[int]) -> list[Flag]:
    """Paragraphs (runs of text lines) whose text occurs earlier in the document."""
    paragraphs: list[tuple[int, list[str]]] = []
    current: list[str] = []
    start = 0
    for index, kind in enumerate([*structure.kinds, LineKind.BLANK]):
        if index in removed:
            continue
        if kind is LineKind.TEXT:
            if not current:
                start = index
            current.append(structure.lines[index])
        elif current:
            paragraphs.append((start, current))
            current = []

    first: dict[str, int] = {}
    flags: list[Flag] = []
    for start, paragraph in paragraphs:
        text = _SPACE.sub(" ", " ".join(paragraph)).strip()
        if len(text) < MIN_DUPLICATE_CHARS:
            continue
        key = text.casefold()
        if key not in first:
            first[key] = start + 1
            continue
        flags.append(
            Flag(
                rule="duplicate_paragraph",
                line=start + 1,
                page=None,
                message=f"Same text as the paragraph at line {first[key]}; both kept.",
                text=_excerpt(text),
            )
        )
    return flags
