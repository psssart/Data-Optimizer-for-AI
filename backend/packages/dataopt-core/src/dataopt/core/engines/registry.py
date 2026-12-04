"""Engines the application knows about, and where their Python environments are."""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel


@dataclass(frozen=True)
class EngineSpec:
    id: str
    name: str
    module: str
    """Worker module, started as ``python -m <module>`` in the engine's environment."""
    distribution: str
    """Python distribution that provides the adapter."""
    testing: bool = False
    """Only for tests and development; hidden from end users."""


ENGINE_SPECS: dict[str, EngineSpec] = {
    spec.id: spec
    for spec in [
        EngineSpec(
            id="fake",
            name="Fake (testing only)",
            module="dataopt.engines.fake",
            distribution="dataopt-engine-fake",
            testing=True,
        ),
    ]
}
"""Docling, MinerU and Marker are added with their adapters."""


class LocationSource(StrEnum):
    ENV = "env"
    """``DATAOPT_ENGINE_<ID>_PYTHON`` points at the interpreter."""
    MANAGED = "managed"
    """A virtual environment installed by the application in the data directory."""
    CURRENT = "current"
    """The adapter is importable in the application's own environment (development)."""


class EngineLocation(BaseModel):
    python: Path
    source: LocationSource


def python_env_var(engine_id: str) -> str:
    return f"DATAOPT_ENGINE_{engine_id.upper().replace('-', '_')}_PYTHON"


def managed_venv_dir(data_dir: Path, engine_id: str) -> Path:
    return data_dir / "engines" / engine_id / "venv"


def venv_python(venv: Path) -> Path:
    if sys.platform == "win32":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def locate_engine(
    spec: EngineSpec, data_dir: Path, environ: Mapping[str, str] | None = None
) -> EngineLocation | None:
    """Find the interpreter that runs an engine's worker, or ``None`` if not installed."""
    environ = os.environ if environ is None else environ
    override = environ.get(python_env_var(spec.id))
    if override:
        return EngineLocation(python=Path(override), source=LocationSource.ENV)

    managed = venv_python(managed_venv_dir(data_dir, spec.id))
    if managed.is_file():
        return EngineLocation(python=managed, source=LocationSource.MANAGED)

    if importlib.util.find_spec(spec.module) is not None:
        return EngineLocation(python=Path(sys.executable), source=LocationSource.CURRENT)
    return None
