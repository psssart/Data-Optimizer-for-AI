"""Image links in Markdown: find them, point them elsewhere, or replace them.

Engines link their extracted pictures as ``![alt](path)`` or, inside HTML (tables),
as ``<img src="path">``. Paths are relative to the work directory. Only links whose
destination is a given path are touched; other text is left exactly as it was.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from urllib.parse import unquote

IMAGE_PLACEHOLDER = "<!-- image -->"
"""What marks a picture in the Markdown when images are placeholders."""

_MD_IMAGE = re.compile(
    r"!\[(?:[^\]\\\n]|\\.)*\]"  # ![alt]
    r"\(\s*(?P<dest><[^<>\n]*>|[^\s()<>]*(?:\([^\s()]*\)[^\s()<>]*)*)"  # (destination
    r"(?P<title>\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*\)"  # "title")
)
_HTML_IMAGE = re.compile(
    r"(?P<head><img\b[^>]*?\bsrc\s*=\s*)(?P<quote>[\"'])(?P<dest>[^\"'>]*)(?P=quote)[^>]*>",
    re.IGNORECASE,
)


def normalize_destination(dest: str) -> str:
    """A link destination as a relative path: no ``<>``, ``./`` or percent-encoding."""
    dest = dest.strip()
    if dest.startswith("<") and dest.endswith(">"):
        dest = dest[1:-1]
    dest = unquote(dest)
    while dest.startswith("./"):
        dest = dest[2:]
    return dest


def image_links(markdown: str) -> list[str]:
    """The destinations of all image links, normalized, in order of appearance."""
    found = [(m.start(), m.group("dest")) for m in _MD_IMAGE.finditer(markdown)]
    found += [(m.start(), m.group("dest")) for m in _HTML_IMAGE.finditer(markdown)]
    return [normalize_destination(dest) for _, dest in sorted(found)]


def rewrite_image_links(markdown: str, new_destination: Callable[[str], str | None]) -> str:
    """Point image links elsewhere.

    ``new_destination`` gets each normalized destination and returns the new one,
    already encoded for a URL, or ``None`` to keep the link as it is.
    """

    def swap(match: re.Match[str]) -> str:
        new = new_destination(normalize_destination(match.group("dest")))
        if new is None:
            return match.group(0)
        start, end = (index - match.start() for index in match.span("dest"))
        text = match.group(0)
        return text[:start] + new + text[end:]

    return _HTML_IMAGE.sub(swap, _MD_IMAGE.sub(swap, markdown))


def replace_image_links(markdown: str, paths: Collection[str], replacement: str) -> str:
    """Replace each image link to one of ``paths`` with ``replacement``.

    With an empty replacement a line left blank is removed, and so is the blank line
    that separated it from the next paragraph, so no extra empty lines remain.
    """
    wanted = {normalize_destination(path) for path in paths}
    sentinel = "\x00image\x00"

    def replace(match: re.Match[str]) -> str:
        if normalize_destination(match.group("dest")) in wanted:
            return sentinel
        return match.group(0)

    marked = _HTML_IMAGE.sub(replace, _MD_IMAGE.sub(replace, markdown))
    if sentinel not in marked:
        return markdown
    if replacement:
        return marked.replace(sentinel, replacement)

    lines = marked.split("\n")
    kept: list[str] = []
    skip_blank = False
    for line in lines:
        if sentinel in line:
            line = line.replace(sentinel, "")
            if not line.strip():
                # A picture paragraph: drop it, and one of the blank lines around it.
                skip_blank = not kept or not kept[-1].strip()
                continue
        if skip_blank and not line.strip():
            skip_blank = False
            continue
        skip_blank = False
        kept.append(line)
    return "\n".join(kept)
