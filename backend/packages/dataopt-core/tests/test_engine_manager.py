from __future__ import annotations

import sys
from pathlib import Path

import pytest

from dataopt.core.engines import (
    EngineManager,
    EngineNotInstalled,
    EngineSpec,
    EngineState,
    UnknownEngineError,
    WorkerError,
)
from dataopt.core.engines.registry import (
    LocationSource,
    managed_venv_dir,
    python_env_var,
    venv_python,
)


def _spec(engine_id: str, module: str) -> EngineSpec:
    return EngineSpec(
        id=engine_id, name=engine_id, module=module, distribution=f"dataopt-engine-{engine_id}"
    )


SPECS = {
    "fake": _spec("fake", "dataopt.engines.fake"),
    "missing": _spec("missing", "dataopt.engines.does_not_exist"),
    "liar": _spec("liar", "dataopt.engines.fake.alt"),
}


def test_status_of_installed_engine(tmp_path: Path) -> None:
    status = EngineManager(tmp_path, specs=SPECS, environ={}).status("fake")
    assert status.state is EngineState.AVAILABLE and status.available
    assert status.location is not None and status.location.source is LocationSource.CURRENT
    assert status.info is not None and status.info.id == "fake"


def test_not_installed(tmp_path: Path) -> None:
    manager = EngineManager(tmp_path, specs=SPECS, environ={})
    assert manager.status("missing").state is EngineState.NOT_INSTALLED
    with pytest.raises(EngineNotInstalled):
        manager.open_worker("missing")
    with pytest.raises(UnknownEngineError):
        manager.status("nope")


def test_env_override_and_broken_interpreter(tmp_path: Path) -> None:
    environ = {python_env_var("missing"): sys.executable}
    manager = EngineManager(tmp_path, specs=SPECS, environ=environ)
    location = manager.locate("missing")
    assert location is not None and location.source is LocationSource.ENV
    # The interpreter exists but the module does not: the worker exits at startup.
    status = manager.status("missing")
    assert status.state is EngineState.BROKEN
    assert status.error and status.error_details and "No module named" in status.error_details


def test_managed_venv_is_preferred_to_current(tmp_path: Path) -> None:
    python = venv_python(managed_venv_dir(tmp_path, "fake"))
    python.parent.mkdir(parents=True)
    python.write_text("")
    location = EngineManager(tmp_path, specs=SPECS, environ={}).locate("fake")
    assert location is not None and location.source is LocationSource.MANAGED
    assert python_env_var("fake-alt") == "DATAOPT_ENGINE_FAKE_ALT_PYTHON"


def test_worker_must_report_the_expected_id(tmp_path: Path) -> None:
    with pytest.raises(WorkerError, match="expected 'liar'"):
        EngineManager(tmp_path, specs=SPECS, environ={}).open_worker("liar")
