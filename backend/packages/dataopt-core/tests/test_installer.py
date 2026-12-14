"""EngineInstaller with real uv, installing the fake engine from the source checkout."""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from dataopt.core.engines import (
    EngineInstaller,
    EngineManager,
    EngineState,
    InstallCancelled,
    InstallError,
    InstallLocked,
    UvNotFound,
    read_record,
)
from dataopt.core.engines import installer as installer_module
from dataopt.core.engines import manager as manager_module
from dataopt.core.engines.installer import (
    LOCK_FILE,
    UV_CACHE_ENV_VAR,
    _process_alive,
    cuda_crash_message,
    engine_lock,
    find_uv,
    find_workspace_root,
    package_source,
    plan_cuda,
)
from dataopt.core.engines.records import SourceKind, dataopt_version, write_record
from dataopt.core.engines.registry import (
    ENGINE_SPECS,
    LocationSource,
    engine_home,
    managed_venv_dir,
    models_dir,
    uv_cache_dir,
)
from dataopt.engine_sdk.hardware import NvidiaGpu

FAKE = ENGINE_SPECS["fake"]

needs_uv = pytest.mark.skipif(
    shutil.which("uv") is None and "DATAOPT_UV" not in os.environ, reason="uv is not installed"
)


def _user_uv_cache() -> str | None:
    """The developer's uv cache, so test installs do not download everything again."""
    uv = shutil.which("uv")
    if uv is None:
        return None
    # CI sets FORCE_COLOR, and uv would wrap the path in ANSI escapes (invalid on Windows).
    env = {**os.environ, "NO_COLOR": "1"}
    out = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, check=False, env=env)
    return out.stdout.strip() or None


USER_UV_CACHE = _user_uv_cache()


def _manager(data_dir: Path, **environ: str) -> EngineManager:
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATAOPT_")}
    if USER_UV_CACHE:
        env[UV_CACHE_ENV_VAR] = USER_UV_CACHE
    return EngineManager(data_dir, specs={"fake": FAKE}, environ={**env, **environ})


def test_package_sources(tmp_path: Path) -> None:
    root = find_workspace_root()
    assert root is not None and (root / "packages" / "engines").is_dir()
    workspace = package_source(FAKE, {})
    assert workspace.kind is SourceKind.WORKSPACE
    assert workspace.args[-1].endswith("dataopt-engine-fake")

    wheels = package_source(FAKE, {"DATAOPT_ENGINE_WHEELS": str(tmp_path)})
    assert wheels.kind is SourceKind.WHEELS
    assert wheels.args == [
        "--find-links",
        str(tmp_path),
        "--reinstall-package",
        "dataopt-engine-sdk",
        "--reinstall-package",
        "dataopt-engine-fake",
        "dataopt-engine-fake",
    ]

    cuda = package_source(FAKE, {"DATAOPT_ENGINE_WHEELS": str(tmp_path)}, ["cuda"])
    assert cuda.args[-1] == "dataopt-engine-fake[cuda]"
    assert package_source(FAKE, {}, ["cuda"]).args[-1].endswith("dataopt-engine-fake[cuda]")


def test_plan_cuda() -> None:
    gpu = NvidiaGpu("NVIDIA GeForce RTX 3070 Ti", 8192)
    small = NvidiaGpu("NVIDIA GeForce MX150", 2048)
    spec = dataclasses.replace(FAKE, cuda_extra="cuda")

    def found(*gpus: NvidiaGpu) -> Callable[[], list[NvidiaGpu]]:
        return lambda: list(gpus)

    plain = plan_cuda(FAKE, "auto", found(gpu))
    assert plain.extras == [] and plain.message is None

    plan = plan_cuda(spec, "auto", found(gpu))
    assert plan.extras == ["cuda"] and plan.gpu == gpu
    assert plan.message and "RTX 3070 Ti, 8 GB" in plan.message

    assert plan_cuda(spec, "auto", found()).extras == []
    assert plan_cuda(spec, "auto", found(small)).extras == []
    assert plan_cuda(spec, "auto", found(small, gpu)).gpu == gpu
    assert plan_cuda(spec, "cpu", found(gpu)).extras == []
    assert plan_cuda(spec, "cu128", found()).extras == ["cuda"]


def test_cuda_crash_message() -> None:
    packages = ["numpy==2.5.5", "torch==2.15.0+cu132"]
    plain = cuda_crash_message(-11, packages, None)
    assert "torch==2.15.0+cu132 crashed (signal 11)" in plain and "cu128" in plain
    stray = Path("/usr/lib/x86_64-linux-gnu/libcuda.so.1")
    wsl = cuda_crash_message(-11, packages, stray)
    assert "WSL" in wsl and f"dpkg -S {stray}" in wsl and "--torch-backend cpu" in wsl
    assert "failed (exit 1)" in cuda_crash_message(1, [], None)


@pytest.mark.parametrize(
    ("probe", "fails"),
    [
        ("print(True, True)", False),
        ("print(False, False)", False),
        ("import os; os._exit(3)", True),
    ],
)
def test_check_cuda(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe: str, fails: bool
) -> None:
    monkeypatch.setattr(installer_module, "CUDA_PROBE", probe)
    lines: list[str] = []
    installer = EngineInstaller(_manager(tmp_path), on_line=lines.append)
    python = Path(sys.executable)
    if fails:
        with pytest.raises(InstallError, match="exit 3"):
            installer._check_cuda(python, ["torch==2.15.0"])
    else:
        installer._check_cuda(python, ["torch==2.15.0"])
    assert lines[0] == "Checking that PyTorch can use the GPU..."


def test_check_cuda_timeout_keeps_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A probe that hangs past the limit is reported, not treated as a failed install."""
    monkeypatch.setattr(installer_module, "CUDA_PROBE", "import time; time.sleep(60)")
    monkeypatch.setattr(installer_module, "CHECK_TIMEOUT", 0.5)
    lines: list[str] = []
    installer = EngineInstaller(_manager(tmp_path), on_line=lines.append)
    installer._check_cuda(Path(sys.executable), ["torch==2.15.0"])
    assert "the GPU is unchecked" in lines[-1]


def test_check_cuda_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installer_module, "CUDA_PROBE", "import time; time.sleep(60)")
    installer = EngineInstaller(_manager(tmp_path))
    threading.Timer(0.5, installer.cancel.set).start()
    with pytest.raises(InstallCancelled):
        installer._check_cuda(Path(sys.executable), ["torch==2.15.0"])


def _silent_worker(tmp_path: Path) -> EngineInstaller:
    """An installer whose engine's worker starts but never says hello."""
    (tmp_path / "silent_worker.py").write_text("import time\ntime.sleep(60)\n")
    spec = dataclasses.replace(FAKE, module="silent_worker")
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATAOPT_")}
    manager = EngineManager(
        tmp_path, specs={"fake": spec}, environ={**env, "PYTHONPATH": str(tmp_path)}
    )
    return EngineInstaller(manager)


def test_check_environment_timeout_keeps_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow first start (an antivirus scanning new files) does not fail the install."""
    monkeypatch.setattr(installer_module, "CHECK_TIMEOUT", 1.5)
    monkeypatch.setattr(installer_module, "CHECK_HEARTBEAT", 0.5)
    installer = _silent_worker(tmp_path)
    lines: list[str] = []
    installer.on_line = lines.append
    installer._check_environment("fake", Path(sys.executable), [], with_torch=False)
    assert any(line.startswith("  Still waiting") for line in lines)
    assert "kept unchecked" in lines[-1]


def test_check_environment_cancel(tmp_path: Path) -> None:
    installer = _silent_worker(tmp_path)
    threading.Timer(0.5, installer.cancel.set).start()
    with pytest.raises(InstallCancelled):
        installer._check_environment("fake", Path(sys.executable), [], with_torch=False)


def test_find_uv_override(tmp_path: Path) -> None:
    with pytest.raises(UvNotFound):
        find_uv({"DATAOPT_UV": str(tmp_path / "missing-uv")})
    fake_uv = tmp_path / "uv"
    fake_uv.write_text("")
    assert find_uv({"DATAOPT_UV": str(fake_uv)}) == fake_uv


def test_lock(tmp_path: Path) -> None:
    with engine_lock(tmp_path, "fake"):
        lock = engine_home(tmp_path, "fake") / LOCK_FILE
        assert lock.read_text(encoding="utf-8") == str(os.getpid())
        with pytest.raises(InstallLocked), engine_lock(tmp_path, "fake"):
            pass
    assert not lock.exists()

    # A lock left by a process that no longer exists is taken over.
    lock.write_text("999999999")
    with engine_lock(tmp_path, "fake"):
        assert lock.read_text(encoding="utf-8") == str(os.getpid())


def test_process_alive() -> None:
    assert _process_alive(os.getpid()) is True
    assert _process_alive(999999999) is False


def test_rejects_unknown_torch_backend(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match="torch backend"):
        EngineInstaller(_manager(tmp_path)).install("fake", torch_backend="rocm")


def test_prepare_without_managed_install(tmp_path: Path) -> None:
    """The fake engine runs from the current environment; prepare still fills models/."""
    installer = EngineInstaller(_manager(tmp_path))
    assert installer.prepare("fake") is None
    assert (models_dir(tmp_path, "fake") / "fake-model.txt").is_file()

    failing = EngineInstaller(_manager(tmp_path, DATAOPT_FAKE_PREPARE_FAIL="1"))
    with pytest.raises(InstallError, match="download failed"):
        failing.prepare("fake")


def test_update_needs_a_managed_install(tmp_path: Path) -> None:
    with pytest.raises(InstallError, match="no managed installation"):
        EngineInstaller(_manager(tmp_path)).update("fake")


@needs_uv
def test_install_prepare_uninstall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    progress: list[int] = []
    manager = _manager(tmp_path)
    installer = EngineInstaller(manager, on_line=lines.append)

    record = installer.install("fake", on_progress=lambda c, _t, _m: progress.append(c))
    assert record.source is SourceKind.WORKSPACE and record.models_prepared
    assert record.torch_backend is None and record.python_version
    assert any(p.startswith("pypdfium2==") for p in record.packages)
    assert any(line.startswith("$ ") and " venv " in line for line in lines)
    assert progress == [1, 2, 3]
    assert read_record(tmp_path, "fake") == record
    assert (models_dir(tmp_path, "fake") / "fake-model.txt").is_file()
    assert not list(engine_home(tmp_path, "fake").glob("venv.*"))

    status = manager.status("fake")
    assert status.available and status.location is not None
    assert status.location.source is LocationSource.MANAGED
    assert status.size.measured and status.size.measured_at

    # A failed model download keeps the install and is recorded; prepare can retry.
    failing = EngineInstaller(_manager(tmp_path, DATAOPT_FAKE_PREPARE_FAIL="1"))
    with pytest.raises(InstallError, match="download failed"):
        failing.prepare("fake")
    stored = read_record(tmp_path, "fake")
    assert stored is not None and not stored.models_prepared
    assert stored.models_error and "download failed" in stored.models_error
    retried = installer.prepare("fake")
    assert retried is not None and retried.models_prepared and retried.models_error is None

    # Installed by an older application whose engine wheels differ: outdated until updated.
    monkeypatch.setattr(manager_module, "engine_fingerprint", lambda spec, environ: "new")
    write_record(
        tmp_path,
        retried.model_copy(
            update={"dataopt_version": "0.0.1", "source": SourceKind.WHEELS, "fingerprint": "old"}
        ),
    )
    assert manager.status("fake").state is EngineState.OUTDATED
    lines.clear()
    updated = installer.update("fake")
    assert any("installed by Data Optimizer 0.0.1" in line for line in lines)
    assert updated.dataopt_version == dataopt_version() and updated.models_prepared
    assert updated.source is SourceKind.WORKSPACE and updated.torch_backend is None
    assert read_record(tmp_path, "fake") == updated
    assert manager.status("fake").available

    assert installer.uninstall("fake", keep_models=True)
    assert not managed_venv_dir(tmp_path, "fake").exists()
    assert read_record(tmp_path, "fake") is None
    assert (models_dir(tmp_path, "fake") / "fake-model.txt").is_file()

    assert installer.uninstall("fake")
    assert not engine_home(tmp_path, "fake").exists()
    assert not installer.uninstall("fake")


@needs_uv
def test_cancel_keeps_previous_state(tmp_path: Path) -> None:
    cancel = threading.Event()

    def on_line(line: str) -> None:
        if line.startswith("$ ") and " pip install " in line:
            cancel.set()

    installer = EngineInstaller(_manager(tmp_path), on_line=on_line, cancel=cancel)
    with pytest.raises(InstallCancelled):
        installer.install("fake")
    home = engine_home(tmp_path, "fake")
    assert not managed_venv_dir(tmp_path, "fake").exists()
    assert not list(home.glob("venv.*"))
    assert not (home / LOCK_FILE).exists()
    assert read_record(tmp_path, "fake") is None


@needs_uv
def test_cancel_during_model_download(tmp_path: Path) -> None:
    cancel = threading.Event()
    manager = _manager(tmp_path, DATAOPT_FAKE_PREPARE_DELAY="0.3")
    installer = EngineInstaller(manager, cancel=cancel)
    with pytest.raises(InstallCancelled):
        installer.install("fake", on_progress=lambda *_: cancel.set())
    record = read_record(tmp_path, "fake")
    assert record is not None and not record.models_prepared
    assert record.models_error == "cancelled"
    assert managed_venv_dir(tmp_path, "fake").exists()


@needs_uv
def test_environment_that_cannot_start_is_not_installed(tmp_path: Path) -> None:
    broken = dataclasses.replace(FAKE, module="dataopt.engines.does_not_exist", uses_torch=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATAOPT_")}
    manager = EngineManager(tmp_path, specs={"fake": broken}, environ=env)
    with pytest.raises(InstallError, match="does not work") as caught:
        EngineInstaller(manager).install("fake", torch_backend="cpu")
    assert "--torch-backend" in caught.value.message
    assert caught.value.details and "No module named" in caught.value.details
    assert not managed_venv_dir(tmp_path, "fake").exists()
    assert not list(engine_home(tmp_path, "fake").glob("venv.*"))
    assert read_record(tmp_path, "fake") is None


def test_uninstall_prunes_the_private_cache(tmp_path: Path) -> None:
    manager = EngineManager(tmp_path, specs={"fake": FAKE}, environ={})
    installer = EngineInstaller(manager)
    cache = uv_cache_dir(tmp_path)
    wheel = cache / "archive-v0" / "abc" / "lib.so"
    wheel.parent.mkdir(parents=True)
    wheel.write_bytes(b"x" * 100)
    venv = managed_venv_dir(tmp_path, "fake")
    venv.mkdir(parents=True)
    os.link(wheel, venv / "lib.so")
    assert installer.cache_dir == cache
    assert installer.space_freed("fake") == 100

    # While another engine is being installed, uv may be linking from the cache.
    other = engine_home(tmp_path, "other")
    other.mkdir(parents=True)
    (other / LOCK_FILE).write_text(str(os.getpid()))
    assert installer.uninstall("fake")
    assert wheel.is_file() and not engine_home(tmp_path, "fake").exists()
    (other / LOCK_FILE).unlink()
    assert installer.prune_cache() == 100
    assert not wheel.parent.exists()


def test_an_overridden_cache_is_never_pruned(tmp_path: Path) -> None:
    user_cache = tmp_path / "user-cache"
    unused = user_cache / "archive-v0" / "abc" / "lib.so"
    unused.parent.mkdir(parents=True)
    unused.write_bytes(b"x")
    manager = EngineManager(
        tmp_path / "data", specs={"fake": FAKE}, environ={UV_CACHE_ENV_VAR: str(user_cache)}
    )
    installer = EngineInstaller(manager)
    assert installer.cache_dir == user_cache
    assert installer.prune_cache() == 0 and unused.is_file()
