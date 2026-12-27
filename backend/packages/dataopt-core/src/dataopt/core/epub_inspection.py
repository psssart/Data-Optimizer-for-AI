"""Inspection and baseline text of EPUB books (.epub).

The book is read with ``dataopt.engine_sdk.book`` (standard library only). Its units are the
sections of the reading order (``PageUnit.SECTION``), one per file, usually a chapter each.

The baseline is the text a reading system shows, written like that of an HTML page
(``html_inspection``), with notes where they stand. The table of contents, printed page numbers
and hidden text are left out and counted (``DocumentProperties.book``). A section that is missing
or damaged keeps its number and has no text; a copy-protected book fails.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from dataopt.core.html_inspection import text_lines
from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    BaselineSource,
    BookInfo,
    DocumentProperties,
    InspectionResult,
    InspectionStatus,
    PageInfo,
    PageText,
    UnreadableSection,
    failed_inspection,
    file_sha256,
)
from dataopt.core.ooxml import page_text, text_layer
from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.book import Book, BookError, ProtectedBook, SectionError

PICTURE_BOOK_MAX_CHARS = 200
"""A book with pictures and fewer characters of text may have pictures for pages."""
PICTURE_BOOK_MIN_SECTIONS = 3
"""So may one where at least this many sections, and half of all, have only pictures (a comic
with a page of text)."""


def inspect_epub(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Read properties and, optionally, the baseline text of a book.

    ``min_chars_per_page`` and ``password`` do not apply: the text is exact, and books have no
    passwords.
    """
    del min_chars_per_page, password
    try:
        size = path.stat().st_size
        sha256 = file_sha256(path)
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))
    try:
        with Book(path) as book:
            return _read(book, size, sha256, extract_text=extract_text)
    except OSError as exc:
        status, message = InspectionStatus.UNREADABLE, str(exc)
    except ProtectedBook:
        status = InspectionStatus.COPY_PROTECTED
        message = (
            "The book is copy-protected (DRM): its text is encrypted and can't be converted. "
            "Use a copy without protection, if the publisher offers one."
        )
    except BookError as exc:
        status, message = InspectionStatus.INVALID, f"Not a readable EPUB book: {exc}."
    return failed_inspection(status, message, size_bytes=size, sha256=sha256)


def _read(book: Book, size: int, sha256: str, *, extract_text: bool) -> InspectionResult:
    pages: list[PageInfo] = []
    texts: list[PageText] = []
    unreadable: list[UnreadableSection] = []
    uncertain: list[int] = []
    pictures = 0
    left_out: Counter[webpage.LeftOut] = Counter(book.navigation_outside())
    for section in book.sections:
        number = section.number
        text = PageText(number=number, text="", monospace=[])
        try:
            page = book.read_section(section)
        except SectionError as exc:
            unreadable.append(UnreadableSection(number=number, name=section.name, problem=str(exc)))
        else:
            left_out.update(page.left_out)
            if not page.encoding_certain:
                uncertain.append(number)
            text = page_text(number, text_lines(webpage.read_blocks(page.root)))
            pictures += not text.text.strip() and any(
                element.tag == "img" for element in page.root.elements()
            )
        count = webpage.visible_chars(text.text)
        pages.append(
            PageInfo(
                number=number, width_pt=0.0, height_pt=0.0, char_count=count, has_text=count > 0
            )
        )
        texts.append(text)
    if len(unreadable) == len(pages):
        first = unreadable[0]
        raise BookError(f"none of its sections can be read ({first.name}: {first.problem})")

    hidden = left_out.pop(webpage.LeftOut.HIDDEN, 0)
    properties = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=size,
        sha256=sha256,
        page_count=len(pages),
        text_layer=text_layer(pages),
        pages=pages,
        metadata=book.metadata,
        book=BookInfo(
            unreadable=unreadable,
            auxiliary=[s.number for s in book.sections if not s.linear],
            encoding_uncertain=uncertain,
            hidden_chars=hidden,
            left_out_chars={
                kind.value: left_out[kind] for kind in webpage.LeftOut if left_out[kind]
            },
            picture_book=pictures >= max(PICTURE_BOOK_MIN_SECTIONS, len(pages) / 2)
            or (
                sum(p.char_count for p in pages) < PICTURE_BOOK_MAX_CHARS
                and (book.fixed_layout or book.has_images())
            ),
        ),
    )
    return InspectionResult(
        properties=properties,
        baseline_text=texts if extract_text else None,
        baseline_source=BaselineSource.EPUB_TEXT,
    )
