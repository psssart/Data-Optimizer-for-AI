"""Document inspection and baseline text extraction (pipeline stage 3).

Uses PDFium (via pypdfium2) to read document properties and the embedded text layer.
The baseline text is engine-independent. It is the reference for token estimates and
text-coverage checks. Pages without a text layer (scanned pages) have no baseline,
and checks against them must report "unverifiable".

Files are only opened for reading. Problems with a document are reported in the
result's ``status``; this module does not raise for broken or protected PDFs.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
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


class InspectionStatus(StrEnum):
    OK = "ok"
    PASSWORD_PROTECTED = "password_protected"
    INVALID = "invalid"
    """Not a PDF, or damaged beyond what PDFium can open."""
    UNREADABLE = "unreadable"
    """The file could not be read (missing, permissions, I/O error)."""


class TextLayer(StrEnum):
    FULL = "full"
    """Every page has a usable text layer."""
    PARTIAL = "partial"
    """Some pages have no text layer (for example, scanned pages mixed with digital ones)."""
    NONE = "none"
    """No page has a text layer. The document is most likely scanned and needs OCR."""


class PageInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    """1-based page number."""
    width_pt: float
    height_pt: float
    char_count: int
    """Non-whitespace characters in the text layer."""
    has_text: bool


class PageText(BaseModel):
    model_config = ConfigDict(frozen=True)

    number: int
    text: str


class DocumentProperties(BaseModel):
    status: InspectionStatus
    error: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    page_count: int = 0
    pdf_version: str | None = None
    encrypted: bool = False
    """Has a security handler (possibly opened without a password, e.g. owner-only)."""
    tagged: bool = False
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
        return _failed(InspectionStatus.UNREADABLE, str(exc))

    try:
        pdf = pdfium.PdfDocument(str(path), password=password)
    except pdfium.PdfiumError as exc:
        status = (
            InspectionStatus.PASSWORD_PROTECTED
            if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD
            else InspectionStatus.INVALID
        )
        return _failed(status, str(exc), size_bytes=size, sha256=sha256)

    try:
        return _inspect_open_document(
            pdf,
            size_bytes=size,
            sha256=sha256,
            extract_text=extract_text,
            min_chars_per_page=min_chars_per_page,
        )
    except pdfium.PdfiumError as exc:
        return _failed(InspectionStatus.INVALID, str(exc), size_bytes=size, sha256=sha256)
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
            texts.append(PageText(number=index + 1, text=text))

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
    return InspectionResult(properties=properties, baseline_text=texts if extract_text else None)


def _classify(pages: list[PageInfo]) -> TextLayer | None:
    if not pages:
        return None
    with_text = sum(p.has_text for p in pages)
    if with_text == len(pages):
        return TextLayer.FULL
    if with_text == 0:
        return TextLayer.NONE
    return TextLayer.PARTIAL


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _failed(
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
