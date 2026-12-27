"""Markdown syntax the checks take out to get at the text: images, links and HTML tags."""

from __future__ import annotations

import re

_LABEL = r"(?:\\.|[^\[\]\\]|\[(?:\\.|[^\[\]\\])*\])*"
"""Text in square brackets, which may hold escaped ones or one more pair (``[[18]](…)``)."""
_DESTINATION = r"(?:<[^<>\n]*>|[^()]*(?:\([^()]*\)[^()]*)*)"
"""An address (and title), which may hold pairs of parentheses (``/wiki/Set_(maths)``)."""

IMAGE = re.compile(rf"!\[{_LABEL}\]\({_DESTINATION}\)")
LINK = re.compile(rf"\[({_LABEL})\]\({_DESTINATION}\)")
"""Group 1 is the link's text."""
_ATTRIBUTE = r"""\s+[A-Za-z_:][\w:.-]*(?:\s*=\s*(?:"[^"\n]*"|'[^'\n]*'|[^\s"'=<>`]+))?"""
HTML_TAG = re.compile(
    rf"<[A-Za-z][\w:-]*(?:{_ATTRIBUTE})*\s*/?>|</[A-Za-z][\w:-]*\s*>"
    r"|<[A-Za-z][A-Za-z0-9+.-]+:[^\s<>]*>|<[!?][^>\n]*>"
)
"""A tag, a link in angle brackets or a comment, as Markdown reads them. ``<1776>`` and
``<LETTER KA, COMBINING MARK>`` are text."""
