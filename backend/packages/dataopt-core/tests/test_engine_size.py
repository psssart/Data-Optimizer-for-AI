from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.engines.registry import ENGINE_SPECS, engine_home, managed_venv_dir, venv_python
from dataopt.core.engines.size import (
    SIZE_FILE,
    cached_size,
    disk_usage,
    measure_home,
    prune_cache,
    space_freed,
)


def test_hardlinked_file_counts_once(tmp_path: Path) -> None:
    (tmp_path / "a").write_bytes(b"x" * 1000)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b").write_bytes(b"y" * 10)
    os.link(tmp_path / "a", tmp_path / "sub" / "a-again")
    assert disk_usage(tmp_path) == 1010


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "big").write_bytes(b"z" * 5000)
    home = tmp_path / "home"
    home.mkdir()
    (home / "link").symlink_to(outside, target_is_directory=True)
    (home / "file-link").symlink_to(outside / "big")
    assert disk_usage(home) == 0
    assert disk_usage(tmp_path / "missing") == 0


def test_measurement_is_cached_until_the_install_changes(tmp_path: Path) -> None:
    assert measure_home(tmp_path / "missing") is None
    home = tmp_path / "home"
    (home / "venv").mkdir(parents=True)
    (home / "venv" / "lib").write_bytes(b"x" * 100)
    measured = measure_home(home)
    assert measured is not None and measured[0] == 100
    assert (home / SIZE_FILE).is_file()
    assert cached_size(home) == measured

    # A model download adds the models folder: the cache is out of date.
    (home / "models").mkdir()
    (home / "models" / "weights").write_bytes(b"w" * 50)
    assert cached_size(home) is None
    again = measure_home(home)
    assert again is not None and 150 <= again[0] < 150 + 200  # plus size.json itself


def test_status_reports_estimate_and_measured_size(tmp_path: Path) -> None:
    spec = EngineSpec(
        id="fake",
        name="Fake",
        module="dataopt.engines.fake",
        distribution="dataopt-engine-fake",
        size_estimate=2_000,
        size_estimate_gpu=5_000,
    )
    manager = EngineManager(tmp_path, specs={"fake": spec}, environ={})
    # Found in the application's own environment: nothing of ours to measure.
    current = manager.status("fake", probe=False)
    assert current.size.estimate == 2_000 and current.size.estimate_gpu == 5_000
    assert current.size.measured is None

    python = venv_python(managed_venv_dir(tmp_path, "fake"))
    python.parent.mkdir(parents=True)
    python.write_bytes(b"p" * 300)
    # The quick status only reads a measurement; it does not walk the install.
    assert manager.status("fake", probe=False).size.measured is None
    measured = manager.status("fake").size  # the fake python cannot start: BROKEN
    assert measured.measured == 300 and measured.measured_at is not None
    assert manager.status("fake", probe=False).size.measured == 300
    assert (engine_home(tmp_path, "fake") / SIZE_FILE).is_file()


def test_real_engines_have_an_estimate() -> None:
    for spec in ENGINE_SPECS.values():
        if spec.testing:
            continue
        assert spec.size_estimate
        if spec.cuda_extra or spec.uses_torch:
            assert spec.size_estimate_gpu and spec.size_estimate_gpu > spec.size_estimate


def _file(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _linked(cache_file: Path, *targets: Path) -> None:
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(cache_file, target)


def _two_engines(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Engines a and b installed from one cache: a has a wheel of its own, both share one."""
    cache = tmp_path / "cache"
    a, b = tmp_path / "a", tmp_path / "b"
    own = _file(cache / "archive-v0" / "own" / "lib.so", 1000)
    _file(cache / "archive-v0" / "own" / "RECORD", 7)  # never linked into a venv
    shared = _file(cache / "archive-v0" / "shared" / "lib.so", 100)
    _linked(own, a / "venv" / "own.so")
    _linked(shared, a / "venv" / "shared.so", b / "venv" / "shared.so")
    _file(a / "models" / "weights", 50)
    _file(cache / "archive-v0" / "orphan" / "old.so", 3)  # unused already
    return cache, a, b


def test_space_freed_counts_only_what_no_other_engine_uses(tmp_path: Path) -> None:
    cache, a, b = _two_engines(tmp_path)
    # a's wheel (with its unlinked RECORD), a's models; not the shared wheel.
    assert space_freed(a, cache) == 1000 + 7 + 50 + 3
    assert space_freed(b, cache) == 3  # b's only wheel is also a's
    assert space_freed(tmp_path / "missing", cache) == 3
    # Without the cache (an engine installed with uv's global cache, say).
    assert space_freed(a, tmp_path / "no-cache") == 50


def test_prune_cache_keeps_entries_in_use(tmp_path: Path) -> None:
    cache, a, b = _two_engines(tmp_path)
    assert prune_cache(cache) == 3  # only the orphan: a and b still link the others
    shutil.rmtree(a)
    assert prune_cache(cache) == 1007
    assert sorted(p.name for p in (cache / "archive-v0").iterdir()) == ["shared"]
    assert (b / "venv" / "shared.so").read_bytes() == b"x" * 100
    assert prune_cache(tmp_path / "missing") == 0
