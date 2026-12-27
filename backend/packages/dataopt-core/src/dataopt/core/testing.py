"""Test helpers shared by all dataopt packages.

``build_pdf`` writes small but valid PDFs from plain Python data, so tests can define
their documents in code instead of shipping binary fixtures (``build_pptx``,
``build_docx`` and ``build_xlsx`` do the same for Office files). ``openai_stub`` serves an
OpenAI-compatible chat-completions API on loopback for AI-assisted optimization tests.
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer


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


@contextlib.contextmanager
def openai_stub(answer: Callable[[str], str]) -> Iterator[str]:
    """Serve ``POST /v1/chat/completions`` answering ``answer(last message)``; yields the
    base URL (``http://127.0.0.1:<port>/v1``). Usage is reported as 40 + 10 tokens."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            payload = json.dumps(
                {
                    "choices": [
                        {
                            "message": {"content": answer(body["messages"][-1]["content"])},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 10},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    finally:
        httpd.shutdown()
        httpd.server_close()


from dataopt.core.testing_docx import Para, Raw, Table, TextBox, build_docx  # noqa: E402
from dataopt.core.testing_pptx import Slide, build_pptx  # noqa: E402
from dataopt.core.testing_xlsx import Cell, Sheet, build_xlsx  # noqa: E402
from dataopt.engine_sdk.testing_book import Chapter, build_epub  # noqa: E402

__all__ = [
    "Cell",
    "Chapter",
    "Code",
    "PageSpec",
    "Para",
    "Raw",
    "Sheet",
    "Slide",
    "Table",
    "TextBox",
    "build_docx",
    "build_epub",
    "build_pdf",
    "build_pptx",
    "build_xlsx",
    "openai_stub",
]
