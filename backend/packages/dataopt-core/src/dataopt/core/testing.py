"""Test helpers shared by all dataopt packages.

``build_pdf`` writes small but valid PDFs from plain Python data, so tests can define
their documents in code instead of shipping binary fixtures.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Code:
    """A line set in Courier, indented by its leading spaces (6 pt each, as Courier 10 pt)."""

    text: str


PageSpec = Sequence[str | Code] | None
"""Lines of text on a page, or ``None`` for a page without a text layer (like a scan)."""


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content_stream(lines: PageSpec) -> bytes:
    if lines is None:
        # A filled rectangle: visible content, but no text layer.
        return b"0.5 g 72 72 468 648 re f"
    ops = []
    y = 720
    for line in lines:
        if isinstance(line, Code):
            indent = len(line.text) - len(line.text.lstrip(" "))
            text, font, x = line.text.lstrip(" "), "/F2 10", 72 + 6 * indent
        else:
            text, font, x = line, "/F1 12", 72
        ops.append(f"BT {font} Tf {x} {y} Td ({_escape(text)}) Tj ET")
        y -= 14
    return "\n".join(ops).encode("latin-1")


def build_pdf(pages: Sequence[PageSpec]) -> bytes:
    """Return the bytes of a minimal PDF with one entry of ``pages`` per page."""
    objects: list[bytes] = []
    page_ids = [5 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    for i, lines in enumerate(pages):
        stream = _content_stream(lines)
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
            f"/Contents {page_ids[i] + 1} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")

    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    ).encode()
    return bytes(out)
