"""Word documents for Marker: its own route, checked first and its losses counted.

Marker reads a DOCX with its ``DocumentProvider``: mammoth turns the document into
HTML, WeasyPrint lays that out as an A4 PDF, and Marker's PDF pipeline reads the PDF.
The adapter uses that route as it is. It checks the file and the libraries first, so
an encrypted file or a missing Pango library gets its own error rather than Marker's
"Failed to convert", and it counts the equations, which mammoth drops.

The drawn PDF's pages are not the document's: every block belongs to the one unit of
the document, without a box.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree

from dataopt.engine_sdk import EngineError, EngineWarning, ErrorCode
from dataopt.engines.marker import presentation

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
"""Encrypted Office files are OLE compound files, not ZIP packages."""

_MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"
_PARTS = ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml")
"""The parts mammoth reads text from: the body and the notes."""
_MAX_PART = 64 * 1024 * 1024


def check(path: Path) -> None:
    """Raise the engine error saying why Marker cannot read the document, if it cannot."""
    if not path.is_file():
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {path}")
    with path.open("rb") as file:
        if file.read(len(_OLE_MAGIC)) == _OLE_MAGIC:
            raise EngineError(
                ErrorCode.PASSWORD_REQUIRED,
                "The document is encrypted; Marker cannot open password-protected files.",
            )
    if not zipfile.is_zipfile(path):
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, "Cannot open the document: it is not a DOCX package."
        )
    presentation.load_weasyprint()
    try:
        import mammoth  # noqa: F401
    except ImportError as exc:
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE,
            "mammoth is not installed in Marker's environment; reinstall the engine.",
        ) from exc


def equation_count(path: Path) -> int:
    """Equations in the body and the notes (nested ones count once); 0 if unreadable."""
    count = 0
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            for name in _PARTS:
                if name not in names or archive.getinfo(name).file_size > _MAX_PART:
                    continue
                count += _outer_equations(ElementTree.fromstring(archive.read(name)))
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError):
        return 0
    return count


def _outer_equations(root: ElementTree.Element) -> int:
    count = 0
    stack = [root]
    while stack:
        for child in stack.pop():
            if child.tag == _MATH:
                count += 1  # not looking inside it
            else:
                stack.append(child)
    return count


def equations_warning(count: int) -> EngineWarning | None:
    if count == 0:
        return None
    return EngineWarning(
        code="equations_not_read",
        message=f"Marker reads Word documents through mammoth, which drops equations; "
        f"{count} equation(s) are missing from its output.",
    )
