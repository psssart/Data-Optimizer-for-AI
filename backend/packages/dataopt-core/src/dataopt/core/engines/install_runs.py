"""Engine installs and model downloads started from the UI, each in a background thread.

At most one run (install or model download) per engine. The latest run of every engine is
kept in memory so the UI can show its progress, then its outcome, until the application closes.
"""

from __future__ import annotations

import contextlib
import threading
from collections import deque
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel

from dataopt.core.engines.installer import EngineInstaller, InstallCancelled, InstallError
from dataopt.core.engines.manager import EngineManager
from dataopt.engine_sdk.engine import LogLevel

LOG_LINES = 200
"""Lines of installer output kept per run, for the error details."""


class InstallRunState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class InstallAction(StrEnum):
    INSTALL = "install"
    """Install the environment, then download the models."""
    PREPARE = "prepare"
    """Download the models of an installed engine."""
    UPDATE = "update"
    """Install a managed engine again for this application version, as it was set up."""


_VERBS = {
    InstallAction.INSTALL: "installed",
    InstallAction.PREPARE: "prepared",
    InstallAction.UPDATE: "updated",
}


class EngineInstallRun(BaseModel):
    engine_id: str
    action: InstallAction = InstallAction.INSTALL
    state: InstallRunState
    started_at: datetime
    finished_at: datetime | None = None
    step: str | None = None
    """What the installer is doing now."""
    current: int | None = None
    total: int | None = None
    """Model download progress, when the engine reports it."""
    error: str | None = None
    details: str | None = None
    """The end of the installer output, on failure."""
    models_error: str | None = None
    """The environment was installed but its models are not ready."""
    selected_as_default: bool = False
    """The engine became the default engine: there was no usable default before."""


class InstallRunConflict(RuntimeError):
    pass


class InstallRunNotFound(LookupError):
    pass


class _Run:
    def __init__(self, engine_id: str, action: InstallAction) -> None:
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.lines: deque[str] = deque(maxlen=LOG_LINES)
        self.status = EngineInstallRun(
            engine_id=engine_id,
            action=action,
            state=InstallRunState.RUNNING,
            started_at=datetime.now(UTC),
            step="Starting",
        )
        self.thread: threading.Thread | None = None

    def update(self, **changes: object) -> None:
        with self.lock:
            self.status = self.status.model_copy(update=changes)

    def snapshot(self) -> EngineInstallRun:
        with self.lock:
            return self.status


OnReady = Callable[[EngineManager, str], bool]
"""Called after an engine was installed or its models downloaded; returns whether it became
the default engine."""


class InstallRunManager:
    def __init__(
        self, manager_factory: Callable[[], EngineManager], *, on_ready: OnReady | None = None
    ) -> None:
        self._manager_factory = manager_factory
        self._on_ready = on_ready
        self._lock = threading.Lock()
        self._runs: dict[str, _Run] = {}
        self._removing: set[str] = set()
        self._closed = False

    def start(
        self, engine_id: str, action: InstallAction = InstallAction.INSTALL
    ) -> EngineInstallRun:
        manager = self._manager_factory()
        manager.spec(engine_id)  # raises UnknownEngineError
        with self._lock:
            if self._closed:
                raise InstallRunConflict("The application is shutting down.")
            if engine_id in self._removing:
                raise InstallRunConflict(f"{engine_id} is being deleted.")
            current = self._runs.get(engine_id)
            if current and current.snapshot().state is InstallRunState.RUNNING:
                verb = _VERBS[current.status.action]
                raise InstallRunConflict(f"{engine_id} is already being {verb}.")
            run = _Run(engine_id, action)
            self._runs[engine_id] = run
            run.thread = threading.Thread(
                target=self._install,
                args=(manager, run),
                name=f"install-{engine_id}",
                daemon=True,
            )
            run.thread.start()
        return run.snapshot()

    @contextlib.contextmanager
    def removing(self, engine_id: str) -> Iterator[None]:
        """Hold off installs of the engine while it is deleted.

        Raises ``InstallRunConflict`` if it is being installed or deleted already.
        """
        with self._lock:
            current = self._runs.get(engine_id)
            if current and current.snapshot().state is InstallRunState.RUNNING:
                raise InstallRunConflict(f"Wait for {engine_id} to finish installing.")
            if engine_id in self._removing:
                raise InstallRunConflict(f"{engine_id} is being deleted.")
            self._removing.add(engine_id)
        try:
            yield
        finally:
            with self._lock:
                self._removing.discard(engine_id)
            # The finished install of an engine that is gone no longer matters.
            if current is not None:
                with self._lock:
                    if self._runs.get(engine_id) is current:
                        del self._runs[engine_id]

    def runs(self) -> list[EngineInstallRun]:
        with self._lock:
            runs = list(self._runs.values())
        return [run.snapshot() for run in runs]

    def cancel(self, engine_id: str) -> EngineInstallRun:
        with self._lock:
            run = self._runs.get(engine_id)
        if run is None:
            raise InstallRunNotFound(f"No install of {engine_id} was started.")
        run.cancel.set()
        return run.snapshot()

    def close(self, timeout: float = 30.0) -> None:
        with self._lock:
            self._closed = True
            runs = list(self._runs.values())
        for run in runs:
            run.cancel.set()
        for run in runs:
            if run.thread is not None:
                run.thread.join(timeout)

    def _install(self, manager: EngineManager, run: _Run) -> None:
        def on_line(line: str) -> None:
            run.lines.append(line)
            run.update(step=_short(line))

        def on_progress(current: int, total: int | None, message: str | None) -> None:
            run.update(step=message or "Downloading models", current=current, total=total)

        def on_log(level: LogLevel, message: str) -> None:
            if level is not LogLevel.DEBUG:
                run.lines.append(f"{level.value}: {message}")

        installer = EngineInstaller(manager, on_line=on_line, cancel=run.cancel)
        engine_id = run.status.engine_id
        try:
            if run.status.action is InstallAction.PREPARE:
                installer.prepare(engine_id, on_progress=on_progress, on_log=on_log)
                models_error = None
            elif run.status.action is InstallAction.UPDATE:
                record = installer.update(engine_id, on_progress=on_progress, on_log=on_log)
                models_error = record.models_error
            else:
                record = installer.install(engine_id, on_progress=on_progress, on_log=on_log)
                models_error = record.models_error
        except InstallCancelled as exc:
            run.update(state=InstallRunState.CANCELLED, error=exc.message)
        except InstallError as exc:
            details = exc.details or "\n".join(run.lines) or None
            run.update(state=InstallRunState.FAILED, error=exc.message, details=details)
        except Exception as exc:  # reported to the UI instead of lost
            run.update(
                state=InstallRunState.FAILED,
                error=str(exc) or type(exc).__name__,
                details="\n".join(run.lines) or None,
            )
        else:
            selected = False
            if models_error is None and self._on_ready is not None:
                run.update(step="Checking the engine")
                try:
                    selected = self._on_ready(manager, engine_id)
                except Exception as exc:  # the install itself succeeded
                    run.lines.append(f"Could not choose the default engine: {exc}")
            run.update(
                state=InstallRunState.SUCCEEDED,
                models_error=models_error,
                selected_as_default=selected,
            )
        finally:
            run.update(finished_at=datetime.now(UTC), step=None)


def _short(line: str, limit: int = 120) -> str:
    line = line.strip()
    return line if len(line) <= limit else line[: limit - 1] + "…"
