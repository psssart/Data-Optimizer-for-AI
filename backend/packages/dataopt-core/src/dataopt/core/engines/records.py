"""Install records: what a managed engine install was built from, and whether it is current."""

from __future__ import annotations

import hashlib
import threading
import zipfile
from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from pydantic import BaseModel, ValidationError

from dataopt.core.engines.registry import EngineSpec, engine_home
from dataopt.core.fsutil import atomic_write_text

INSTALL_RECORD = "install.json"
WHEELS_ENV_VAR = "DATAOPT_ENGINE_WHEELS"
"""Directory with adapter wheels; used instead of the source checkout when set."""
SDK_DISTRIBUTION = "dataopt-engine-sdk"
_METADATA_FIELDS = ("Requires-Python:", "Requires-Dist:", "Provides-Extra:")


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
    fingerprint: str | None = None
    """``engine_fingerprint`` of the wheels it was installed from (none before 0.2.0)."""

    def outdated(self, current: str | None) -> bool:
        """Installed from wheels other than the application's ``current`` ones.

        The environment keeps the adapter and the SDK it was installed with, and the worker
        protocol may have changed since: such an engine must be updated before it is used.
        An editable install from the source checkout follows the code and is never outdated,
        and nothing is outdated when the current wheels cannot be read.
        """
        return (
            self.source is SourceKind.WHEELS and current is not None and self.fingerprint != current
        )


def dataopt_version() -> str:
    try:
        return version("dataopt-core")
    except PackageNotFoundError:
        return "0.0.0"


def record_path(data_dir: Path, engine_id: str) -> Path:
    return engine_home(data_dir, engine_id) / INSTALL_RECORD


def read_record(data_dir: Path, engine_id: str) -> InstallRecord | None:
    """The install record, or ``None`` if missing or unreadable."""
    try:
        text = record_path(data_dir, engine_id).read_text(encoding="utf-8")
        return InstallRecord.model_validate_json(text)
    except (OSError, ValidationError):
        return None


def write_record(data_dir: Path, record: InstallRecord) -> None:
    atomic_write_text(record_path(data_dir, record.engine_id), record.model_dump_json(indent=2))


_fingerprints: dict[tuple[str, ...], str | None] = {}
_fingerprints_lock = threading.Lock()


def engine_fingerprint(spec: EngineSpec, environ: Mapping[str, str]) -> str | None:
    """What the application's wheels would install for the engine, version numbers left out.

    A SHA-256 over the SDK's and the adapter's files (the hashes in each wheel's ``RECORD``,
    without ``.dist-info``) and their declared dependencies. Every release bumps the version
    of every wheel, so a release that changes neither package gives the same fingerprint,
    and the engines installed before it stay current. ``None`` without wheels
    (``DATAOPT_ENGINE_WHEELS`` unset) or when a wheel is missing or unreadable.
    """
    directory = environ.get(WHEELS_ENV_VAR)
    if not directory:
        return None
    wheels: list[Path] = []
    for distribution in (SDK_DISTRIBUTION, spec.distribution):
        found = sorted(Path(directory).glob(f"{distribution.replace('-', '_')}-*.whl"))
        if len(found) != 1:
            return None
        wheels.append(found[0])
    try:
        key = tuple(f"{w}:{w.stat().st_mtime_ns}:{w.stat().st_size}" for w in wheels)
    except OSError:
        return None
    with _fingerprints_lock:
        if key in _fingerprints:
            return _fingerprints[key]
    digest = hashlib.sha256()
    try:
        for distribution, wheel in zip((SDK_DISTRIBUTION, spec.distribution), wheels, strict=True):
            digest.update(f"{distribution}\n".encode())
            for line in _wheel_contents(wheel):
                digest.update(f"{line}\n".encode())
        result: str | None = digest.hexdigest()
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        result = None
    with _fingerprints_lock:
        _fingerprints[key] = result
    return result


def _wheel_contents(wheel: Path) -> list[str]:
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        records = [n for n in names if n.endswith(".dist-info/RECORD") and n.count("/") == 1]
        if len(records) != 1:
            raise ValueError(f"{wheel.name} has no single .dist-info/RECORD")
        dist_info = records[0].split("/", 1)[0]
        record = archive.read(f"{dist_info}/RECORD").decode("utf-8")
        metadata = archive.read(f"{dist_info}/METADATA").decode("utf-8")
    files = [
        line.rsplit(",", 1)[0]  # path and hash; the size adds nothing
        for line in record.splitlines()
        if line.strip() and not line.startswith(f"{dist_info}/")
    ]
    requires = [line for line in metadata.splitlines() if line.startswith(_METADATA_FIELDS)]
    return sorted(files) + sorted(requires)
