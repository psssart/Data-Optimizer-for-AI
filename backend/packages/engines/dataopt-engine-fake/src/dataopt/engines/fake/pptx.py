"""Slide text of a .pptx, read with the standard library only.

Good enough for tests, not a real reader: slides in the order of the slide list, each
paragraph of the slide's text bodies as a line (a slide title marked as such), then the
paragraphs of its speaker notes. Hidden slides are read like the others.
"""

from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

MAX_PART_BYTES = 64 * 1024 * 1024
_TITLE_TYPES = {"title", "ctrTitle"}


class PptxError(Exception):
    """Not a readable presentation."""


@dataclass
class SlideText:
    title: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    """Body text, then notes."""


def read_slides(path: Path) -> list[SlideText]:
    try:
        with zipfile.ZipFile(path) as package:
            main = _target(package, "", "/officeDocument")
            if main is None:
                raise PptxError("no presentation part")
            presentation = _xml(package, main)
            rels = _rels(package, main)
            slides: list[SlideText] = []
            for element in presentation.iter():
                if _local(element.tag) != "sldId":
                    continue
                # r:id, the relationship; the plain id attribute is the slide's number.
                rel_id = next(
                    (
                        v
                        for k, v in element.attrib.items()
                        if k.startswith("{") and _local(k) == "id"
                    ),
                    None,
                )
                if rel_id not in rels:
                    raise PptxError(f"slide relationship {rel_id!r} is missing")
                slides.append(_slide(package, rels[rel_id][1]))
            return slides
    except (zipfile.BadZipFile, KeyError, ET.ParseError, ValueError, OSError) as exc:
        raise PptxError(f"{type(exc).__name__}: {exc}") from exc


def _slide(package: zipfile.ZipFile, part: str) -> SlideText:
    result = SlideText()
    for shape in _shapes(_xml(package, part)):
        is_title = any(
            _local(e.tag) == "ph" and e.get("type") in _TITLE_TYPES for e in shape.iter()
        )
        (result.title if is_title else result.lines).extend(_paragraphs(shape))
    notes = _target(package, part, "/notesSlide")
    if notes is not None:
        for shape in _shapes(_xml(package, notes)):
            if any(_local(e.tag) == "ph" and e.get("type") == "body" for e in shape.iter()):
                result.lines.extend(_paragraphs(shape))
    return result


def _shapes(root: ET.Element) -> list[ET.Element]:
    return [e for e in root.iter() if _local(e.tag) in {"sp", "graphicFrame"}]


def _paragraphs(shape: ET.Element) -> list[str]:
    lines: list[str] = []
    for paragraph in shape.iter():
        if _local(paragraph.tag) != "p":
            continue
        text = "".join(
            (e.text or "") if _local(e.tag) == "t" else "\n"
            for e in paragraph.iter()
            if _local(e.tag) in {"t", "br"}
        )
        lines.extend(line.strip() for line in text.split("\n") if line.strip())
    return lines


def _rels(package: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """Relationship id → (type, target part) of ``part`` ("" for the package)."""
    folder, name = posixpath.split(part)
    rels_part = posixpath.join(folder, "_rels", f"{name}.rels")
    if rels_part not in package.namelist():
        return {}
    found: dict[str, tuple[str, str]] = {}
    for rel in _xml(package, rels_part):
        target = rel.get("Target", "")
        if rel.get("TargetMode") == "External":
            continue
        resolved = target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
        found[rel.get("Id", "")] = (rel.get("Type", ""), posixpath.normpath(resolved))
    return found


def _target(package: zipfile.ZipFile, part: str, rel_type: str) -> str | None:
    return next((t for kind, t in _rels(package, part).values() if kind.endswith(rel_type)), None)


def _xml(package: zipfile.ZipFile, part: str) -> ET.Element:
    if package.getinfo(part).file_size > MAX_PART_BYTES:
        raise PptxError(f"part {part} is too large")
    data = package.read(part)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise PptxError(f"part {part} declares a DOCTYPE")
    return ET.fromstring(data)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
