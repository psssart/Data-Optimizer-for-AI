"""File manifest: the result of scanning an input directory (pipeline stages 1-2)."""

from __future__ import annotations

from collections.abc import Sequence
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


class FollowedLink(BaseModel):
    """A symbolic link the scan followed (``ScanOptions.follow_symlinks``)."""

    model_config = ConfigDict(frozen=True)

    relative_path: str
    """POSIX-style path of the link itself, relative to the input root."""
    target: Path
    """The real path the link resolves to."""


class Manifest(BaseModel):
    """Everything the pipeline needs to know about an input directory."""

    input_root: Path
    output_root: Path
    entries: list[ManifestEntry] = Field(default_factory=list)
    skipped: list[SkippedPath] = Field(default_factory=list)
    links: list[FollowedLink] = Field(default_factory=list)
    """Followed symbolic links, folders and files, so they can be marked as such."""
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

    def select(self, relative_paths: Sequence[str] | None) -> list[ManifestEntry]:
        """Entries with these relative paths, in the given order without repeats.

        ``None`` selects every entry. Backslashes and leading/trailing slashes are
        normalized. Raises ``UnknownEntriesError`` naming every path not in the manifest.
        """
        if relative_paths is None:
            return list(self.entries)
        by_path = {e.relative_path: e for e in self.entries}
        wanted = [p.replace("\\", "/").strip("/") for p in relative_paths]
        missing = [p for p in wanted if p not in by_path]
        if missing:
            raise UnknownEntriesError(missing)
        return [by_path[p] for p in dict.fromkeys(wanted)]


class UnknownEntriesError(ValueError):
    def __init__(self, paths: list[str]) -> None:
        super().__init__(f"not among the scanned PDFs: {', '.join(paths)}")
        self.paths = paths
