"""Source formats the application converts, and how each one is inspected.

This is the only place that knows which document formats exist. The scanner collects
the extensions registered here, the pipeline inspects each file with its format's
inspector, and the API lists the formats for the desktop app. Adding a format means
registering it here (with an inspector) and teaching engines to declare it; nothing
else in the core names a format.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from dataopt.core.docx_inspection import inspect_docx
from dataopt.core.epub_inspection import inspect_epub
from dataopt.core.html_inspection import inspect_html
from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    InspectionResult,
    InspectionStatus,
    failed_inspection,
    inspect_pdf,
)
from dataopt.core.pptx_inspection import inspect_pptx
from dataopt.core.xlsx_inspection import inspect_xlsx


class PageUnit(StrEnum):
    """What a format's numbered units are called. Blocks' ``page`` counts them."""

    PAGE = "page"
    SLIDE = "slide"
    SHEET = "sheet"
    """A worksheet of a spreadsheet workbook."""
    SECTION = "section"
    """A file of a book's reading order, usually a chapter."""
    DOCUMENT = "document"
    """The whole file is one unit (page 1): a format without stored pages, such as a
    word-processor document, whose page breaks exist only once an application lays it out."""

    @property
    def numbered(self) -> bool:
        """A file has more than one of these units, so their numbers say where."""
        return self is not PageUnit.DOCUMENT


class Inspector(Protocol):
    def __call__(
        self,
        path: Path,
        *,
        extract_text: bool = True,
        min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
        password: str | None = None,
    ) -> InspectionResult: ...


@dataclass(frozen=True)
class SourceFormat:
    id: str
    """Stable id, e.g. ``pdf``. Engines declare the ids they read (``Capabilities.formats``)."""
    name: str
    """Shown to people, e.g. ``PDF``."""
    extensions: tuple[str, ...]
    """Lower-case file extensions with the dot, the first one the usual."""
    media_type: str
    unit: PageUnit
    previewable: bool
    """The desktop app can draw the source next to its Markdown."""
    inspect: Inspector

    def info(self) -> FormatInfo:
        return FormatInfo(
            id=self.id,
            name=self.name,
            extensions=list(self.extensions),
            media_type=self.media_type,
            unit=self.unit,
            previewable=self.previewable,
        )


class FormatInfo(BaseModel):
    """A source format as the API lists it (``SourceFormat`` without its inspector)."""

    id: str
    name: str
    extensions: list[str]
    """Lower-case, with the dot; the first one the usual."""
    media_type: str
    unit: PageUnit
    """What the format's units are called: ``page``, ``slide``, ``sheet``, ``section`` or
    ``document``."""
    previewable: bool
    """The desktop app can draw the source next to its Markdown."""


PDF = SourceFormat(
    id="pdf",
    name="PDF",
    extensions=(".pdf",),
    media_type="application/pdf",
    unit=PageUnit.PAGE,
    previewable=True,
    inspect=inspect_pdf,
)

PPTX = SourceFormat(
    id="pptx",
    name="PowerPoint",
    extensions=(".pptx",),
    media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
    unit=PageUnit.SLIDE,
    previewable=False,
    inspect=inspect_pptx,
)

DOCX = SourceFormat(
    id="docx",
    name="Word",
    extensions=(".docx",),
    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    unit=PageUnit.DOCUMENT,
    previewable=True,
    inspect=inspect_docx,
)

XLSX = SourceFormat(
    id="xlsx",
    name="Excel",
    extensions=(".xlsx", ".xlsm"),
    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    unit=PageUnit.SHEET,
    previewable=True,
    inspect=inspect_xlsx,
)

HTML = SourceFormat(
    id="html",
    name="HTML",
    extensions=(".html", ".htm", ".xhtml"),
    media_type="text/html",
    unit=PageUnit.DOCUMENT,
    previewable=True,
    inspect=inspect_html,
)

EPUB = SourceFormat(
    id="epub",
    name="EPUB",
    extensions=(".epub",),
    media_type="application/epub+zip",
    unit=PageUnit.SECTION,
    previewable=False,
    inspect=inspect_epub,
)

FORMATS: dict[str, SourceFormat] = {fmt.id: fmt for fmt in [PDF, PPTX, DOCX, XLSX, HTML, EPUB]}


def supported_extensions(formats: Iterable[SourceFormat] | None = None) -> frozenset[str]:
    """Every extension of these formats (all registered formats by default)."""
    chosen = FORMATS.values() if formats is None else formats
    return frozenset(ext for fmt in chosen for ext in fmt.extensions)


def format_of(path: Path | str) -> SourceFormat | None:
    """The format a file name's extension belongs to (any letter case), or ``None``."""
    name = Path(path).name.lower()
    for fmt in FORMATS.values():
        if any(name.endswith(ext) and len(name) > len(ext) for ext in fmt.extensions):
            return fmt
    return None


def unit_of(path: Path | str) -> PageUnit:
    """What a file's page counts count; ``page`` for an unknown extension."""
    fmt = format_of(path)
    return fmt.unit if fmt else PageUnit.PAGE


@dataclass(frozen=True)
class UnitTotals:
    """Numbered units of many files, by kind. A whole-file unit (a Word document) adds
    nothing: it is counted as a file."""

    pages: int = 0
    slides: int = 0
    sheets: int = 0
    sections: int = 0

    @classmethod
    def of(cls, counts: Iterable[tuple[PageUnit, int | None]]) -> UnitTotals:
        totals = dict.fromkeys(_TOTALED, 0)
        for unit, count in counts:
            if unit in totals:
                totals[unit] += count or 0
        return cls(
            pages=totals[PageUnit.PAGE],
            slides=totals[PageUnit.SLIDE],
            sheets=totals[PageUnit.SHEET],
            sections=totals[PageUnit.SECTION],
        )

    def describe(self) -> str:
        """``12 pages, 30 slides, 4 sheets``, leaving out a kind there is none of
        (``0 pages`` when there is none of any)."""
        counts = (
            (self.pages, "page"),
            (self.slides, "slide"),
            (self.sheets, "sheet"),
            (self.sections, "section"),
        )
        parts = [_plural(number, noun) for number, noun in counts if number]
        return ", ".join(parts) or _plural(0, "page")


_TOTALED = (PageUnit.PAGE, PageUnit.SLIDE, PageUnit.SHEET, PageUnit.SECTION)


def _plural(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def inspect_document(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Inspect a file with its format's inspector; an unknown format is ``unsupported``."""
    fmt = format_of(path)
    if fmt is None:
        return failed_inspection(
            InspectionStatus.UNSUPPORTED, f"Not a supported document format: {path.name}"
        )
    result = fmt.inspect(
        path,
        extract_text=extract_text,
        min_chars_per_page=min_chars_per_page,
        password=password,
    )
    properties = result.properties.model_copy(update={"format": fmt.id})
    return result.model_copy(update={"properties": properties})
