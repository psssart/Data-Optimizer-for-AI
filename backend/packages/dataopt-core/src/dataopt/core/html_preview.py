"""An HTML page made safe to show next to its Markdown.

The page is untrusted. The Preview screen shows it in a frame without any permission
(``sandbox=""``), and three things here keep it from doing anything but being looked at:

- What runs, loads or leads away is not written: scripts, event handlers, frames, embedded
  objects, media, linked stylesheets, redirects, and the addresses of links and forms.
- Images are embedded: those in the page, and files in its folder or below, by the same rules as
  for the conversion (``dataopt.engine_sdk.webpage_copy``). Others are left out and counted.
- A content security policy of its own allows only what is in the document, so a style that asks
  for an address gets nothing either.

Otherwise it is the original page: menus and hidden text are not left out, unlike in the
conversion. The page's source comes along as text. The file is only read.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from pydantic import BaseModel

from dataopt.core.html_inspection import MAX_BYTES
from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.webpage import Element
from dataopt.engine_sdk.webpage_copy import ImageSource, PageImages

MAX_SOURCE_CHARS = 2_000_000
"""More would only slow the preview down: it is mostly pictures written into the page."""
POLICY = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; "
    "base-uri 'none'; form-action 'none'"
)

_DROPPED = frozenset(
    [
        "applet",
        "audio",
        "base",
        "embed",
        "frame",
        "frameset",
        "iframe",
        "link",
        "meta",
        "noembed",
        "noframes",
        "noscript",
        "object",
        "param",
        "portal",
        "script",
        "source",
        "template",
        "title",
        "track",
        "video",
    ]
)
_DROPPED_ATTRIBUTES = frozenset(
    [
        "action",
        "autofocus",
        "background",
        "data",
        "formaction",
        "href",
        "lowsrc",
        "ping",
        "poster",
        "src",
        "srcdoc",
        "srcset",
        "target",
        "xlink:href",
    ]
)
"""Attributes that load, lead away or grab the focus; ``src`` of images and links within the
page are written back."""
_RAW_TEXT = frozenset({"listing", "plaintext", "xmp"})
"""Elements whose content browsers don't read as markup: written as ``pre``."""
_NAME = re.compile(r"[a-z][a-z0-9_-]*")
_ATTRIBUTE = re.compile(r"[a-z_][a-z0-9_:.-]*")


class PagePreview(BaseModel):
    """An HTML page, or a section of a book, to show in a sandboxed frame."""

    html: str
    """The whole document, for the frame's ``srcdoc``. It fetches nothing."""
    images_left_out: int
    """Images that are on the web, outside the page's folder, missing or unreadable."""
    source: str
    """The file as written, decoded: to read as text, never as a page."""
    source_truncated: bool = False
    """``source`` is only the first ``MAX_SOURCE_CHARS`` characters."""


class PageUnreadable(Exception):
    """The page can't be shown. The text is for people."""


def page_preview(path: Path) -> PagePreview:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise PageUnreadable(f"The page is larger than {MAX_BYTES // 1024**2} MiB.")
        text = webpage.decode(path.read_bytes()).text
    except OSError as exc:
        raise PageUnreadable(str(exc)) from exc
    if "\0" in text:
        raise PageUnreadable("Not an HTML page: the file holds binary data.")
    xml = path.suffix.lower() == ".xhtml" or webpage.is_xml(text)
    root = webpage.parse(text, xml=xml)
    return safe_page(root, PageImages(path.parent, root), text)


def safe_page(root: Element, images: ImageSource, source: str) -> PagePreview:
    """The page of a tree, written anew without what runs, loads or leads away. ``source``: the
    text it was read from."""
    parts = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{html.escape(POLICY)}">'
        "</head><body>"
    ]
    _write(root, images, parts)
    parts.append("</body></html>")
    return PagePreview(
        html="".join(parts),
        images_left_out=images.problems.total(),
        source=source[:MAX_SOURCE_CHARS],
        source_truncated=len(source) > MAX_SOURCE_CHARS,
    )


def _write(element: Element, images: ImageSource, parts: list[str]) -> None:
    for child in element.children:
        if isinstance(child, str):
            parts.append(html.escape(child, quote=False))
        elif child.tag == "style":
            # Read as it is up to "</style", which can only be here from an XHTML file.
            style = child.text().replace("</", "<\\/")
            parts.append(f"<style>{style}</style>")
        elif child.tag == "head":
            _write(child, images, parts)
        elif child.tag not in _DROPPED and _NAME.fullmatch(child.tag):
            tag = "pre" if child.tag in _RAW_TEXT else child.tag
            parts.append(f"<{tag}{_attributes(child, images)}>")
            if tag not in webpage.VOID:
                _write(child, images, parts)
                parts.append(f"</{tag}>")
        elif child.tag not in _DROPPED:
            _write(child, images, parts)  # broken markup: its text is still shown


def _attributes(element: Element, images: ImageSource) -> str:
    kept = {
        name: value
        for name, value in element.attrs.items()
        if _ATTRIBUTE.fullmatch(name)
        and not name.startswith("on")
        and name not in _DROPPED_ATTRIBUTES
    }
    if element.tag == "img" and (source := images.source(element)):
        kept["src"] = source
    target = element.attrs.get("href", "").strip()
    if element.tag == "a" and target.startswith("#"):
        kept["href"] = target
    return "".join(f' {name}="{html.escape(value)}"' for name, value in kept.items())
