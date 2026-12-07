from __future__ import annotations

from pathlib import Path

import pytest

from dataopt.core.engines.defaults import adopt_as_default_engine, forget_engine
from dataopt.core.engines.manager import EngineManager
from dataopt.core.engines.registry import EngineSpec
from dataopt.core.settings import ConversionDefaults, Settings, load_settings, save_settings

SPECS = {
    engine_id: EngineSpec(
        id=engine_id, name=engine_id, module=module, distribution=f"dataopt-engine-{engine_id}"
    )
    for engine_id, module in {
        "fake": "dataopt.engines.fake",
        "missing": "dataopt.engines.does_not_exist",
        "other": "dataopt.engines.fake",
    }.items()
}


@pytest.fixture
def manager(tmp_path: Path) -> EngineManager:
    return EngineManager(tmp_path / "data", specs=SPECS, environ={})


def _save(path: Path, engine: str | None, fallbacks: list[str] | None = None) -> None:
    conversion = ConversionDefaults(engine=engine, fallback_engines=fallbacks or [])
    save_settings(Settings(conversion=conversion), path)


@pytest.mark.parametrize("current", [None, "missing", "removed-engine"])
def test_replaces_a_default_that_cannot_be_used(
    manager: EngineManager, tmp_path: Path, current: str | None
) -> None:
    path = tmp_path / "settings.json"
    _save(path, current, ["fake", "missing"])
    assert adopt_as_default_engine(manager, "fake", path)
    conversion = load_settings(path).conversion
    assert conversion.engine == "fake"
    assert conversion.fallback_engines == ["missing"]


def test_keeps_an_installed_default(manager: EngineManager, tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    _save(path, "fake")
    assert not adopt_as_default_engine(manager, "fake", path)
    _save(path, "fake")
    assert not adopt_as_default_engine(manager, "missing", path)
    assert load_settings(path).conversion.engine == "fake"


def test_never_adopts_an_engine_that_cannot_run(manager: EngineManager, tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    _save(path, None)
    assert not adopt_as_default_engine(manager, "missing", path)
    assert load_settings(path).conversion.engine is None


def test_forgetting_the_default_picks_another_installed_engine(
    manager: EngineManager, tmp_path: Path
) -> None:
    path = tmp_path / "settings.json"
    _save(path, "fake", ["missing", "other", "fake"])
    assert forget_engine(manager, "fake", path)
    conversion = load_settings(path).conversion
    assert conversion.engine == "other"
    assert conversion.fallback_engines == ["missing"]


def test_forgetting_the_last_engine_leaves_no_default(tmp_path: Path) -> None:
    manager = EngineManager(tmp_path / "data", specs={"fake": SPECS["fake"]}, environ={})
    path = tmp_path / "settings.json"
    _save(path, "fake")
    assert forget_engine(manager, "fake", path)
    assert load_settings(path).conversion.engine is None


def test_forgetting_a_fallback_keeps_the_default(manager: EngineManager, tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    _save(path, "other", ["fake", "missing"])
    assert not forget_engine(manager, "fake", path)
    conversion = load_settings(path).conversion
    assert conversion.engine == "other"
    assert conversion.fallback_engines == ["missing"]
    _save(path, "other")
    assert not forget_engine(manager, "fake", path)
