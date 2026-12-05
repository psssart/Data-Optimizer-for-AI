"""What AI-assisted optimization may send to a model, and how a rewrite is checked.

Only plain prose paragraphs are sent. Headings, code, mathematics, HTML blocks, tables,
blank lines and possible indented code stay as they are and are never sent. Inside a
paragraph, the parts that must survive byte for byte (inline code and mathematics,
link and image targets, bare URLs, inline HTML tags, footnote references) are replaced
by numbered placeholders before sending and put back afterwards; a rewrite that loses,
repeats or invents a placeholder is rejected.

The checks of a rewrite are mechanical: placeholders, the set of numbers, and the
Markdown structure (one paragraph, the same list and quote markers). They cannot tell
whether the meaning was kept; results say so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from dataopt.core.optimize.structure import LineKind, analyse, find_inline_spans

PLACEHOLDER_OPEN = "⟦"
PLACEHOLDER_CLOSE = "⟧"
_PLACEHOLDER = re.compile(r"⟦(\d+)⟧")

_TABLE_ROW = re.compile(r"^\s*\|")
_MARKER = re.compile(r"^\s*((?:[-*+]|\d+[.)]|>)+)(?:\s|$)")
_LINK_DEFINITION = re.compile(r"^\s{0,3}\[[^\]]+\]:\s")
_KEEP = [
    re.compile(r"\]\([^)\n]*\)"),  # link and image targets: ](url "title")
    re.compile(r"<(?:https?|mailto):[^>\s]+>"),  # autolinks
    re.compile(r"https?://[^\s<>()\[\]]+"),  # bare URLs
    re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>"),  # inline HTML tags
    re.compile(r"\[\^[^\]\s]+\]"),  # footnote references
]
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


@dataclass(frozen=True)
class Paragraph:
    start: int
    """First line, 0-based, of the (line-ending normalized) Markdown."""
    end: int
    """Last line, inclusive."""
    text: str
    """The lines joined with ``\\n``."""
    skip: str | None
    """Why it is not sent (``table``, ``link_definitions``, ``indented_code``,
    ``placeholder_text``); ``None`` when it may be."""


def paragraphs(markdown: str) -> list[Paragraph]:
    """Every run of text lines (not headings, blank lines or protected regions)."""
    structure = analyse(markdown)
    lines = structure.lines
    found: list[Paragraph] = []
    index = 0
    while index < len(lines):
        if structure.kinds[index] is not LineKind.TEXT:
            index += 1
            continue
        start = index
        while index < len(lines) and structure.kinds[index] is LineKind.TEXT:
            index += 1
        run = lines[start:index]
        text = "\n".join(run)
        skip = None
        if any(_TABLE_ROW.match(line) for line in run):
            skip = "table"
        elif any(_LINK_DEFINITION.match(line) for line in run):
            skip = "link_definitions"
        elif any(structure.keep_trailing[start:index]):
            skip = "indented_code"
        elif PLACEHOLDER_OPEN in text or PLACEHOLDER_CLOSE in text:
            skip = "placeholder_text"
        found.append(Paragraph(start, index - 1, text, skip))
    return found


@dataclass(frozen=True)
class Masked:
    text: str
    """The paragraph with every kept part replaced by ``⟦n⟧``."""
    kept: list[str]
    """The parts, in order: ``kept[n]`` replaces ``⟦n⟧``."""


def mask(text: str) -> Masked:
    spans = list(find_inline_spans(text))
    for pattern in _KEEP:
        spans += [(m.start(), m.end()) for m in pattern.finditer(text)]
    spans.sort(key=lambda s: (s[0], -s[1]))
    kept: list[str] = []
    parts: list[str] = []
    position = 0
    for start, end in spans:
        if start < position:  # inside a part already kept
            continue
        parts.append(text[position:start])
        parts.append(f"{PLACEHOLDER_OPEN}{len(kept)}{PLACEHOLDER_CLOSE}")
        kept.append(text[start:end])
        position = end
    parts.append(text[position:])
    return Masked("".join(parts), kept)


def unmask(text: str, kept: list[str]) -> str:
    """Put the kept parts back; an invented placeholder stays as it is."""

    def part(match: re.Match[str]) -> str:
        n = int(match.group(1))
        return kept[n] if n < len(kept) else match.group(0)

    return _PLACEHOLDER.sub(part, text)


def clean_answer(text: str) -> str:
    """The model's answer without surrounding whitespace or a fence around all of it."""
    text = text.strip()
    fenced = re.fullmatch(r"```[A-Za-z]*\n(.*)\n```", text, re.DOTALL)
    return (fenced.group(1) if fenced else text).strip()


def _markers(text: str) -> list[str]:
    return [m.group(1) for line in text.split("\n") if (m := _MARKER.match(line))]


def check_rewrite(before: Masked, after: str) -> list[str]:
    """Why a rewrite (still masked) cannot be accepted; empty when it passes."""
    if not after.strip():
        return ["The answer is empty."]
    reasons: list[str] = []

    found = [int(n) for n in _PLACEHOLDER.findall(after)]
    expected = list(range(len(before.kept)))
    if sorted(found) != expected:
        missing = sorted(set(expected) - set(found))
        if missing:
            parts = ", ".join(repr(before.kept[n]) for n in missing[:3])
            reasons.append(f"Lost parts that must be kept: {parts}.")
        if len(found) != len(set(found)) or any(n not in expected for n in found):
            reasons.append("Repeated or invented placeholders.")
    rest = _PLACEHOLDER.sub("", after)
    if PLACEHOLDER_OPEN in rest or PLACEHOLDER_CLOSE in rest:
        reasons.append("Broken placeholders.")

    numbers_before = set(_NUMBER.findall(_PLACEHOLDER.sub(" ", before.text)))
    numbers_after = set(_NUMBER.findall(_PLACEHOLDER.sub(" ", after)))
    if numbers_before != numbers_after:
        missing_numbers = sorted(numbers_before - numbers_after)
        new_numbers = sorted(numbers_after - numbers_before)
        detail = []
        if missing_numbers:
            detail.append("missing " + ", ".join(missing_numbers[:5]))
        if new_numbers:
            detail.append("new " + ", ".join(new_numbers[:5]))
        reasons.append(f"Numbers changed ({'; '.join(detail)}).")

    if re.search(r"\n[ \t]*\n", after):
        reasons.append("Split into several paragraphs.")
    structure = analyse(after)
    if any(kind is not LineKind.TEXT for kind in structure.kinds) or any(
        _TABLE_ROW.match(line) or _LINK_DEFINITION.match(line) for line in structure.lines
    ):
        reasons.append("Adds headings, code, mathematics, HTML or tables.")
    if _markers(before.text) != _markers(after):
        reasons.append("List or quote markers changed.")
    return reasons
