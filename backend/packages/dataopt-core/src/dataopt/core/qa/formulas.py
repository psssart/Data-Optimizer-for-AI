"""Formulas: are they in the Markdown as math, well formed, and saying what the PDF says?

Three things are checked:

- Pictures. A formula block the engine wrote as an image (``![](…equation….jpg)``) is
  lost to a language model: its content is not text. Reported per page.
- Structure. Each math span is read for errors that stop it from rendering: unbalanced
  braces, ``\\left`` without ``\\right``, ``\\begin`` without its ``\\end``
  (``dataopt.core.qa.latex``).
- Symbols. The letters, Greek letters and digits a formula prints are compared with the
  page's text layer. A text layer has a formula's symbols but not its layout (scripts and
  fractions come out of order), so the comparison is order-free: the stretch of page text
  with most of the formula's symbols is taken as its source, and symbols of the formula
  that are not there are reported (``\\frac{m(n+1)}{2}`` where the PDF has ``n(n+1)``).
  Formulas printing fewer than ``MIN_SYMBOLS`` symbols are not compared (``$A$`` would
  match anywhere); formulas whose symbols are mostly not in the text layer (drawn as
  pictures in the PDF, or invented) cannot be verified and are counted as such.

Limits: operators, signs, relations and layout are not compared, so ``a+b`` read as
``a-b`` or a moved exponent goes unnoticed; a wrong symbol that also occurs right next to
the formula is not seen; the check cannot say whether a formula renders in KaTeX beyond
the structural errors above.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa.framework import QaInput, page_list_text
from dataopt.core.qa.latex import MathSpan, math_spans, problems, symbols
from dataopt.core.qa.models import CheckResult, CheckStatus, Finding, PageCheck, worst
from dataopt.engine_sdk.models import BlockType

MIN_SYMBOLS = 6
"""Formulas printing fewer letters and digits are not compared with the PDF text."""
MATCH_MIN = 0.6
"""Below this share of its symbols found together in the PDF text, a formula is
unverifiable rather than different."""
FAIL_MIN_PROBLEMS = 3
"""A page fails with at least this many differing or broken formulas ..."""
FAIL_MIN_SHARE = 0.5
"""... when they are more than this share of its formulas."""
MAX_SLACK = 8
MAX_FINDINGS_PER_PAGE = 5
MAX_FINDINGS = 100
EXCERPT_CHARS = 160
LIST_SYMBOLS = 6

_IMAGE_ONLY = re.compile(r"^(?:\s|<[^>]*>|!\[[^\]]*\]\([^)]*\))*$")
_IMAGE_LINK = re.compile(r"!\[[^\]]*\]\([^)]*\)")


@dataclass
class _Formula:
    page: int | None
    span: MathSpan
    errors: list[str]
    missing: Counter[str] = field(default_factory=Counter)
    instead: Counter[str] = field(default_factory=Counter)
    pdf_excerpt: str = ""
    outcome: str = "short"
    """``short``, ``matched``, ``differs``, ``unverified`` (no matching text) or
    ``no_text`` (page without a text layer)."""


@dataclass
class _PageText:
    tokens: list[str]
    positions: list[int]
    text: str


@dataclass
class _Page:
    number: int | None
    formulas: list[_Formula] = field(default_factory=list)
    pictures: int = 0
    status: CheckStatus = CheckStatus.PASS

    @property
    def broken(self) -> int:
        return sum(1 for f in self.formulas if f.errors or f.outcome == "differs")


class FormulaCheck:
    id = "formulas"
    title = "Formulas"

    def run(self, data: QaInput) -> CheckResult:
        to_check = set(data.pages_to_check())
        texts = {
            n: _page_text(t)
            for n, t in data.baseline.items()
            if n in to_check and n not in data.pages_without_text
        }
        pages: dict[int | None, _Page] = {}
        for segment in data.segments:
            for span in math_spans(segment.markdown):
                formula = _Formula(segment.page, span, problems(span.body))
                _compare(formula, texts)
                pages.setdefault(segment.page, _Page(segment.page)).formulas.append(formula)
        for block in data.blocks:
            visible = block.metadata.get("in_markdown") is not False
            if block.type is BlockType.FORMULA and visible and _is_picture(block.text):
                pages.setdefault(block.page, _Page(block.page)).pictures += 1

        ordered = sorted(pages.values(), key=lambda p: (p.number is not None, p.number or 0))
        findings: list[Finding] = []
        for page in ordered:
            page.status = _page_status(page)
            findings.extend(_page_findings(page, data.source))
        truncated = max(0, len(findings) - MAX_FINDINGS)

        formulas = [f for p in ordered for f in p.formulas]
        outcomes = Counter(f.outcome for f in formulas)
        pictures = sum(p.pictures for p in ordered)
        errors = sum(1 for f in formulas if f.errors)
        statuses = [p.status for p in ordered]
        return CheckResult(
            id=self.id,
            title=self.title,
            status=worst(statuses) if statuses else CheckStatus.PASS,
            summary=_summary(outcomes, errors, pictures, ordered, data.source),
            metrics={
                "formulas": len(formulas),
                "formulas_compared": outcomes["matched"] + outcomes["differs"],
                "formulas_matched": outcomes["matched"],
                "formulas_differ": outcomes["differs"],
                "formulas_unverified": outcomes["unverified"] + outcomes["no_text"],
                "formulas_too_short": outcomes["short"],
                "formulas_with_errors": errors,
                "formula_pictures": pictures,
            },
            pages=[
                PageCheck(
                    page=p.number,
                    status=p.status,
                    metrics={
                        "formulas": len(p.formulas),
                        "formulas_differ": sum(1 for f in p.formulas if f.outcome == "differs"),
                        "formulas_with_errors": sum(1 for f in p.formulas if f.errors),
                        "formula_pictures": p.pictures,
                    },
                )
                for p in ordered
                if p.number is not None
            ],
            findings=findings[:MAX_FINDINGS],
            findings_truncated=truncated,
        )


def _is_picture(text: str) -> bool:
    return bool(_IMAGE_LINK.search(text)) and bool(_IMAGE_ONLY.match(text))


def _page_text(text: str) -> _PageText:
    text = unicodedata.normalize("NFKC", text)
    tokens: list[str] = []
    positions: list[int] = []
    for index, char in enumerate(text):
        if char.isalnum():
            tokens.append(char)
            positions.append(index)
    return _PageText(tokens, positions, text)


def _compare(formula: _Formula, texts: dict[int, _PageText]) -> None:
    printed = symbols(formula.span.body)
    length = len(printed.printed)
    if length < MIN_SYMBOLS:
        return
    if formula.page is not None:
        candidates = [texts[formula.page]] if formula.page in texts else []
    else:
        # Not mapped to a page: the page whose text holds most of its symbols.
        candidates = list(texts.values())
    candidates = [c for c in candidates if c.tokens]
    if not candidates:
        formula.outcome = "no_text"
        return
    wanted = Counter(printed.printed)
    found = [(_slide(c.tokens, wanted, length), c) for c in candidates]
    (_, offset), page = max(found, key=lambda item: item[0][0])
    start, end = _refine(page.tokens, wanted, offset, length)
    window = Counter(page.tokens[start:end])
    formula.missing = wanted - window
    formula.instead = (window - wanted) - printed.stand_ins
    missing = sum(formula.missing.values())
    if missing == 0:
        formula.outcome = "matched"
    elif missing > (1 - MATCH_MIN) * length:
        formula.outcome = "unverified"
    else:
        formula.outcome = "differs"
        first = page.positions[start]
        last = page.positions[end - 1] + 1
        formula.pdf_excerpt = " ".join(page.text[first:last].split())


def _slide(tokens: list[str], wanted: Counter[str], length: int) -> tuple[int, int]:
    """The most of ``wanted`` a stretch of ``length`` tokens holds, and where it starts."""
    if len(tokens) <= length:
        return sum((Counter(tokens) & wanted).values()), 0
    have: Counter[str] = Counter(tokens[:length])
    overlap = sum((have & wanted).values())
    best, best_start = overlap, 0
    for start in range(1, len(tokens) - length + 1):
        out, into = tokens[start - 1], tokens[start + length - 1]
        have[out] -= 1
        if have[out] < wanted[out]:
            overlap -= 1
        have[into] += 1
        if have[into] <= wanted[into]:
            overlap += 1
        if overlap > best:
            best, best_start = overlap, start
    return best, best_start


def _refine(tokens: list[str], wanted: Counter[str], offset: int, length: int) -> tuple[int, int]:
    """Move the window's edges: scripts and fractions shift symbols by a few places.

    The best window misses the fewest of ``wanted``, then has the fewest extra tokens.
    """
    slack = min(MAX_SLACK, length // 4 + 1)
    choice = (offset, min(len(tokens), offset + length))
    choice_score: tuple[int, int] | None = None
    for left in range(-slack, slack + 1):
        for right in range(-slack, slack + 1):
            start = max(0, offset + left)
            end = min(len(tokens), offset + length + right)
            if end <= start:
                continue
            window = Counter(tokens[start:end])
            missing = sum((wanted - window).values())
            score = (missing, missing + sum((window - wanted).values()))
            if choice_score is None or score < choice_score:
                choice, choice_score = (start, end), score
    return choice


def _page_status(page: _Page) -> CheckStatus:
    broken = page.broken
    if broken >= FAIL_MIN_PROBLEMS and broken > FAIL_MIN_SHARE * len(page.formulas):
        return CheckStatus.FAIL
    if broken or page.pictures:
        return CheckStatus.WARN
    if any(f.outcome == "no_text" for f in page.formulas):
        return CheckStatus.UNVERIFIABLE
    return CheckStatus.PASS


def _page_findings(page: _Page, source: BaselineSource) -> list[Finding]:
    status = CheckStatus.FAIL if page.status is CheckStatus.FAIL else CheckStatus.WARN
    findings: list[Finding] = []
    if page.pictures:
        findings.append(
            Finding(
                code="formula_picture",
                status=CheckStatus.WARN,
                page=page.number,
                message=(
                    f"{page.pictures} formulas are pictures in the Markdown, not text: "
                    "a language model cannot read them."
                    if page.pictures > 1
                    else "1 formula is a picture in the Markdown, not text: "
                    "a language model cannot read it."
                ),
            )
        )
    for formula in page.formulas:
        if formula.errors:
            findings.append(
                Finding(
                    code="formula_syntax",
                    status=status,
                    page=page.number,
                    message=f"The formula is not valid LaTeX: {'; '.join(formula.errors)}.",
                    excerpt=_shorten(formula.span.source),
                )
            )
        if formula.outcome == "differs":
            findings.append(
                Finding(
                    code="formula_differs",
                    status=status,
                    page=page.number,
                    message=_differs_message(formula, source),
                    excerpt=_shorten(formula.span.source),
                )
            )
    unverified = sum(1 for f in page.formulas if f.outcome == "unverified")
    shown = findings[:MAX_FINDINGS_PER_PAGE]
    if len(findings) > MAX_FINDINGS_PER_PAGE:
        shown.append(
            Finding(
                code="more_formula_findings",
                status=status,
                page=page.number,
                message=f"{len(findings) - MAX_FINDINGS_PER_PAGE} more formula findings on "
                f"this {source.unit} are not listed.",
            )
        )
    if unverified:
        shown.append(
            Finding(
                code="formula_not_in_text_layer",
                status=CheckStatus.UNVERIFIABLE,
                page=page.number,
                message=f"{unverified} formula{'s' if unverified > 1 else ''} could not be "
                f"compared: most of the symbols are not in the {source.text} here (the "
                f"formula may be a picture in the source, or not from this {source.unit}).",
            )
        )
    return shown


def _differs_message(formula: _Formula, source: BaselineSource) -> str:
    has = _symbol_list(formula.missing)
    text = f"The formula has {has}, which the {source.text} here does not have"
    if formula.instead:
        text += f"; the {source.text} has {_symbol_list(formula.instead)}"
    name = source.text[0].upper() + source.text[1:]
    return f"{text}. {name}: “{_shorten(formula.pdf_excerpt)}”"


def _symbol_list(counts: Counter[str]) -> str:
    items = [s if n == 1 else f"{s} ({n} times)" for s, n in sorted(counts.items())]
    if len(items) > LIST_SYMBOLS:
        items = [*items[:LIST_SYMBOLS], "…"]
    return ", ".join(items)


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= EXCERPT_CHARS else text[: EXCERPT_CHARS - 1] + "…"


def _summary(
    outcomes: Counter[str],
    errors: int,
    pictures: int,
    pages: list[_Page],
    source: BaselineSource,
) -> str:
    total = sum(outcomes.values())
    if not total and not pictures:
        return "No formulas in the Markdown."
    parts: list[str] = []
    compared = outcomes["matched"] + outcomes["differs"]
    if compared:
        if outcomes["differs"]:
            parts.append(
                f"{outcomes['differs']} of {compared} compared formulas may differ from "
                f"the {source.text}"
            )
        else:
            parts.append(f"All {compared} compared formulas match the {source.text}")
    elif total:
        parts.append(f"{total} formulas, none long enough to compare or with {source.text}")
    if errors:
        parts.append(f"{errors} with LaTeX errors")
    if pictures:
        numbers = sorted({p.number for p in pages if p.pictures and p.number})
        where = page_list_text(numbers, source.unit)
        parts.append(f"{pictures} formulas are pictures ({where[0].lower()}{where[1:]})")
    unverified = outcomes["unverified"] + outcomes["no_text"]
    if unverified:
        parts.append(f"{unverified} could not be compared")
    return "; ".join(parts) + "."
