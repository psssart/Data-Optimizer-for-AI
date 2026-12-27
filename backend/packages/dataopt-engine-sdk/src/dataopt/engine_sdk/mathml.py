"""MathML formulas as LaTeX.

Pages and books often have a formula only as MathML, without its TeX. ``to_tex`` writes it as
LaTeX, for engines that would run its characters together (``2/15`` becomes ``215``). Characters
stay as they are in the source (``≤``, ``∑``, Greek letters): renderers read them, and nothing is
guessed. What is not known is written as its content. Only the structure is translated, not
spacing or sizes. The rules are in docs/formats/html.md.
"""

from __future__ import annotations

import re

from dataopt.engine_sdk.webpage import NOT_SHOWN, Element, fence, tags, wide_space

_FUNCTIONS = tags(
    "arccos arcsin arctan arg cos cosh cot coth csc deg det dim exp gcd hom inf ker lg lim "
    "liminf limsup ln log max min Pr sec sin sinh sup tan tanh"
)
_TEXT_ESCAPES = {
    "\\": "\\textbackslash{}",
    "{": "\\{",
    "}": "\\}",
    "$": "\\textdollar{}",  # "\$" would end the math for a simple reader
    "%": "\\%",
    "&": "\\&",
    "#": "\\#",
    "_": "\\_",
    "^": "\\textasciicircum{}",
    "~": "\\textasciitilde{}",
}
_MATH_ESCAPES = {
    **_TEXT_ESCAPES,
    "\\": "\\backslash",
    "$": "\\text{\\textdollar}",
    "^": "\\wedge",
    "~": "\\sim",
    "\u2212": "-",
    "\u2032": "\\prime",
    "\u2033": "\\prime\\prime",
    "\u2016": "\\|",
    "\xa0": "\\ ",
    # Function application and invisible operators: nothing to see.
    **dict.fromkeys("\u200b\u2061\u2062\u2063\u2064", ""),
}
_VARIANTS = {
    "normal": "\\mathrm",
    "bold": "\\mathbf",
    "bold-italic": "\\boldsymbol",
    "double-struck": "\\mathbb",
    "script": "\\mathcal",
    "fraktur": "\\mathfrak",
    "sans-serif": "\\mathsf",
    "monospace": "\\mathtt",
}
_OVER = {
    **dict.fromkeys("^\u02c6\u0302", "\\hat"),
    **dict.fromkeys("~\u02dc\u0303", "\\tilde"),
    **dict.fromkeys("\xaf\u203e\u0304\u0305\u2013_-\u2015\u2212", "\\overline"),
    **dict.fromkeys("\u2192\u20d7", "\\vec"),
    **dict.fromkeys("\u02d9\u0307.", "\\dot"),
    **dict.fromkeys("\xa8\u0308", "\\ddot"),
    "\u23de": "\\overbrace",
}
_WIDE_OVER = {"\\hat": "\\widehat", "\\tilde": "\\widetilde", "\\vec": "\\overrightarrow"}
_UNDER = {
    **dict.fromkeys("_\u0332\xaf\u203e\u2013-\u2015\u2212", "\\underline"),
    "\u23df": "\\underbrace",
}
_BIG_OPERATORS = frozenset("∑∏∐∫∬∭∮⋂⋃⋀⋁⨁⨂⨀⨄⨆")  # noqa: RUF001
_SCRIPTED = frozenset({"msub", "msup", "msubsup"})
_COMMAND_END = re.compile(r"\\[A-Za-z]+$")
_SINGLE = re.compile(r"\\[A-Za-z]+|\d+|[^\\{}\s]")
"""One symbol or number, which needs no braces under a script."""


def to_tex(math: Element) -> str | None:
    """The formula in LaTeX on one line, without delimiters; ``None`` when it is empty or
    nested too deep."""
    try:
        return _trimmed(_row(math)).strip() or None
    except RecursionError:
        return None


def _parts(element: Element) -> list[Element]:
    return [
        child
        for child in element.children
        if isinstance(child, Element) and child.tag not in NOT_SHOWN
    ]


def _row(element: Element) -> str:
    return _join([_node(child) for child in _parts(element)])


def _join(parts: list[str]) -> str:
    """The parts in a row, with a space where a command would run into a letter."""
    text = ""
    for part in parts:
        if part[:1].isalpha() and _COMMAND_END.search(text):
            text += " "
        text += part
    return text


def _node(element: Element) -> str:
    tag = element.tag
    if tag in ("mi", "mn", "mo", "mtext", "ms"):
        return _token(element)
    if tag == "mspace":
        return "\\quad " if wide_space(element) else ""
    if tag in ("mphantom", "none"):
        return ""
    if tag in ("mtable", "mfenced", "menclose", "msqrt", "mmultiscripts"):
        return _CONTAINERS[tag](element)
    parts = _parts(element)
    if tag == "maction":
        return _node(parts[0]) if parts else ""
    if tag == "mfrac" and len(parts) == 2:
        over, under = map(_node, parts)
        if re.fullmatch(r"0+(\.0+)?\s*[a-z%]*", element.attrs.get("linethickness", "")):
            return f"{{{over} \\atop {under}}}"
        return f"\\frac{{{over}}}{{{under}}}"
    if tag == "mroot" and len(parts) == 2:
        return f"\\sqrt[{_node(parts[1])}]{{{_node(parts[0])}}}"
    if tag in _SCRIPTED and len(parts) == (3 if tag == "msubsup" else 2):
        scripts = [_node(part) for part in parts[1:]]
        below = scripts[0] if tag != "msup" else ""
        above = scripts[-1] if tag != "msub" else ""
        return _scripts(_base(parts[0]), below, above)
    if tag in ("munder", "mover") and len(parts) == 2:
        return _stacked(parts[0], *((parts[1], None) if tag == "munder" else (None, parts[1])))
    if tag == "munderover" and len(parts) == 3:
        return _stacked(*parts)
    return _row(element)


def _token(element: Element) -> str:
    text = re.sub(r"[ \t\n]+", " ", element.text()).strip(" ")
    if not text:
        return ""
    if element.tag in ("mtext", "ms"):
        if element.tag == "ms":
            text = f'"{text}"'
        text = "".join(_TEXT_ESCAPES.get(ch, ch) for ch in text.replace("\xa0", " "))
        return f"\\text{{{text}}}"
    if element.tag == "mn":
        return _escaped(text).replace(",", "{,}")
    if text in _FUNCTIONS:
        return f"\\{text}"
    escaped = _escaped(text)
    variant = _VARIANTS.get(element.attrs.get("mathvariant", ""))
    if element.tag == "mi" and variant:
        return f"{variant}{{{escaped}}}"
    if len(text) > 1 and text.replace(" ", "").isalpha():
        return f"\\mathrm{{{escaped}}}"
    return escaped


def _escaped(text: str) -> str:
    return _join([_MATH_ESCAPES.get(ch, ch) for ch in text])


def _base(element: Element) -> str:
    text = _node(element)
    return text if _SINGLE.fullmatch(text) or not text else f"{{{text}}}"


def _scripts(base: str, below: str, above: str) -> str:
    return (base or "{}") + (f"_{{{below}}}" if below else "") + (f"^{{{above}}}" if above else "")


def _stacked(base: Element, under: Element | None, over: Element | None) -> str:
    """Something set under or over: the limits of an operator, an accent, or just that."""
    text = _node(base)
    if text in _BIG_OPERATORS or (text.startswith("\\") and text[1:] in _FUNCTIONS):
        return _scripts(text, _node(under) if under else "", _node(over) if over else "")
    if over is not None:
        accent = _OVER.get(over.text().strip())
        if accent and not _SINGLE.fullmatch(text):
            accent = _WIDE_OVER.get(accent, accent)
        text = f"{accent}{{{text}}}" if accent else f"\\overset{{{_node(over)}}}{{{text}}}"
    if under is not None:
        accent = _UNDER.get(under.text().strip())
        text = f"{accent}{{{text}}}" if accent else f"\\underset{{{_node(under)}}}{{{text}}}"
    return text


def _trimmed(text: str) -> str:
    """Without spaces at the ends."""
    return re.sub(r"^(?:\\quad\s+)+|(?:\\quad\s+)+$", "", text)


def _table(element: Element) -> str:
    rows = []
    for row in _parts(element):
        cells = [_trimmed(_row(c) if c.tag == "mtd" else _node(c)) for c in _parts(row)]
        while cells and not cells[-1]:
            cells.pop()  # columns that only space the formula out
        rows.append(" & ".join(cells))
    # With a space, as a simple reader takes "\\x" for a command.
    return "\\begin{matrix}" + " \\\\ ".join(rows) + "\\end{matrix}"


def _fenced(element: Element) -> str:
    opening, closing, separators = fence(element)
    parts = [_node(part) for part in _parts(element)]
    text = parts[0] if parts else ""
    for index, part in enumerate(parts[1:]):
        separator = separators[min(index, len(separators) - 1)] if separators else ""
        text = _join([text, _escaped(separator), " " if separator else "", part])
    return _join([_escaped(opening), text, _escaped(closing)])


def _enclosed(element: Element) -> str:
    notation = element.attrs.get("notation", "").split()
    if "box" in notation:
        return f"\\boxed{{{_row(element)}}}"
    if "updiagonalstrike" in notation or "downdiagonalstrike" in notation:
        return f"\\cancel{{{_row(element)}}}"
    return _row(element)


def _root(element: Element) -> str:
    return f"\\sqrt{{{_row(element)}}}"


def _multiscripts(element: Element) -> str:
    """A base, then pairs of scripts (below, above); those after ``mprescripts`` go before it."""
    base, *rest = _parts(element) or [Element("mrow")]
    before: list[str] = []
    after: list[str] = []
    side = after
    for part in rest:
        if part.tag == "mprescripts":
            side = before
        else:
            side.append(_node(part))

    def pairs(scripts: list[str], start: str) -> str:
        scripts = [*scripts, ""] if len(scripts) % 2 else scripts
        text = start
        for index in range(0, len(scripts), 2):
            text = _scripts(text if index == 0 else text + "{}", *scripts[index : index + 2])
        return text

    return (pairs(before, "{}") if any(before) else "") + pairs(after, _base(base))


_CONTAINERS = {
    "mtable": _table,
    "mfenced": _fenced,
    "menclose": _enclosed,
    "msqrt": _root,
    "mmultiscripts": _multiscripts,
}
