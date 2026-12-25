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
HTML_TAG = re.compile(r"<[^>\n]+>")
