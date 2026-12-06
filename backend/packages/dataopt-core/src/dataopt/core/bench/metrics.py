"""Scores of one converted document against its ground truth.

Every score compares two Markdown texts, the ground truth and what the engine (and the
chosen optimization) produced, so that all engines are measured the same way:

- **text**: words (letters and digits, case-folded). *Recall* and *precision* count words
  regardless of order; *order* is the share of ground-truth words found in the same order
  (a longest-matching-blocks alignment), which drops when columns are read across.
- **formulas**: each ground-truth formula against the most similar formula of the output,
  after a normalization that ignores spacing, braces, sizing and a few synonyms. *Exact*
  is the share found identical after normalization; *similarity* the mean best match.
- **numbers**: numbers of two or more digits, as a multiset: recall and spurious ones.
- **tables**: for each ground-truth table the output table sharing most cells; whether one
  was found, has the same shape, how many cells and complete rows it reproduces.
- **code**: lines of the ground truth's code blocks found in code blocks of the output,
  and found anywhere in it.
- **headings**: ground-truth headings found as headings, whatever their level.
- **tokens**: estimated tokens of the output against those of the ground truth.

A score is ``None`` when the ground truth has nothing of that kind.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from difflib import SequenceMatcher

from pydantic import BaseModel

from dataopt.core.qa.coverage import markdown_text
from dataopt.core.qa.latex import mask_code, math_spans
from dataopt.core.qa.numbers import markdown_number_text, numbers
from dataopt.core.qa.tables import alnum, markdown_tables
from dataopt.core.tokens import Tokenizer

_WORD = re.compile(r"[^\W_]+")
_TOKEN = re.compile(r"\\(?:[A-Za-z]+|.)|\S")
_DROP = frozenset(
    {
        r"\,",
        r"\;",
        r"\:",
        r"\!",
        r"\quad",
        r"\qquad",
        r"\left",
        r"\right",
        r"\displaystyle",
        r"\textstyle",
        r"\scriptstyle",
        r"\big",
        r"\Big",
        r"\bigg",
        r"\Bigg",
        r"\bigl",
        r"\bigr",
        r"\Bigl",
        r"\Bigr",
        r"\biggl",
        r"\biggr",
        r"\Biggl",
        r"\Biggr",
        r"\limits",
        r"\nolimits",
        r"\mathrm",
        r"\mathit",
        r"\mathnormal",
        r"\operatorname",
        r"\text",
        r"\textrm",
        r"\mbox",
        r"{",
        r"}",
        r"~",
        "\\ ",
    }
)
_SYNONYMS = {
    r"\dfrac": r"\frac",
    r"\tfrac": r"\frac",
    r"\le": r"\leq",
    r"\leqslant": r"\leq",
    r"\ge": r"\geq",
    r"\geqslant": r"\geq",
    r"\ne": r"\neq",
    r"\to": r"\rightarrow",
    r"\lbrace": r"\{",
    r"\rbrace": r"\}",
    r"\vert": "|",
    r"\lvert": "|",
    r"\rvert": "|",
    r"\colon": ":",
    r"\dots": r"\ldots",
    r"\cdots": r"\ldots",
}
_FENCED = re.compile(r"^ {0,3}(`{3,}|~{3,})[^\n]*\n(.*?)^ {0,3}\1[ \t]*$", re.DOTALL | re.MULTILINE)
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t#]*$", re.MULTILINE)
_HTML_HEADING = re.compile(r"<h[1-6][^>]*>(.*?)</h[1-6]>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>\n]+>")
_LATEX_COMMAND = re.compile(r"\\[A-Za-z]+")


class TextScores(BaseModel):
    truth_words: int
    output_words: int
    recall: float | None
    precision: float | None
    order: float | None


class FormulaScores(BaseModel):
    inline: int
    display: int
    inline_exact: float | None
    display_exact: float | None
    inline_similarity: float | None
    display_similarity: float | None
    output_formulas: int


class NumberScores(BaseModel):
    total: int
    found: int
    spurious: int
    recall: float | None


class TableScores(BaseModel):
    total: int
    found: int
    same_shape: int
    cell_recall: float | None
    """Ground-truth cells (letters and digits) found in the matched table, any position."""
    row_exact: float | None
    """Ground-truth rows found complete, cell for cell, in the matched table."""
    output_tables: int


class CodeScores(BaseModel):
    lines: int
    in_blocks: float | None
    anywhere: float | None


class HeadingScores(BaseModel):
    total: int
    found: int
    recall: float | None


class TokenScores(BaseModel):
    tokenizer: str
    method: str
    truth: int
    output: int
    ratio: float | None
    """Output tokens / ground-truth tokens: above 1 means more tokens than needed."""


class DocumentScores(BaseModel):
    text: TextScores
    formulas: FormulaScores
    numbers: NumberScores
    tables: TableScores
    code: CodeScores
    headings: HeadingScores
    tokens: TokenScores | None = None


def score(truth: str, output: str, tokenizer: Tokenizer | None = None) -> DocumentScores:
    return DocumentScores(
        text=text_scores(truth, output),
        formulas=formula_scores(truth, output),
        numbers=number_scores(truth, output),
        tables=table_scores(truth, output),
        code=code_scores(truth, output),
        headings=heading_scores(truth, output),
        tokens=None if tokenizer is None else token_scores(truth, output, tokenizer),
    )


def _share(found: float, total: int) -> float | None:
    return round(found / total, 4) if total else None


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


# Text -------------------------------------------------------------------------------


def words(markdown: str) -> list[str]:
    text = unicodedata.normalize("NFKC", markdown_text(markdown)).casefold()
    return _WORD.findall(text)


def text_scores(truth: str, output: str) -> TextScores:
    expected, got = words(truth), words(output)
    common = sum((Counter(expected) & Counter(got)).values())
    matcher = SequenceMatcher(None, expected, got, autojunk=False)
    in_order = sum(block.size for block in matcher.get_matching_blocks())
    return TextScores(
        truth_words=len(expected),
        output_words=len(got),
        recall=_share(common, len(expected)),
        precision=_share(common, len(got)),
        order=_share(in_order, len(expected)),
    )


# Formulas ---------------------------------------------------------------------------


def formula_tokens(latex: str) -> list[str]:
    """Normalized tokens of a formula: what it says, not how it is spaced or sized."""
    tokens: list[str] = []
    for token in _TOKEN.findall(latex):
        token = _SYNONYMS.get(token, token)
        if token not in _DROP:
            tokens.append(token)
    while tokens and tokens[-1] in {".", ","}:
        tokens.pop()
    return tokens


def formula_scores(truth: str, output: str) -> FormulaScores:
    candidates = [formula_tokens(span.body) for span in math_spans(output)]
    best: dict[bool, list[float]] = {False: [], True: []}
    for span in math_spans(truth):
        expected = formula_tokens(span.body)
        best[span.display].append(_best_similarity(expected, candidates))
    inline, display = best[False], best[True]
    return FormulaScores(
        inline=len(inline),
        display=len(display),
        inline_exact=_share(sum(s == 1.0 for s in inline), len(inline)),
        display_exact=_share(sum(s == 1.0 for s in display), len(display)),
        inline_similarity=_mean(inline),
        display_similarity=_mean(display),
        output_formulas=len(candidates),
    )


def _best_similarity(expected: list[str], candidates: Iterable[list[str]]) -> float:
    best = 0.0
    for candidate in candidates:
        if candidate == expected:
            return 1.0
        matcher = SequenceMatcher(None, expected, candidate, autojunk=False)
        if matcher.real_quick_ratio() <= best or matcher.quick_ratio() <= best:
            continue
        best = max(best, matcher.ratio())
    return best


# Numbers ----------------------------------------------------------------------------


def _number_keys(markdown: str) -> Counter[str]:
    return Counter(n.key for n in numbers(markdown_number_text(markdown)))


def number_scores(truth: str, output: str) -> NumberScores:
    expected, got = _number_keys(truth), _number_keys(output)
    total = sum(expected.values())
    found = sum((expected & got).values())
    return NumberScores(
        total=total,
        found=found,
        spurious=sum((got - expected).values()),
        recall=_share(found, total),
    )


# Tables -----------------------------------------------------------------------------


def _cell(text: str) -> str:
    return alnum(_LATEX_COMMAND.sub(" ", _TAG.sub(" ", text)))


def _grid(rows: list[list[str]]) -> list[tuple[str, ...]]:
    grid = [tuple(_cell(cell) for cell in row) for row in rows]
    return [row for row in grid if any(row)]


def table_scores(truth: str, output: str) -> TableScores:
    got = [_grid(t.rows) for t in markdown_tables(output)]
    expected = [_grid(t.rows) for t in markdown_tables(truth)]
    found = same_shape = 0
    cells_total = cells_found = rows_total = rows_found = 0
    for table in expected:
        cells = Counter(cell for row in table for cell in row if cell)
        cells_total += sum(cells.values())
        rows_total += len(table)
        best: tuple[int, list[tuple[str, ...]]] | None = None
        for candidate in got:
            shared = sum((cells & Counter(c for row in candidate for c in row if c)).values())
            if shared and (best is None or shared > best[0]):
                best = (shared, candidate)
        if best is None:
            continue
        shared, match = best
        cells_found += shared
        if shared * 2 >= sum(cells.values()):
            found += 1
        if len(match) == len(table) and {len(r) for r in match} == {len(r) for r in table}:
            same_shape += 1
        remaining = Counter(match)
        for row in table:
            if remaining[row] > 0:
                remaining[row] -= 1
                rows_found += 1
    return TableScores(
        total=len(expected),
        found=found,
        same_shape=same_shape,
        cell_recall=_share(cells_found, cells_total),
        row_exact=_share(rows_found, rows_total),
        output_tables=len(got),
    )


# Code -------------------------------------------------------------------------------


def _code_line(line: str) -> str:
    return " ".join(line.split())


def code_lines(markdown: str) -> list[str]:
    """Non-blank lines of the fenced code blocks, whitespace collapsed."""
    lines: list[str] = []
    for match in _FENCED.finditer(markdown):
        lines += [_code_line(line) for line in match.group(2).split("\n") if line.strip()]
    return lines


def code_scores(truth: str, output: str) -> CodeScores:
    expected = code_lines(truth)
    in_blocks = Counter(code_lines(output))
    anywhere = Counter(_code_line(line) for line in output.split("\n"))
    return CodeScores(
        lines=len(expected),
        in_blocks=_share(sum((Counter(expected) & in_blocks).values()), len(expected)),
        anywhere=_share(sum((Counter(expected) & anywhere).values()), len(expected)),
    )


# Headings ---------------------------------------------------------------------------


def headings(markdown: str) -> list[str]:
    masked = mask_code(markdown)
    found = [m.group(1) for m in _HEADING.finditer(masked)]
    found += [m.group(1) for m in _HTML_HEADING.finditer(masked)]
    return [key for key in (alnum(_TAG.sub(" ", h)) for h in found) if key]


def heading_scores(truth: str, output: str) -> HeadingScores:
    expected = Counter(headings(truth))
    total = sum(expected.values())
    found = sum((expected & Counter(headings(output))).values())
    return HeadingScores(total=total, found=found, recall=_share(found, total))


# Tokens -----------------------------------------------------------------------------


def token_scores(truth: str, output: str, tokenizer: Tokenizer) -> TokenScores:
    expected, got = tokenizer.count(truth), tokenizer.count(output)
    return TokenScores(
        tokenizer=tokenizer.id,
        method=str(tokenizer.method),
        truth=expected,
        output=got,
        ratio=round(got / expected, 4) if expected else None,
    )
