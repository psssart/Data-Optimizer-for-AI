"""Inspection and baseline text of PowerPoint presentations (.pptx).

A .pptx is a zip of XML parts (Office Open XML). Only the standard library reads it,
so the core needs no Office dependency. Slides are numbered in the order of the
presentation's slide list, as PowerPoint shows them and as engines number them (a
slide's number is the ``page`` of its blocks). Hidden slides keep their number and are
marked ``hidden``.

The baseline of a slide is all text on it (text boxes, placeholders, tables and groups,
in the slide's drawing order) followed by its speaker notes. Text inside charts,
SmartArt diagrams and embedded objects lives in other parts and is not in the baseline.
Unlike a PDF text layer this text is exact: there is no OCR threshold, so a slide has
text when it has any character. Lines whose runs name a monospace typeface (Consolas,
Courier New, ...) are recorded as monospace, so code on slides can be checked.

The package is opened and read with ``dataopt.core.ooxml``, which reports encrypted
presentations (password protected) and legacy .ppt files renamed to .pptx.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from pathlib import Path

from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    MONOSPACE_MIN_SHARE,
    MONOSPACE_NAME,
    BaselineSource,
    DocumentProperties,
    InspectionResult,
    InspectionStatus,
    PageInfo,
    PageText,
)
from dataopt.core.ooxml import (
    DamagedPackage,
    Line,
    PackageKind,
    child,
    children,
    inspect_package,
    join_bodies,
    local,
    main_part,
    metadata,
    namespaced_id,
    page_text,
    parse,
    related_part,
    relationships,
    text_layer,
)

EMU_PER_PT = 12700
PPTX_KIND = PackageKind(
    noun="presentation", application="PowerPoint", extension=".pptx", legacy_extension=".ppt"
)
_REL_NOTES_SLIDE = "/notesSlide"


def inspect_pptx(
    path: Path,
    *,
    extract_text: bool = True,
    min_chars_per_page: int = DEFAULT_MIN_CHARS_PER_PAGE,
    password: str | None = None,
) -> InspectionResult:
    """Read properties and, optionally, the baseline text of a .pptx.

    ``min_chars_per_page`` does not apply (slide text is exact) and ``password`` is not
    supported: encrypted presentations are reported as ``password_protected``.
    """
    del min_chars_per_page, password

    def read(package: zipfile.ZipFile, size: int, sha256: str) -> InspectionResult:
        return _inspect_package(package, size, sha256, extract_text=extract_text)

    return inspect_package(path, PPTX_KIND, read)


def _inspect_package(
    package: zipfile.ZipFile, size: int, sha256: str, *, extract_text: bool
) -> InspectionResult:
    main = main_part(package, PPTX_KIND)
    presentation = parse(package, main)
    slide_targets = relationships(package, main)

    slide_size = child(presentation, "sldSz")
    if slide_size is None:
        raise DamagedPackage("the presentation has no slide size")
    width = int(slide_size.get("cx", "0")) / EMU_PER_PT
    height = int(slide_size.get("cy", "0")) / EMU_PER_PT

    pages: list[PageInfo] = []
    texts: list[PageText] = []
    slide_list = child(presentation, "sldIdLst")
    for number, slide_id in enumerate(children(slide_list, "sldId"), start=1):
        rel_id = namespaced_id(slide_id)
        target = slide_targets.get(rel_id) if rel_id else None
        if target is None or target[1] not in package.NameToInfo:
            raise DamagedPackage(f"slide {number} is missing from the package")
        part = target[1]
        slide = parse(package, part)
        lines = join_bodies([_slide_lines(slide), _notes_lines(package, part)])
        text_of_page = page_text(number, lines)
        char_count = sum(1 for ch in text_of_page.text if not ch.isspace())
        pages.append(
            PageInfo(
                number=number,
                width_pt=round(width, 2),
                height_pt=round(height, 2),
                char_count=char_count,
                has_text=char_count > 0,
                hidden=slide.get("show") in ("0", "false"),
            )
        )
        if extract_text:
            texts.append(text_of_page)

    properties = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=size,
        sha256=sha256,
        page_count=len(pages),
        text_layer=text_layer(pages),
        pages=pages,
        metadata=metadata(package),
    )
    return InspectionResult(
        properties=properties,
        baseline_text=texts if extract_text else None,
        baseline_source=BaselineSource.PPTX_TEXT,
    )


# --- text --------------------------------------------------------------------------


def _slide_lines(slide: ET.Element) -> list[Line]:
    tree = child(child(slide, "cSld"), "spTree")
    if tree is None:
        return []
    return join_bodies(_body_lines(body) for body in _text_bodies(tree))


def _text_bodies(element: ET.Element) -> Iterator[ET.Element]:
    """Text bodies in drawing order. Of alternative content only the first choice is
    read, so a shape saved twice (new and fallback form) is not counted twice."""
    for item in element:
        name = local(item.tag)
        if name == "txBody":
            yield item
        elif name == "AlternateContent":
            choice = child(item, "Choice")
            if choice is not None:
                yield from _text_bodies(choice)
        else:
            yield from _text_bodies(item)


def _body_lines(body: ET.Element) -> list[Line]:
    lines = [line for p in children(body, "p") for line in _paragraph_lines(p)]
    while lines and not lines[0].text:
        lines.pop(0)
    while lines and not lines[-1].text:
        lines.pop()
    return lines


def _paragraph_lines(paragraph: ET.Element) -> list[Line]:
    """The paragraph's lines (a line break starts a new one). A line is monospace when
    most of its characters are in runs with a monospace typeface."""
    lines: list[list[tuple[str, bool]]] = [[]]
    for item in paragraph:
        if local(item.tag) == "br":
            lines.append([])
            continue
        text = "".join(e.text for e in item.iter() if local(e.tag) == "t" and e.text)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        monospace = _monospace_run(item)
        for index, piece in enumerate(text.split("\n")):
            if index:
                lines.append([])
            lines[-1].append((piece, monospace))
    found = []
    for pieces in lines:
        chars = sum(len(text) - text.count(" ") for text, _ in pieces)
        mono = sum(len(text) - text.count(" ") for text, flag in pieces if flag)
        text = "".join(text for text, _ in pieces)
        found.append(Line(text, chars > 0 and mono >= MONOSPACE_MIN_SHARE * chars))
    return found


def _monospace_run(run: ET.Element) -> bool:
    """Whether a run names a monospace Latin typeface. Theme fonts (``+mn-lt``) and
    inherited ones are not resolved: they count as proportional."""
    latin = child(child(run, "rPr"), "latin")
    typeface = latin.get("typeface", "") if latin is not None else ""
    return not typeface.startswith("+") and bool(MONOSPACE_NAME.search(typeface.replace(" ", "")))


def _notes_lines(package: zipfile.ZipFile, slide_part: str) -> list[Line]:
    """Lines of the speaker notes: the notes page's body placeholder only (its slide
    image, slide number and header placeholders are not notes)."""
    part = related_part(package, slide_part, _REL_NOTES_SLIDE)
    if part is None:
        return []
    tree = child(child(parse(package, part), "cSld"), "spTree")
    if tree is None:
        return []
    bodies = []
    for shape in tree.iter():
        if local(shape.tag) != "sp":
            continue
        placeholder = next((e for e in shape.iter() if local(e.tag) == "ph"), None)
        body = child(shape, "txBody")
        if placeholder is not None and placeholder.get("type") == "body" and body is not None:
            bodies.append(_body_lines(body))
    return join_bodies(bodies)
