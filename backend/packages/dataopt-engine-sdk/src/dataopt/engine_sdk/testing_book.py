"""Small EPUB books for tests, written with the standard library."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html import escape

_CONTAINER = (
    '<?xml version="1.0"?>'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" '
    'media-type="application/oebps-package+xml"/></rootfiles></container>'
)


@dataclass(frozen=True)
class Chapter:
    body: str | bytes
    """What is in ``<body>``, or the whole file when it is bytes or starts with ``<?xml``."""
    name: str = ""
    """Its file in ``OEBPS``; ``ch1.xhtml`` and so on when empty."""
    linear: bool = True
    media_type: str = "application/xhtml+xml"
    properties: str = ""
    in_spine: bool = True
    in_archive: bool = True


def xhtml(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><!DOCTYPE html>'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops">'
        f"<head><title>Section</title></head><body>{body}</body></html>"
    )


def build_epub(
    chapters: Sequence[Chapter | str],
    *,
    title: str = "A book",
    authors: Sequence[str] = ("Ann Author",),
    metadata: str = "",
    guide: str = "",
    files: Mapping[str, bytes] | None = None,
    media_types: Mapping[str, str] | None = None,
) -> bytes:
    """An EPUB 3 book. ``guide`` is the content of the package's ``<guide>``, ``metadata`` more
    of its metadata; ``files`` are further files by their full name in the archive, listed in
    the package when ``media_types`` has their type."""
    items, spine = [], []
    contents: dict[str, bytes] = {}
    for index, given in enumerate(chapters, start=1):
        chapter = Chapter(given) if isinstance(given, str) else given
        name = chapter.name or f"ch{index}.xhtml"
        body = chapter.body
        if isinstance(body, str):
            body = (body if body.startswith("<?xml") else xhtml(body)).encode()
        if chapter.in_archive:
            contents[f"OEBPS/{name}"] = body
        properties = f' properties="{chapter.properties}"' if chapter.properties else ""
        items.append(
            f'<item id="s{index}" href="{escape(name)}" '
            f'media-type="{chapter.media_type}"{properties}/>'
        )
        if chapter.in_spine:
            linear = "" if chapter.linear else ' linear="no"'
            spine.append(f'<itemref idref="s{index}"{linear}/>')
    for index, (name, media_type) in enumerate((media_types or {}).items()):
        href = name.removeprefix("OEBPS/")
        items.append(f'<item id="f{index}" href="{escape(href)}" media-type="{media_type}"/>')
    creators = "".join(f"<dc:creator>{escape(a)}</dc:creator>" for a in authors)
    package = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="id">x</dc:identifier><dc:title>{title}</dc:title>'
        f"<dc:language>en</dc:language>{creators}{metadata}</metadata>"
        f"<manifest>{''.join(items)}</manifest><spine>{''.join(spine)}</spine>"
        f"{f'<guide>{guide}</guide>' if guide else ''}</package>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
        written = {
            "META-INF/container.xml": _CONTAINER.encode(),
            "OEBPS/content.opf": package.encode(),
            **contents,
            **(files or {}),
        }
        for name, data in written.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def encryption(paths: Mapping[str, str]) -> bytes:
    """``META-INF/encryption.xml`` for files by their full name, with each one's algorithm."""
    entries = "".join(
        '<enc:EncryptedData xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
        f'<enc:EncryptionMethod Algorithm="{algorithm}"/>'
        f'<enc:CipherData><enc:CipherReference URI="{escape(path)}"/></enc:CipherData>'
        "</enc:EncryptedData>"
        for path, algorithm in paths.items()
    )
    return (
        '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        f"{entries}</encryption>"
    ).encode()
