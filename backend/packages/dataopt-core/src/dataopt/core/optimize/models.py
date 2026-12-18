"""Optimization modes, the change log and the stored record (``optimization.json``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import cached_property

from pydantic import BaseModel

from dataopt.core.inspection import BaselineSource
from dataopt.core.segments import segment_markdown
from dataopt.engine_sdk.models import Block


class OptimizationMode(StrEnum):
    NONE = "none"
    """Export the engine's Markdown as converted."""
    LOSSLESS = "lossless"
    """Formatting only: whitespace, line endings, heading markers and the dashes of table
    delimiter rows. No word changes."""
    RULES = "rules"
    """Lossless formatting, verified removal of repeated page headers and footers, and
    heading levels without gaps. Duplicate paragraphs are flagged, never removed."""


class ChangeEffect(StrEnum):
    """What a change does to the content; verification accepts nothing else."""

    FORMAT = "format"
    """Whitespace only."""
    REMOVE_LINE = "remove_line"
    """The whole line (``before``) is removed."""
    HEADING_LEVEL = "heading_level"
    """Only the number of ``#`` markers of a heading changes (``before`` → ``after``)."""
    TABLE_DELIMITER = "table_delimiter"
    """A table's delimiter row is rewritten with the same cells and alignment
    (``|:----|`` → ``|:---|``)."""


class Change(BaseModel):
    """One modification of the raw Markdown."""

    rule: str
    line: int
    """1-based line of ``raw.md`` (line endings normalized) where the change is."""
    page: int | None
    """Source page of that line (``dataopt.core.segments``); ``None`` when unknown."""
    count: int = 1
    """Lines affected, e.g. blank lines removed."""
    message: str
    before: str | None = None
    after: str | None = None
    effect: ChangeEffect = ChangeEffect.FORMAT


class Flag(BaseModel):
    """Something a mode found but did not change: for people to review."""

    rule: str
    line: int
    """1-based line of ``raw.md`` (line endings normalized)."""
    page: int | None
    message: str
    text: str | None = None
    """An excerpt of the line or paragraph."""


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    """Every non-whitespace character and every protected part is unchanged, apart from
    the recorded line removals, heading levels and table delimiter rows
    (:class:`ChangeEffect`)."""
    FAILED = "failed"
    """The result was discarded: the raw Markdown is exported instead."""


class Verification(BaseModel):
    status: VerificationStatus
    content_preserved: bool
    """The non-whitespace characters, in order, are the same once the recorded content
    changes are applied to the raw Markdown."""
    protected_preserved: bool
    """Code, mathematics, HTML and inline spans are the same, byte for byte."""
    message: str
    content_changes: int = 0
    """Recorded line removals and heading levels the verification accounted for."""


class OptimizationSummary(BaseModel):
    mode: OptimizationMode
    optimizer_version: int
    status: VerificationStatus
    changes: int
    """Changed lines, all rules together."""
    rules: dict[str, int]
    """Changed lines per rule."""
    flags: int = 0
    """Things found but left unchanged (``OptimizationRecord.flags``)."""


class OptimizationRecord(BaseModel):
    """Stored next to ``raw.md`` as ``optimization.json``; ``raw.md`` is never changed."""

    mode: OptimizationMode
    optimizer_version: int
    optimized_at: datetime
    raw_sha256: str
    optimized_sha256: str | None
    """Of ``optimized.md``; ``None`` when verification failed and nothing was kept."""
    verification: Verification
    rules: dict[str, int]
    changes: list[Change]
    """Every change, in line order."""
    flags: list[Flag] = []
    """Found but left unchanged, in line order."""

    def summary(self) -> OptimizationSummary:
        return OptimizationSummary(
            mode=self.mode,
            optimizer_version=self.optimizer_version,
            status=self.verification.status,
            changes=sum(self.rules.values()),
            rules=self.rules,
            flags=len(self.flags),
        )


@dataclass(frozen=True)
class OptimizeInput:
    """A stored conversion, as the modes see it."""

    markdown: str
    """``raw.md`` exactly as converted."""
    blocks: list[Block] = field(default_factory=list)
    baseline: dict[int, str] = field(default_factory=dict)
    """The source's own text per 1-based page; empty when it was not extracted."""
    source: BaselineSource = BaselineSource.PDF_TEXT_LAYER
    """What the baseline is; only a PDF text layer can confirm a header or footer."""

    @cached_property
    def line_pages(self) -> list[int | None]:
        """Source page of every line of the normalized Markdown (index 0 = line 1)."""
        text = normalize_line_endings(self.markdown)
        pages: list[int | None] = []
        for segment in segment_markdown(text, self.blocks)[0]:
            lines = segment.markdown.count("\n") + (0 if segment.markdown.endswith("\n") else 1)
            pages += [segment.page] * lines
        return pages

    def page_of(self, line: int) -> int | None:
        pages = self.line_pages
        return pages[line - 1] if 0 < line <= len(pages) else None


@dataclass
class OptimizeResult:
    text: str
    changes: list[Change]
    """Every change, by line of the input, in line order."""
    flags: list[Flag] = field(default_factory=list)


def normalize_line_endings(markdown: str) -> str:
    """The Markdown as the rules see it: no byte order mark, LF line endings."""
    return markdown.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
