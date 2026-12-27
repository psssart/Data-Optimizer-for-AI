"""Presentations for Marker: slides drawn into a PDF, and its pages traced back to slides.

Marker reads a PPTX by writing its slides out as HTML and laying that out as an A4 PDF
with WeasyPrint, then running its PDF pipeline. Its own provider leaves speaker notes
out and runs slides together across pages. The adapter draws the PDF itself, with
Marker's HTML for each shape: every slide starts a page, its notes follow on a page of
their own, and each page carries the slide's anchor, so blocks get slide numbers and
notes can be told from slide text. Hidden slides are included and flagged.

The pages are Marker's layout of the slide content, not pictures of the slides: shapes
follow each other in the slide's order, and their positions on the slide are not kept.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dataopt.engine_sdk import EngineError, ErrorCode

# Marker's landscape A4 page; each slide and each slide's notes start a page.
_CSS = """
@page { size: A4 landscape; margin: 1.5cm; }
section { break-before: page; }
section:first-child { break-before: auto; }
table { width: 100%; border-collapse: collapse; break-inside: auto; font-size: 10pt; }
tr { break-inside: avoid; page-break-inside: avoid; }
td { border: 0.75pt solid #000; padding: 6pt; }
img { max-width: 100%; height: auto; object-fit: contain; }
"""

_ANCHOR = re.compile(r"^(slide|notes|sheet)-(\d+)$")
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
"""Encrypted Office files are OLE compound files, not ZIP packages."""


@dataclass(frozen=True)
class PageOrigin:
    """Where a page of a drawn PDF comes from: a slide (or its notes), a sheet or a
    section of a book."""

    unit: int
    """1-based slide number in the presentation, sheet number in the workbook or section
    number in the book."""
    notes: bool = False
    hidden: bool = False


@dataclass(frozen=True)
class Slides:
    pdf: Path
    slide_count: int
    pages: list[PageOrigin]
    """One per page of ``pdf``, in order."""


def open_presentation(path: Path) -> Any:
    """The python-pptx presentation, or the engine error saying why it cannot be read."""
    if not path.is_file():
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {path}")
    with path.open("rb") as file:
        if file.read(len(_OLE_MAGIC)) == _OLE_MAGIC:
            raise EngineError(
                ErrorCode.PASSWORD_REQUIRED,
                "The presentation is encrypted; Marker cannot open password-protected files.",
            )
    from pptx import Presentation

    try:
        return Presentation(str(path))
    except Exception as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, f"Cannot open the presentation: {exc}"
        ) from exc


def slide_count(path: Path) -> int:
    return len(open_presentation(path).slides)


def draw_slides(source: Path, target: Path, numbers: list[int] | None = None) -> Slides:
    """Write the slides (1-based ``numbers``, or all) to ``target`` as a PDF."""
    weasyprint = load_weasyprint()
    presentation = open_presentation(source)
    slides = list(presentation.slides)
    wanted = set(numbers) if numbers is not None else None
    writer = _slide_html()
    hidden: dict[int, bool] = {}
    parts: list[str] = []
    for number, slide in enumerate(slides, start=1):
        if wanted is not None and number not in wanted:
            continue
        hidden[number] = slide._element.get("show") in ("0", "false")
        parts.append(f'<section id="slide-{number}">{writer.slide(slide)}</section>')
        notes = _notes(slide)
        if notes:
            paragraphs = "".join(f"<p>{html.escape(line)}</p>" for line in notes)
            parts.append(f'<section id="notes-{number}">{paragraphs}</section>')
    stylesheets = [weasyprint.CSS(string=_CSS), writer.get_font_css()]
    document = weasyprint.HTML(string="\n".join(parts), url_fetcher=_url_fetcher()).render(
        stylesheets=stylesheets
    )
    document.write_pdf(target)
    return Slides(pdf=target, slide_count=len(slides), pages=page_origins(document.pages, hidden))


def page_origins(pages: list[Any], hidden: dict[int, bool]) -> list[PageOrigin]:
    """A page belongs to the first anchor on it; a continued page to the one before it.

    ``pages``: WeasyPrint's, of sections with ``slide-N``, ``notes-N`` or ``sheet-N`` ids.
    """
    origins: list[PageOrigin] = []
    for page in pages:
        found = [m for m in (_ANCHOR.match(name) for name in page.anchors) if m]
        if found:
            kind, number = found[0].group(1), int(found[0].group(2))
            origin = PageOrigin(unit=number, notes=kind == "notes", hidden=hidden[number])
        elif origins:
            origin = origins[-1]
        else:
            raise EngineError(ErrorCode.INTERNAL, "A drawn page has no slide or sheet anchor.")
        origins.append(origin)
    return origins


def _notes(slide: Any) -> list[str]:
    """The speaker notes' non-empty lines."""
    if not slide.has_notes_slide:
        return []
    frame = slide.notes_slide.notes_text_frame
    if frame is None:
        return []
    return [line.strip() for line in frame.text.splitlines() if line.strip()]


def load_weasyprint() -> Any:
    try:
        import weasyprint
    except ImportError as exc:
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE,
            "WeasyPrint is not installed in Marker's environment; reinstall the engine.",
        ) from exc
    except OSError as exc:  # its system libraries
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE,
            "Marker reads presentations, Word documents, workbooks, web pages and "
            "books through "
            "WeasyPrint, which needs the Pango library "
            "(https://doc.courtbouillon.org/weasyprint/stable/first_steps.html): "
            f"{exc}",
        ) from exc
    return weasyprint


def _url_fetcher() -> Any:
    from marker.providers.utils import safe_weasyprint_url_fetcher

    return safe_weasyprint_url_fetcher


def _slide_html() -> Any:
    """Marker's PowerPoint provider as an HTML writer: its shape helpers, no PDF of its own."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    from marker.providers.powerpoint import PowerPointProvider

    class SlideHtml(PowerPointProvider):  # type: ignore[misc]
        def __init__(self) -> None:  # the provider's own converts the file at once
            pass

        def slide(self, slide: Any) -> str:
            """The shapes as in ``PowerPointProvider.convert_pptx_to_pdf``."""
            parts: list[str] = []
            for shape in slide.shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                    parts.append(self._handle_group(shape))
                elif shape.has_table:
                    parts.append(self._handle_table(shape))
                elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    parts.append(self._handle_image(shape))
                elif getattr(shape, "text", None) is not None:
                    if shape.has_text_frame:
                        parts.append(self._handle_text(shape))
                    else:
                        parts.append(f"<p>{self._escape_html(shape.text)}</p>")
            return "".join(parts)

        def _escape_html(self, text: str) -> str:
            # python-pptx gives a line break inside a paragraph as a vertical tab.
            return str(super()._escape_html(text)).replace("\v", "<br>")

        def _handle_text(self, shape: Any) -> str:
            """Marker's, with each paragraph's whole text: it joins the runs, which drops
            line breaks and runs words together ("Line one" + "line two")."""
            from pptx.enum.shapes import PP_PLACEHOLDER

            tag = "p"
            if shape.is_placeholder:
                kind = shape.placeholder_format.type
                if kind in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE):
                    tag = "h3"
                elif kind == PP_PLACEHOLDER.SUBTITLE:
                    tag = "h4"
            parts: list[str] = []
            open_list: str | None = None
            for paragraph in shape.text_frame.paragraphs:
                element = paragraph._element
                numbered = element.find(".//a:buAutoNum", namespaces=element.nsmap) is not None
                bullet = element.find(".//a:buChar", namespaces=element.nsmap) is not None
                list_type = "ol" if numbered else "ul" if bullet or paragraph.level > 0 else None
                if open_list is not None and list_type != open_list:
                    parts.append(f"</{open_list}>")
                    open_list = None
                if list_type is not None and open_list is None:
                    parts.append(f"<{list_type}>")
                    open_list = list_type
                text = paragraph.text
                if not text.strip():
                    continue
                item = "li" if list_type is not None else tag
                parts.append(f"<{item}>{self._escape_html(text)}</{item}>")
            if open_list is not None:
                parts.append(f"</{open_list}>")
            return "".join(parts)

    return SlideHtml()
