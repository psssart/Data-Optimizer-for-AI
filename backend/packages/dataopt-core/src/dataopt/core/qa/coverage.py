"""Text coverage: is the source's own text found in the Markdown?

The reference is the baseline (``baseline.json``): the PDF text layer, or the text of a
presentation's slides and notes. It is independent of the engine. The check compares
words, not characters, so differences in layout, whitespace, Markdown syntax and letter
case do not count.

How a word is "found": the page's words are taken in order and every run of three
consecutive words (a 3-gram) is looked up in the Markdown. A word is found when
any 3-gram containing it occurs in the Markdown. This tolerates reordering of
paragraphs and columns, but not words that are merely present somewhere else.
A short gap of one or two words between found words also counts as found when
those words occur anywhere in the Markdown (an engine fixed a typo, reflowed a
formula, ...). Words the engine left out on purpose and reported as hidden blocks
(``in_markdown: false``, for example repeated slide headers) are counted as
excluded, not missing.

Only words of at least three letters are compared, letters only. Numbers belong to
the numeric check; one- and two-letter tokens are mostly math variables (``a``,
``bn``), which text layers garble. Formulas in the Markdown contribute their function
names (``gcd``, ``log``) and spelled-out text (``\\text{for every}``), not notation.
Pages without a text layer cannot be checked and are ``unverifiable``; a blank slide
(the slide text is exact) has nothing to find and passes.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa.framework import QaInput, unknown_text
from dataopt.core.qa.latex import MATH, outside_code
from dataopt.core.qa.markdown import HTML_TAG, IMAGE, LINK
from dataopt.core.qa.models import CheckResult, CheckStatus, Finding, PageCheck, worst

PASS_MAX_MISSING = 0.03
"""A page passes when at most this share of its words is missing."""
WARN_MAX_MISSING = 0.15
"""Above this share a page fails; in between it warns."""
MIN_MISSING_WARN = 3
"""Fewer missing words never warn, whatever the share (short pages)."""
MIN_MISSING_FAIL = 10
"""Fewer missing words never fail."""
PASSAGE_MIN_WORDS = 6
"""Consecutive missing words reported as one ``missing_passage`` finding."""
LOOSE_GAP_MAX = 2
MAX_PASSAGES_PER_PAGE = 5
MAX_FINDINGS = 100
EXCERPT_CHARS = 240
MIN_WORD_LETTERS = 3
"""Shorter words are not compared: in math they are variables, which text layers garble."""

_WORD = re.compile(r"[^\W\d_]+")
_SOFT_HYPHEN = re.compile(r"(?<=[^\W\d_])[\u00ad\ufffe\x02]\s*(?=[^\W\d_])")
"""Soft hyphens (PDFium reports U+FFFE or U+0002 for them) are invisible: always joined."""
_LINE_BREAK_HYPHEN = re.compile(r"(?<=[^\W\d_])[-\u2010]\s*\n\s*(?=[^\W\d_])")
_INNER_HYPHEN = re.compile(r"(?<=[^\W_])[-\u2010\u2011](?=[^\W_])")
_LATEX_COMMAND = re.compile(r"\\([A-Za-z]+)\*?")
_SPACED_LETTER = re.compile(r"(?<![A-Za-z])([A-Za-z]) (?=[A-Za-z](?![A-Za-z]))")
"""OCR'd LaTeX spells words letter by letter: ``\\mathrm { f o r }``."""

# LaTeX commands that print a word: kept as that word. Others (\frac, \mathrm,
# \alpha ...) are notation, dropped.
_LATEX_WORDS = frozenset(
    [
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "arcsin",
        "arccos",
        "arctan",
        "sinh",
        "cosh",
        "tanh",
        "coth",
        "log",
        "ln",
        "lg",
        "exp",
        "lim",
        "liminf",
        "limsup",
        "sup",
        "inf",
        "max",
        "min",
        "arg",
        "det",
        "dim",
        "ker",
        "deg",
        "gcd",
        "lcm",
        "hom",
        "mod",
        "bmod",
        "pmod",
        "Pr",
    ]
)

Shingle = tuple[str, str, str]


@dataclass(frozen=True)
class _Word:
    key: str
    start: int
    end: int


def _normalize(token: str) -> str:
    return unicodedata.normalize("NFKC", token).casefold()


def _is_word(key: str) -> bool:
    return len(key) >= MIN_WORD_LETTERS


def _words(text: str) -> list[_Word]:
    words: list[_Word] = []
    for match in _WORD.finditer(text):
        key = _normalize(match.group())
        if _is_word(key):
            words.append(_Word(key, match.start(), match.end()))
    return words


def baseline_words(text: str) -> tuple[str, list[_Word]]:
    """Words of a page's text layer, with hyphenation at line ends undone."""
    joined = _LINE_BREAK_HYPHEN.sub("", _SOFT_HYPHEN.sub("", text))
    return joined, _words(joined)


def markdown_text(markdown: str) -> str:
    """The readable text of Markdown: no link targets, tags or LaTeX notation; code as it is."""
    return outside_code(markdown, _readable)


def _readable(markdown: str) -> str:
    text = IMAGE.sub(" ", markdown)
    text = LINK.sub(r"\1", text)
    text = HTML_TAG.sub(" ", text)
    text = html.unescape(text)
    text = MATH.sub(lambda m: _math_text(m.group()), text)
    return _LINE_BREAK_HYPHEN.sub("", _SOFT_HYPHEN.sub("", text))


def _math_text(math: str) -> str:
    """Words in a formula: function names and spelled-out text, not notation."""
    while True:
        joined = _SPACED_LETTER.sub(r"\1", math)
        if joined == math:
            break
        math = joined
    return _LATEX_COMMAND.sub(
        lambda m: f" | {m.group(1)} | " if m.group(1) in _LATEX_WORDS else " | ", math
    )


class _Index:
    """3-grams and words of a text, also with hyphenated compounds joined."""

    def __init__(self, text: str) -> None:
        self.shingles: set[Shingle] = set()
        self.words: set[str] = set()
        for variant in (text, _INNER_HYPHEN.sub("", text)):
            keys = [w.key for w in _words(variant)]
            self.words.update(keys)
            self.shingles.update(zip(keys, keys[1:], keys[2:], strict=False))

    def covers(self, keys: list[str]) -> list[bool]:
        """Which of ``keys`` (one page, in order) occur in this text."""
        if len(keys) < 3:
            return [key in self.words for key in keys]
        found = [False] * len(keys)
        for i in range(len(keys) - 2):
            if (keys[i], keys[i + 1], keys[i + 2]) in self.shingles:
                found[i] = found[i + 1] = found[i + 2] = True
        return found


@dataclass
class _PageResult:
    check: PageCheck
    findings: list[Finding]
    total: int = 0
    found: int = 0
    excluded: int = 0

    @property
    def missing(self) -> int:
        return self.total - self.found - self.excluded


class TextCoverageCheck:
    id = "text_coverage"
    title = "Text coverage"

    def run(self, data: QaInput) -> CheckResult:
        markdown = _Index(markdown_text(data.markdown))
        hidden = _Index("\n\n".join(markdown_text(b.text) for b in data.hidden_blocks))

        pages: list[_PageResult] = []
        unverifiable: list[int] = []
        for number in data.pages_to_check():
            text = data.baseline.get(number)
            if number in data.pages_without_text or text is None:
                unverifiable.append(number)
                continue
            pages.append(self._page(number, text, markdown, hidden, data.source))

        findings = [f for page in pages for f in page.findings]
        if unverifiable:
            findings.insert(
                0, _no_text_layer(unverifiable, data.source, has_baseline=bool(data.baseline))
            )
        if data.left_out:
            findings.insert(0, _left_out_note(data.left_out, data.source))
        truncated = max(0, len(findings) - MAX_FINDINGS)

        total = sum(p.total for p in pages)
        found = sum(p.found for p in pages)
        excluded = sum(p.excluded for p in pages)
        missing = total - found - excluded
        compared = total - excluded
        coverage = round(found / compared, 4) if compared else 1.0
        page_checks = [p.check for p in pages] + [
            PageCheck(page=n, status=CheckStatus.UNVERIFIABLE) for n in unverifiable
        ]
        page_checks.sort(key=lambda p: p.page)
        statuses = [p.status for p in page_checks]
        return CheckResult(
            id=self.id,
            title=self.title,
            status=worst(statuses),
            summary=_summary(coverage, missing, len(pages), unverifiable, data.source),
            metrics={
                "words_total": total,
                "words_found": found,
                "words_excluded": excluded,
                "words_missing": missing,
                "coverage": coverage,
                "pages_checked": len(pages),
                "pages_unverifiable": len(unverifiable),
            },
            pages=page_checks,
            findings=findings[:MAX_FINDINGS],
            findings_truncated=truncated,
        )

    def _page(
        self, number: int, text: str, markdown: _Index, hidden: _Index, source: BaselineSource
    ) -> _PageResult:
        joined, words = baseline_words(text)
        keys = [w.key for w in words]
        found = markdown.covers(keys)
        _accept_short_gaps(keys, found, markdown.words)
        in_hidden = hidden.covers(keys) if hidden.words else [False] * len(keys)
        excluded = [not f and h for f, h in zip(found, in_hidden, strict=True)]
        missing = [not f and not e for f, e in zip(found, excluded, strict=True)]

        result = _PageResult(
            check=PageCheck(page=number, status=CheckStatus.PASS),
            findings=[],
            total=len(keys),
            found=sum(found),
            excluded=sum(excluded),
        )
        compared = result.total - result.excluded
        share = result.missing / compared if compared else 0.0
        status = _page_status(result.missing, share)
        result.check = PageCheck(
            page=number,
            status=status,
            metrics={
                "words_total": result.total,
                "words_found": result.found,
                "words_excluded": result.excluded,
                "words_missing": result.missing,
                "coverage": round(1 - share, 4),
            },
        )
        if status is not CheckStatus.PASS:
            result.findings.append(
                Finding(
                    code="low_page_coverage",
                    status=status,
                    page=number,
                    message=f"{result.missing} of {compared} words of the {source.text} "
                    f"({share:.0%}) were not found in the Markdown.",
                )
            )
        result.findings.extend(_passages(number, joined, words, missing, status, source.unit))
        return result


def _page_status(missing: int, share: float) -> CheckStatus:
    if share > WARN_MAX_MISSING and missing >= MIN_MISSING_FAIL:
        return CheckStatus.FAIL
    if share > PASS_MAX_MISSING and missing >= MIN_MISSING_WARN:
        return CheckStatus.WARN
    return CheckStatus.PASS


def _accept_short_gaps(keys: list[str], found: list[bool], words: set[str]) -> None:
    """Treat a gap of up to ``LOOSE_GAP_MAX`` words between found words as found,
    when every word of the gap occurs in the Markdown."""
    i = 0
    while i < len(keys):
        if found[i]:
            i += 1
            continue
        j = i
        while j < len(keys) and not found[j]:
            j += 1
        bounded = i > 0 and j < len(keys)
        if bounded and j - i <= LOOSE_GAP_MAX and all(k in words for k in keys[i:j]):
            for k in range(i, j):
                found[k] = True
        i = j


def _passages(
    page: int,
    text: str,
    words: list[_Word],
    missing: list[bool],
    page_status: CheckStatus,
    unit: str,
) -> list[Finding]:
    runs: list[tuple[int, int]] = []
    i = 0
    while i < len(words):
        if not missing[i]:
            i += 1
            continue
        j = i
        while j < len(words) and missing[j]:
            j += 1
        if j - i >= PASSAGE_MIN_WORDS:
            runs.append((i, j))
        i = j
    runs.sort(key=lambda r: r[1] - r[0], reverse=True)
    status = CheckStatus.FAIL if page_status is CheckStatus.FAIL else CheckStatus.WARN
    findings = [
        Finding(
            code="missing_passage",
            status=status,
            page=page,
            message=f"{end - start} consecutive words not found in the Markdown.",
            excerpt=_excerpt(text[words[start].start : words[end - 1].end]),
        )
        for start, end in sorted(runs[:MAX_PASSAGES_PER_PAGE])
    ]
    if len(runs) > MAX_PASSAGES_PER_PAGE:
        findings.append(
            Finding(
                code="more_missing_passages",
                status=status,
                page=page,
                message=f"{len(runs) - MAX_PASSAGES_PER_PAGE} more missing passages "
                f"on this {unit} are not listed.",
            )
        )
    return findings


def _excerpt(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= EXCERPT_CHARS else flat[: EXCERPT_CHARS - 1] + "…"


def _no_text_layer(pages: list[int], source: BaselineSource, *, has_baseline: bool) -> Finding:
    if not has_baseline:
        code = "no_text_layer"
        message = f"The {source.text} was not stored, so the text cannot be compared."
    else:
        code, reason = unknown_text(pages, source)
        message = f"{reason}, so the text there cannot be compared."
    return Finding(code=code, status=CheckStatus.UNVERIFIABLE, message=message)


_LEFT_OUT_NAMES = {
    "navigation": "menus",
    "sidebar": "sidebars",
    "header": "page header",
    "footer": "page footer",
    "contents": "table of contents",
    "page_number": "printed page numbers",
}


def _left_out_note(left_out: dict[str, int], source: BaselineSource) -> Finding:
    parts = ", ".join(f"{_LEFT_OUT_NAMES.get(k, k)} {n:,}" for k, n in left_out.items())
    return Finding(
        code="page_clutter_left_out",
        status=CheckStatus.PASS,
        message=f"{sum(left_out.values()):,} characters around the {source.document}'s content do "
        f"not count as content, so they are not looked for in the Markdown ({parts}).",
    )


def _summary(
    coverage: float, missing: int, checked: int, unverifiable: list[int], source: BaselineSource
) -> str:
    if not checked:
        if source.exact:
            return f"The {source.text} was not stored, so the text cannot be compared."
        return "No page has a text layer to compare with."
    text = f"{coverage:.1%} of the {source.text} found in the Markdown"
    if missing:
        text += f" ({missing} words missing)"
    if unverifiable:
        reason = "that can't be read" if source.exact else "without a text layer"
        text += f"; {len(unverifiable)} {source.unit}(s) {reason} not checked"
    return text + "."
