"""Engine discovery and status."""

from __future__ import annotations

import os
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from dataopt.core.engines.client import (
    DEFAULT_CANCEL_GRACE,
    DEFAULT_HELLO_TIMEOUT,
    WorkerClient,
    WorkerError,
)
from dataopt.core.engines.conversion_settings import EngineSettingsSchema
from dataopt.core.engines.records import (
    InstallRecord,
    dataopt_version,
    engine_fingerprint,
    read_record,
)
from dataopt.core.engines.registry import (
    ENGINE_SPECS,
    EngineLocation,
    EngineSpec,
    LocationSource,
    engine_home,
    locate_engine,
    models_dir,
)
from dataopt.core.engines.size import EngineSize, cached_size, measure_home
from dataopt.engine_sdk.engine import MODELS_DIR_ENV_VAR
from dataopt.engine_sdk.models import Capabilities, EngineInfo


class UnknownEngineError(ValueError):
    def __init__(self, engine_id: str, known: list[str]) -> None:
        super().__init__(f"Unknown engine {engine_id!r}. Known engines: {', '.join(known)}.")
        self.engine_id = engine_id


class EngineNotInstalled(WorkerError):
    code = "engine_not_installed"


class EngineOutdated(WorkerError):
    code = "engine_outdated"


class EngineState(StrEnum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    """Installed, but the engine reports it cannot run (see ``info.problems``)."""
    NOT_INSTALLED = "not_installed"
    OUTDATED = "outdated"
    """Installed by another application version: update it before use (no worker is run)."""
    BROKEN = "broken"
    """Installed, but the worker failed to start or answer."""
    UNCHECKED = "unchecked"
    """Installed, but its worker was not asked yet (a quick status: ``probe=False``)."""


class EngineStatus(BaseModel):
    id: str
    name: str
    testing: bool
    state: EngineState
    location: EngineLocation | None = None
    info: EngineInfo | None = None
    capabilities: Capabilities
    """The worker's, when it answered; otherwise what the engine declares."""
    settings: EngineSettingsSchema
    """The conversion settings offered for this engine and how they limit each other."""
    error: str | None = None
    error_details: str | None = None
    size: EngineSize = Field(default_factory=EngineSize)
    """Estimated before install, measured after (managed installs only)."""

    @property
    def available(self) -> bool:
        return self.state is EngineState.AVAILABLE


class EngineManager:
    def __init__(
        self,
        data_dir: Path,
        *,
        specs: Mapping[str, EngineSpec] = ENGINE_SPECS,
        environ: Mapping[str, str] | None = None,
        hello_timeout: float = DEFAULT_HELLO_TIMEOUT,
        cancel_grace: float = DEFAULT_CANCEL_GRACE,
    ) -> None:
        self.data_dir = data_dir
        self.specs = dict(specs)
        self.environ = dict(os.environ if environ is None else environ)
        self.hello_timeout = hello_timeout
        self.cancel_grace = cancel_grace

    def spec(self, engine_id: str) -> EngineSpec:
        try:
            return self.specs[engine_id]
        except KeyError:
            raise UnknownEngineError(engine_id, sorted(self.specs)) from None

    def locate(self, engine_id: str) -> EngineLocation | None:
        return locate_engine(self.spec(engine_id), self.data_dir, self.environ)

    def worker_client(
        self, engine_id: str, *, python: Path | None = None, hello_timeout: float | None = None
    ) -> WorkerClient:
        """The engine's worker, not started yet.

        ``python`` runs the worker with that interpreter instead of the located one
        (the installer checks a new environment this way before switching to it).
        """
        spec = self.spec(engine_id)
        if python is None:
            location = locate_engine(spec, self.data_dir, self.environ)
            if location is None:
                raise EngineNotInstalled(f"Engine {spec.name!r} is not installed.")
            outdated = self.outdated_record(engine_id, location)
            if outdated is not None:
                raise EngineOutdated(outdated_message(spec.name, outdated))
            python = location.python
        return WorkerClient(
            [str(python), "-m", spec.module],
            name=f"engine {spec.id!r}",
            env=self.worker_env(engine_id),
            hello_timeout=self.hello_timeout if hello_timeout is None else hello_timeout,
            cancel_grace=self.cancel_grace,
        )

    def outdated_record(
        self, engine_id: str, location: EngineLocation | None
    ) -> InstallRecord | None:
        """The install record of a managed install whose engine packages are not the ones
        this application ships (see ``engine_fingerprint``)."""
        if location is None or location.source is not LocationSource.MANAGED:
            return None
        record = read_record(self.data_dir, engine_id)
        if record is None:
            return None
        current = engine_fingerprint(self.spec(engine_id), self.environ)
        return record if record.outdated(current) else None

    def open_worker(self, engine_id: str, *, python: Path | None = None) -> WorkerClient:
        """Start the engine's worker. The caller closes it."""
        spec = self.spec(engine_id)
        client = self.worker_client(engine_id, python=python)
        client.start()
        if client.hello is not None and client.hello.engine_id != spec.id:
            client.close()
            raise WorkerError(
                f"{client.command[0]} -m {spec.module} reports engine "
                f"{client.hello.engine_id!r}, expected {spec.id!r}."
            )
        return client

    def worker_env(self, engine_id: str) -> dict[str, str]:
        return {
            **self.environ,
            MODELS_DIR_ENV_VAR: str(models_dir(self.data_dir, engine_id)),
        }

    def status(self, engine_id: str, *, probe: bool = True) -> EngineStatus:
        """Locate the engine and ask its worker for ``EngineInfo``. Starts a process.

        Without ``probe`` no process is started: an installed engine is ``UNCHECKED``.
        """
        spec = self.spec(engine_id)
        base = {
            "id": spec.id,
            "name": spec.name,
            "testing": spec.testing,
            "capabilities": spec.capabilities,
            "settings": spec.settings,
        }
        location = locate_engine(spec, self.data_dir, self.environ)
        size = EngineSize(estimate=spec.size_estimate, estimate_gpu=spec.size_estimate_gpu)
        if location is not None and location.source is LocationSource.MANAGED:
            home = engine_home(self.data_dir, engine_id)
            measured = measure_home(home) if probe else cached_size(home)
            if measured is not None:
                size.measured, size.measured_at = measured
        base["size"] = size
        if location is None:
            return EngineStatus(**base, state=EngineState.NOT_INSTALLED)
        outdated = self.outdated_record(engine_id, location)
        if outdated is not None:
            return EngineStatus(
                **base,
                state=EngineState.OUTDATED,
                location=location,
                error=outdated_message(spec.name, outdated),
            )
        if not probe:
            return EngineStatus(**base, state=EngineState.UNCHECKED, location=location)
        try:
            with self.open_worker(engine_id) as worker:
                info = worker.info()
        except WorkerError as exc:
            return EngineStatus(
                **base,
                state=EngineState.BROKEN,
                location=location,
                error=exc.message,
                error_details=exc.details,
            )
        state = EngineState.AVAILABLE if info.available else EngineState.UNAVAILABLE
        base["capabilities"] = info.capabilities
        return EngineStatus(**base, state=state, location=location, info=info)

    def statuses(self, *, include_testing: bool = True, probe: bool = True) -> list[EngineStatus]:
        """Every engine's status, in registry order. Workers are asked in parallel."""
        ids = [spec.id for spec in self.specs.values() if include_testing or not spec.testing]
        if not probe or len(ids) < 2:
            return [self.status(engine_id, probe=probe) for engine_id in ids]
        with ThreadPoolExecutor(max_workers=len(ids)) as pool:
            return list(pool.map(self.status, ids))


def outdated_message(name: str, record: InstallRecord) -> str:
    return (
        f"Engine {name!r} was installed by Data Optimizer {record.dataopt_version}, and "
        f"{dataopt_version()} ships a changed engine: update it to use it."
    )
