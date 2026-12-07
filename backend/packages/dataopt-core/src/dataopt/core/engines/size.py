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
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from dataopt.core.fsutil import atomic_write_text

SIZE_FILE = "size.json"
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


def disk_usage(path: Path) -> int:
    """Bytes of the files under ``path``, each file once however many links it has.

    Symbolic links are not followed; unreadable entries are skipped.
    """
    seen: set[int] = set()
    total = 0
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
                inode = entry.inode()
                if inode:
                    if inode in seen:
                        continue
                    seen.add(inode)
                total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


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
