"""Slide text of a .pptx, read with the standard library only.

Good enough for tests, not a real reader: slides in the order of the slide list, each
paragraph of the slide's text bodies as a line (a slide title marked as such), then the
paragraphs of its speaker notes. Hidden slides are read like the others.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from dataopt.engines.fake import ooxml
from dataopt.engines.fake.ooxml import PackageError

_TITLE_TYPES = {"title", "ctrTitle"}


@dataclass
class SlideText:
    title: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    """Body text, then notes."""


def read_slides(path: Path) -> list[SlideText]:
    try:
        with zipfile.ZipFile(path) as package:
            main = ooxml.target(package, "", "/officeDocument")
            if main is None:
                raise PackageError("no presentation part")
            presentation = ooxml.xml(package, main)
            rels = ooxml.rels(package, main)
            slides: list[SlideText] = []
            for element in presentation.iter():
                if ooxml.local(element.tag) != "sldId":
                    continue
                # r:id, the relationship; the plain id attribute is the slide's number.
                rel_id = next(
                    (
                        v
                        for k, v in element.attrib.items()
                        if k.startswith("{") and ooxml.local(k) == "id"
                    ),
                    None,
                )
                if rel_id not in rels:
                    raise PackageError(f"slide relationship {rel_id!r} is missing")
                slides.append(_slide(package, rels[rel_id][1]))
            return slides
    except ooxml.READ_ERRORS as exc:
        raise PackageError(f"{type(exc).__name__}: {exc}") from exc


def _slide(package: zipfile.ZipFile, part: str) -> SlideText:
    result = SlideText()
    for shape in _shapes(ooxml.xml(package, part)):
        is_title = any(
            ooxml.local(e.tag) == "ph" and e.get("type") in _TITLE_TYPES for e in shape.iter()
        )
        (result.title if is_title else result.lines).extend(_paragraphs(shape))
    notes = ooxml.target(package, part, "/notesSlide")
    if notes is not None:
        for shape in _shapes(ooxml.xml(package, notes)):
            if any(ooxml.local(e.tag) == "ph" and e.get("type") == "body" for e in shape.iter()):
                result.lines.extend(_paragraphs(shape))
    return result


def _shapes(root: ET.Element) -> list[ET.Element]:
    return [e for e in root.iter() if ooxml.local(e.tag) in {"sp", "graphicFrame"}]


def _paragraphs(shape: ET.Element) -> list[str]:
    lines: list[str] = []
    for paragraph in shape.iter():
        if ooxml.local(paragraph.tag) != "p":
            continue
        text = "".join(
            (e.text or "") if ooxml.local(e.tag) == "t" else "\n"
            for e in paragraph.iter()
            if ooxml.local(e.tag) in {"t", "br"}
        )
        lines.extend(line.strip() for line in text.split("\n") if line.strip())
    return lines
