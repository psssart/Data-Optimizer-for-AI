"""Reading LaTeX math in Markdown: where it is, what it prints, whether it is well formed.

This is not a TeX engine. It knows enough to say which letters and digits a formula
prints and to find structural errors that keep it from rendering; anything it does not
know is passed over, never guessed.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

MATH = re.compile(
    r"\$\$.+?\$\$|\$[^$\n]+\$"
    r"|(?<!\w)\\\[(?!\s*(?:\d+\s*)?\\\])(?:(?!\]\().)+?\\\]|\\\(.+?\\\)",
    re.DOTALL,
)
"""Math in Markdown: ``$$…$$``, ``$…$`` (one line), ``\\[…\\]`` and ``\\(…\\)``. Escaped
brackets of ordinary text are not math: ``string\\[\\]``, a reference ``\\[18\\]``, link text."""

FENCE_START = r"^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)*"
"""What may stand before a code fence: indentation and the markers of list items."""
_CODE = re.compile(
    FENCE_START
    + r"(?P<fence>`{3,}(?=[^`\n]*\n)|~{3,})[^\n]*\n(?P<block>.*?)^[ \t]*(?P=fence)[ \t]*$"
    r"|(?<![`\\])(?P<ticks>`+)(?!`)(?P<span>[^\n]+?)(?<!`)(?P=ticks)(?!`)",
    re.DOTALL | re.MULTILINE,
)
_CODE_MARKS = 0xF0000
"""A plane of private characters: the n-th stands for the n-th piece of code."""
_MAX_CODE_MARKS = 0xFFFD
_DELIMITERS = re.compile(r"^(\$\$|\$|\\\[|\\\()|(\$\$|\$|\\\]|\\\))$")
_TOKEN = re.compile(r"\\(?:[A-Za-z]+|.)|.", re.DOTALL)


def _words(text: str) -> list[str]:
    return text.split()


GREEK = {
    name: unicodedata.lookup(
        f"GREEK {'CAPITAL' if name[0].isupper() else 'SMALL'} LETTER "
        + name.upper().replace("LAMBDA", "LAMDA")
    )
    for name in _words(
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron "
        "pi rho sigma tau upsilon phi chi psi omega "
        "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega"
    )
}
GREEK |= {
    "varepsilon": "ε",
    "vartheta": "θ",
    "varpi": "π",
    "varrho": "\u03c1",
    "varsigma": "ς",
    "varphi": "φ",
    "ell": "l",
}

FUNCTIONS = frozenset(
    _words(
        "arccos arcsin arctan arg cos cosh cot coth csc deg det dim exp gcd hom inf ker lg lim "
        "liminf limsup ln log max min mod bmod pmod Pr sec sin sinh sup tan tanh"
    )
)
"""Commands that print their own name (``\\log`` prints ``log``)."""

BIG_OPERATORS = {
    "sum": "PX",
    "prod": "QY",
    "coprod": "`a",
    "int": "RZ",
    "oint": "HI",
    "bigcup": "S[",
    "bigcap": "T\\",
    "sqrt": "pqrstu",
}
"""Computer Modern's extension font puts these glyphs at letter codes, so a text layer
may show ``∑`` as ``X`` and ``√`` as ``p``: such letters are allowed, not compared."""

_SKIP_ARGUMENT = frozenset(
    _words(
        "begin end label ref eqref color textcolor hspace vspace hskip vskip kern rule phantom "
        "hphantom vphantom"
    )
)
"""Commands whose first argument is not printed (an environment name, a colour, a
length…)."""


@dataclass(frozen=True)
class MathSpan:
    start: int
    end: int
    source: str
    """The math with its delimiters."""
    display: bool

    @property
    def body(self) -> str:
        return _DELIMITERS.sub("", self.source.strip())


def mask_code(markdown: str) -> str:
    """``markdown`` with code spans and fenced code blanked out, keeping every offset and
    line break."""
    return _CODE.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), markdown)


def outside_code(markdown: str, transform: Callable[[str], str]) -> str:
    """``transform`` of the Markdown with its code left alone: in code, ``<table>``, ``&amp;``
    or ``$x`` are text, not a tag, an entity or math. Fences and backticks are dropped."""
    pieces: list[str] = []

    def hide(match: re.Match[str]) -> str:
        if len(pieces) == _MAX_CODE_MARKS:
            return match.group()
        block = match.group("block")
        pieces.append(match.group("span") if block is None else f"\n{block}")
        return chr(_CODE_MARKS + len(pieces) - 1)

    text = transform(_CODE.sub(hide, markdown))
    if not pieces:
        return text
    marks = re.compile(f"[{chr(_CODE_MARKS)}-{chr(_CODE_MARKS + len(pieces) - 1)}]")
    return marks.sub(lambda m: pieces[ord(m.group()) - _CODE_MARKS], text)


def math_spans(markdown: str) -> list[MathSpan]:
    """Math in ``markdown``, outside code spans and fenced code."""
    masked = mask_code(markdown)
    spans: list[MathSpan] = []
    for match in MATH.finditer(masked):
        source = markdown[match.start() : match.end()]
        display = source.startswith(("$$", "\\["))
        spans.append(MathSpan(match.start(), match.end(), source, display))
    return spans


@dataclass(frozen=True)
class Symbols:
    printed: list[str]
    """Letters (Latin and Greek) and digits the formula prints, in source order."""
    stand_ins: Counter[str]
    """Letters a text layer may show for its big operators (``BIG_OPERATORS``)."""


def symbols(latex: str) -> Symbols:
    printed: list[str] = []
    stand_ins: Counter[str] = Counter()
    tokens = _TOKEN.findall(latex)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.startswith("\\") and len(token) > 1 and token[1].isalpha():
            name = token[1:]
            if name in GREEK:
                printed.append(GREEK[name])
            elif name in FUNCTIONS:
                printed.extend("mod" if name in {"bmod", "pmod"} else name)
            elif name in BIG_OPERATORS:
                stand_ins.update(BIG_OPERATORS[name])
            if name in _SKIP_ARGUMENT:
                index = _skip_group(tokens, index)
                if name == "begin" and _peek_group(tokens, index):
                    # ``\begin{array}{cc}``: the column spec is not printed either.
                    index = _skip_group(tokens, index)
            continue
        if len(token) == 1:
            char = unicodedata.normalize("NFKC", token)
            printed.extend(c for c in char if c.isalnum())
    return Symbols(printed, stand_ins)


def _skip_group(tokens: list[str], index: int) -> int:
    """Skip spaces and one ``{…}`` group (or one token) starting at ``index``."""
    while index < len(tokens) and tokens[index].isspace():
        index += 1
    if index >= len(tokens):
        return index
    if tokens[index] != "{":
        return index + 1
    depth = 0
    while index < len(tokens):
        if tokens[index] == "{":
            depth += 1
        elif tokens[index] == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return index


def _peek_group(tokens: list[str], index: int) -> bool:
    """Is the next non-space token a ``{`` (an argument), not the environment's content?"""
    while index < len(tokens) and tokens[index].isspace():
        index += 1
    return index < len(tokens) and tokens[index] == "{" and _looks_like_spec(tokens, index)


def _looks_like_spec(tokens: list[str], index: int) -> bool:
    end = _skip_group(tokens, index)
    spec = "".join(tokens[index + 1 : end - 1])
    return bool(spec) and all(c in "lcrp|{}0123456789.@ *" for c in spec)


def problems(latex: str) -> list[str]:
    """Structural errors that keep ``latex`` (the math body) from rendering."""
    found: list[str] = []
    if not latex.strip():
        return ["the formula is empty"]
    depth = 0
    lefts: list[int] = []
    environments: list[str] = []
    tokens = _TOKEN.findall(latex)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token == "{":
            depth += 1
        elif token == "}":
            if depth == 0:
                found.append("a } closes a group that was never opened")
            else:
                if lefts and lefts[-1] == depth:
                    found.append("a group closes before its \\left is matched by \\right")
                    lefts.pop()
                depth -= 1
        elif token == "\\left":
            lefts.append(depth)
        elif token == "\\right":
            if not lefts or lefts[-1] != depth:
                found.append("\\right has no matching \\left")
            else:
                lefts.pop()
        elif token in {"\\begin", "\\end"}:
            end = _skip_group(tokens, index)
            name = "".join(tokens[index:end]).strip().strip("{}").strip()
            index = end
            if token == "\\begin":
                environments.append(name)
            elif not environments:
                found.append(f"\\end{{{name}}} has no \\begin")
            elif environments[-1] != name:
                found.append(f"\\begin{{{environments.pop()}}} is closed by \\end{{{name}}}")
            else:
                environments.pop()
    if depth > 0:
        found.append(f"{depth} {{ {'is' if depth == 1 else 'are'} never closed")
    if lefts:
        found.append(f"{len(lefts)} \\left without \\right")
    found.extend(f"\\begin{{{name}}} has no \\end" for name in environments)
    return list(dict.fromkeys(found))
