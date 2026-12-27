"""Quality check: code listings.

Code is found in the source text by its font: runs of lines set in a monospace font
(``dataopt.core.inspection.MonospaceLine``), whose positions give the indentation. Each
listing is looked for in the Markdown of its page:

- in a fenced code block: every character is compared, and so are line breaks and
  indentation (which Python and YAML need);
- in ordinary text: the listing is not marked as code, and its lines are often joined;
- nowhere: the listing is missing.

Whitespace inside a line is not compared, typographic quotes and dashes count as their
ASCII forms, and Markdown escapes outside code (``\\_``) count as the character.

A workbook's cells record no fonts, so for a workbook the check passes without comparing:
cell text, code included, is the text coverage check's job.

Code typeset in a proportional font is not seen, and Markdown code blocks with no
monospace text on their page are not compared.
"""

from __future__ import annotations

import html
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import pairwise

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa.framework import QaInput, page_list_text
from dataopt.core.qa.latex import FENCE_START
from dataopt.core.qa.models import CheckResult, CheckStatus, Finding, PageCheck, worst

MIN_LINE_CHARS = 3
"""Lines with fewer non-space characters (``}``) are compared, but not used to locate."""
SINGLE_LINE_MIN_CHARS = 20
"""A lone monospace line is a listing only when this long and with code punctuation:
shorter ones are file names, commands in a sentence, e-mail addresses…"""
LOCATE_MIN_SHARE = 0.5
"""Share of a listing's lines that must be found for the listing to count as found."""
FAIL_MIN_LINES = 3
FAIL_MIN_SHARE = 0.25
"""A page fails when its listings lost or changed this many lines and this share of them."""
RUNNING_MIN_PAGES = 3
TAB_WIDTH = 4
MAX_FINDINGS_PER_PAGE = 5
MAX_FINDINGS = 100
EXCERPT_CHARS = 200

_CODE_PUNCTUATION = frozenset("(){}[];=<>$|&")
_FENCE = re.compile(
    FENCE_START + r"(`{3,}(?=[^`\n]*\n)|~{3,})[^\n]*\n(.*?)^[ \t]*\1[ \t]*$",
    re.DOTALL | re.MULTILINE,
)
_INLINE = re.compile(r"(`+)([^`\n]+?)\1")
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
_FOLD = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
    }
)


# Streams of comparable characters ---------------------------------------------------------


@dataclass
class _Stream:
    """The non-space characters of some lines, each with the line it came from."""

    source: list[str]
    chars: str = ""
    owner: list[int] = field(default_factory=list)
    column: list[int] = field(default_factory=list)
    """Position of each character in its line of ``folded``."""
    folded: list[str] = field(default_factory=list)
    line_starts: set[int] = field(default_factory=set)
    """Positions in ``chars`` of the first character of a line."""

    def __post_init__(self) -> None:
        chars: list[str] = []
        for number, line in enumerate(self.source):
            first = True
            self.folded.append(_fold(line))
            for column, char in enumerate(self.folded[-1]):
                if char.isspace():
                    continue
                if first:
                    self.line_starts.add(len(chars))
                    first = False
                chars.append(char)
                self.owner.append(number)
                self.column.append(column)
        self.chars = "".join(chars)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_FOLD)


def _key(text: str) -> str:
    return "".join(c for c in _fold(text) if not c.isspace())


def _indent(line: str) -> int:
    expanded = line.expandtabs(TAB_WIDTH)
    return len(expanded) - len(expanded.lstrip(" "))


# PDF listings -------------------------------------------------------------------------------


@dataclass
class _Listing:
    page: int
    lines: list[str]
    indents: list[int]
    """Indentation of each line in characters, from the PDF positions."""
    where: str = "missing"
    """``fence``, ``text``, ``inline``, ``hidden`` or ``missing``."""
    lost: set[int] = field(default_factory=set)
    """Lines whose characters are not all in the Markdown, or that gained some."""
    joined: int = 0
    """Lines that do not start a line of their own in the Markdown."""
    indentation: str = ""
    """``lost`` or ``differs`` (fenced listings only)."""
    indentation_line: tuple[str, int, int] | None = None
    findings: list[Finding] = field(default_factory=list)

    @property
    def stream(self) -> _Stream:
        return _Stream(self.lines)

    @property
    def lost_lines(self) -> int:
        return len(self.lines) if self.where == "missing" else len(self.lost)


def pdf_listings(
    page: int,
    text: str,
    monospace: dict[int, tuple[float, float]],
    running: set[str],
    starts: frozenset[int] = frozenset(),
) -> list[_Listing]:
    """Runs of consecutive monospace lines on one page (blank lines do not break a run).

    ``starts``: lines the source marks as the first of a listing (an HTML page's ``<pre>``). A
    listing of numbers only is then the line numbers beside another one, not code."""
    lines = text.split("\n")
    runs: list[list[int]] = []
    previous = -2
    for number in sorted(monospace):
        if number >= len(lines) or _no_digits(lines[number]) in running:
            continue
        between = lines[previous + 1 : number] if previous >= 0 else ["x"]
        if runs and number not in starts and all(not line.strip() for line in between):
            runs[-1].append(number)
        else:
            runs.append([number])
        previous = number

    listings: list[_Listing] = []
    for run in runs:
        texts = [lines[n].rstrip() for n in run]
        if starts and all(t.strip().isdigit() for t in texts):
            continue
        chars = sum(len(_key(t)) for t in texts)
        if len(run) == 1 and (
            chars < SINGLE_LINE_MIN_CHARS or not _CODE_PUNCTUATION.intersection(texts[0])
        ):
            continue
        advances = [monospace[n][1] for n in run if monospace[n][1] > 0]
        advance = statistics.median(advances) if advances else 0.0
        left = min(monospace[n][0] for n in run)
        indents = [round((monospace[n][0] - left) / advance) if advance else 0 for n in run]
        listings.append(_Listing(page, [t.strip() for t in texts], indents))
    return listings


def _no_digits(line: str) -> str:
    return re.sub(r"\d+", "", _key(line))


def _running_lines(
    monospace: dict[int, dict[int, tuple[float, float]]], texts: dict[int, str]
) -> set[str]:
    """Monospace lines repeated on many pages apart from their digits: running headers and
    footers set in a typewriter font, not code."""
    if len(texts) < RUNNING_MIN_PAGES:
        return set()
    pages_with: Counter[str] = Counter()
    for page, text in texts.items():
        lines = text.split("\n")
        pages_with.update({_no_digits(lines[n]) for n in monospace.get(page, {}) if n < len(lines)})
    minimum = max(RUNNING_MIN_PAGES, len(texts) / 2)
    return {key for key, count in pages_with.items() if key and count >= minimum}


# Markdown code ------------------------------------------------------------------------------


@dataclass
class _PageMarkdown:
    fences: list[_Stream]
    text: _Stream
    """Everything outside fenced code, Markdown escapes and entities resolved."""
    inline: list[str]
    """Keys of inline code spans."""


def _page_markdown(markdown: str) -> _PageMarkdown:
    fences = [
        _Stream(match.group(2).split("\n")[:-1] if match.group(2) else [])
        for match in _FENCE.finditer(markdown)
    ]
    outside = _FENCE.sub("", markdown)
    inline = [_key(match.group(2)) for match in _INLINE.finditer(outside)]
    plain = _INLINE.sub(lambda m: m.group(2), outside)
    plain = html.unescape(_ESCAPE.sub(r"\1", plain))
    return _PageMarkdown(fences, _Stream(plain.split("\n")), inline)


def _locating_keys(listing: _Listing) -> list[str]:
    keys = [_key(line) for line in listing.lines]
    long = [k for k in keys if len(k) >= MIN_LINE_CHARS]
    return long or [k for k in keys if k]


def _found_share(keys: list[str], chars: str) -> float:
    return sum(1 for k in keys if k in chars) / len(keys) if keys else 0.0


# Comparing ----------------------------------------------------------------------------------


def _compare(listing: _Listing, target: _Stream, window: tuple[int, int], fenced: bool) -> None:
    """Align the listing's characters with ``target.chars[window]`` and record lost lines,
    joined lines and (for code blocks) indentation."""
    own = listing.stream
    start, end = window
    matcher = SequenceMatcher(None, own.chars, target.chars[start:end], autojunk=False)
    match_of: dict[int, int] = {}
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            match_of[a + k] = start + b + k
    if not match_of:
        listing.lost = set(range(len(listing.lines)))
        return

    for position in range(len(own.chars)):
        if position not in match_of:
            listing.lost.add(own.owner[position])
    # Characters added inside the listing (between two of its matched characters).
    matched = sorted(match_of.items())
    for (a1, b1), (_a2, b2) in pairwise(matched):
        if b2 > b1 + 1:
            listing.lost.add(own.owner[a1])

    # Line breaks and indentation, on lines whose first character was found.
    pairs: list[tuple[int, int, int]] = []  # (listing line, PDF indent, Markdown indent)
    used: set[int] = set()
    for position in sorted(own.line_starts):
        line = own.owner[position]
        if line in listing.lost or position not in match_of:
            continue
        found = match_of[position]
        if found not in target.line_starts:
            if line > 0:
                listing.joined += 1
            continue
        target_line = target.owner[found]
        if target_line in used:
            continue
        used.add(target_line)
        pairs.append((line, listing.indents[line], _indent(target.source[target_line])))
    if fenced and len(pairs) > 1:
        _judge_indentation(listing, pairs)


def _judge_indentation(listing: _Listing, pairs: list[tuple[int, int, int]]) -> None:
    pdf_ranks = _dense_ranks([p[1] for p in pairs])
    markdown_ranks = _dense_ranks([p[2] for p in pairs])
    if pdf_ranks == markdown_ranks:
        return
    if len(set(markdown_ranks)) == 1:
        listing.indentation = "lost"
    else:
        listing.indentation = "differs"
    for (line, pdf, markdown), r1, r2 in zip(pairs, pdf_ranks, markdown_ranks, strict=True):
        if r1 != r2:
            listing.indentation_line = (listing.lines[line], pdf, markdown)
            break


def _dense_ranks(values: list[int]) -> list[int]:
    order = {value: rank for rank, value in enumerate(sorted(set(values)))}
    return [order[v] for v in values]


def _window(listing: _Listing, target: _Stream) -> tuple[int, int]:
    """Where in running text to compare: around the first line found there."""
    own = listing.stream
    length = len(own.chars)
    for key in _locating_keys(listing):
        found = target.chars.find(key)
        offset = own.chars.find(key)
        if found >= 0 and offset >= 0:
            begin = found - offset
            slack = length // 4 + 10
            return max(0, begin - slack), min(len(target.chars), begin + length + slack)
    return 0, 0


def judge_listing(listing: _Listing, markdown: _PageMarkdown, hidden: str) -> None:
    keys = _locating_keys(listing)
    shares = [_found_share(keys, fence.chars) for fence in markdown.fences]
    if shares and max(shares) >= LOCATE_MIN_SHARE:
        fence = _best_fence(listing, markdown)
        listing.where = "fence"
        _compare(listing, fence, (0, len(fence.chars)), fenced=True)
        return
    if len(listing.lines) == 1 and any(keys[0] in span for span in markdown.inline):
        listing.where = "inline"
        return
    if _found_share(keys, markdown.text.chars) >= LOCATE_MIN_SHARE:
        listing.where = "text"
        _compare(listing, markdown.text, _window(listing, markdown.text), fenced=False)
        return
    if hidden and _found_share(keys, hidden) >= LOCATE_MIN_SHARE:
        listing.where = "hidden"


# Findings -----------------------------------------------------------------------------------


def _quote(text: str) -> str:
    return f"“{text if len(text) <= 120 else text[:119] + '…'}”"


def _lines(count: int) -> str:
    return f"{count} line{'' if count == 1 else 's'}"


def _listing_findings(
    listing: _Listing, page: int, target: _Stream | None, source: BaselineSource
) -> list[Finding]:
    where = f"the {source.document}"
    excerpt = "\n".join(listing.lines)[:EXCERPT_CHARS]
    size = _lines(len(listing.lines))
    first = _quote(listing.lines[0])
    found: list[Finding] = []
    if listing.where == "missing":
        found.append(
            Finding(
                code="code_missing",
                status=CheckStatus.FAIL
                if len(listing.lines) >= FAIL_MIN_LINES
                else CheckStatus.WARN,
                message=f"A code listing ({size}, starting {first}) is not in the Markdown.",
                page=page,
                excerpt=excerpt,
            )
        )
        return found
    if listing.where == "hidden":
        found.append(
            Finding(
                code="code_hidden",
                status=CheckStatus.WARN,
                message=(
                    f"The engine left a code listing ({size}, starting {first}) out of the "
                    f"Markdown, as a {source.unit} header, footer or other non-content block."
                ),
                page=page,
                excerpt=excerpt,
            )
        )
        return found
    if listing.where == "text":
        joined = (
            f"; {_lines(listing.joined)} {'is' if listing.joined == 1 else 'are'} joined to "
            "the line before, so the line breaks are lost"
            if listing.joined
            else ""
        )
        found.append(
            Finding(
                code="code_not_fenced",
                status=CheckStatus.WARN,
                message=(
                    f"A code listing ({size}, starting {first}) is ordinary text in the "
                    f"Markdown, not a code block{joined}."
                ),
                page=page,
                excerpt=excerpt,
            )
        )
    elif listing.joined:
        found.append(
            Finding(
                code="code_lines_joined",
                status=CheckStatus.WARN,
                message=(
                    f"In the code block starting {first}, {_lines(listing.joined)} of {where} "
                    f"{'is' if listing.joined == 1 else 'are'} joined to the line before."
                ),
                page=page,
                excerpt=excerpt,
            )
        )
    for run in _runs(sorted(listing.lost)):
        pdf = " / ".join(listing.lines[n] for n in run)
        markdown = _markdown_lines(listing, run, target)
        one = len(run) == 1
        lines = "This line of code" if one else f"These {len(run)} lines of code"
        if markdown:
            message = (
                f"{lines} {'differs' if one else 'differ'} from {where}: {_quote(pdf)} is "
                f"{_quote(markdown)} in the Markdown."
            )
        else:
            message = f"{lines} {'is' if one else 'are'} missing from the Markdown: {_quote(pdf)}."
        found.append(
            Finding(
                code="code_differs",
                status=CheckStatus.WARN,
                message=message,
                page=page,
                excerpt=pdf[:EXCERPT_CHARS],
            )
        )
    if listing.indentation and listing.indentation_line:
        line, pdf_indent, markdown_indent = listing.indentation_line
        if listing.indentation == "lost":
            message = (
                f"The code block starting {first} lost its indentation: in {where} its lines "
                f"are indented by up to {max(listing.indents)} characters, in the Markdown "
                "not at all."
            )
        else:
            message = (
                f"The code block starting {first} is indented differently from {where}: "
                f"{_quote(line)} is indented by {pdf_indent} characters there, "
                f"by {markdown_indent} in the Markdown."
            )
        found.append(
            Finding(
                code=f"code_indentation_{listing.indentation}",
                status=CheckStatus.WARN,
                message=message,
                page=page,
                excerpt=excerpt,
            )
        )
    return found


def _runs(numbers: list[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return runs


def _markdown_lines(listing: _Listing, run: list[int], target: _Stream | None) -> str:
    """The Markdown that stands where the PDF lines ``run`` should be ("" when nothing
    does): whole lines of a code block, the stretch of running text otherwise."""
    if target is None:
        return ""
    own = listing.stream
    start, end = _window(listing, target) if listing.where == "text" else (0, len(target.chars))
    matcher = SequenceMatcher(None, own.chars, target.chars[start:end], autojunk=False)
    opcodes = matcher.get_opcodes()
    equal = [(b1, b2) for tag, _a1, _a2, b1, b2 in opcodes if tag == "equal"]
    if not equal:
        return ""
    # Only what lies between the listing's first and last matched characters stands in
    # for it; the rest of the window is the text around it.
    low, high = equal[0][0], equal[-1][1]
    positions = sorted(
        start + b
        for tag, a1, a2, b1, b2 in opcodes
        if any(own.owner[a] in run for a in range(a1, a2))
        or (tag == "insert" and a1 > 0 and own.owner[a1 - 1] in run)
        for b in range(max(b1, low), min(b2, high))
    )
    if not positions:
        return ""
    lines = sorted({target.owner[p] for p in positions})
    if listing.where != "text":
        return " / ".join(target.source[n].strip() for n in lines)
    stretches = []
    for line in lines:
        columns = [target.column[p] for p in positions if target.owner[p] == line]
        stretches.append(target.folded[line][min(columns) : max(columns) + 1])
    return " / ".join(stretches)


# The check ----------------------------------------------------------------------------------


@dataclass
class _Page:
    number: int
    listings: list[_Listing] = field(default_factory=list)
    markdown_blocks: int = 0
    findings: list[Finding] = field(default_factory=list)
    status: CheckStatus = CheckStatus.PASS


class CodeCheck:
    id = "code"
    title = "Code"

    def run(self, data: QaInput) -> CheckResult:
        if data.source is BaselineSource.XLSX_TEXT:
            return CheckResult(
                id=self.id,
                title=self.title,
                status=CheckStatus.PASS,
                summary=(
                    "A workbook has no code listings to compare: its cells record no fonts. "
                    "Their text, code included, is compared by text coverage."
                ),
            )
        if data.monospace is None:
            return CheckResult(
                id=self.id,
                title=self.title,
                status=CheckStatus.UNVERIFIABLE,
                summary=(
                    f"This conversion did not record the fonts of the {data.source.text}, "
                    "so code in it cannot be found. Convert the file again to check code."
                ),
            )
        to_check = data.pages_to_check()
        texts = {
            n: data.baseline[n]
            for n in to_check
            if n in data.baseline and n not in data.pages_without_text
        }
        running = _running_lines(data.monospace, texts)
        markdown = _markdown_by_page(data, to_check)
        hidden = _key("\n".join(b.text for b in data.hidden_blocks))

        pages: list[_Page] = []
        for number in to_check:
            page = _Page(number)
            page_markdown = _page_markdown(markdown.get(number, ""))
            page.markdown_blocks = len(page_markdown.fences)
            if number in texts:
                page.listings = pdf_listings(
                    number,
                    texts[number],
                    data.monospace.get(number, {}),
                    running,
                    data.listing_starts.get(number, frozenset()),
                )
            for listing in page.listings:
                judge_listing(listing, page_markdown, hidden)
                target = (
                    _best_fence(listing, page_markdown)
                    if listing.where == "fence"
                    else page_markdown.text
                )
                page.findings.extend(_listing_findings(listing, number, target, data.source))
            page.status = _page_status(page, number in texts)
            if page.listings or page.markdown_blocks:
                pages.append(page)

        findings: list[Finding] = []
        for page in pages:
            findings.extend(page.findings[:MAX_FINDINGS_PER_PAGE])
            extra = len(page.findings) - MAX_FINDINGS_PER_PAGE
            if extra > 0:
                findings.append(
                    Finding(
                        code="more_code_findings",
                        status=CheckStatus.UNVERIFIABLE,
                        message=(
                            f"{extra} more code finding{'' if extra == 1 else 's'} "
                            f"on this {data.source.unit}."
                        ),
                        page=page.number,
                    )
                )
        truncated = max(0, len(findings) - MAX_FINDINGS)

        listings = [listing for page in pages for listing in page.listings]
        statuses = [p.status for p in pages]
        return CheckResult(
            id=self.id,
            title=self.title,
            status=worst(statuses) if statuses else CheckStatus.PASS,
            summary=_summary(pages, listings, data.source),
            metrics={
                "code_listings": len(listings),
                "code_listing_lines": sum(len(item.lines) for item in listings),
                "code_listings_fenced": _count(listings, "fence", "inline"),
                "code_listings_not_fenced": _count(listings, "text"),
                "code_listings_missing": _count(listings, "missing", "hidden"),
                "code_lines_differing": sum(len(item.lost) for item in listings),
                "code_lines_joined": sum(item.joined for item in listings),
                "code_listings_indentation_wrong": sum(1 for i in listings if i.indentation),
                "markdown_code_blocks": sum(p.markdown_blocks for p in pages),
            },
            pages=[
                PageCheck(
                    page=p.number,
                    status=p.status,
                    metrics={
                        "code_listings": len(p.listings),
                        "code_lines_lost": sum(item.lost_lines for item in p.listings),
                    },
                )
                for p in pages
            ],
            findings=findings[:MAX_FINDINGS],
            findings_truncated=truncated,
        )


def _markdown_by_page(data: QaInput, pages: list[int]) -> dict[int, str]:
    segments = data.segments
    if all(segment.page is None for segment in segments):
        # Nothing maps the Markdown to pages: every page is compared with all of it.
        return dict.fromkeys(pages, data.markdown)
    by_page: dict[int, str] = {}
    for segment in segments:
        if segment.page is not None:
            by_page[segment.page] = by_page.get(segment.page, "") + segment.markdown
    return by_page


def _best_fence(listing: _Listing, markdown: _PageMarkdown) -> _Stream:
    """The block with most of the listing's lines; of several, the one nearest to its size, as
    a short listing may also be part of a longer one."""
    keys = _locating_keys(listing)
    length = len(listing.stream.chars)
    return max(
        markdown.fences,
        key=lambda fence: (_found_share(keys, fence.chars), -abs(len(fence.chars) - length)),
    )


def _page_status(page: _Page, has_text: bool) -> CheckStatus:
    if not has_text:
        return CheckStatus.UNVERIFIABLE if page.markdown_blocks else CheckStatus.PASS
    lost = sum(item.lost_lines for item in page.listings)
    total = sum(len(item.lines) for item in page.listings)
    if lost >= FAIL_MIN_LINES and lost > FAIL_MIN_SHARE * total:
        return CheckStatus.FAIL
    return worst([CheckStatus.PASS, *(f.status for f in page.findings)])


def _count(listings: list[_Listing], *where: str) -> int:
    return sum(1 for item in listings if item.where in where)


def _summary(pages: list[_Page], listings: list[_Listing], source: BaselineSource) -> str:
    blocks = sum(p.markdown_blocks for p in pages)
    unverifiable = [p.number for p in pages if p.status is CheckStatus.UNVERIFIABLE]
    if not listings:
        if not blocks:
            return f"No code in the {source.document} or the Markdown."
        text = (
            f"No code in the {source.text} (set in a monospace font); {blocks} code "
            f"block{'' if blocks == 1 else 's'} in the Markdown not compared."
        )
        if unverifiable:
            reason = "can't be read" if source.exact else "without a text layer"
            text += f" {page_list_text(unverifiable, source.unit)} {reason}."
        return text
    lines = sum(len(item.lines) for item in listings)
    count = len(listings)
    parts = [f"{_count(listings, 'fence', 'inline')} in code blocks"]
    if not_fenced := _count(listings, "text"):
        parts.append(f"{not_fenced} as ordinary text")
    if missing := _count(listings, "missing", "hidden"):
        parts.append(f"{missing} missing")
    text = (
        f"{count} code listing{'' if count == 1 else 's'} in the {source.document} "
        f"({_lines(lines)}): " + ", ".join(parts) + "."
    )
    differing = sum(len(item.lost) for item in listings)
    problems = []
    if differing:
        problems.append(f"{_lines(differing)} differ{'s' if differing == 1 else ''}")
    if joined := sum(item.joined for item in listings):
        problems.append(f"{_lines(joined)} joined to the line before")
    if indentation := sum(1 for item in listings if item.indentation):
        problems.append(
            f"indentation wrong in {indentation} listing{'' if indentation == 1 else 's'}"
        )
    if problems:
        joined_problems = "; ".join(problems)
        text += f" {joined_problems[0].upper()}{joined_problems[1:]}."
    failed = [p.number for p in pages if p.status is CheckStatus.FAIL]
    if failed:
        text += f" {page_list_text(failed, source.unit)} lost much of their code."
    return text
