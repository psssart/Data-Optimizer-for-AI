"""Inspection and baseline text of HTML pages (.html, .htm, .xhtml).

The page is read with ``dataopt.engine_sdk.webpage`` (standard library only): no script runs
and nothing is fetched. A page has no stored pages, so it is one unit
(``PageUnit.DOCUMENT``, page 1).

The baseline is the text browsers show, in reading order: a line per block or ``<br>``, a line
per table row (cells separated by tabs), preformatted text with its spaces. The lines of
preformatted text are monospace, so code can be checked.

What is not the page's content is left out and counted (``DocumentProperties.html``): menus,
sidebars, page headers and footers, and hidden text. A page that has almost no text but runs
scripts is flagged, because a browser may build its content (``HtmlInfo.script_built``).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    BaselineSource,
    DocumentProperties,
    HtmlInfo,
    InspectionResult,
    InspectionStatus,
    PageInfo,
    failed_inspection,
)
from dataopt.core.ooxml import Line, page_text, text_layer
from dataopt.engine_sdk import webpage

MAX_BYTES = 64 * 1024 * 1024
"""Larger files are refused: they are no page a person reads."""
SCRIPT_BUILT_MAX_CHARS = 200
"""A page with scripts and fewer characters of text may be built by them."""
_METADATA = {
    "author": "Author",
    "description": "Subject",
    "keywords": "Keywords",
    "generator": "Creator",
}
"""``<meta name>`` by the key PDFs use."""


def inspect_html(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Read properties and, optionally, the baseline text of an HTML page.

    ``min_chars_per_page`` and ``password`` do not apply: the text is exact and a page can't
    be encrypted.
    """
    del min_chars_per_page, password
    try:
        size = path.stat().st_size
        if size > MAX_BYTES:
            return failed_inspection(
                InspectionStatus.INVALID,
                f"The page is larger than {MAX_BYTES // 1024**2} MiB.",
                size_bytes=size,
            )
        data = path.read_bytes()
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))
    sha256 = hashlib.sha256(data).hexdigest()

    decoded = webpage.decode(data)
    if "\0" in decoded.text:
        return failed_inspection(
            InspectionStatus.INVALID,
            "Not an HTML page: the file holds binary data.",
            size_bytes=len(data),
            sha256=sha256,
        )
    xml = path.suffix.lower() == ".xhtml" or webpage.is_xml(decoded.text)
    root = webpage.parse(decoded.text, xml=xml)
    webpage.write_out_ruby(root)
    left_out = webpage.mark_left_out(root)
    text = page_text(1, text_lines(webpage.read_blocks(root)))
    char_count = webpage.visible_chars(text.text)

    pages = [
        PageInfo(
            number=1, width_pt=0.0, height_pt=0.0, char_count=char_count, has_text=char_count > 0
        )
    ]
    hidden = left_out.pop(webpage.LeftOut.HIDDEN, 0)
    properties = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=len(data),
        sha256=sha256,
        page_count=1,
        text_layer=text_layer(pages),
        pages=pages,
        metadata=_metadata(root),
        html=HtmlInfo(
            encoding=decoded.encoding,
            encoding_certain=decoded.certain,
            hidden_chars=hidden,
            left_out_chars={kind.value: count for kind, count in left_out.items()},
            script_built=char_count < SCRIPT_BUILT_MAX_CHARS and _runs_scripts(root),
        ),
    )
    return InspectionResult(
        properties=properties,
        baseline_text=[text] if extract_text else None,
        baseline_source=BaselineSource.HTML_TEXT,
    )


def text_lines(blocks: list[webpage.TextBlock]) -> list[Line]:
    """The baseline lines of a page's blocks; those of listings are monospace."""
    lines = []
    for block in blocks:
        code = block.kind is webpage.TextKind.CODE
        lines += [
            Line(line, monospace=code, starts=code and index == 0)
            for index, line in enumerate(block.lines)
        ]
    return lines


def _runs_scripts(root: webpage.Element) -> bool:
    """The page has a script a browser would run, not only data (JSON, templates)."""
    for element in root.elements():
        if element.tag == "script" and (element.attrs.get("src") or element.text().strip()):
            kind = element.attrs.get("type", "").strip().lower()
            if kind in ("", "module") or "javascript" in kind or "ecmascript" in kind:
                return True
    return False


def _metadata(root: webpage.Element) -> dict[str, str]:
    found = {}
    if title := webpage.title(root):
        found["Title"] = title
    for element in root.elements():
        if element.tag == "meta":
            key = _METADATA.get(element.attrs.get("name", "").strip().lower())
            value = " ".join(element.attrs.get("content", "").split())
            if key and value:
                found.setdefault(key, value)
    return found
