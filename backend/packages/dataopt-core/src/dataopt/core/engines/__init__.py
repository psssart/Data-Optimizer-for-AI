"""Engine registry, worker processes and engine status."""

from dataopt.core.engines.client import (
    RequestFailed,
    WorkerCancelled,
    WorkerClient,
    WorkerCrashed,
    WorkerError,
    WorkerStartError,
    WorkerStartTimeout,
    WorkerTimeout,
)
from dataopt.core.engines.install_runs import (
    EngineInstallRun,
    InstallAction,
    InstallRunConflict,
    InstallRunManager,
    InstallRunNotFound,
    InstallRunState,
)
from dataopt.core.engines.installer import (
    TORCH_BACKENDS,
    EngineInstaller,
    InstallCancelled,
    InstallError,
    InstallLocked,
    UvNotFound,
)
from dataopt.core.engines.manager import (
    EngineManager,
    EngineNotInstalled,
    EngineOutdated,
    EngineState,
    EngineStatus,
    UnknownEngineError,
)
from dataopt.core.engines.records import InstallRecord, read_record
from dataopt.core.engines.registry import ENGINE_SPECS, EngineLocation, EngineSpec

__all__ = [
    "ENGINE_SPECS",
    "TORCH_BACKENDS",
    "EngineInstallRun",
    "EngineInstaller",
    "EngineLocation",
    "EngineManager",
    "EngineNotInstalled",
    "EngineOutdated",
    "EngineSpec",
    "EngineState",
    "EngineStatus",
    "InstallAction",
    "InstallCancelled",
    "InstallError",
    "InstallLocked",
    "InstallRecord",
    "InstallRunConflict",
    "InstallRunManager",
    "InstallRunNotFound",
    "InstallRunState",
    "RequestFailed",
    "UnknownEngineError",
    "UvNotFound",
    "WorkerCancelled",
    "WorkerClient",
    "WorkerCrashed",
    "WorkerError",
    "WorkerStartError",
    "WorkerStartTimeout",
    "WorkerTimeout",
    "read_record",
]
