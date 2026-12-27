"""An EPUB book's sections, to show one at a time next to the Markdown.

A section is made safe as a web page is (``html_preview``): nothing in it runs, loads or leads
away, and its images come from the book. The book's linked stylesheets are not applied. Unlike on a
web page, hidden notes are shown, as the conversion reads them. The file is only read.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from dataopt.core.html_preview import PagePreview, safe_page
from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.book import Book, BookError, SectionError
from dataopt.engine_sdk.book_copy import BookImages
from dataopt.engine_sdk.webpage import Element

MAX_TITLE_CHARS = 120
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})


class BookSection(BaseModel):
    """A section to choose in the preview."""

    number: int
    """Its page in the Markdown."""
    title: str | None = None
    """Its first heading, shortened."""
    auxiliary: bool = False
    """Outside the main reading order (``linear="no"``)."""
    problem: str | None = None
    """Why it can't be read, if it can't."""


class BookUnreadable(Exception):
    """The book or the section can't be shown. The text is for people."""


class NoSuchSection(Exception):
    """The book has fewer sections."""


def book_sections(path: Path) -> list[BookSection]:
    """The sections in reading order."""
    try:
        with Book(path) as book:
            found = []
            for section in book.sections:
                title = problem = None
                try:
                    title = _title(book.read_section(section).root)
                except SectionError as exc:
                    problem = str(exc)
                found.append(
                    BookSection(
                        number=section.number,
                        title=title,
                        auxiliary=not section.linear,
                        problem=problem,
                    )
                )
            return found
    except (BookError, OSError) as exc:
        raise BookUnreadable(str(exc)) from exc


def section_preview(path: Path, number: int) -> PagePreview:
    """The section with this number, for a sandboxed frame."""
    try:
        with Book(path) as book:
            if not 1 <= number <= len(book.sections):
                raise NoSuchSection(f"The book has {len(book.sections)} sections, not {number}.")
            section = book.sections[number - 1]
            page = book.read_section(section, as_drawn=True)
            assert section.path is not None
            for element in page.root.elements():
                if element.left_out is None and webpage.is_hidden(element):
                    # A note for the reading system to show as a pop-up.
                    element.attrs.pop("hidden", None)
                    element.attrs.pop("style", None)
            return safe_page(page.root, BookImages(book, section.path, page.root), page.text)
    except (BookError, OSError) as exc:
        raise BookUnreadable(str(exc)) from exc


def _title(root: Element) -> str | None:
    for element in root.elements():
        if element.tag in _HEADINGS:
            title = " ".join(element.text().split())
            if len(title) > MAX_TITLE_CHARS:
                return title[: MAX_TITLE_CHARS - 1] + "…"
            if title:
                return title
    return None
