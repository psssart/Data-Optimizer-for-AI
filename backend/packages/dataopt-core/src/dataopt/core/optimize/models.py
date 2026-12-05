"""Optimization modes, the change log and the stored record (``optimization.json``)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel


class OptimizationMode(StrEnum):
    NONE = "none"
    """Export the engine's Markdown as converted."""
    LOSSLESS = "lossless"
    """Formatting only: whitespace, line endings and heading markers. No word changes."""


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


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    """Every non-whitespace character and every protected part is unchanged."""
    FAILED = "failed"
    """The result was discarded: the raw Markdown is exported instead."""


class Verification(BaseModel):
    status: VerificationStatus
    content_preserved: bool
    """The non-whitespace characters, in order, are the same."""
    protected_preserved: bool
    """Code, mathematics, HTML and inline spans are the same, byte for byte."""
    message: str


class OptimizationSummary(BaseModel):
    mode: OptimizationMode
    optimizer_version: int
    status: VerificationStatus
    changes: int
    """Changed lines, all rules together."""
    rules: dict[str, int]
    """Changed lines per rule."""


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

    def summary(self) -> OptimizationSummary:
        return OptimizationSummary(
            mode=self.mode,
            optimizer_version=self.optimizer_version,
            status=self.verification.status,
            changes=sum(self.rules.values()),
            rules=self.rules,
        )
