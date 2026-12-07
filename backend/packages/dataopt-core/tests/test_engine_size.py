from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.engines.registry import ENGINE_SPECS, engine_home, managed_venv_dir, venv_python
from dataopt.core.engines.size import SIZE_FILE, cached_size, disk_usage, measure_home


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
