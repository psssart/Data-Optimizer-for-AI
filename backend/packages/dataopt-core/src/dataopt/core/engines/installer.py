"""Install engines into managed virtual environments with uv.

Layout of ``<data>/engines/<id>/``::

    venv/          the engine's Python environment (``python -m <module>`` runs here)
    models/        model weights, filled by the worker's ``prepare`` request
    install.json   what was installed, from where, and whether models are ready
    .lock          present while an install or uninstall runs

A new environment is built next to the old one (``venv.partial-*``) and only replaces
it when complete, so a failed or cancelled install leaves the previous one working.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ValidationError

from dataopt.core.engines.client import (
    LogCallback,
    ProgressCallback,
    WorkerCancelled,
    WorkerError,
    WorkerStartTimeout,
    WorkerTimeout,
)
from dataopt.core.engines.manager import EngineManager
from dataopt.core.engines.process import kill_tree, new_group_kwargs
from dataopt.core.engines.registry import (
    EngineSpec,
    engine_home,
    managed_venv_dir,
    models_dir,
    uv_cache_dir,
    venv_python,
)
from dataopt.core.engines.size import prune_cache as prune_uv_cache
from dataopt.core.engines.size import space_freed as home_space_freed
from dataopt.core.fsutil import atomic_write_text
from dataopt.engine_sdk.hardware import NvidiaGpu, detect_nvidia_gpus, stray_wsl_cuda_driver

UV_ENV_VAR = "DATAOPT_UV"
"""Path to the ``uv`` executable, if not the bundled or the one on ``PATH``."""
WHEELS_ENV_VAR = "DATAOPT_ENGINE_WHEELS"
"""Directory with adapter wheels; used instead of the source checkout when set."""
UV_CACHE_ENV_VAR = "DATAOPT_UV_CACHE_DIR"
"""uv cache for installs, instead of the private one in the data directory."""
INSTALL_RECORD = "install.json"
LOCK_FILE = ".lock"
STALE_LOCK_SECONDS = 6 * 3600
"""Where a lock's owner cannot be checked (Windows), an older lock counts as stale."""

TORCH_BACKENDS = ("auto", "cpu", "cu118", "cu121", "cu124", "cu126", "cu128", "cu130")
"""Values for ``--torch-backend``. ``auto`` lets uv pick CUDA or CPU from the GPU driver."""

MIN_CUDA_MEMORY_MIB = 4000
"""Smaller NVIDIA GPUs do not get an engine's CUDA extra: its models would not fit."""

CUDA_PROBE = "import torch; print(torch.version.cuda is not None, torch.cuda.is_available())"
CHECK_TIMEOUT = 900.0
"""Seconds the new environment gets to start the engine, and PyTorch to answer for the GPU.

The first start loads gigabytes of new files (PyTorch, CUDA), and an antivirus may hold each
one while it scans it: on Windows that can take many minutes. A check that runs out of time
keeps the install, since a failed install would delete the files and the next try would be
just as slow."""
CHECK_HEARTBEAT = 60.0
"""Seconds between "still waiting" lines while a check runs."""

LineCallback = Callable[[str], None]


class InstallError(RuntimeError):
    def __init__(self, message: str, *, details: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        if details:
            # Tracebacks (logs, test failures) then show uv's output, not only the summary.
            self.add_note(details)


class InstallCancelled(InstallError):
    def __init__(self, message: str = "Installation was cancelled.") -> None:
        super().__init__(message)


class InstallLocked(InstallError):
    """Another install or uninstall of the same engine is running."""


class UvNotFound(InstallError):
    pass


SDK_DISTRIBUTION = "dataopt-engine-sdk"


class SourceKind(StrEnum):
    WORKSPACE = "workspace"
    """Editable install from the source checkout (development)."""
    WHEELS = "wheels"
    """Adapter wheels from ``DATAOPT_ENGINE_WHEELS`` (packaged application)."""


class InstallRecord(BaseModel):
    engine_id: str
    distribution: str
    installed_at: datetime
    dataopt_version: str
    source: SourceKind
    python_version: str | None = None
    torch_backend: str | None = None
    extras: list[str] = []
    """Adapter extras installed, such as ``cuda``."""
    gpu: str | None = None
    """The NVIDIA GPU the CUDA extra was installed for."""
    packages: list[str] = []
    """``uv pip freeze`` of the environment."""
    models_prepared: bool = False
    models_prepared_at: datetime | None = None
    models_error: str | None = None


@dataclass(frozen=True)
class PackageSource:
    kind: SourceKind
    args: list[str]
    """Arguments for ``uv pip install`` that name the packages."""


# --- locating uv and the packages ----------------------------------------------------


def find_uv(environ: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    override = environ.get(UV_ENV_VAR)
    if override:
        path = Path(override)
        if not path.is_file():
            raise UvNotFound(f"{UV_ENV_VAR} points to {path}, which does not exist.")
        return path
    try:
        from uv import find_uv_bin  # the uv PyPI package ships the binary
    except ImportError:
        pass
    else:
        with contextlib.suppress(FileNotFoundError):
            return Path(find_uv_bin())
    found = shutil.which("uv")
    if found:
        return Path(found)
    raise UvNotFound(f"Cannot find uv, which installs engines. Install it or set {UV_ENV_VAR}.")


def find_workspace_root(start: Path | None = None) -> Path | None:
    """The backend source checkout this module runs from, if any."""
    here = (start or Path(__file__)).resolve()
    for directory in here.parents:
        pyproject = directory / "pyproject.toml"
        if (
            (directory / "packages" / "engines").is_dir()
            and pyproject.is_file()
            and "[tool.uv.workspace]" in pyproject.read_text(encoding="utf-8")
        ):
            return directory
    return None


def package_source(
    spec: EngineSpec,
    environ: Mapping[str, str] | None = None,
    extras: Sequence[str] = (),
) -> PackageSource:
    environ = os.environ if environ is None else environ
    suffix = f"[{','.join(extras)}]" if extras else ""
    wheels = environ.get(WHEELS_ENV_VAR)
    if wheels:
        # Our wheels keep their version from build to build, and uv reuses a cached wheel
        # of the same name and version; an updated application would install old code.
        fresh = [
            arg
            for name in (SDK_DISTRIBUTION, spec.distribution)
            for arg in ("--reinstall-package", name)
        ]
        return PackageSource(
            SourceKind.WHEELS,
            ["--find-links", str(Path(wheels)), *fresh, spec.distribution + suffix],
        )
    root = find_workspace_root()
    if root is not None:
        adapter = root / "packages" / "engines" / spec.distribution
        if adapter.is_dir():
            sdk = root / "packages" / "dataopt-engine-sdk"
            return PackageSource(SourceKind.WORKSPACE, ["-e", str(sdk), "-e", f"{adapter}{suffix}"])
    raise InstallError(
        f"No package source for {spec.distribution}: not running from a source checkout "
        f"and {WHEELS_ENV_VAR} is not set."
    )


@dataclass(frozen=True)
class CudaPlan:
    extras: list[str]
    gpu: NvidiaGpu | None
    message: str | None
    """What was decided and why, for the install log."""


def plan_cuda(
    spec: EngineSpec,
    torch_backend: str,
    detect: Callable[[], list[NvidiaGpu]] = detect_nvidia_gpus,
) -> CudaPlan:
    """Whether to add the engine's CUDA extra: automatic unless ``torch_backend`` says.

    ``auto`` adds it when the driver reports an NVIDIA GPU with enough memory, a CUDA
    backend (``cu128``...) always adds it, and ``cpu`` never does.
    """
    if spec.cuda_extra is None:
        return CudaPlan([], None, None)
    if torch_backend == "cpu":
        return CudaPlan([], None, "Installing without GPU support (--torch-backend cpu).")
    if torch_backend != "auto":
        return CudaPlan(
            [spec.cuda_extra], None, f"Installing GPU support for CUDA ({torch_backend})."
        )
    gpus = detect()
    if not gpus:
        return CudaPlan([], None, "No NVIDIA GPU found: the engine picks its device itself.")
    usable = [g for g in gpus if g.memory_mib is None or g.memory_mib >= MIN_CUDA_MEMORY_MIB]
    if not usable:
        return CudaPlan(
            [],
            None,
            f"NVIDIA GPU {gpus[0].describe()} has less than {MIN_CUDA_MEMORY_MIB // 1000} GB "
            "of memory: installing without CUDA support.",
        )
    gpu = usable[0]
    return CudaPlan(
        [spec.cuda_extra], gpu, f"Found NVIDIA GPU {gpu.describe()}: installing CUDA support."
    )


def cuda_crash_message(returncode: int, packages: list[str], stray_driver: Path | None) -> str:
    """Why the new environment's CUDA check failed, and what to do about it."""
    how = f"crashed (signal {-returncode})" if returncode < 0 else f"failed (exit {returncode})"
    torch = next((p for p in packages if p.lower().startswith("torch==")), "PyTorch")
    message = (
        f"GPU support was not installed: {torch} {how} when asking for the GPU. "
        "The previous installation, if any, is kept."
    )
    if stray_driver is not None:
        return (
            f"{message} This is WSL with a Linux NVIDIA driver installed next to the Windows "
            f"one ({stray_driver}); WSL loads parts of it and newer CUDA versions crash. "
            f"Remove it (`dpkg -S {stray_driver}` names the package; under WSL only the "
            "Windows driver is needed) and install again, or install without GPU support: "
            "--torch-backend cpu."
        )
    return (
        f"{message} Update the NVIDIA driver and install again, or pick an older CUDA "
        "version (for example --torch-backend cu128), or cpu."
    )


# --- install records -----------------------------------------------------------------


def record_path(data_dir: Path, engine_id: str) -> Path:
    return engine_home(data_dir, engine_id) / INSTALL_RECORD


def read_record(data_dir: Path, engine_id: str) -> InstallRecord | None:
    """The install record, or ``None`` if missing or unreadable."""
    try:
        text = record_path(data_dir, engine_id).read_text(encoding="utf-8")
        return InstallRecord.model_validate_json(text)
    except (OSError, ValidationError):
        return None


def _write_record(data_dir: Path, record: InstallRecord) -> None:
    atomic_write_text(record_path(data_dir, record.engine_id), record.model_dump_json(indent=2))


# --- lock ----------------------------------------------------------------------------


@contextlib.contextmanager
def engine_lock(data_dir: Path, engine_id: str) -> Iterator[None]:
    home = engine_home(data_dir, engine_id)
    home.mkdir(parents=True, exist_ok=True)
    lock = home / LOCK_FILE
    for _attempt in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _lock_is_stale(lock):
                lock.unlink(missing_ok=True)
                continue
            raise InstallLocked(
                f"Engine {engine_id!r} is being installed or removed by another process "
                f"(lock: {lock})."
            ) from None
        with os.fdopen(fd, "w") as handle:
            handle.write(str(os.getpid()))
        break
    else:
        raise InstallLocked(f"Cannot take the lock {lock}.")
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def _lock_is_stale(lock: Path) -> bool:
    try:
        pid = int(lock.read_text(encoding="utf-8").strip() or "0")
        age = time.time() - lock.stat().st_mtime
    except (OSError, ValueError):
        return True
    if pid <= 0:
        return True
    alive = _process_alive(pid)
    if alive is None:
        return age > STALE_LOCK_SECONDS
    return not alive


def _process_alive(pid: int) -> bool | None:
    """Whether process ``pid`` is running; ``None`` when that cannot be told."""
    if sys.platform == "win32":
        # os.kill(pid, 0) would terminate the process on Windows: ask the kernel instead.
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        process_query_limited_information, still_active = 0x1000, 259
        error_access_denied, error_invalid_parameter = 5, 87

        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            if error == error_invalid_parameter:  # no process with this id
                return False
            return True if error == error_access_denied else None
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# --- installer -----------------------------------------------------------------------


class EngineInstaller:
    """Install, prepare and remove engines in the manager's data directory."""

    def __init__(
        self,
        manager: EngineManager,
        *,
        on_line: LineCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        self.manager = manager
        self.on_line = on_line or (lambda _line: None)
        self.cancel = cancel or threading.Event()

    @property
    def data_dir(self) -> Path:
        return self.manager.data_dir

    def install(
        self,
        engine_id: str,
        *,
        torch_backend: str = "auto",
        skip_models: bool = False,
        on_progress: ProgressCallback | None = None,
        on_log: LogCallback | None = None,
    ) -> InstallRecord:
        """Build the engine's environment, then download its models.

        A failure to get the models does not undo the install: it is recorded in
        ``models_error`` and ``prepare`` can be retried later.
        """
        spec = self.manager.spec(engine_id)
        if torch_backend not in TORCH_BACKENDS:
            raise InstallError(
                f"Unknown torch backend {torch_backend!r}; use one of {', '.join(TORCH_BACKENDS)}."
            )
        cuda = plan_cuda(spec, torch_backend)
        if cuda.message:
            self.on_line(cuda.message)
        with_torch = spec.uses_torch or bool(cuda.extras)
        source = package_source(spec, self.manager.environ, cuda.extras)
        uv = find_uv(self.manager.environ)
        home = engine_home(self.data_dir, engine_id)
        with engine_lock(self.data_dir, engine_id):
            partial = home / f"venv.partial-{uuid.uuid4().hex[:8]}"
            try:
                self._uv(
                    uv,
                    [
                        "venv",
                        "--relocatable",
                        "--no-project",
                        # Never a Python installed on the machine: uv's own, in data_dir/python.
                        "--managed-python",
                        "--python",
                        spec.python,
                        partial,
                    ],
                )
                python = venv_python(partial)
                args: list[str | Path] = ["pip", "install", "--python", python]
                if with_torch:
                    args += ["--torch-backend", torch_backend]
                self._uv(uv, [*args, *source.args])
                packages = self._uv(uv, ["pip", "freeze", "--python", python], echo=False)
                python_version = _venv_python_version(partial)
                self._check_environment(engine_id, python, packages, with_torch=with_torch)
                if with_torch:
                    self._check_cuda(python, packages)
                _replace_dir(partial, managed_venv_dir(self.data_dir, engine_id))
            finally:
                shutil.rmtree(partial, ignore_errors=True)

            record = InstallRecord(
                engine_id=engine_id,
                distribution=spec.distribution,
                installed_at=datetime.now(UTC),
                dataopt_version=_dataopt_version(),
                source=source.kind,
                python_version=python_version,
                torch_backend=torch_backend if with_torch else None,
                extras=cuda.extras,
                gpu=cuda.gpu.describe() if cuda.gpu else None,
                packages=[line for line in packages if line and not line.startswith("#")],
            )
            _write_record(self.data_dir, record)

        if not skip_models:
            record = self._prepare_and_record(engine_id, on_progress, on_log, record)
        return record

    def prepare(
        self,
        engine_id: str,
        *,
        on_progress: ProgressCallback | None = None,
        on_log: LogCallback | None = None,
    ) -> InstallRecord | None:
        """Download or verify the engine's models, wherever the engine is installed.

        Raises ``InstallError`` on failure. Returns the updated install record, if the
        engine has one (only managed installs do).
        """
        record = read_record(self.data_dir, engine_id)
        if record is None:
            self._prepare(engine_id, on_progress, on_log)
            return None
        record = self._prepare_and_record(engine_id, on_progress, on_log, record)
        if record.models_error is not None:
            raise InstallError(f"Cannot prepare engine {engine_id!r}: {record.models_error}")
        return record

    def uninstall(
        self, engine_id: str, *, keep_models: bool = False, prune_cache: bool = True
    ) -> bool:
        """Remove the managed install. Returns ``False`` if there was nothing to remove.

        With ``prune_cache``, then delete the private uv cache entries no other engine
        uses (skipped while another engine is being installed).
        """
        self.manager.spec(engine_id)
        home = engine_home(self.data_dir, engine_id)
        if not home.exists():
            return False
        with engine_lock(self.data_dir, engine_id):
            removed = False
            for child in home.iterdir():
                if child.name == LOCK_FILE or (keep_models and child.name == "models"):
                    continue
                _remove(child)
                removed = True
        if not keep_models:
            with contextlib.suppress(OSError):
                home.rmdir()
        if prune_cache:
            self.prune_cache()
        return removed

    @property
    def cache_dir(self) -> Path:
        """uv's cache for installs: private to the application unless overridden."""
        override = self.manager.environ.get(UV_CACHE_ENV_VAR)
        return Path(override) if override else uv_cache_dir(self.data_dir)

    def space_freed(self, engine_id: str) -> int:
        """Roughly the bytes ``uninstall`` would free, cache entries included."""
        self.manager.spec(engine_id)
        home = engine_home(self.data_dir, engine_id)
        if not home.exists():
            return 0
        cache = uv_cache_dir(self.data_dir)
        if UV_CACHE_ENV_VAR in self.manager.environ:
            cache = home / ".no-cache"  # an overridden cache is never pruned
        return home_space_freed(home, cache)

    def prune_cache(self) -> int:
        """Delete private cache entries no engine links to; returns the bytes freed.

        Never touches an overridden cache (it may be the user's own uv cache), and waits
        for a later uninstall while any engine is being installed: uv may be about to link
        from an entry that nothing links to yet.
        """
        if UV_CACHE_ENV_VAR in self.manager.environ:
            return 0
        engines = self.data_dir / "engines"
        try:
            locks = [p / LOCK_FILE for p in engines.iterdir() if (p / LOCK_FILE).exists()]
        except OSError:
            locks = []
        if any(not _lock_is_stale(lock) for lock in locks):
            self.on_line("Another engine is being installed: the uv cache is left as it is.")
            return 0
        return prune_uv_cache(uv_cache_dir(self.data_dir))

    # --- helpers ---------------------------------------------------------------------

    def _prepare_and_record(
        self,
        engine_id: str,
        on_progress: ProgressCallback | None,
        on_log: LogCallback | None,
        record: InstallRecord,
    ) -> InstallRecord:
        try:
            self._prepare(engine_id, on_progress, on_log)
        except InstallCancelled:
            record = record.model_copy(
                update={"models_prepared": False, "models_error": "cancelled"}
            )
            _write_record(self.data_dir, record)
            raise
        except InstallError as exc:
            record = record.model_copy(
                update={"models_prepared": False, "models_error": exc.message}
            )
        else:
            record = record.model_copy(
                update={
                    "models_prepared": True,
                    "models_prepared_at": datetime.now(UTC),
                    "models_error": None,
                }
            )
        _write_record(self.data_dir, record)
        return record

    def _prepare(
        self,
        engine_id: str,
        on_progress: ProgressCallback | None,
        on_log: LogCallback | None,
    ) -> None:
        models_dir(self.data_dir, engine_id).mkdir(parents=True, exist_ok=True)
        try:
            with self.manager.open_worker(engine_id) as worker:
                worker.prepare(on_progress=on_progress, on_log=on_log, cancel=self.cancel)
        except WorkerCancelled as exc:
            raise InstallCancelled("Model download was cancelled.") from exc
        except WorkerError as exc:
            raise InstallError(exc.message, details=exc.details) from exc

    def _check_environment(
        self, engine_id: str, python: Path, packages: list[str], *, with_torch: bool
    ) -> None:
        """Start the worker from the new environment and ask for its info.

        Catches environments that install fine but cannot run, such as a PyTorch CUDA
        build that crashes with the machine's GPU driver.
        """
        if self.cancel.is_set():
            raise InstallCancelled()
        self.on_line("Checking that the engine starts in the new environment...")
        worker = self.manager.worker_client(engine_id, python=python, hello_timeout=CHECK_TIMEOUT)
        try:
            with self._waiting(worker.kill), worker:
                worker.info(timeout=CHECK_TIMEOUT)
        except WorkerError as exc:
            if self.cancel.is_set():
                raise InstallCancelled() from exc
            if isinstance(exc, (WorkerStartTimeout, WorkerTimeout)):
                self.on_line(
                    f"  The engine did not answer within {CHECK_TIMEOUT / 60:.0f} minutes; "
                    "the new environment is kept unchecked."
                )
                return
            message = f"The new environment does not work: {exc.message}"
            if with_torch:
                torch = next((p for p in packages if p.lower().startswith("torch==")), None)
                message += (
                    f" It has {torch or 'no PyTorch'}. If the build does not suit this "
                    "machine's GPU driver, install again with --torch-backend set to an "
                    "older CUDA version (for example cu128) or cpu."
                )
            raise InstallError(message, details=exc.details) from exc

    def _check_cuda(self, python: Path, packages: list[str]) -> None:
        """Ask a CUDA build of PyTorch in the new environment for the GPU, in its own process.

        The worker starts without touching CUDA, so a CUDA runtime that crashes with the
        machine's driver would only show at the first conversion, crashing every one.
        """
        if self.cancel.is_set():
            raise InstallCancelled()
        self.on_line("Checking that PyTorch can use the GPU...")
        try:
            process = subprocess.Popen(
                [str(python), "-c", CUDA_PROBE],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
                env={k: v for k, v in self.manager.environ.items() if k != "VIRTUAL_ENV"},
            )
        except OSError as exc:
            raise InstallError(f"Checking the GPU failed: {exc}") from exc
        with self._waiting(process.kill):
            try:
                stdout, stderr = process.communicate(timeout=CHECK_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                self.on_line(
                    f"  PyTorch did not answer within {CHECK_TIMEOUT / 60:.0f} minutes; the GPU "
                    "is unchecked. If conversions crash, reinstall the engine for the CPU."
                )
                return
        if self.cancel.is_set():
            raise InstallCancelled()
        if process.returncode == 0:
            if stdout.split() == ["True", "False"]:
                self.on_line("  PyTorch does not see the GPU; the engine will run on the CPU.")
            return
        raise InstallError(
            cuda_crash_message(process.returncode, packages, stray_wsl_cuda_driver()),
            details=stderr[-4000:] or None,
        )

    @contextlib.contextmanager
    def _waiting(self, kill: Callable[[], None]) -> Iterator[None]:
        """While a check runs: say every minute that it is still waiting; kill it on cancel."""
        done = threading.Event()

        def watch() -> None:
            started = time.monotonic()
            next_line = started + CHECK_HEARTBEAT
            while not done.wait(0.5):
                if self.cancel.is_set():
                    kill()  # again on each turn: the process may not have been running yet
                elif time.monotonic() >= next_line:
                    minutes = (time.monotonic() - started) / 60
                    self.on_line(
                        f"  Still waiting after {minutes:.0f} min. The first start loads "
                        "large new files, and an antivirus scanning them can slow it down."
                    )
                    next_line += CHECK_HEARTBEAT

        thread = threading.Thread(target=watch, name="install-check-watch", daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join()

    def _uv(self, uv: Path, args: Sequence[str | Path], *, echo: bool = True) -> list[str]:
        """Run uv and return its output lines.

        With ``echo``, stdout and stderr are streamed to ``on_line``; without it, only
        stdout is kept (for commands whose output is parsed).
        """
        if self.cancel.is_set():
            raise InstallCancelled()
        command = [str(uv), *(str(arg) for arg in args)]
        env = {
            **self.manager.environ,
            "UV_PYTHON_INSTALL_DIR": str(self.data_dir / "python"),
            "UV_CACHE_DIR": str(self.cache_dir),
            "UV_NO_PROGRESS": "1",
            "NO_COLOR": "1",
        }
        if sys.platform == "darwin":
            # Linux and Windows hardlink by default, falling back to copies (across drives,
            # say); macOS would clone, and a deleted engine's clones could not be told apart
            # from files other engines still use.
            env["UV_LINK_MODE"] = "hardlink"
        env.pop("VIRTUAL_ENV", None)
        if echo:
            self.on_line("$ " + " ".join(command))
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT if echo else subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                **new_group_kwargs(),
            )
        except OSError as exc:
            raise InstallError(f"Cannot run uv: {exc}") from exc

        done = threading.Event()

        def watch() -> None:
            while not done.is_set():
                if self.cancel.wait(0.2):
                    if not done.is_set():
                        kill_tree(proc)
                    return

        watcher = threading.Thread(target=watch, name="uv-cancel", daemon=True)
        watcher.start()
        lines: list[str] = []
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                lines.append(line)
                if echo:
                    self.on_line(line)
            code = proc.wait()
        finally:
            done.set()
            watcher.join()
        if self.cancel.is_set():
            raise InstallCancelled()
        if code != 0:
            tail = "\n".join(lines[-40:])
            raise InstallError(f"uv {args[0]} failed with exit code {code}.", details=tail)
        return lines


def _venv_python_version(venv: Path) -> str | None:
    try:
        text = (venv / "pyvenv.cfg").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() in ("version_info", "version"):
            return value.strip()
    return None


def _replace_dir(source: Path, target: Path) -> None:
    previous: Path | None = None
    if target.exists():
        previous = target.with_name(f"{target.name}.old-{uuid.uuid4().hex[:8]}")
        os.rename(target, previous)
    try:
        os.rename(source, target)
    except OSError:
        if previous is not None:
            os.rename(previous, target)
        raise
    if previous is not None:
        shutil.rmtree(previous, ignore_errors=True)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _dataopt_version() -> str:
    from dataopt.core.pipeline.runner import dataopt_version

    return dataopt_version()
