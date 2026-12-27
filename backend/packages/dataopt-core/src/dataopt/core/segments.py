"""Map the raw Markdown back to source pages, using the engine's blocks.

Used by the Preview (page-synced panes) and by quality checks that report per page.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel

from dataopt.engine_sdk.models import Block


class MarkdownSegment(BaseModel):
    """A run of the raw Markdown that starts with content from ``page``.

    Segments split the Markdown at line starts; joined in order they are the raw
    Markdown exactly. ``page`` is ``None`` for text before the first located block.
    """

    page: int | None
    markdown: str


class PageMapping(BaseModel):
    located_blocks: int
    """Blocks with a page whose text was found in the Markdown, in order."""
    unlocated_blocks: int
    """Blocks with a page and text that could not be found (reported, not guessed)."""
    hidden_blocks: int
    """Blocks the engine marked as not in the Markdown (``in_markdown: false``)."""
    pages_with_content: list[int]
    """Pages that start a segment, ascending."""


_LEADING_MARKUP = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+|>\s*|\d+[.)]\s+|\|\s*|\$\$\s*)*")
_MIN_NEEDLE = 4
_MAX_NEEDLE = 80
_SHORT_NEEDLE = 16
_SHORT_WINDOW = 2000
"""Short needles ("Proof.") are common words; they may only match close to the cursor."""
_WITNESSES = 6
"""Blocks after one found far ahead that are asked whether the text between was passed over."""


def _needle(text: str) -> str | None:
    """The first line of a block's text with Markdown markers removed."""
    for line in text.splitlines():
        stripped = _LEADING_MARKUP.sub("", line).strip()
        if len(stripped) >= _MIN_NEEDLE:
            return stripped[:_MAX_NEEDLE]
    return None


def _passes_over(
    markdown: str, following: Sequence[str | None], cursor: int, position: int
) -> bool:
    """Whether going on at ``position``, far ahead, would leave text of the blocks after this one
    behind: the block's own text is written differently, and the same words come up again
    later. Most of the next blocks say so by being found before it."""
    before = after = 0
    for needle in following:
        if needle is None or len(needle) <= _SHORT_NEEDLE:
            continue
        if markdown.find(needle, cursor, position) >= 0:
            before += 1
        elif markdown.find(needle, position) >= 0:
            after += 1
        if before + after == _WITNESSES:
            break
    return before > after


def segment_markdown(
    markdown: str, blocks: list[Block]
) -> tuple[list[MarkdownSegment], PageMapping]:
    """Split Markdown where content from a later page starts.

    Blocks are found in reading order by the first line of their text. A new segment
    starts at the line holding the first block of a higher page; going back to an
    earlier page (a footnote, a float) never splits. Blocks that cannot be found, or only
    beyond the blocks that follow them, are counted, not guessed.
    """
    needles = [
        None if b.page is None or b.metadata.get("in_markdown") is False else _needle(b.text)
        for b in blocks
    ]
    cursor = 0
    current_page: int | None = None
    starts: list[tuple[int, int]] = []
    located = unlocated = hidden = 0
    for index, block in enumerate(blocks):
        if block.page is None:
            continue
        if block.metadata.get("in_markdown") is False:
            hidden += 1
            continue
        needle = needles[index]
        if needle is None:
            continue
        end = len(markdown) if len(needle) > _SHORT_NEEDLE else cursor + _SHORT_WINDOW
        position = markdown.find(needle, cursor, end + len(needle))
        if position < 0 or (
            position - cursor > _SHORT_WINDOW
            and _passes_over(markdown, needles[index + 1 :], cursor, position)
        ):
            unlocated += 1
            continue
        located += 1
        cursor = position + len(needle)
        if current_page is not None and block.page <= current_page:
            continue
        current_page = block.page
        line_start = markdown.rfind("\n", 0, position) + 1
        if starts and line_start <= starts[-1][0]:
            # Two pages begin on the same line: the line stays with the earlier page.
            continue
        starts.append((line_start, block.page))

    segments: list[MarkdownSegment] = []
    if not starts or starts[0][0] > 0:
        first_end = starts[0][0] if starts else len(markdown)
        segments.append(MarkdownSegment(page=None, markdown=markdown[:first_end]))
    for number, (start, page) in enumerate(starts):
        end = starts[number + 1][0] if number + 1 < len(starts) else len(markdown)
        segments.append(MarkdownSegment(page=page, markdown=markdown[start:end]))
    if len(segments) > 1 and segments[0].page is None and not segments[0].markdown.strip():
        # Only blank lines before the first page: give them to that page.
        blank = segments.pop(0).markdown
        segments[0] = MarkdownSegment(page=segments[0].page, markdown=blank + segments[0].markdown)
    mapping = PageMapping(
        located_blocks=located,
        unlocated_blocks=unlocated,
        hidden_blocks=hidden,
        pages_with_content=[page for _, page in starts],
    )
    return segments, mapping
