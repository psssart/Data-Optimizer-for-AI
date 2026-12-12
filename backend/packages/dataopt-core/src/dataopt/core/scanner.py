"""Recursive input-directory scanning (pipeline stages 1-2).

The scanner only reads directory metadata. It never opens, modifies, or creates files.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict, field_validator

from dataopt.core.formats import supported_extensions
from dataopt.core.manifest import (
    EntryIssue,
    FollowedLink,
    Manifest,
    ManifestEntry,
    SkippedPath,
    SkipReason,
)

OUTPUT_EXTENSION = ".md"
INTERNAL_DIR_NAME = ".dataopt"
"""Where versions before 0.1 kept raw outputs inside the output root; never scanned."""


class ScanConfigError(ValueError):
    """The input/output directory combination is unsafe or invalid."""


class ScanOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    extensions: frozenset[str] | None = None
    """Lower-case source extensions to collect; matching is case-insensitive. ``None``
    (the default) collects every format the application supports, so new formats are
    picked up without changing saved settings."""

    @field_validator("extensions")
    @classmethod
    def _normalize_extensions(cls, value: frozenset[str] | None) -> frozenset[str] | None:
        if value is None:
            return None
        normalized = frozenset(
            ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in value
        )
        if not normalized or any(len(ext) < 2 for ext in normalized):
            raise ValueError("extensions must be non-empty, e.g. '.pdf'")
        unknown = normalized - supported_extensions()
        if unknown:
            supported = ", ".join(sorted(supported_extensions()))
            raise ValueError(
                f"unsupported extensions: {', '.join(sorted(unknown))} (supported: {supported})"
            )
        return normalized

    follow_symlinks: bool = False
    skip_hidden: bool = True

    @property
    def effective_extensions(self) -> frozenset[str]:
        """The extensions a scan collects: ``extensions``, or every supported one."""
        return supported_extensions() if self.extensions is None else self.extensions


def validate_roots(input_root: Path, output_root: Path) -> tuple[Path, Path]:
    """Resolve both roots and reject combinations that could touch the originals.

    Rules:
    * the input directory must exist;
    * output must differ from input;
    * input must not lie inside output, otherwise mirrored files could land inside
      the input tree. Output inside input is allowed and excluded from scanning.
    """
    input_root = input_root.expanduser()
    if not input_root.is_dir():
        raise ScanConfigError(f"Input directory does not exist: {input_root}")
    input_resolved = input_root.resolve(strict=True)
    output_resolved = output_root.expanduser().resolve()

    if output_resolved == input_resolved:
        raise ScanConfigError("Output directory must differ from the input directory.")
    if input_resolved.is_relative_to(output_resolved):
        raise ScanConfigError(
            "The input directory must not be inside the output directory; "
            "converted files could be written into the source tree."
        )
    return input_resolved, output_resolved


def output_relative_path(relative_source: str, variant: str | None = None) -> str:
    """Map ``Math/Calculus.pdf`` to ``Math/Calculus.md``.

    With ``variant`` (an engine id): ``Math/Calculus (variant).md``, the name of a
    conversion by another engine kept next to the first one.
    """
    pure = PurePosixPath(relative_source)
    if variant is None:
        return str(pure.with_suffix(OUTPUT_EXTENSION))
    return str(pure.with_name(f"{pure.stem} ({variant}){OUTPUT_EXTENSION}"))


@dataclass
class _ScanState:
    input_root: Path
    output_root: Path
    options: ScanOptions
    found: list[tuple[Path, str, os.stat_result]] = field(default_factory=list)
    skipped: list[SkippedPath] = field(default_factory=list)
    visited_dirs: set[Path] = field(default_factory=set)
    links: list[FollowedLink] = field(default_factory=list)

    def skip(self, path: Path, reason: SkipReason, detail: str | None = None) -> None:
        self.skipped.append(SkippedPath(path=path, reason=reason, detail=detail))


def scan_directory(
    input_root: Path,
    output_root: Path,
    options: ScanOptions | None = None,
) -> Manifest:
    """Recursively collect source documents and compute their mirrored output paths.

    ``input_root`` may also be one document: the manifest then holds only that file,
    with its folder as the input root.
    """
    options = options or ScanOptions()
    if input_root.expanduser().is_file():
        return _scan_file(input_root.expanduser(), output_root, options)
    input_resolved, output_resolved = validate_roots(input_root, output_root)

    state = _ScanState(input_root=input_resolved, output_root=output_resolved, options=options)
    state.visited_dirs.add(input_resolved)
    _walk(state, input_resolved, PurePosixPath())

    entries = _build_entries(state.found)
    return Manifest(
        input_root=input_resolved,
        output_root=output_resolved,
        entries=entries,
        skipped=sorted(state.skipped, key=lambda s: str(s.path)),
        links=sorted(state.links, key=lambda link: link.relative_path),
        scanned_at=datetime.now(UTC),
    )


def _scan_file(path: Path, output_root: Path, options: ScanOptions) -> Manifest:
    if not _matches_extension(path.name, options.effective_extensions):
        kinds = ", ".join(sorted(options.effective_extensions))
        raise ScanConfigError(f"Not a supported document ({kinds}): {path}")
    real = path.resolve(strict=True)
    input_resolved, output_resolved = validate_roots(real.parent, output_root)
    try:
        stat = real.stat()
    except OSError as exc:
        raise ScanConfigError(f"Cannot read {path}: {exc}") from exc
    return Manifest(
        input_root=input_resolved,
        output_root=output_resolved,
        entries=_build_entries([(real, real.name, stat)]),
        scanned_at=datetime.now(UTC),
    )


def _walk(state: _ScanState, directory: Path, relative: PurePosixPath) -> None:
    try:
        with os.scandir(directory) as it:
            children = sorted(it, key=lambda e: e.name)
    except PermissionError as exc:
        state.skip(directory, SkipReason.PERMISSION_DENIED, str(exc))
        return
    except OSError as exc:
        state.skip(directory, SkipReason.UNREADABLE, str(exc))
        return

    for child in children:
        path = Path(child.path)
        try:
            is_symlink = child.is_symlink()
            is_dir = child.is_dir(follow_symlinks=True)
        except OSError as exc:
            state.skip(path, SkipReason.UNREADABLE, str(exc))
            continue

        if is_dir:
            _visit_dir(state, child, path, relative / child.name, is_symlink)
        elif _matches_extension(child.name, state.options.effective_extensions):
            _visit_file(state, child, path, relative / child.name, is_symlink)


def _visit_dir(
    state: _ScanState,
    entry: os.DirEntry[str],
    path: Path,
    relative: PurePosixPath,
    is_symlink: bool,
) -> None:
    hidden = state.options.skip_hidden and entry.name.startswith(".")
    if entry.name == INTERNAL_DIR_NAME or hidden:
        state.skip(path, SkipReason.HIDDEN)
        return
    if is_symlink and not state.options.follow_symlinks:
        state.skip(path, SkipReason.SYMLINK)
        return
    try:
        real = path.resolve(strict=True)
    except OSError as exc:
        state.skip(path, SkipReason.UNREADABLE, str(exc))
        return
    if real == state.output_root or real.is_relative_to(state.output_root):
        state.skip(path, SkipReason.OUTPUT_DIRECTORY)
        return
    if real in state.visited_dirs:
        state.skip(path, SkipReason.SYMLINK_LOOP, f"already visited as {real}")
        return
    state.visited_dirs.add(real)
    if is_symlink:
        state.links.append(FollowedLink(relative_path=str(relative), target=real))
    _walk(state, path, relative)


def _visit_file(
    state: _ScanState,
    entry: os.DirEntry[str],
    path: Path,
    relative: PurePosixPath,
    is_symlink: bool,
) -> None:
    if state.options.skip_hidden and entry.name.startswith("."):
        state.skip(path, SkipReason.HIDDEN)
        return
    if is_symlink and not state.options.follow_symlinks:
        state.skip(path, SkipReason.SYMLINK)
        return
    try:
        stat = entry.stat(follow_symlinks=True)
    except OSError as exc:
        state.skip(path, SkipReason.UNREADABLE, str(exc))
        return
    if is_symlink:
        state.links.append(FollowedLink(relative_path=str(relative), target=path.resolve()))
    state.found.append((path, str(relative), stat))


def _matches_extension(name: str, extensions: Iterable[str]) -> bool:
    lower = name.lower()
    return any(lower.endswith(ext) and len(lower) > len(ext) for ext in extensions)


def _build_entries(found: list[tuple[Path, str, os.stat_result]]) -> list[ManifestEntry]:
    """Create entries and flag output paths that collide case-insensitively.

    Case-insensitive comparison is used on every OS so that output trees stay portable
    to Windows and macOS. Collisions are flagged, not auto-renamed.
    """
    by_output: dict[str, list[int]] = defaultdict(list)
    outputs = [output_relative_path(rel) for _, rel, _ in found]
    for index, out in enumerate(outputs):
        by_output[out.casefold()].append(index)
    colliding = {i for indices in by_output.values() if len(indices) > 1 for i in indices}

    entries = [
        ManifestEntry(
            source_path=path,
            relative_path=rel,
            output_relative_path=outputs[i],
            size_bytes=stat.st_size,
            modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
            issues=frozenset({EntryIssue.OUTPUT_COLLISION}) if i in colliding else frozenset(),
        )
        for i, (path, rel, stat) in enumerate(found)
    ]
    return sorted(entries, key=lambda e: e.relative_path)
