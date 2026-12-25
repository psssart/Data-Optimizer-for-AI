"""Reading Office Open XML packages (.pptx, .docx, .xlsx) with the standard library only.

An Office file is a zip of XML parts linked by relationship parts (``_rels/*.rels``).
This module opens the package safely and gives the inspectors of each format what they
share: the failure reports, part lookup and parsing, the document's core properties, and
the lines of baseline text with their monospace marks.

Parts are read with limits: a part larger than ``MAX_PART_BYTES``, or one that declares
a DTD (which Office never writes, and which entity expansion would need), makes the
package damaged. An encrypted file (saved with a password to open) is a different
container, an OLE compound file, as is a legacy binary file (.ppt, .doc) renamed to the
new extension; both are reported, neither can be opened.
"""

from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from dataopt.core.inspection import (
    InspectionResult,
    InspectionStatus,
    MonospaceLine,
    PageInfo,
    PageText,
    TextLayer,
    failed_inspection,
    file_sha256,
)

MAX_PART_BYTES = 64 * 1024 * 1024
"""Largest XML part read; a bigger one is treated as damaged (or a zip bomb)."""

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ENCRYPTION_INFO = "EncryptionInfo".encode("utf-16-le")
_REL_OFFICE_DOCUMENT = "/officeDocument"
_REL_CORE_PROPERTIES = "/core-properties"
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


class DamagedPackage(Exception):
    """The package is a zip but not a readable document of its format."""


@dataclass(frozen=True)
class PackageKind:
    """How one Office format is named in failure reports."""

    noun: str
    """What a file is, e.g. ``presentation``."""
    application: str
    """The application that saves it, e.g. ``PowerPoint``."""
    extension: str
    """Its usual extension, e.g. ``.pptx``."""
    legacy_extension: str
    """The binary format it replaced, e.g. ``.ppt``."""


ReadPackage = Callable[[zipfile.ZipFile, int, str], InspectionResult]
"""Reads an opened package, given its size in bytes and SHA-256."""


def inspect_package(path: Path, kind: PackageKind, read: ReadPackage) -> InspectionResult:
    """Open the package at ``path`` and ``read`` it; a file that cannot be opened, is
    encrypted, legacy or damaged is reported as a failed inspection."""
    try:
        size = path.stat().st_size
        sha256 = file_sha256(path)
        with path.open("rb") as handle:
            head = handle.read(len(_OLE_MAGIC))
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))

    if head == _OLE_MAGIC:
        return _ole_container(path, kind, size, sha256)
    try:
        with zipfile.ZipFile(path) as package:
            return read(package, size, sha256)
    except OSError as exc:
        return failed_inspection(
            InspectionStatus.UNREADABLE, str(exc), size_bytes=size, sha256=sha256
        )
    except (zipfile.BadZipFile, DamagedPackage, ET.ParseError, ValueError, KeyError) as exc:
        message = f"Not a valid {kind.application} {kind.noun}"
        detail = str(exc)
        return failed_inspection(
            InspectionStatus.INVALID,
            f"{message}: {detail}" if detail else message,
            size_bytes=size,
            sha256=sha256,
        )


def _ole_container(path: Path, kind: PackageKind, size: int, sha256: str) -> InspectionResult:
    """An OLE compound file: an encrypted package, or a legacy binary file renamed."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return failed_inspection(InspectionStatus.UNREADABLE, str(exc))
    if _ENCRYPTION_INFO in data:
        return failed_inspection(
            InspectionStatus.PASSWORD_PROTECTED,
            f"The {kind.noun} is encrypted with a password; remove the password in "
            f"{kind.application} and save it again",
            size_bytes=size,
            sha256=sha256,
        )
    return failed_inspection(
        InspectionStatus.INVALID,
        f"Not a {kind.extension} file (a legacy binary {kind.legacy_extension}?); save it as "
        f"{kind.extension} in {kind.application}",
        size_bytes=size,
        sha256=sha256,
    )


def text_layer(pages: list[PageInfo]) -> TextLayer | None:
    """How many of the pages have text: all, some or none."""
    if not pages:
        return None
    with_text = sum(1 for p in pages if p.has_text)
    if with_text == len(pages):
        return TextLayer.FULL
    return TextLayer.PARTIAL if with_text else TextLayer.NONE


# --- package structure -------------------------------------------------------------


def main_part(package: zipfile.ZipFile, kind: PackageKind) -> str:
    """The name of the package's main part (``ppt/presentation.xml``, ...)."""
    part = related_part(package, "", _REL_OFFICE_DOCUMENT)
    if part is None:
        raise DamagedPackage(f"no {kind.noun} part")
    return part


def related_part(package: zipfile.ZipFile, source: str, type_suffix: str) -> str | None:
    """The first part of the package that ``source`` relates to with a relationship type
    ending in ``type_suffix``, or ``None``."""
    for kind, part in relationships(package, source).values():
        if kind.endswith(type_suffix) and part in package.NameToInfo:
            return part
    return None


def relationships(package: zipfile.ZipFile, source: str) -> dict[str, tuple[str, str]]:
    """``{relationship id: (type, target part name)}`` of a part ("" for the package)."""
    folder, name = posixpath.split(source)
    rels_name = posixpath.join(folder, "_rels", f"{name}.rels")
    if rels_name not in package.NameToInfo:
        return {}
    found: dict[str, tuple[str, str]] = {}
    for rel in parse(package, rels_name):
        if local(rel.tag) != "Relationship" or rel.get("TargetMode") == "External":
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


def parse(package: zipfile.ZipFile, name: str) -> ET.Element:
    """Parse one XML part, within the size limit and without a DTD."""
    return ET.fromstring(read_part(package, name))


def read_part(package: zipfile.ZipFile, name: str) -> bytes:
    """The bytes of one XML part, within the size limit and without a DTD. For a part too
    large to hold as a tree (a worksheet), parse them with ``ET.iterparse``."""
    info = package.getinfo(name)
    if info.file_size > MAX_PART_BYTES:
        raise DamagedPackage(f"{name} is too large ({info.file_size} bytes)")
    with package.open(info) as handle:
        data = handle.read(MAX_PART_BYTES + 1)
    if len(data) > MAX_PART_BYTES:
        raise DamagedPackage(f"{name} is too large")
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        raise DamagedPackage(f"{name} declares a DTD, which Office files never do")
    return data


def local(tag: str) -> str:
    """An element's name without its namespace: Strict and Transitional files differ
    only in namespaces."""
    return tag.rsplit("}", 1)[-1]


def child(element: ET.Element | None, name: str) -> ET.Element | None:
    """The first child with this local name."""
    return next(children(element, name), None)


def children(element: ET.Element | None, name: str) -> Iterator[ET.Element]:
    """The children with this local name."""
    if element is None:
        return iter(())
    return (item for item in element if local(item.tag) == name)


def namespaced_id(element: ET.Element) -> str | None:
    """The ``r:id`` attribute, whatever its namespace (it differs in Strict files)."""
    for key, value in element.attrib.items():
        if key.startswith("{") and local(key) == "id":
            return value
    return None


def metadata(package: zipfile.ZipFile) -> dict[str, str]:
    """The core properties (title, author, dates...), under the keys PDFs use."""
    part = related_part(package, "", _REL_CORE_PROPERTIES)
    if part is None:
        return {}
    found: dict[str, str] = {}
    for element in parse(package, part):
        key = _CORE_PROPERTIES.get(local(element.tag))
        if key and element.text and element.text.strip():
            found[key] = element.text.strip()
    return found


# --- baseline text -----------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """A line of baseline text."""

    text: str
    monospace: bool = False
    """Set (mostly) in a monospace typeface: code, as a rule."""
    starts: bool = False
    """The first line of a listing the source marks as one (``MonospaceLine.starts``)."""


def join_bodies(bodies: Iterable[list[Line]]) -> list[Line]:
    """Text bodies with text, a blank line between them."""
    lines: list[Line] = []
    for body in bodies:
        if not any(line.text.strip() for line in body):
            continue
        if lines:
            lines.append(Line(""))
        lines.extend(body)
    return lines


def page_text(number: int, lines: list[Line]) -> PageText:
    """The baseline text of one unit. Indentation of a monospace line is given by its
    leading whitespace, in characters (a tab counts as four)."""
    monospace = []
    for index, line in enumerate(lines):
        if line.monospace and line.text.strip():
            expanded = line.text.expandtabs(4)
            indent = len(expanded) - len(expanded.lstrip())
            monospace.append(
                MonospaceLine(line=index, x=float(indent), advance=1.0, starts=line.starts)
            )
    text = "\n".join(line.text for line in lines)
    return PageText(number=number, text=text, monospace=monospace)
