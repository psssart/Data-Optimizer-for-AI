from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

from dataopt.core.engines import (
    EngineManager,
    EngineNotInstalled,
    EngineSpec,
    EngineState,
    RequestFailed,
    UnknownEngineError,
    WorkerCancelled,
    WorkerError,
)
from dataopt.core.engines.registry import (
    LocationSource,
    managed_venv_dir,
    models_dir,
    module_importable,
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


def test_quick_status_starts_no_worker(tmp_path: Path) -> None:
    manager = EngineManager(tmp_path, specs=SPECS, environ={})
    status = manager.status("fake", probe=False)
    assert status.state is EngineState.UNCHECKED and not status.available
    assert status.location is not None and status.info is None
    assert manager.status("missing", probe=False).state is EngineState.NOT_INSTALLED


def test_statuses_keep_registry_order(tmp_path: Path) -> None:
    manager = EngineManager(tmp_path, specs=SPECS, environ={})
    probed = manager.statuses()
    assert [s.id for s in probed] == list(SPECS)
    assert [s.state for s in probed][:2] == [EngineState.AVAILABLE, EngineState.NOT_INSTALLED]
    quick = manager.statuses(probe=False)
    assert [s.id for s in quick] == list(SPECS)
    assert quick[0].state is EngineState.UNCHECKED


def test_engine_whose_parent_package_is_missing_is_not_installed(tmp_path: Path) -> None:
    # A packaged server has no ``dataopt.engines`` package at all: find_spec raises then.
    assert not module_importable("dataopt.no_such_package.engine")
    specs = {"orphan": _spec("orphan", "dataopt.no_such_package.engine")}
    status = EngineManager(tmp_path, specs=specs, environ={}).status("orphan")
    assert status.state is EngineState.NOT_INSTALLED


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


def test_worker_prepares_into_models_dir(tmp_path: Path) -> None:
    manager = EngineManager(tmp_path, specs=SPECS, environ={})
    assert manager.worker_env("fake")["DATAOPT_ENGINE_MODELS_DIR"] == str(
        models_dir(tmp_path, "fake")
    )
    progress: list[tuple[int, int | None, str | None]] = []
    logs: list[str] = []
    with manager.open_worker("fake") as worker:
        worker.prepare(
            on_progress=lambda c, t, m: progress.append((c, t, m)),
            on_log=lambda _level, text: logs.append(text),
        )
    assert progress == [(n, 3, f"model part {n}") for n in (1, 2, 3)]
    assert logs == ["models ready"]
    assert (models_dir(tmp_path, "fake") / "fake-model.txt").is_file()


def test_prepare_failure_and_cancel(tmp_path: Path) -> None:
    failing = EngineManager(tmp_path, specs=SPECS, environ={"DATAOPT_FAKE_PREPARE_FAIL": "1"})
    with failing.open_worker("fake") as worker, pytest.raises(RequestFailed, match="download"):
        worker.prepare()

    slow = EngineManager(tmp_path, specs=SPECS, environ={"DATAOPT_FAKE_PREPARE_DELAY": "0.3"})
    cancel = threading.Event()
    with slow.open_worker("fake") as worker, pytest.raises(WorkerCancelled) as caught:
        worker.prepare(on_progress=lambda *_: cancel.set(), cancel=cancel)
    assert not caught.value.killed
