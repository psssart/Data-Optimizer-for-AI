"""How much disk space an installed engine takes.

The size is that of the engine's home (environment, models, install record), each
file counted once: uv hardlinks installed files to its cache, so a file can have
several names. Walking a large environment takes a moment, so the result is kept in
``size.json`` next to the install record, stamped with the modification times of
what an install or a model download changes; it is measured again when they move.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from dataopt.core.fsutil import atomic_write_text

SIZE_FILE = "size.json"
ARCHIVE_DIR = "archive-v0"
"""uv's folder of unpacked wheels in its cache (uv 0.11)."""
STAMPED = ("venv", "models", "install.json")
"""Entries of the engine's home whose modification times date a measurement."""


class EngineSize(BaseModel):
    estimate: int | None = None
    """Rough bytes an install takes, before it is installed."""
    estimate_gpu: int | None = None
    """The same with GPU support, for engines that can add it."""
    measured: int | None = None
    """Bytes the managed install takes now; ``None`` until measured."""
    measured_at: datetime | None = None


class _Measurement(BaseModel):
    stamp: list[int | None]
    bytes: int
    measured_at: datetime


def _files(path: Path, *, nlinks: bool = False) -> Iterator[tuple[int, int, int]]:
    """``(inode, size, links)`` of each file under ``path``; symlinks are not followed.

    ``links`` is 0 unless ``nlinks`` is set: on Windows it costs a ``stat`` per file.
    An inode of 0 means the file system gave none. Unreadable entries are skipped.
    """
    stack = [path]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                    continue
                st = entry.stat(follow_symlinks=False)
                links = 0
                if nlinks:
                    # DirEntry.stat leaves st_nlink at 0 on Windows.
                    links = st.st_nlink or os.stat(entry.path, follow_symlinks=False).st_nlink
                yield entry.inode(), st.st_size, links
            except OSError:
                continue


def disk_usage(path: Path) -> int:
    """Bytes of the files under ``path``, each file once however many links it has."""
    seen: set[int] = set()
    total = 0
    for inode, size, _links in _files(path):
        if inode:
            if inode in seen:
                continue
            seen.add(inode)
        total += size
    return total


def _archive_entries(cache: Path) -> list[Path]:
    """Unpacked wheels in uv's cache: the files uv hardlinks into environments."""
    try:
        return [p for p in (cache / ARCHIVE_DIR).iterdir() if p.is_dir() and not p.is_symlink()]
    except OSError:
        return []


def space_freed(home: Path, cache: Path) -> int:
    """Bytes that deleting the engine's home, then the cache entries nobody else uses, frees.

    A file is freed when all its links are in the home or in such cache entries; files
    also linked from another engine (or from uv's global cache, for engines installed
    before the private one) stay.
    """
    sizes: dict[int, int] = {}
    links: dict[int, int] = {}
    in_home: Counter[int] = Counter()
    unknown = 0
    for inode, size, nlink in _files(home, nlinks=True):
        if not inode:
            unknown += size
            continue
        sizes[inode], links[inode] = size, nlink
        in_home[inode] += 1
    in_cache: Counter[int] = Counter()
    for entry in _archive_entries(cache):
        files = list(_files(entry, nlinks=True))
        here = Counter(inode for inode, _size, _links in files)
        if all(nlink <= in_home[inode] + here[inode] for inode, _size, nlink in files if inode):
            for inode, size, nlink in files:
                if inode:
                    sizes[inode], links[inode] = size, nlink
            in_cache.update(here)
    freed = sum(
        size for inode, size in sizes.items() if links[inode] <= in_home[inode] + in_cache[inode]
    )
    return freed + unknown


def prune_cache(cache: Path) -> int:
    """Delete the cache entries no environment links to any more; returns the bytes freed.

    uv unpacks a wheel again when its entry is gone. Must not run while an install may be
    linking from the cache.
    """
    freed = 0
    for entry in _archive_entries(cache):
        files = list(_files(entry, nlinks=True))
        if any(nlink > 1 for _inode, _size, nlink in files):
            continue
        shutil.rmtree(entry, ignore_errors=True)
        if not entry.exists():
            freed += sum(size for _inode, size, _nlink in files)
    return freed


def _stamp(home: Path) -> list[int | None]:
    stamp: list[int | None] = []
    for name in STAMPED:
        try:
            stamp.append((home / name).stat().st_mtime_ns)
        except OSError:
            stamp.append(None)
    return stamp


def _read(home: Path) -> _Measurement | None:
    try:
        return _Measurement.model_validate_json((home / SIZE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


def cached_size(home: Path) -> tuple[int, datetime] | None:
    """The last measurement, if nothing has changed since."""
    measurement = _read(home)
    if measurement is None or measurement.stamp != _stamp(home):
        return None
    return measurement.bytes, measurement.measured_at


def measure_home(home: Path) -> tuple[int, datetime] | None:
    """The engine's size, from the cache or measured now; ``None`` without a home."""
    if not home.is_dir():
        return None
    cached = cached_size(home)
    if cached is not None:
        return cached
    stamp = _stamp(home)
    size = disk_usage(home)
    measured_at = datetime.now(UTC)
    # An install that moved things while we walked makes the result unreliable:
    # return it, but do not keep it.
    if _stamp(home) == stamp:
        measurement = _Measurement(stamp=stamp, bytes=size, measured_at=measured_at)
        with contextlib.suppress(OSError):
            atomic_write_text(home / SIZE_FILE, measurement.model_dump_json())
    return size, measured_at
