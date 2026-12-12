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
text when it has any character.

Encrypted presentations (saved with a password to open) are a different container
(OLE compound file) and are reported as password protected; they cannot be opened.
"""

from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from dataopt.core.inspection import (
    DEFAULT_MIN_CHARS_PER_PAGE,
    DocumentProperties,
    InspectionResult,
    InspectionStatus,
    PageInfo,
    PageText,
    TextLayer,
    failed_inspection,
    file_sha256,
)

EMU_PER_PT = 12700
MAX_PART_BYTES = 64 * 1024 * 1024
"""Largest XML part read; a bigger one is treated as damaged (or a zip bomb)."""

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENCRYPTION_INFO = "EncryptionInfo".encode("utf-16-le")
_REL_OFFICE_DOCUMENT = "/officeDocument"
_REL_NOTES_SLIDE = "/notesSlide"
_CORE_PROPERTIES = {
    "title": "Title",
    "creator": "Author",
    "subject": "Subject",
    "keywords": "Keywords",
    "description": "Description",
    "created": "CreationDate",
    "modified": "ModDate",
}
"""docProps/core.xml elements, by local name, and the metadata keys PDFs use for them."""


class _Damaged(Exception):
    """The package is a zip but not a readable presentation."""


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
    try:
        size = path.stat().st_size
        sha256 = file_sha256(path)
        with path.open("rb") as handle:
            head = handle.read(len(_OLE_MAGIC))
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))

    if head == _OLE_MAGIC:
        return _ole_container(path, size, sha256)
    try:
        with zipfile.ZipFile(path) as package:
            return _inspect_package(package, size, sha256, extract_text=extract_text)
    except OSError as exc:
        return failed_inspection(
            InspectionStatus.UNREADABLE, str(exc), size_bytes=size, sha256=sha256
        )
    except (zipfile.BadZipFile, _Damaged, ET.ParseError, ValueError, KeyError) as exc:
        message = "Not a valid PowerPoint presentation"
        detail = str(exc)
        return failed_inspection(
            InspectionStatus.INVALID,
            f"{message}: {detail}" if detail else message,
            size_bytes=size,
            sha256=sha256,
        )


def _ole_container(path: Path, size: int, sha256: str) -> InspectionResult:
    """An OLE compound file: an encrypted .pptx, or a legacy .ppt with the wrong name."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))
    if _ENCRYPTION_INFO in data:
        return failed_inspection(
            InspectionStatus.PASSWORD_PROTECTED,
            "The presentation is encrypted with a password; remove the password in "
            "PowerPoint and save it again",
            size_bytes=size,
            sha256=sha256,
        )
    return failed_inspection(
        InspectionStatus.INVALID,
        "Not a .pptx file (a legacy binary .ppt?); save it as .pptx in PowerPoint",
        size_bytes=size,
        sha256=sha256,
    )


def _inspect_package(
    package: zipfile.ZipFile, size: int, sha256: str, *, extract_text: bool
) -> InspectionResult:
    main = _main_part(package)
    presentation = _parse(package, main)
    slide_targets = _relationships(package, main)

    slide_size = _child(presentation, "sldSz")
    if slide_size is None:
        raise _Damaged("the presentation has no slide size")
    width = int(slide_size.get("cx", "0")) / EMU_PER_PT
    height = int(slide_size.get("cy", "0")) / EMU_PER_PT

    pages: list[PageInfo] = []
    texts: list[PageText] = []
    slide_list = _child(presentation, "sldIdLst")
    for number, slide_id in enumerate(_children(slide_list, "sldId"), start=1):
        rel_id = _namespaced_id(slide_id)
        target = slide_targets.get(rel_id) if rel_id else None
        if target is None or target[1] not in package.NameToInfo:
            raise _Damaged(f"slide {number} is missing from the package")
        part = target[1]
        slide = _parse(package, part)
        text = _slide_text(slide)
        notes = _notes_text(package, part)
        if notes:
            text = f"{text}\n\n{notes}" if text else notes
        char_count = sum(1 for ch in text if not ch.isspace())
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
            texts.append(PageText(number=number, text=text))

    properties = DocumentProperties(
        status=InspectionStatus.OK,
        size_bytes=size,
        sha256=sha256,
        page_count=len(pages),
        text_layer=_classify(pages),
        pages=pages,
        metadata=_metadata(package),
    )
    return InspectionResult(properties=properties, baseline_text=texts if extract_text else None)


def _classify(pages: list[PageInfo]) -> TextLayer | None:
    if not pages:
        return None
    with_text = sum(1 for p in pages if p.has_text)
    if with_text == len(pages):
        return TextLayer.FULL
    return TextLayer.PARTIAL if with_text else TextLayer.NONE


# --- package structure -------------------------------------------------------------


def _main_part(package: zipfile.ZipFile) -> str:
    for kind, part in _relationships(package, "").values():
        if kind.endswith(_REL_OFFICE_DOCUMENT) and part in package.NameToInfo:
            return part
    raise _Damaged("no presentation part")


def _relationships(package: zipfile.ZipFile, source: str) -> dict[str, tuple[str, str]]:
    """``{relationship id: (type, target part name)}`` of a part ("" for the package)."""
    folder, name = posixpath.split(source)
    rels_name = posixpath.join(folder, "_rels", f"{name}.rels")
    if rels_name not in package.NameToInfo:
        return {}
    found: dict[str, tuple[str, str]] = {}
    for rel in _parse(package, rels_name):
        if _local(rel.tag) != "Relationship" or rel.get("TargetMode") == "External":
            continue
        rel_id, kind, target = rel.get("Id"), rel.get("Type", ""), rel.get("Target", "")
        if not rel_id or not target:
            continue
        joined = target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
        found[rel_id] = (kind, _normalize_part(joined))
    return found


def _normalize_part(name: str) -> str:
    parts: list[str] = []
    for piece in PurePosixPath(name).parts:
        if piece == "..":
            if parts:
                parts.pop()
        elif piece not in (".", "/"):
            parts.append(piece)
    return "/".join(parts)


def _parse(package: zipfile.ZipFile, name: str) -> ET.Element:
    info = package.getinfo(name)
    if info.file_size > MAX_PART_BYTES:
        raise _Damaged(f"{name} is too large ({info.file_size} bytes)")
    with package.open(info) as handle:
        data = handle.read(MAX_PART_BYTES + 1)
    if len(data) > MAX_PART_BYTES:
        raise _Damaged(f"{name} is too large")
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        raise _Damaged(f"{name} declares a DTD, which Office files never do")
    return ET.fromstring(data)


def _local(tag: str) -> str:
    """An element's name without its namespace: Strict and Transitional files differ
    only in namespaces."""
    return tag.rsplit("}", 1)[-1]


def _child(element: ET.Element | None, name: str) -> ET.Element | None:
    return next(_children(element, name), None)


def _children(element: ET.Element | None, name: str) -> Iterator[ET.Element]:
    if element is None:
        return iter(())
    return (child for child in element if _local(child.tag) == name)


def _namespaced_id(element: ET.Element) -> str | None:
    """The ``r:id`` attribute, whatever its namespace (it differs in Strict files)."""
    for key, value in element.attrib.items():
        if key.startswith("{") and _local(key) == "id":
            return value
    return None


# --- text --------------------------------------------------------------------------


def _slide_text(slide: ET.Element) -> str:
    tree = _child(_child(slide, "cSld"), "spTree")
    if tree is None:
        return ""
    bodies = [_body_text(body) for body in _text_bodies(tree)]
    return "\n\n".join(body for body in bodies if body.strip())


def _text_bodies(element: ET.Element) -> Iterator[ET.Element]:
    """Text bodies in drawing order. Of alternative content only the first choice is
    read, so a shape saved twice (new and fallback form) is not counted twice."""
    for child in element:
        name = _local(child.tag)
        if name == "txBody":
            yield child
        elif name == "AlternateContent":
            choice = _child(child, "Choice")
            if choice is not None:
                yield from _text_bodies(choice)
        else:
            yield from _text_bodies(child)


def _body_text(body: ET.Element) -> str:
    return "\n".join(_paragraph_text(p) for p in _children(body, "p")).strip("\n")


def _paragraph_text(paragraph: ET.Element) -> str:
    pieces: list[str] = []
    for element in paragraph.iter():
        name = _local(element.tag)
        if name == "t" and element.text:
            pieces.append(element.text)
        elif name == "br":
            pieces.append("\n")
    return "".join(pieces).replace("\r\n", "\n").replace("\r", "\n")


def _notes_text(package: zipfile.ZipFile, slide_part: str) -> str:
    """Text of the speaker notes: the notes page's body placeholder only (its slide
    image, slide number and header placeholders are not notes)."""
    for kind, part in _relationships(package, slide_part).values():
        if kind.endswith(_REL_NOTES_SLIDE) and part in package.NameToInfo:
            break
    else:
        return ""
    tree = _child(_child(_parse(package, part), "cSld"), "spTree")
    if tree is None:
        return ""
    texts = []
    for shape in tree.iter():
        if _local(shape.tag) != "sp":
            continue
        placeholder = next((e for e in shape.iter() if _local(e.tag) == "ph"), None)
        body = _child(shape, "txBody")
        if placeholder is not None and placeholder.get("type") == "body" and body is not None:
            texts.append(_body_text(body))
    return "\n\n".join(text for text in texts if text.strip())


def _metadata(package: zipfile.ZipFile) -> dict[str, str]:
    for kind, part in _relationships(package, "").values():
        if kind.endswith("/core-properties") and part in package.NameToInfo:
            break
    else:
        return {}
    found: dict[str, str] = {}
    for element in _parse(package, part):
        key = _CORE_PROPERTIES.get(_local(element.tag))
        if key and element.text and element.text.strip():
            found[key] = element.text.strip()
    return found
