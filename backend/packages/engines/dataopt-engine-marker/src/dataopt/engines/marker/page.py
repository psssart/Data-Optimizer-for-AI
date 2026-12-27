"""HTML pages and books for Marker: the SDK's cleaned copy, drawn into a PDF by the adapter.

Marker's own ``HTMLProvider`` also draws a page with WeasyPrint, but reads every file as UTF-8,
blocks the images next to the page and draws its menus, and code loses lines on the way. The
adapter draws the cleaned copy (``dataopt.engine_sdk.webpage_copy``) instead, with Marker's
font, and Marker's PDF pipeline reads that. Marks stand for code and formulas, whose content
is put back afterwards, and for images, whose files the adapter writes: Marker reads a page
with only a picture as a scan. Nothing is fetched.

The drawn PDF's pages are not the source's: every block belongs to the one unit of the page,
without a box.

An EPUB book is drawn the same way, its sections one after the other into one PDF: Marker finds
heading levels by comparing sizes over the whole document. Each section starts a page, so every
page belongs to one section.
"""

from __future__ import annotations

import base64
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import unquote_to_bytes

from dataopt.engine_sdk import ConversionContext, EngineError, EngineWarning, ErrorCode, webpage
from dataopt.engine_sdk.book_copy import BookContent
from dataopt.engine_sdk.webpage_copy import Marks, cleaned_copy, image_warnings
from dataopt.engines.marker import presentation
from dataopt.engines.marker.presentation import PageOrigin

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
                    html=getattr(block, "html", None),  # its text, if it was recognized
                )
                page.replace_block(block, new)


_WRITTEN_TAGS = frozenset({"br", "math", "span", "sub", "sup", "u"})
"""Tags Marker writes itself, so one of these in its Markdown may not be the page's text."""


@dataclass(frozen=True)
class DrawnPage:
    """A web page or a book, drawn."""

    marks: Marks
    warnings: list[EngineWarning]
    """Images that are not in it, and letters that could not be drawn."""
    tag_names: frozenset[str]
    """What stands after a ``<`` in the page's text (``Vec`` in ``<Vec>``)."""
    pages: list[PageOrigin] | None = None
    """The section each drawn page belongs to, for a book."""

    def restore(self, markdown: str, images: Mapping[str, str]) -> str:
        """The Markdown with code, formulas and ``images`` in place of their marks, and with
        ``<Vec>`` from the page's text escaped: Marker writes it as it is, and Markdown takes it
        for a tag."""
        if self.tag_names:
            names = "|".join(map(re.escape, sorted(self.tag_names)))
            markdown = re.sub(rf"<(?=/?(?:{names})(?![\w-]))", "&lt;", markdown)
        return self.marks.restore(markdown, images)


def text_tag_names(markup: str) -> frozenset[str]:
    """The names that follow an escaped ``<`` in the copy."""
    names = frozenset(re.findall(r"&lt;/?([A-Za-z][\w-]*)", markup))
    return frozenset(name for name in names if name.lower() not in _WRITTEN_TAGS)


def write_images(marks: Marks, workdir: Path) -> dict[str, str]:
    """Save the images behind the marks, each content once: the path of each mark's file in
    ``workdir``. The bytes stay as they are, but for formats few programs show."""
    paths: dict[str, str] = {}
    written: dict[str, str] = {}
    for mark, address in marks.images.items():
        if address not in written:
            head, _, content = address.partition(",")
            media_type = head.removeprefix("data:").partition(";")[0].strip().lower()
            data = (
                base64.b64decode(content)
                if head.rstrip().lower().endswith(";base64")
                else unquote_to_bytes(content)
            )
            extension = _EXTENSIONS.get(media_type)
            if extension is None:
                extension, data = "png", _as_png(data)
            path = f"images/picture-{len(written) + 1}.{extension}"
            target = workdir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            written[address] = path
        paths[mark] = written[address]
    return paths


_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}


def _as_png(data: bytes) -> bytes:
    from PIL import Image

    buffer = BytesIO()
    Image.open(BytesIO(data)).convert("RGBA").save(buffer, format="PNG")
    return buffer.getvalue()


class TooManyPages(Exception):
    """The drawn page is longer than Marker should read."""

    def __init__(self, pages: int, limit: int) -> None:
        super().__init__(f"{pages} pages (limit {limit})")
        self.pages = pages
        """For a book, those drawn when the limit was reached."""
        self.limit = limit


class LettersNotDrawn(Exception):
    """So many letters are missing from the drawn page that reading it makes no sense."""

    def __init__(self, share: float, examples: str) -> None:
        super().__init__(f"{share:.0%} of the letters, such as {examples}")
        self.share = share
        self.examples = examples


MAX_LETTERS_LOST = 0.2
"""Above this share of letters missing from the drawn page, it is not read."""


def check_letters(markup_text: Counter[str], pdf: Path) -> list[EngineWarning]:
    """Compare the letters of the drawn PDF with those that went in. A computer without a font
    for a script (often Chinese or Japanese) draws nothing for it, and Marker would read empty
    pages. Raises ``LettersNotDrawn`` when many are missing, warns about fewer."""
    import pypdfium2

    drawn: Counter[str] = Counter()
    document = pypdfium2.PdfDocument(pdf)
    try:
        for page in document:
            drawn.update(letters(page.get_textpage().get_text_range()))
    finally:
        document.close()
    lost = markup_text - drawn
    if not lost:
        return []
    share = lost.total() / markup_text.total()
    examples = ", ".join(letter for letter, _ in lost.most_common(5))
    if share > MAX_LETTERS_LOST:
        raise LettersNotDrawn(share, examples)
    return [
        EngineWarning(
            code="letters_not_drawn",
            message=f"{lost.total():,} of {markup_text.total():,} letters (such as {examples}) "
            "could not be read back from the PDF Marker reads: this computer has no font with "
            "them, or their script is written in joined shapes. Words with them can be missing or "
            "wrong. Docling and MinerU read the text directly.",
        )
    ]


def letters(text: str) -> Counter[str]:
    return Counter(ch for ch in unicodedata.normalize("NFKC", text) if ch.isalpha())


def draw_page(source: Path, target: Path, *, images: bool, max_pages: int) -> DrawnPage:
    """Write the page's content to ``target`` as a PDF.

    Raises ``TooManyPages`` before any model runs when it takes more than ``max_pages``."""
    draw = _drawer()
    try:
        with cleaned_copy(source, target.parent, images=images, marks="all") as page:
            markup = page.path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {exc}") from exc
    except OSError as exc:
        raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable page: {exc}") from exc
    document = draw(markup)
    if len(document.pages) > max_pages:
        raise TooManyPages(len(document.pages), max_pages)
    document.write_pdf(target)
    undrawn = check_letters(letters(webpage.parse(markup).text()), target)
    return DrawnPage(page.marks, [*page.warnings, *undrawn], text_tag_names(markup))


def draw_book(
    book: BookContent, target: Path, context: ConversionContext, *, max_pages: int
) -> DrawnPage:
    """Write the book's sections to ``target`` as one PDF; none is written when they have no
    text or images (``DrawnPage.pages`` is empty).

    Raises ``TooManyPages`` as soon as the sections drawn take more than ``max_pages``."""
    draw = _drawer()
    documents: list[Any] = []
    origins: list[PageOrigin] = []
    tag_names: frozenset[str] = frozenset()
    text: Counter[str] = Counter()
    for number, content in book.sections():
        context.raise_if_cancelled()
        context.report_progress(number - 1, book.section_count, f"drawing section {number}")
        document = draw(content.document)
        documents.append(document)
        origins += [PageOrigin(unit=number)] * len(document.pages)
        if len(origins) > max_pages:
            raise TooManyPages(len(origins), max_pages)
        tag_names |= text_tag_names(content.body)
        text.update(letters(webpage.parse(content.body).text()))
    warnings = image_warnings(book.problems, "book")
    if documents:
        pages = [page for document in documents for page in document.pages]
        documents[0].copy(pages).write_pdf(target)
        warnings += check_letters(text, target)
    return DrawnPage(book.marks, warnings, tag_names, origins)


def _drawer() -> Callable[[str], Any]:
    """Lays HTML out as WeasyPrint's document, with Marker's font."""
    weasyprint = presentation.load_weasyprint()
    from marker.providers.pdf import PdfProvider
    from marker.providers.utils import safe_weasyprint_url_fetcher

    stylesheets = [weasyprint.CSS(string=_CSS), PdfProvider.get_font_css()]

    def draw(markup: str) -> Any:
        return weasyprint.HTML(string=markup, url_fetcher=safe_weasyprint_url_fetcher).render(
            stylesheets=stylesheets
        )

    return draw
