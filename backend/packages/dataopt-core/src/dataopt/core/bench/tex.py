"""Ground-truth Markdown → LaTeX, for the benchmark documents.

A benchmark document is written once, as the Markdown a perfect conversion would give;
this module typesets it. It accepts a small subset of Markdown and refuses everything
else, so the PDF never shows something the ground truth does not say:

- headings ``#``, ``##``, ``###``; paragraphs; ``**bold**`` and ``*italic*``;
- inline math ``$…$`` and display math ``$$…$$`` (passed to LaTeX unchanged);
- inline code and fenced code blocks (set verbatim);
- pipe tables with ``---``, ``:--``, ``--:`` or ``:-:`` alignment (any number of dashes);
- lists (``- `` or ``1. ``, one level);
- ``<!-- newpage -->`` to start a new page (not part of the text).

Text is escaped so that it prints as written: straight quotes stay straight, ``--`` stays
two hyphens, ``,,`` two commas. Paragraphs with Cyrillic letters are set in Russian
when the layout loads it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NEWPAGE = "<!-- newpage -->"

_HEADING = re.compile(r"^(#{1,3}) (\S.*)$")
_FENCE = re.compile(r"^(`{3,})([A-Za-z0-9_+-]*)$")
_BULLET = re.compile(r"^- (\S.*)$")
_NUMBERED = re.compile(r"^(\d+)\. (\S.*)$")
_DELIMITER_CELL = re.compile(r"^:?-+:?$")
_INLINE = re.compile(
    r"(?P<math>\$[^$\n]+\$)|(?P<code>`[^`\n]+`)|\*\*(?P<bold>[^*\n]+)\*\*|\*(?P<italic>[^*\s][^*\n]*)\*"
)
_UNSUPPORTED = re.compile(r"\]\(|<[A-Za-z/!]")
"""Links, images and HTML: not typeset."""
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")

_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "#": r"\#",
    "_": r"\_",
    "%": r"\%",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "`": r"\textasciigrave{}",
    "<": r"\textless{}",
    ">": r"\textgreater{}",
    "|": r"\textbar{}",
    '"': r"\textquotedbl{}",
    "'": r"\textquotesingle{}",
}


class SourceError(ValueError):
    """The Markdown uses something the generator does not typeset faithfully."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(f"line {line}: {message}")
        self.line = line


@dataclass(frozen=True)
class Layout:
    columns: int = 1
    """Text columns (``multicol``) for the whole document."""
    font_size: int = 11
    russian: bool = False
    """Load Cyrillic fonts and Russian hyphenation (paragraphs with Cyrillic use them)."""


def escape(text: str) -> str:
    """``text`` as LaTeX that prints it character for character."""
    out: list[str] = []
    for index, char in enumerate(text):
        if char in _ESCAPES:
            out.append(_ESCAPES[char])
        elif char in "-," and text[index + 1 : index + 2] == char:
            out.append(char + "{}")  # no dash or low-quote ligature
        else:
            out.append(char)
    return "".join(out)


def inline(text: str) -> str:
    """One line or paragraph of Markdown text as LaTeX."""
    parts: list[str] = []
    position = 0
    for match in _INLINE.finditer(text):
        parts.append(escape(text[position : match.start()]))
        if match.group("math"):
            parts.append(match.group("math"))
        elif match.group("code"):
            parts.append(r"\texttt{" + escape(match.group("code")[1:-1]) + "}")
        elif match.group("bold"):
            parts.append(r"\textbf{" + inline(match.group("bold")) + "}")
        else:
            parts.append(r"\emph{" + inline(match.group("italic")) + "}")
        position = match.end()
    parts.append(escape(text[position:]))
    return "".join(parts)


def to_latex(markdown: str, layout: Layout) -> str:
    """The complete LaTeX document for ``markdown``. Raises ``SourceError``."""
    blocks = _blocks(markdown.split("\n"), layout)
    body = "\n".join(blocks)
    if layout.columns > 1:
        # A leading title spans the columns, as in a journal.
        title = blocks[0] if blocks and blocks[0].startswith("\\section*") else ""
        columns = "\n".join(blocks[1:] if title else blocks)
        body = f"{title}\\begin{{multicols}}{{{layout.columns}}}\n{columns}\n\\end{{multicols}}"
    return _preamble(layout) + "\\begin{document}\n" + body + "\n\\end{document}\n"


def _preamble(layout: Layout) -> str:
    lines = [
        f"\\documentclass[{layout.font_size}pt]{{article}}",
        "% Deterministic output: no dates, no file names, no random trailer id.",
        r"\pdfinfoomitdate=1",
        r"\pdftrailerid{}",
        r"\pdfsuppressptexinfo=-1",
        "% A text layer with real characters for ligatures and accented letters.",
        r"\input{glyphtounicode}",
        r"\pdfgentounicode=1",
        r"\usepackage[T2A,T1]{fontenc}" if layout.russian else r"\usepackage[T1]{fontenc}",
        r"\usepackage[utf8]{inputenc}",
    ]
    if layout.russian:
        lines.append(r"\usepackage[russian,english]{babel}")
    lines += [
        r"\usepackage[a4paper,margin=2.2cm]{geometry}",
        r"\usepackage{amsmath,amssymb}",
        "% Straight quotes in code, as typed (what the upquote package does).",
        r"\makeatletter",
        r"\begingroup\catcode`\'=\active\catcode`\`=\active",
        r"\gdef\dataopt@upquote{\let`\textasciigrave\let'\textquotesingle}",
        r"\endgroup",
        r"\g@addto@macro\@noligs{\dataopt@upquote}",
        r"\makeatother",
    ]
    if layout.columns > 1:
        lines += [r"\usepackage{multicol}", r"\setlength{\columnsep}{0.7cm}"]
    lines += [
        r"\setlength{\parindent}{0pt}",
        r"\setlength{\parskip}{0.6em plus 0.2em}",
        r"\setlength{\emergencystretch}{3em}",
        r"\pagestyle{plain}",
    ]
    return "\n".join(lines) + "\n"


def _blocks(lines: list[str], layout: Layout) -> list[str]:
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        number = index + 1
        if not line:
            index += 1
            continue
        if line == NEWPAGE:
            out.append("\\newpage\n")
            index += 1
            continue
        if heading := _HEADING.match(line):
            command = ("section", "subsection", "subsubsection")[len(heading.group(1)) - 1]
            out.append(f"\\{command}*{{{_paragraph(heading.group(2), layout, number)}}}\n")
            index += 1
            continue
        if fence := _FENCE.match(line):
            index = _code(lines, index, fence.group(1), out)
            continue
        if line.startswith("$$"):
            index = _display(lines, index, out)
            continue
        if line.startswith("|"):
            index = _table(lines, index, layout, out)
            continue
        if _BULLET.match(line) or _NUMBERED.match(line):
            index = _list(lines, index, layout, out)
            continue
        start = index
        paragraph: list[str] = []
        while index < len(lines) and lines[index].strip() and not _starts_block(lines[index]):
            paragraph.append(lines[index].rstrip())
            index += 1
        out.append(_paragraph(" ".join(paragraph), layout, start + 1) + "\n")
    return out


def _starts_block(line: str) -> bool:
    return bool(
        line == NEWPAGE
        or _HEADING.match(line)
        or _FENCE.match(line)
        or line.startswith(("$$", "|"))
        or _BULLET.match(line)
        or _NUMBERED.match(line)
    )


def _paragraph(text: str, layout: Layout, number: int) -> str:
    if _UNSUPPORTED.search(text) or text.startswith((">", "* ", "+ ")):
        raise SourceError(number, f"unsupported Markdown in {text[:60]!r}")
    if text.count("$") % 2 or text.count("`") % 2:
        raise SourceError(number, "unbalanced $ or ` in a paragraph")
    latex = inline(text)
    if _CYRILLIC.search(text):
        if not layout.russian:
            raise SourceError(number, "Cyrillic text needs `russian = true` in the corpus")
        latex = f"\\foreignlanguage{{russian}}{{{latex}}}"
    return latex


def _code(lines: list[str], index: int, fence: str, out: list[str]) -> int:
    start = index
    index += 1
    body: list[str] = []
    while index < len(lines) and lines[index].rstrip() != fence:
        if "\\end{verbatim}" in lines[index]:
            raise SourceError(index + 1, "code must not contain \\end{verbatim}")
        if "\t" in lines[index]:
            raise SourceError(index + 1, "use spaces, not tabs, in code")
        body.append(lines[index].rstrip())
        index += 1
    if index >= len(lines):
        raise SourceError(start + 1, "code block is not closed")
    out.append("\\begin{verbatim}\n" + "\n".join(body) + "\n\\end{verbatim}\n")
    return index + 1


def _display(lines: list[str], index: int, out: list[str]) -> int:
    start = index
    text = lines[index].strip()
    body = [text[2:]]
    if not (len(text) > 4 and text.endswith("$$")):
        index += 1
        while index < len(lines) and not lines[index].rstrip().endswith("$$"):
            body.append(lines[index].rstrip())
            index += 1
        if index >= len(lines):
            raise SourceError(start + 1, "display math is not closed")
        body.append(lines[index].rstrip())
    latex = "\n".join(body).strip()
    latex = latex[:-2].strip() if latex.endswith("$$") else latex
    if not latex or "$" in latex:
        raise SourceError(start + 1, "display math must be one $$…$$ block")
    out.append("\\[\n" + latex + "\n\\]\n")
    return index + 1


def _row(line: str) -> list[str]:
    line = line.strip()
    if not (line.startswith("|") and line.endswith("|")):
        raise SourceError(0, "table rows start and end with |")
    return [cell.strip() for cell in line[1:-1].split("|")]


def _table(lines: list[str], index: int, layout: Layout, out: list[str]) -> int:
    start = index
    rows: list[list[str]] = []
    while index < len(lines) and lines[index].startswith("|"):
        try:
            rows.append(_row(lines[index]))
        except SourceError:
            raise SourceError(index + 1, "table rows start and end with |") from None
        index += 1
    if len(rows) < 3 or not all(_DELIMITER_CELL.match(c) for c in rows[1]):
        raise SourceError(start + 1, "a table needs a header, a delimiter row and a body")
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise SourceError(start + 1, "every table row needs the same number of cells")
    spec = "".join(
        "c" if c.startswith(":") and c.endswith(":") else "r" if c.endswith(":") else "l"
        for c in rows[1]
    )
    body = [rows[0], *rows[2:]]
    cells = [[_paragraph(cell, layout, start + 1) for cell in row] for row in body]
    tex = [f"\\begin{{tabular}}{{{spec}}}", "\\hline", " & ".join(cells[0]) + " \\\\", "\\hline"]
    tex += [" & ".join(row) + " \\\\" for row in cells[1:]]
    tex += ["\\hline", "\\end{tabular}"]
    out.append("\\begin{center}\n" + "\n".join(tex) + "\n\\end{center}\n")
    return index


def _list(lines: list[str], index: int, layout: Layout, out: list[str]) -> int:
    numbered = bool(_NUMBERED.match(lines[index]))
    pattern = _NUMBERED if numbered else _BULLET
    items: list[str] = []
    expected = 1
    while index < len(lines) and (match := pattern.match(lines[index].rstrip())):
        if numbered and int(match.group(1)) != expected:
            raise SourceError(index + 1, "number the list 1., 2., 3., …")
        expected += 1
        text = match.group(match.lastindex or 1)
        items.append("\\item " + _paragraph(text, layout, index + 1))
        index += 1
    environment = "enumerate" if numbered else "itemize"
    out.append(f"\\begin{{{environment}}}\n" + "\n".join(items) + f"\n\\end{{{environment}}}\n")
    return index
