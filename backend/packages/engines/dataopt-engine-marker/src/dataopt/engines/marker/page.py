"""HTML pages for Marker: the SDK's cleaned copy, drawn into a PDF by the adapter.

Marker's own ``HTMLProvider`` also draws a page with WeasyPrint, but reads every file as UTF-8,
blocks the images next to the page and draws its menus, and code loses lines on the way. The
adapter draws the cleaned copy (``dataopt.engine_sdk.webpage_copy``) instead, with Marker's
font, and Marker's PDF pipeline reads that. Marks stand for code and formulas, whose content
is put back afterwards. Nothing is fetched.

The drawn PDF's pages are not the source's: every block belongs to the one unit of the page,
without a box.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dataopt.engine_sdk import EngineError, ErrorCode
from dataopt.engine_sdk.webpage_copy import CleanedCopy, cleaned_copy
from dataopt.engines.marker import presentation

# Marker reads its own font reliably; from a system's monospace font it lost underscores.
# Indents make it read terms and definitions, or quotes, as columns, in the wrong order. A
# dash is a bullet in Markdown too.
_CSS = """
@page { size: A4; margin: 2cm; }
body { font-size: 10pt; }
* { hyphens: none; }
p, div, li, dd { overflow-wrap: break-word; }
dl, dt, dd, figure, blockquote { margin-left: 0; margin-right: 0; }
dt, dd { margin-bottom: 6pt; }
ul { list-style-type: "- "; }
img { max-width: 100%; max-height: 22cm; object-fit: contain; }
table { width: 100%; border-collapse: collapse; }
tr { break-inside: avoid; }
td, th { border: 0.75pt solid #000; padding: 4pt; text-align: left; }
code, kbd, samp, tt, pre { font-family: inherit; }
"""


SKIPPED_PROCESSORS = frozenset(
    {
        "FootnoteProcessor",
        "IgnoreTextProcessor",
        "LineNumbersProcessor",
        "MarginaliaProcessor",
        "PageHeaderProcessor",
    }
)
"""Steps of Marker that move or drop what a printed page has around its text: page headers and
footers, repeated lines, line numbers, margin notes. A page drawn here has none, but its first
and last paragraphs, and marks, which look alike, were taken for them."""


def furniture_to_text(document: Any) -> None:
    """Make what Marker's layout model took for page headers and footers ordinary text."""
    from marker.schema import BlockTypes
    from marker.schema.registry import get_block_class

    text = get_block_class(BlockTypes.Text)
    for page in document.pages:
        for block in page.structure_blocks(document):
            if block.block_type in (BlockTypes.PageHeader, BlockTypes.PageFooter):
                new = text(
                    polygon=block.polygon,
                    page_id=block.page_id,
                    structure=block.structure,
                    text_extraction_method=block.text_extraction_method,
                    source="heuristics",
                    top_k=block.top_k,
                    metadata=block.metadata,
                )
                page.replace_block(block, new)


_WRITTEN_TAGS = frozenset({"br", "math", "span", "sub", "sup", "u"})
"""Tags Marker writes itself, so one of these in its Markdown may not be the page's text."""


@dataclass(frozen=True)
class DrawnPage:
    copy: CleanedCopy
    tag_names: frozenset[str]
    """What stands after a ``<`` in the page's text (``Vec`` in ``<Vec>``)."""

    def restore(self, markdown: str) -> str:
        """The Markdown with code and formulas in place of their marks, and with ``<Vec>`` from
        the page's text escaped: Marker writes it as it is, and Markdown takes it for a tag."""
        if self.tag_names:
            names = "|".join(map(re.escape, sorted(self.tag_names)))
            markdown = re.sub(rf"<(?=/?(?:{names})(?![\w-]))", "&lt;", markdown)
        return self.copy.marks.restore(markdown)


def text_tag_names(markup: str) -> frozenset[str]:
    """The names that follow an escaped ``<`` in the copy."""
    names = frozenset(re.findall(r"&lt;/?([A-Za-z][\w-]*)", markup))
    return frozenset(name for name in names if name.lower() not in _WRITTEN_TAGS)


class TooManyPages(Exception):
    """The drawn page is longer than Marker should read."""

    def __init__(self, pages: int, limit: int) -> None:
        super().__init__(f"{pages} pages (limit {limit})")
        self.pages = pages
        self.limit = limit


def draw_page(source: Path, target: Path, *, images: bool, max_pages: int) -> DrawnPage:
    """Write the page's content to ``target`` as a PDF.

    Raises ``TooManyPages`` before any model runs when it takes more than ``max_pages``."""
    weasyprint = presentation.load_weasyprint()
    from marker.providers.pdf import PdfProvider
    from marker.providers.utils import safe_weasyprint_url_fetcher

    try:
        with cleaned_copy(source, target.parent, images=images, marks="all") as page:
            markup = page.path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {exc}") from exc
    except OSError as exc:
        raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable page: {exc}") from exc
    document = weasyprint.HTML(string=markup, url_fetcher=safe_weasyprint_url_fetcher).render(
        stylesheets=[weasyprint.CSS(string=_CSS), PdfProvider.get_font_css()]
    )
    if len(document.pages) > max_pages:
        raise TooManyPages(len(document.pages), max_pages)
    document.write_pdf(target)
    return DrawnPage(page, text_tag_names(markup))
