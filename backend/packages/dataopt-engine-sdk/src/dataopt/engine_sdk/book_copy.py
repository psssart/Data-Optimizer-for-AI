"""Converting an EPUB book section by section, from the cleaned copy that web pages get.

``convert_book`` gives an engine the copy (``webpage_copy``) of one section after the other and
joins the results: blocks, pictures and warnings carry the section's number as their page. What
is content is decided in ``book``, so every engine gets the same. ``BookContent`` gives the
sections to an engine that reads the book as a whole. Rules are in
docs/formats/epub.md.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from dataopt.engine_sdk.book import Book, BookError, ProtectedBook, Section, SectionError
from dataopt.engine_sdk.engine import (
    ConversionCancelled,
    ConversionContext,
    EngineError,
    ErrorCode,
)
from dataopt.engine_sdk.models import (
    Asset,
    Block,
    ConvertedDocument,
    ConvertRequest,
    EngineWarning,
    ImageMode,
)
from dataopt.engine_sdk.webpage import Element
from dataopt.engine_sdk.webpage_copy import (
    CleanedCopy,
    Content,
    ImageProblem,
    ImageSource,
    Marked,
    Marks,
    content_markup,
    image_warnings,
    unused_word,
    written_copy,
)

MAX_BOOK_IMAGE_BYTES = 128 * 1024 * 1024
"""Image files in a book that is read as a whole (``BookContent``), together."""

ConvertSection = Callable[[CleanedCopy, int], ConvertedDocument]
"""Converts a section's copy, given the section's number. Files it writes must be named after the
number: every section is converted in the same work directory."""


class BookImages(ImageSource):
    """The images of a section: files in the book."""

    def __init__(self, book: Book, path: str, root: Element, *, remote_links: bool = False) -> None:
        super().__init__(root, remote_links=remote_links)
        self._book = book
        self._path = path

    def _read(self, address: str) -> bytes | ImageProblem:
        name = self._book.resolve(address, self._path)
        if name is None:
            return ImageProblem.MISSING
        if not self._fits(self._book.size(name)):
            return ImageProblem.TOO_LARGE
        try:
            return self._book.read(name)
        except ProtectedBook:
            return ImageProblem.PROTECTED
        except BookError:
            return ImageProblem.UNSUPPORTED


@contextmanager
def section_copy(
    book: Book,
    section: Section,
    workdir: Path,
    *,
    images: bool = True,
    remote_links: bool = False,
    marks: Marked | None = None,
) -> Iterator[CleanedCopy]:
    """The cleaned copy of a section (see ``cleaned_copy``), removed when the block ends. Links
    to other places in the book lose their address, as the Markdown has no targets for them.
    Raises ``SectionError`` when the section can't be read."""
    root = book.read_section(section).root
    assert section.path is not None
    found = BookImages(book, section.path, root, remote_links=remote_links) if images else None
    with written_copy(root, workdir, found, marks=marks, local_links=False) as copy:
        yield copy


def convert_book(
    request: ConvertRequest,
    context: ConversionContext,
    convert: ConvertSection,
    *,
    engine_id: str,
    engine_version: str,
    remote_links: bool = False,
    marks: Marked | None = None,
) -> ConvertedDocument:
    """The book, its requested sections converted one by one. A section without text or images
    (a contents page) is not given to the engine, nor is one that can't be read: the
    application reports those when it inspects the book. An engine error in a section fails the
    book, so that nothing is missing unnoticed."""
    book = _open(request)
    empty = ConvertedDocument(
        engine_id=engine_id, engine_version=engine_version, page_count=0, markdown=""
    )
    with book:
        return _convert(book, request, context, convert, remote_links, marks, empty)


def _convert(
    book: Book,
    request: ConvertRequest,
    context: ConversionContext,
    convert: ConvertSection,
    remote_links: bool,
    marks: Marked | None,
    empty: ConvertedDocument,
) -> ConvertedDocument:
    parts: list[ConvertedDocument] = []
    texts: list[str] = []
    blocks: list[Block] = []
    assets: dict[str, Asset] = {}
    warnings: list[EngineWarning] = []
    problems: Counter[ImageProblem] = Counter()
    chosen = _chosen(book, request)
    for done, section in enumerate(chosen):
        context.raise_if_cancelled()
        context.report_progress(done, len(chosen), f"section {section.number}")
        try:
            with section_copy(
                book,
                section,
                request.workdir,
                images=request.options.images is not ImageMode.OFF,
                remote_links=remote_links,
                marks=marks,
            ) as copy:
                if not copy.has_text and not copy.has_images:
                    continue
                part = convert(copy, section.number)
        except SectionError:
            continue
        except ConversionCancelled:
            raise
        except EngineError as exc:
            where = f"Section {section.number} ({section.name})"
            raise EngineError(exc.code, f"{where}: {exc.message}") from exc
        problems.update(copy.problems)
        at_section = {"page": section.number}
        parts.append(part)
        texts.append(part.markdown.strip("\n"))
        blocks += [
            block.model_copy(update={"id": f"b{len(blocks) + index}", **at_section})
            for index, block in enumerate(part.blocks)
        ]
        for asset in part.assets:
            if asset.path in assets:
                raise EngineError(
                    ErrorCode.INTERNAL, f"Two sections of the book wrote the file {asset.path}."
                )
            assets[asset.path] = asset.model_copy(update=at_section)
        warnings += [warning.model_copy(update=at_section) for warning in part.warnings]
    context.raise_if_cancelled()
    if not parts:
        warnings.append(
            EngineWarning(code="empty_document", message="The sections have no text or images.")
        )
    context.report_progress(len(chosen), len(chosen), "sections read")
    return (parts or [empty])[0].model_copy(
        update={
            "page_count": len(book.sections),
            "markdown": "\n\n".join(text for text in texts if text) + "\n",
            "blocks": blocks,
            "assets": list(assets.values()),
            "warnings": [*image_warnings(problems, "book"), *warnings],
        }
    )


class BookContent:
    """The requested sections of a book for an engine that reads them together, as one
    document. They share their marks. Use it as a context manager."""

    def __init__(self, request: ConvertRequest) -> None:
        """Raises ``EngineError`` when the book can't be read, or not from that section."""
        self._book = _open(request)
        try:
            self._chosen = _chosen(self._book, request)
        except EngineError:
            self._book.close()
            raise
        self._images = request.options.images is not ImageMode.OFF
        self.section_count = len(self._book.sections)
        self.marks = Marks("", {}, {})
        self.problems: Counter[ImageProblem] = Counter()
        """Images left out of the sections read so far."""

    def __enter__(self) -> BookContent:
        return self

    def __exit__(self, *_: object) -> None:
        self._book.close()

    def sections(self) -> Iterator[tuple[int, Content]]:
        """Each section with text or images, under its number. Formulas, code and
        images are marks (``marks``), which are complete once every section was read."""
        # Marks must be in no section, so all are looked at first.
        text = " ".join(root.text() for _, root in self._roots())
        self.marks = Marks(unused_word(text), {}, {})
        embedded = 0
        for section, root in self._roots():
            images = None
            if self._images:
                assert section.path is not None
                images = BookImages(self._book, section.path, root)
                images.limit, images.total = MAX_BOOK_IMAGE_BYTES, embedded
            content = content_markup(root, images, self.marks, mark_all=True, local_links=False)
            if images is not None:
                embedded = images.total
                self.problems.update(images.problems)
            if content.has_text or content.has_images:
                yield section.number, content

    def _roots(self) -> Iterator[tuple[Section, Element]]:
        for section in self._chosen:
            try:
                yield section, self._book.read_section(section).root
            except SectionError:
                continue  # the application reports it when it inspects the book


def _open(request: ConvertRequest) -> Book:
    try:
        return Book(request.input_path)
    except FileNotFoundError as exc:
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {exc}") from exc
    except (BookError, OSError) as exc:
        raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable book: {exc}") from exc


def _chosen(book: Book, request: ConvertRequest) -> list[Section]:
    pages, count = request.options.pages, len(book.sections)
    if pages is None:
        return book.sections
    if pages.first > count:
        raise EngineError(
            ErrorCode.INVALID_OPTIONS,
            f"The section range starts at section {pages.first}, but the book has {count} "
            "section(s).",
        )
    return [book.sections[number - 1] for number in pages.pages(count)]
