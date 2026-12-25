"""Numeric values: are the numbers of the source's own text still in the Markdown?

A changed digit is the most damaging conversion error that text coverage cannot see:
the words around it are all there. This check compares the numbers themselves with the
baseline (the PDF text layer, or a presentation's slide text; "PDF text" below).

What a number is: a run of digits, with ``.`` between digit runs kept (``3.14``,
``24.09.2026``) and ``,`` kept only as a thousands separator (``12,345`` is read as
``12345``; ``1,2`` is two numbers). Text is NFKC-normalized first, so superscript and
full-width digits count as digits. Signs are not compared: a text layer cannot tell a
minus from a hyphen or a range dash. Single digits are not compared either: they are
list markers, indices and variables, occur on every page and say nothing.

Inside math the Markdown is read the way LaTeX prints it: spaces between digits do not
separate them (OCR'd formulas spell ``13`` as ``1 3``), ``{,}`` is a comma. Text layers
run superscripts into the base (``10^{5}`` is ``105`` there), so a missing number is
also looked for with sub- and superscripts joined to the digits before them.

How a number is "found": occurrences are counted, not just looked up, over the whole
Markdown, so a value that occurs five times in the PDF must occur five times in the
Markdown. Numbers in blocks the engine left out on purpose (``in_markdown: false``:
page footers, slide numbers) are excluded, not missing. Missing occurrences are put on
the pages whose Markdown (``dataopt.core.segments``) has fewer of them than the PDF
text. Where a missing number and a number the PDF text lacks are on the same page and
differ by one digit, the finding says it may have been misread.

Charts drawn as vector graphics put their axis labels in the text layer, while engines
keep the chart as a picture. Missing numbers in an evenly spaced run (``-30 -20 -10 0
10``, at least four values) on a page where the engine kept a picture are counted as
``numbers_in_charts`` and listed in one note, not as missing. Where the engine kept no
picture, they stay missing but are reported as one ``chart_labels_missing`` finding.

A workbook's sheet text shows cells as Excel displays them (``569,108.10``), while some
engines write the stored value (``569108.1000000001``). For a workbook, a number still
missing is found by value when a Markdown number nobody else matched rounds to it at its
own decimal places (``247`` is ``247.000``, ``158.5714285714286`` is ``158.571``); these
are counted as ``numbers_by_value`` and listed in one note. A Markdown number with fewer
decimals than the sheet shows (``158.57``) does not match: digits were lost.

Limits: only numbers in the text layer are seen (not in scans or pictures); a changed
copy of a number that also occurs elsewhere on the page may go unnoticed; a lost sign,
or a decimal comma that became a dot, is not detected.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from dataopt.core.formats import PageUnit
from dataopt.core.inspection import BaselineSource
from dataopt.core.qa.framework import QaInput, page_list_text
from dataopt.core.qa.latex import MATH, outside_code
from dataopt.core.qa.markdown import HTML_TAG, IMAGE, LINK
from dataopt.core.qa.models import CheckResult, CheckStatus, Finding, PageCheck, worst
from dataopt.engine_sdk.models import BlockType

FAIL_MIN_MISSING = 5
"""A page fails with at least this many missing numbers ..."""
FAIL_MAX_MISSING_SHARE = 0.2
"""... when they are more than this share of the page's numbers. Fewer: it warns."""
MIN_DIGITS = 2
AXIS_MIN_VALUES = 4
"""An evenly spaced run of at least this many numbers reads as chart axis labels."""
MAX_FINDINGS_PER_PAGE = 5
MAX_FINDINGS = 100
CONTEXT_CHARS = 60

_NUMBER = re.compile(r"\d+(?:\.\d+)*(?:,\d{3}(?!\d)(?:\.\d+)?)*")
_THOUSANDS = re.compile(r",(?=\d{3})")
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
_MATH_SINGLE_SCRIPT = re.compile(r"([\^_])\s*(\d)")
"""``\\log_5 125``: an unbraced script is one character and does not run on."""
_MATH_SPACE = re.compile(r"(?<=\d)(?:\s|\\[,!;: ]|~)+(?=\d)")
_MATH_POINT = re.compile(r"(?<=\d)\s*(?:\{\.\}|\.)\s*(?=\d)")
_MATH_COMMA = re.compile(r"(?<=\d)\s*\{,\}\s*(?=\d)")
_SCRIPT = re.compile(r"(?<=\d)\s*[\^_]\s*\{?\s*(?=\d)")
"""``10^{5}`` → ``105``: how a text layer shows a superscript next to its base."""
_HTML_SCRIPT = re.compile(r"(?<=\d)\s*<su[pb]>\s*(?=\d)", re.IGNORECASE)
_SIGNED = re.compile(r"[-\u2212]?\d+(?:\.\d+)?")
_DECIMAL = re.compile(r"\d+(?:\.\d+)?")


@dataclass(frozen=True)
class _Number:
    key: str
    start: int
    end: int
    axis: bool = False
    """Part of an evenly spaced run, like chart axis labels."""


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def numbers(text: str) -> list[_Number]:
    """The compared numbers of ``text`` (already normalized), in order."""
    axis = _axis_spans(text)
    found: list[_Number] = []
    for match in _NUMBER.finditer(text):
        key = _THOUSANDS.sub("", match.group())
        if sum(c.isdigit() for c in key) >= MIN_DIGITS:
            in_axis = any(a <= match.start() and match.end() <= b for a, b in axis)
            found.append(_Number(key, match.start(), match.end(), in_axis))
    return found


def _axis_spans(text: str) -> list[tuple[int, int]]:
    """Runs of at least ``AXIS_MIN_VALUES`` numbers, separated only by whitespace, with
    a constant non-zero step: how chart axis labels read in a text layer."""
    spans: list[tuple[int, int]] = []
    run: list[tuple[float, int, int]] = []

    def close() -> None:
        start = 0
        while start + AXIS_MIN_VALUES <= len(run):
            step = run[start + 1][0] - run[start][0]
            end = start + 1
            while end + 1 < len(run) and abs(run[end + 1][0] - run[end][0] - step) < 1e-9:
                end += 1
            if step != 0 and end - start + 1 >= AXIS_MIN_VALUES:
                spans.append((run[start][1], run[end][2]))
                start = end
            else:
                start += 1

    for match in _SIGNED.finditer(text):
        if run and text[run[-1][2] : match.start()].strip():
            close()
            run = []
        value = float(match.group().replace("\u2212", "-"))
        run.append((value, match.start(), match.end()))
    close()
    return spans


def markdown_number_text(markdown: str, *, join_scripts: bool = False) -> str:
    """The Markdown as text for number matching: no link targets, tags or escapes,
    and math read as printed; code as it is. With ``join_scripts``, sub- and superscripts
    are run into the digits before them, as a text layer shows them."""
    return outside_code(
        _normalize(markdown), lambda text: _number_text(text, join_scripts=join_scripts)
    )


def _number_text(markdown: str, *, join_scripts: bool) -> str:
    parts: list[str] = []
    position = 0
    for match in MATH.finditer(markdown):
        parts.append(_plain_text(markdown[position : match.start()], join_scripts=join_scripts))
        parts.append(_math_text(match.group(), join_scripts=join_scripts))
        position = match.end()
    parts.append(_plain_text(markdown[position:], join_scripts=join_scripts))
    return "".join(parts)


def _plain_text(text: str, *, join_scripts: bool) -> str:
    text = IMAGE.sub(" ", text)
    text = LINK.sub(r"\1", text)
    if join_scripts:
        text = _HTML_SCRIPT.sub("", text)
    text = HTML_TAG.sub(" ", text)
    text = html.unescape(text)
    return _ESCAPE.sub(r"\1", text)


def _math_text(math: str, *, join_scripts: bool) -> str:
    """Digits as LaTeX prints them: spacing between digits does not separate them.
    Brace groups and commands do: ``\\frac{1}{2}`` is 1 and 2."""
    math = _MATH_SINGLE_SCRIPT.sub(r"\1{\2}", math)
    math = _MATH_POINT.sub(".", math)
    math = _MATH_COMMA.sub(",", math)
    if join_scripts:
        math = _SCRIPT.sub("", math)
    return " " + _MATH_SPACE.sub("", math) + " "


def _keys(text: str) -> Counter[str]:
    return Counter(n.key for n in numbers(text))


@dataclass
class _Page:
    number: int
    text: str
    found: list[_Number]
    counts: Counter[str]
    excluded: Counter[str]
    missing: Counter[str]
    in_charts: Counter[str]
    has_picture: bool
    status: CheckStatus = CheckStatus.PASS
    by_value: list[tuple[str, str]] = field(default_factory=list)
    """Missing numbers found by value: (sheet text key, Markdown key)."""

    @property
    def total(self) -> int:
        return len(self.found)

    @property
    def excluded_total(self) -> int:
        return sum(self.excluded.values())

    @property
    def missing_total(self) -> int:
        return sum(self.missing.values())

    @property
    def in_charts_total(self) -> int:
        return sum(self.in_charts.values())


class NumericCheck:
    id = "numbers"
    title = "Numbers"

    def run(self, data: QaInput) -> CheckResult:
        markdown = _keys(markdown_number_text(data.markdown))
        joined = _keys(markdown_number_text(data.markdown, join_scripts=True))
        hidden_by_page: dict[int | None, Counter[str]] = {}
        for block in data.hidden_blocks:
            counts = hidden_by_page.setdefault(block.page, Counter())
            counts.update(_keys(_normalize(block.text)))
        segment_counts: dict[int, Counter[str]] = {}
        segment_text: dict[int, str] = {}
        for segment in data.segments:
            if segment.page is not None:
                text = markdown_number_text(segment.markdown)
                segment_counts.setdefault(segment.page, Counter()).update(_keys(text))
                segment_text[segment.page] = segment_text.get(segment.page, "") + text

        pictures = {b.page for b in data.blocks if b.type is BlockType.IMAGE}
        pages: list[_Page] = []
        unverifiable: list[int] = []
        for number in data.pages_to_check():
            baseline = data.baseline.get(number)
            if number in data.pages_without_text or baseline is None:
                unverifiable.append(number)
                continue
            text = _normalize(baseline)
            found = numbers(text)
            counts = Counter(n.key for n in found)
            pages.append(
                _Page(
                    number,
                    text,
                    found,
                    counts,
                    excluded=Counter(),
                    missing=Counter(),
                    in_charts=Counter(),
                    has_picture=number in pictures,
                )
            )

        _exclude_hidden(pages, hidden_by_page)
        _assign_missing(pages, markdown, joined, segment_counts)
        if data.source is BaselineSource.XLSX_TEXT:
            _match_by_value(pages, markdown)
        _move_chart_labels(pages)

        findings: list[Finding] = []
        if unverifiable:
            findings.append(
                _no_text_layer(unverifiable, data.source, has_baseline=bool(data.baseline))
            )
        for page in pages:
            page.status = _page_status(page)
            unexpected = _unexpected(segment_text.get(page.number), page)
            findings.extend(_page_findings(page, unexpected, data.source.unit))
        charts = [p for p in pages if p.in_charts_total]
        if charts:
            findings.append(_chart_note(charts, data.source.unit))
        by_value = [p for p in pages if p.by_value]
        if by_value:
            findings.append(_by_value_note(by_value, data.source))
        truncated = max(0, len(findings) - MAX_FINDINGS)

        total = sum(p.total for p in pages)
        excluded = sum(p.excluded_total for p in pages)
        missing = sum(p.missing_total for p in pages)
        in_charts = sum(p.in_charts_total for p in pages)
        compared = total - excluded
        page_checks = [
            PageCheck(
                page=p.number,
                status=p.status,
                metrics={
                    "numbers_total": p.total,
                    "numbers_excluded": p.excluded_total,
                    "numbers_missing": p.missing_total,
                    "numbers_in_charts": p.in_charts_total,
                    "numbers_by_value": len(p.by_value),
                },
            )
            for p in pages
        ] + [PageCheck(page=n, status=CheckStatus.UNVERIFIABLE) for n in unverifiable]
        page_checks.sort(key=lambda p: p.page)
        return CheckResult(
            id=self.id,
            title=self.title,
            status=worst([p.status for p in page_checks]),
            summary=_summary(compared, missing, in_charts, len(pages), unverifiable, data.source),
            metrics={
                "numbers_total": total,
                "numbers_found": compared - missing - in_charts,
                "numbers_excluded": excluded,
                "numbers_missing": missing,
                "numbers_in_charts": in_charts,
                "numbers_by_value": sum(len(p.by_value) for p in pages),
                "pages_checked": len(pages),
                "pages_unverifiable": len(unverifiable),
            },
            pages=page_checks,
            findings=findings[:MAX_FINDINGS],
            findings_truncated=truncated,
        )


def _exclude_hidden(pages: list[_Page], hidden_by_page: dict[int | None, Counter[str]]) -> None:
    """Numbers the engine left out on purpose: taken from the page the hidden block is on
    (blocks without a page: from any page)."""
    for page in pages:
        hidden = hidden_by_page.get(page.number)
        if hidden:
            page.excluded = page.counts & hidden
            hidden.subtract(page.excluded)
    anywhere = hidden_by_page.get(None)
    if anywhere:
        for page in pages:
            taken = (page.counts - page.excluded) & anywhere
            page.excluded.update(taken)
            anywhere.subtract(taken)


def _assign_missing(
    pages: list[_Page],
    markdown: Counter[str],
    joined: Counter[str],
    segment_counts: dict[int, Counter[str]],
) -> None:
    """Missing occurrences per number over the whole document, put on the pages whose
    Markdown segment is shortest of them (earlier pages first on ties)."""
    expected: Counter[str] = Counter()
    for page in pages:
        expected.update(page.counts - page.excluded)
    # Compound numbers that exist only once sub/superscripts are joined (``10^{5}``).
    extra = joined - markdown
    for key, count in expected.items():
        short = count - markdown[key]
        if short > 0:
            short -= min(short, extra[key])
        if short <= 0:
            continue
        deficits = []
        for page in pages:
            wanted = page.counts[key] - page.excluded[key]
            if wanted > 0:
                have = segment_counts.get(page.number, Counter())[key]
                deficits.append((-(wanted - have), page.number, page, wanted))
        for _, _, page, wanted in sorted(deficits, key=lambda d: (d[0], d[1])):
            take = min(short, wanted)
            page.missing[key] += take
            short -= take
            if short == 0:
                break


def _match_by_value(pages: list[_Page], markdown: Counter[str]) -> None:
    """Missing numbers that a Markdown number no other occurrence matched rounds to, at
    the missing number's decimal places: a stored value written in place of the
    displayed one. Each Markdown number matches once, pages in order."""
    expected: Counter[str] = Counter()
    for page in pages:
        expected.update(page.counts - page.excluded)
    spare = markdown - expected
    places = {_places(key) for page in pages for key in page.missing if _value(key) is not None}
    # Rounded value at each needed number of places -> spare Markdown keys with it.
    rounded: dict[tuple[int, Decimal], list[str]] = {}
    for key in sorted(spare):
        value = _value(key)
        if value is not None:
            for p in places:
                rounded.setdefault((p, _round(value, p)), []).append(key)
    for page in pages:
        for key in list(page.missing.elements()):
            value = _value(key)
            candidates = rounded.get((_places(key), value)) if value is not None else None
            other = next((c for c in candidates or [] if spare[c] > 0), None)
            if other is None:
                continue
            spare[other] -= 1
            page.missing[key] -= 1
            page.by_value.append((key, other))
        page.missing += Counter()


def _value(key: str) -> Decimal | None:
    if not _DECIMAL.fullmatch(key):
        return None
    try:
        return Decimal(key)
    except InvalidOperation:
        return None


def _places(key: str) -> int:
    return len(key.partition(".")[2])


def _round(value: Decimal, places: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def _move_chart_labels(pages: list[_Page]) -> None:
    """Missing axis labels on a page with a picture: in the chart, not lost."""
    for page in pages:
        if page.has_picture and page.missing:
            page.in_charts = page.missing & Counter(n.key for n in page.found if n.axis)
            page.missing -= page.in_charts


def _page_status(page: _Page) -> CheckStatus:
    missing = page.missing_total
    if not missing:
        return CheckStatus.PASS
    compared = page.total - page.excluded_total - page.in_charts_total
    if missing >= FAIL_MIN_MISSING and missing / compared > FAIL_MAX_MISSING_SHARE:
        return CheckStatus.FAIL
    return CheckStatus.WARN


def _unexpected(segment: str | None, page: _Page) -> list[str]:
    """Numbers in the page's Markdown that its PDF text does not have."""
    if segment is None:
        return []
    return sorted((_keys(segment) - page.counts).elements())


def _misread(key: str, candidates: list[str]) -> str | None:
    """A number on the same page that differs from ``key`` by one digit."""
    for other in candidates:
        if len(other) == len(key):
            if sum(a != b for a, b in zip(key, other, strict=True)) == 1:
                return other
            swaps = [i for i, (a, b) in enumerate(zip(key, other, strict=True)) if a != b]
            if len(swaps) == 2 and swaps[1] == swaps[0] + 1:
                i = swaps[0]
                if key[i] == other[i + 1] and key[i + 1] == other[i]:
                    return other
        elif abs(len(other) - len(key)) == 1:
            longer, shorter = (key, other) if len(key) > len(other) else (other, key)
            if any(longer[:i] + longer[i + 1 :] == shorter for i in range(len(longer))):
                return other
    return None


def _page_findings(page: _Page, unexpected: list[str], unit: str) -> list[Finding]:
    if not page.missing_total:
        return []
    status = CheckStatus.FAIL if page.status is CheckStatus.FAIL else CheckStatus.WARN
    findings: list[Finding] = []
    # Occurrences in reading order; a number missing twice is reported at its last two.
    # Chart labels were moved out of ``missing``; their occurrences are skipped here.
    candidates = [n for n in page.found if not (n.axis and page.in_charts[n.key])]
    remaining = Counter(page.missing)
    seen = Counter(n.key for n in candidates) - page.missing
    lost: list[_Number] = []
    for occurrence in candidates:
        if seen[occurrence.key] > 0:
            seen[occurrence.key] -= 1
        elif remaining[occurrence.key] > 0:
            remaining[occurrence.key] -= 1
            lost.append(occurrence)
    # Axis labels of a chart the engine dropped with no picture: one finding, not one each.
    axis = [n for n in lost if n.axis]
    if len(axis) >= AXIS_MIN_VALUES:
        lost = [n for n in lost if not n.axis]
        span = _Number("", axis[0].start, axis[-1].end)
        findings.append(
            Finding(
                code="chart_labels_missing",
                status=status,
                page=page.number,
                message=f"{len(axis)} evenly spaced numbers, probably chart axis labels, "
                f"are not in the Markdown, and the engine kept no picture on this {unit}: "
                "the chart may be lost.",
                excerpt=_context(page.text, span),
            )
        )
    for occurrence in lost:
        other = _misread(occurrence.key, unexpected)
        if other is not None:
            unexpected.remove(other)
            code = "number_changed"
            message = (
                f"{occurrence.key} was not found in the Markdown; it has {other} here "
                "instead, which may be a misread."
            )
        else:
            code = "missing_number"
            message = f"{occurrence.key} was not found in the Markdown."
        findings.append(
            Finding(
                code=code,
                status=status,
                page=page.number,
                message=message,
                excerpt=_context(page.text, occurrence),
            )
        )
    shown = findings[:MAX_FINDINGS_PER_PAGE]
    if len(findings) > MAX_FINDINGS_PER_PAGE:
        shown.append(
            Finding(
                code="more_missing_numbers",
                status=status,
                page=page.number,
                message=f"{len(findings) - MAX_FINDINGS_PER_PAGE} more missing numbers "
                f"on this {unit} are not listed.",
            )
        )
    return shown


def _chart_note(pages: list[_Page], unit: str) -> Finding:
    count = sum(p.in_charts_total for p in pages)
    where = page_list_text([p.number for p in pages], unit)
    where_kept = "where" if unit == PageUnit.DOCUMENT else f"on {unit}s where"
    return Finding(
        code="numbers_in_charts",
        status=CheckStatus.PASS,
        message=f"{count} numbers on {where[0].lower()}{where[1:]} are not in the Markdown "
        f"but read like chart axis labels (evenly spaced values) {where_kept} the engine "
        "kept a picture. Check the picture if the values matter.",
    )


def _by_value_note(pages: list[_Page], source: BaselineSource) -> Finding:
    count = sum(len(p.by_value) for p in pages)
    where = page_list_text([p.number for p in pages], source.unit)
    examples = [pair for p in pages for pair in p.by_value if pair[0] != pair[1]][:3]
    shown = ", ".join(f"{markdown} for {sheet}" for sheet, markdown in examples)
    return Finding(
        code="numbers_by_value",
        status=CheckStatus.PASS,
        message=f"{count} numbers on {where[0].lower()}{where[1:]} are in the Markdown with "
        f"more digits than the {source.document} shows (the stored value"
        + (f", e.g. {shown}" if shown else "")
        + "): they match by value and are counted as found.",
    )


def _context(text: str, number: _Number) -> str:
    start = max(0, number.start - CONTEXT_CHARS)
    end = min(len(text), number.end + CONTEXT_CHARS)
    before = " ".join(text[start : number.start].split())
    after = " ".join(text[number.end : end].split())
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    value = " ".join(text[number.start : number.end].split())
    return f"{prefix}{before} [{value}] {after}{suffix}".strip()


def _no_text_layer(pages: list[int], source: BaselineSource, *, has_baseline: bool) -> Finding:
    if not has_baseline:
        message = f"The {source.text} was not stored, so numbers cannot be compared."
    else:
        message = (
            f"{page_list_text(pages)} {'has' if len(pages) == 1 else 'have'} no text layer "
            "(scanned or image-only), so numbers there cannot be compared."
        )
    return Finding(code="no_text_layer", status=CheckStatus.UNVERIFIABLE, message=message)


def _summary(
    compared: int,
    missing: int,
    in_charts: int,
    checked: int,
    unverifiable: list[int],
    source: BaselineSource,
) -> str:
    if not checked:
        if source.exact:
            return f"The {source.text} was not stored, so numbers cannot be compared."
        return "No page has a text layer to compare numbers with."
    where = f"in the {source.text}"
    if not compared:
        text = f"No numbers of two or more digits {where}"
    elif missing:
        text = f"{missing} of {compared} numbers {where} not found in the Markdown"
    else:
        text = f"All {compared - in_charts} numbers {where} found in the Markdown"
    if in_charts:
        text += f" ({in_charts} more probably in charts kept as pictures)"
    if unverifiable:
        text += f"; {len(unverifiable)} page(s) without a text layer not checked"
    return text + "."
