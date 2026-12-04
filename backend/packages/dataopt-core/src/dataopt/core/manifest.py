"""File manifest: the result of scanning an input directory (pipeline stages 1-2)."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class EntryIssue(StrEnum):
    """Problems detected for a single file during scanning.

    Issues are reported, never silently resolved: the user decides what to do.
    """

    OUTPUT_COLLISION = "output_collision"
    """Another source file maps to the same output path (e.g. ``a.pdf`` and ``a.PDF``)."""


class SkipReason(StrEnum):
    """Why a path was not scanned."""

    SYMLINK = "symlink"
    SYMLINK_LOOP = "symlink_loop"
    HIDDEN = "hidden"
    OUTPUT_DIRECTORY = "output_directory"
    PERMISSION_DENIED = "permission_denied"
    UNREADABLE = "unreadable"


class ManifestEntry(BaseModel):
    """A source document discovered during scanning."""

    model_config = ConfigDict(frozen=True)

    source_path: Path
    """Absolute path of the original file. Never written to."""
    relative_path: str
    """POSIX-style path relative to the input root, e.g. ``Math/Algebra/Linear.pdf``."""
    output_relative_path: str
    """POSIX-style mirrored output path, e.g. ``Math/Algebra/Linear.md``."""
    size_bytes: int
    modified_at: datetime
    issues: frozenset[EntryIssue] = frozenset()


class SkippedPath(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: Path
    reason: SkipReason
    detail: str | None = None


class Manifest(BaseModel):
    """Everything the pipeline needs to know about an input directory."""

    input_root: Path
    output_root: Path
    entries: list[ManifestEntry] = Field(default_factory=list)
    skipped: list[SkippedPath] = Field(default_factory=list)
    scanned_at: datetime

    @property
    def file_count(self) -> int:
        return len(self.entries)

    @property
    def has_issues(self) -> bool:
        return any(e.issues for e in self.entries)

    def output_path(self, entry: ManifestEntry) -> Path:
        """Absolute output path for an entry."""
        return self.output_root.joinpath(*entry.output_relative_path.split("/"))
