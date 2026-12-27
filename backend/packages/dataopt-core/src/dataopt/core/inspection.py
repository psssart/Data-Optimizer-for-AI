"""Document inspection and baseline text extraction (pipeline stage 3).

Uses PDFium (via pypdfium2) to read document properties and the embedded text layer.
The baseline text is engine-independent. It is the reference for token estimates and
text-coverage checks. Pages without a text layer (scanned pages) have no baseline,
and checks against them must report "unverifiable".

Files are only opened for reading. Problems with a document are reported in the
result's ``status``; this module does not raise for broken or protected PDFs.
"""

from __future__ import annotations

import ctypes
import hashlib
import re
import statistics
from enum import StrEnum
from itertools import pairwise
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from pydantic import BaseModel, ConfigDict

DEFAULT_MIN_CHARS_PER_PAGE = 20
"""Pages with fewer non-whitespace characters count as having no text layer.

A page number or a stray running header alone should not make a scanned page look
like a text page.
"""

_HASH_CHUNK = 1024 * 1024

MONOSPACE_MIN_SHARE = 0.8
"""A line counts as monospace when at least this share of its characters is."""
_FIXED_PITCH = 1
"""The FixedPitch bit of a PDF font descriptor's flags."""
MONOSPACE_NAME = re.compile(
    r"courier|mono|consol|menlo|monaco|typewriter|inconsolata|cascadia|sourcecode|firacode"
    r"|^(?:cmtt|sftt|txtt|lmtt|ectt|pcr)",
    re.IGNORECASE,
)
"""Monospace font names, for fonts without a descriptor (the standard Courier) or one that
does not set FixedPitch. TeX's typewriter fonts are ``CMTT10``, ``SFTT1000``, ``pcrr8r``…"""


class InspectionStatus(StrEnum):
    OK = "ok"
    PASSWORD_PROTECTED = "password_protected"
    COPY_PROTECTED = "copy_protected"
    """The text is encrypted by a shop or library (DRM), so no password opens it."""
    INVALID = "invalid"
    """Not a PDF, or damaged beyond what PDFium can open."""
    UNREADABLE = "unreadable"
    """The file could not be read (missing, permissions, I/O error)."""
    UNSUPPORTED = "unsupported"
    """No registered format has this file's extension (see ``dataopt.core.formats``)."""


class TextLayer(StrEnum):
    FULL = "full"
    """Every page has a usable text layer."""
    PARTIAL = "partial"
    """Some pages have no text layer (for example, scanned pages mixed with digital ones)."""
    NONE = "none"
    """No page has a text layer. The document is most likely scanned and needs OCR."""


class BaselineSource(StrEnum):
    """Where a document's baseline text comes from, and so what it can confirm.

    The value is stored as ``source`` in ``baseline.json``. The checks and the
    optimization word their findings after it, and use it to tell an empty page from
    one whose text is unknown.
    """

    PDF_TEXT_LAYER = "pdf_text_layer"
    """Text embedded in a PDF's pages, in reading order, with fonts. A page without it may
    be a scan: its text is unknown."""
    PPTX_TEXT = "pptx_text"
    """The text of a presentation's slides and speaker notes, read from its XML. It is
    exact, so a slide without text is empty; but it is in drawing order (not where the
    text sits on the slide), and of its fonts records only which runs name a monospace
    typeface."""
    DOCX_TEXT = "docx_text"
    """The text of a word-processor document read from its XML, as one unit (the file has
    no stored pages): the body in reading order, with its footnotes, endnotes and text
    boxes. It is exact, but has no layout."""
    XLSX_TEXT = "xlsx_text"
    """The cells of a workbook's sheets as Excel shows them (number formats applied), read
    from its XML: one line per row, cells separated by tabs. It is exact, but has no layout
    beyond rows and columns."""
    HTML_TEXT = "html_text"
    """The text a browser shows of an HTML page, as one unit, without its menus, sidebars,
    page header and footer, and hidden text. It is exact, but has no layout."""
    EPUB_TEXT = "epub_text"
    """The text of a book's sections in reading order, with its notes, without its table of
    contents, printed page numbers and hidden text. It is exact, but has no layout. Only a
    section that can't be read has unknown text."""

    @property
    def exact(self) -> bool:
        """A page without baseline text is known to be empty, not unknown."""
        return self is not BaselineSource.PDF_TEXT_LAYER

    @property
    def has_layout(self) -> bool:
        """The first and last lines of a page's baseline are its top and bottom."""
        return self is BaselineSource.PDF_TEXT_LAYER

    @property
    def text(self) -> str:
        """The baseline in findings, e.g. "words of the PDF text"."""
        return {
            BaselineSource.PDF_TEXT_LAYER: "PDF text",
            BaselineSource.PPTX_TEXT: "slide text",
            BaselineSource.DOCX_TEXT: "document text",
            BaselineSource.XLSX_TEXT: "sheet text",
            BaselineSource.HTML_TEXT: "page text",
            BaselineSource.EPUB_TEXT: "book text",
        }[self]

    @property
    def document(self) -> str:
        """The source in findings, e.g. "differs from the PDF"."""
        return {
            BaselineSource.PDF_TEXT_LAYER: "PDF",
            BaselineSource.PPTX_TEXT: "slides",
            BaselineSource.DOCX_TEXT: "document",
            BaselineSource.XLSX_TEXT: "workbook",
            BaselineSource.HTML_TEXT: "page",
            BaselineSource.EPUB_TEXT: "book",
        }[self]

    @property
    def unit(self) -> str:
        """What a numbered page of the source is called."""
        return {
            BaselineSource.PDF_TEXT_LAYER: "page",
            BaselineSource.PPTX_TEXT: "slide",
            BaselineSource.DOCX_TEXT: "document",
            BaselineSource.XLSX_TEXT: "sheet",
            BaselineSource.HTML_TEXT: "document",
            BaselineSource.EPUB_TEXT: "section",
        }[self]


class SheetInfo(BaseModel):
    """What a worksheet holds beyond its text. Counts are of cells with a value."""

    model_config = ConfigDict(frozen=True)

    name: str
    """The sheet's name, as on its tab."""
    cells: int = 0
    """Cells with a value (or a formula)."""
    hidden_rows: int = 0
    """Hidden rows that hold a value: content, in the baseline, but not on screen."""
    hidden_columns: int = 0
    """Hidden columns that hold a value."""
    hidden_values: int = 0
    """Cells whose number format shows nothing (``;;;``): the value is not in the baseline."""
    rounded_values: int = 0
    """Cells whose displayed text shows less than the stored value (``0.00`` on 1.2345)."""
    formulas_without_value: int = 0
    """Formulas saved without a computed value (by a program that does not calculate): the
    cell is empty in the baseline, and engines can't read a value either."""


class HtmlInfo(BaseModel):
    """What an HTML page holds beyond its baseline text. Counts are of non-whitespace
    characters."""

    model_config = ConfigDict(frozen=True)

    encoding: str
    """The character encoding the page was read with."""
    encoding_certain: bool = True
    """``False`` when the encoding is a guess or some bytes did not fit it."""
    hidden_chars: int = 0
    """Hidden text (the ``hidden`` attribute, ``display: none``): not in the baseline."""
    left_out_chars: dict[str, int] = {}
    """Text around the content, by kind (``navigation``, ``sidebar``, ``header``,
    ``footer``): not in the baseline."""
    script_built: bool = False
    """Almost no text, but scripts: a browser may build the page's content."""


class UnreadableSection(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    name: str
    """Its file, as the book names it."""
    problem: str


class BookInfo(BaseModel):
    """What an EPUB book holds beyond its baseline text. Counts are of non-whitespace
    characters."""

    model_config = ConfigDict(frozen=True)

    unreadable: list[UnreadableSection] = []
    """Sections that are missing or damaged: their text is unknown."""
    auxiliary: list[int] = []
    """Sections outside the main reading order (``linear="no"``): content, in the baseline."""
    encoding_uncertain: list[int] = []
    """Sections whose encoding is a guess, or where some bytes did not fit it."""
    hidden_chars: int = 0
    """Hidden text other than notes: not in the baseline."""
    left_out_chars: dict[str, int] = {}
    """Not in the baseline, by kind: ``contents`` (the table of contents and other lists of
    places in the book) and ``page_number`` (where the printed book's pages began)."""
    picture_book: bool = False
    """Almost no text, but pictures: the pages may be images."""


class PageInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    """1-based page number."""
    width_pt: float
    height_pt: float
    char_count: int
    """Non-whitespace characters in the text layer."""
    has_text: bool
    hidden: bool = False
    """A slide marked "Hide Slide" or a hidden sheet: in the file, but not shown."""
    sheet: SheetInfo | None = None
    """Details of a spreadsheet's sheet; ``None`` for other formats."""


class MonospaceLine(BaseModel):
    """A line of the text layer set (mostly) in a monospace font: code, as a rule."""

    model_config = ConfigDict(frozen=True)

    line: int
    """0-based index into the page text's lines."""
    x: float
    """Left edge of the line's first character, in points. A source without layout
    (slide text) gives the line's leading whitespace in characters instead, with an
    advance of 1."""
    advance: float
    """Width of one character, in points; 0 when the line has too few to measure."""
    starts: bool = False
    """The source marks this line as the first of a listing (an HTML page's ``<pre>``), so it
    does not continue the one before. Other sources only show which lines are monospace."""


class PageText(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    text: str
    monospace: list[MonospaceLine] | None = None
    """Lines set in a monospace font, with the position that gives their indentation;
    ``None`` when the source records no fonts."""


class DocumentProperties(BaseModel):
    status: InspectionStatus
    error: str | None = None
    format: str | None = None
    """Source format id (``pdf``, ...), set by ``dataopt.core.formats.inspect_document``."""
    size_bytes: int | None = None
    sha256: str | None = None
    page_count: int = 0
    pdf_version: str | None = None
    encrypted: bool = False
    """Has a security handler (possibly opened without a password, e.g. owner-only)."""
    tagged: bool = False
    tracked_changes: bool = False
    """A word-processor document with tracked changes not yet accepted or rejected. Its
    baseline is the text as if all of them were accepted."""
    html: HtmlInfo | None = None
    """Details of an HTML page; ``None`` for other formats."""
    book: BookInfo | None = None
    """Details of an EPUB book; ``None`` for other formats."""
    text_layer: TextLayer | None = None
    pages: list[PageInfo] = []
    metadata: dict[str, str] = {}

    @property
    def pages_without_text(self) -> list[int]:
        return [p.number for p in self.pages if not p.has_text]


class InspectionResult(BaseModel):
    properties: DocumentProperties
    baseline_text: list[PageText] | None = None
    """Per-page embedded text, or ``None`` when not requested or not available."""
    baseline_source: BaselineSource | None = None
    """What the baseline is (or would be, when not extracted); ``None`` when the file
    could not be inspected."""

    @property
    def pages_text_unknown(self) -> list[int]:
        """Pages whose text the baseline cannot give: pages without text, unless the
        baseline is exact (then such a page is empty, unless it can't be read)."""
        if self.properties.book is not None:
            return [section.number for section in self.properties.book.unreadable]
        if self.baseline_source is not None and self.baseline_source.exact:
            return []
        return self.properties.pages_without_text

    @property
    def baseline_full_text(self) -> str | None:
        if self.baseline_text is None:
            return None
        return "\n\n".join(page.text for page in self.baseline_text)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_pdf(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Read properties and, optionally, the baseline text of a PDF."""
    try:
        size = path.stat().st_size
        sha256 = file_sha256(path)
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))

    try:
        pdf = pdfium.PdfDocument(str(path), password=password)
    except pdfium.PdfiumError as exc:
        status = (
            InspectionStatus.PASSWORD_PROTECTED
            if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD
            else InspectionStatus.INVALID
        )
        return failed_inspection(status, str(exc), size_bytes=size, sha256=sha256)

    try:
        return _inspect_open_document(
            pdf,
            size_bytes=size,
            sha256=sha256,
            extract_text=extract_text,
            min_chars_per_page=min_chars_per_page,
        )
    except pdfium.PdfiumError as exc:
        return failed_inspection(InspectionStatus.INVALID, str(exc), size_bytes=size, sha256=sha256)
    finally:
        pdf.close()


def _inspect_open_document(
    pdf: pdfium.PdfDocument,
    *,
    size_bytes: int,
    sha256: str,
    extract_text: bool,
    min_chars_per_page: int,
) -> InspectionResult:
    pages: list[PageInfo] = []
    texts: list[PageText] = []

    for index in range(len(pdf)):
        page = pdf[index]
        try:
            width, height = page.get_size()
            textpage = page.get_textpage()
            try:
                text = _normalize_newlines(textpage.get_text_range())
                monospace = _monospace_lines(textpage, text) if extract_text else []
            finally:
                textpage.close()
        finally:
            page.close()

        char_count = sum(1 for ch in text if not ch.isspace())
        pages.append(
            PageInfo(
                number=index + 1,
                width_pt=round(width, 2),
                height_pt=round(height, 2),
                char_count=char_count,
                has_text=char_count >= min_chars_per_page,
            )
        )
        if extract_text:
            texts.append(PageText(number=index + 1, text=text, monospace=monospace))

    version = pdf.get_version()
    properties = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=size_bytes,
        sha256=sha256,
        page_count=len(pages),
        pdf_version=f"{version // 10}.{version % 10}" if version else None,
        encrypted=pdfium_c.FPDF_GetSecurityHandlerRevision(pdf.raw) != -1,
        tagged=bool(pdf.is_tagged()),
        text_layer=_classify(pages),
        pages=pages,
        metadata={k: v for k, v in pdf.get_metadata_dict(skip_empty=True).items()},
    )
    return InspectionResult(
        properties=properties,
        baseline_text=texts if extract_text else None,
        baseline_source=BaselineSource.PDF_TEXT_LAYER,
    )


def _classify(pages: list[PageInfo]) -> TextLayer | None:
    if not pages:
        return None
    with_text = sum(p.has_text for p in pages)
    if with_text == len(pages):
        return TextLayer.FULL
    if with_text == 0:
        return TextLayer.NONE
    return TextLayer.PARTIAL


def _monospace_lines(textpage: pdfium.PdfTextPage, text: str) -> list[MonospaceLine]:
    """Lines of ``text`` (the page's normalized text) set in a monospace font."""
    raw = textpage.raw
    count = pdfium_c.FPDFText_CountChars(raw)
    name = ctypes.create_string_buffer(256)
    flags = ctypes.c_int(0)
    x = ctypes.c_double(0)
    y = ctypes.c_double(0)
    fonts: dict[tuple[bytes, int], bool] = {}

    # Per line: characters (to compare with ``text``), non-space and monospace counts, and
    # the x origins of the monospace characters by their position in the line.
    lines: list[list[str]] = [[]]
    stats: list[list[int]] = [[0, 0]]
    origins: list[list[tuple[int, float]]] = [[]]
    previous = ""
    for index in range(count):
        char = chr(pdfium_c.FPDFText_GetUnicode(raw, index))
        if char in "\r\n":
            if not (char == "\n" and previous == "\r"):
                lines.append([])
                stats.append([0, 0])
                origins.append([])
            previous = char
            continue
        previous = char
        lines[-1].append(char)
        if char.isspace():
            continue
        stats[-1][0] += 1
        pdfium_c.FPDFText_GetFontInfo(raw, index, name, len(name), ctypes.byref(flags))
        key = (name.value, flags.value)
        if key not in fonts:
            font = name.value.decode("latin-1").split("+")[-1]
            fonts[key] = bool(flags.value & _FIXED_PITCH) or bool(MONOSPACE_NAME.search(font))
        if fonts[key]:
            stats[-1][1] += 1
            pdfium_c.FPDFText_GetCharOrigin(raw, index, ctypes.byref(x), ctypes.byref(y))
            origins[-1].append((len(lines[-1]) - 1, x.value))

    if ["".join(line) for line in lines] != text.split("\n"):
        return []  # The characters do not line up with the text: no positions to give.
    found: list[MonospaceLine] = []
    for number, ((chars, mono), placed) in enumerate(zip(stats, origins, strict=True)):
        if not chars or mono < MONOSPACE_MIN_SHARE * chars or not placed:
            continue
        steps = [(b - a) / (j - i) for (i, a), (j, b) in pairwise(placed) if j > i and b > a]
        first_column, first_x = placed[0]
        advance = statistics.median(steps) if steps else 0.0
        found.append(
            MonospaceLine(
                line=number,
                x=round(first_x - first_column * advance, 2),
                advance=round(advance, 3),
            )
        )
    return found


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def failed_inspection(
    status: InspectionStatus,
    error: str,
    *,
    size_bytes: int | None = None,
    sha256: str | None = None,
) -> InspectionResult:
    return InspectionResult(
        properties=DocumentProperties(
            status=status, error=error, size_bytes=size_bytes, sha256=sha256
        )
    )
