"""Office Open XML package reading for the fake engine's .pptx, .docx and .xlsx readers.

Engines can't import the core, so this is a small copy of what they need: follow
relationships and parse parts, refusing oversized parts and DTDs.
"""

from __future__ import annotations

import posixpath
import xml.etree.ElementTree as ET
import zipfile

MAX_PART_BYTES = 64 * 1024 * 1024
READ_ERRORS = (zipfile.BadZipFile, KeyError, IndexError, ET.ParseError, ValueError, OSError)
"""What reading a damaged package raises; readers turn these into ``PackageError``."""


class PackageError(Exception):
    """Not a readable Office document."""


def rels(package: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """Relationship id → (type, target part) of ``part`` ("" for the package)."""
    folder, name = posixpath.split(part)
    rels_part = posixpath.join(folder, "_rels", f"{name}.rels")
    if rels_part not in package.namelist():
        return {}
    found: dict[str, tuple[str, str]] = {}
    for rel in xml(package, rels_part):
        target = rel.get("Target", "")
        if rel.get("TargetMode") == "External":
            continue
        resolved = target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
        found[rel.get("Id", "")] = (rel.get("Type", ""), posixpath.normpath(resolved))
    return found


def target(package: zipfile.ZipFile, part: str, rel_type: str) -> str | None:
    """The first part ``part`` relates to with a type ending in ``rel_type``."""
    return next((t for kind, t in rels(package, part).values() if kind.endswith(rel_type)), None)


def xml(package: zipfile.ZipFile, part: str) -> ET.Element:
    if package.getinfo(part).file_size > MAX_PART_BYTES:
        raise PackageError(f"part {part} is too large")
    data = package.read(part)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise PackageError(f"part {part} declares a DOCTYPE")
    return ET.fromstring(data)


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]
