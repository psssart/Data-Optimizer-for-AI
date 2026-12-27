"""Engines the application knows about, and where their Python environments are."""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from dataopt.core.engines.conversion_settings import (
    DOCLING_SETTINGS,
    GENERIC_SETTINGS,
    MARKER_SETTINGS,
    MINERU_SETTINGS,
    EngineSettingsSchema,
)
from dataopt.engine_sdk.models import Capabilities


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
    python: str = "3.12"
    """Python version for the managed environment."""
    uses_torch: bool = False
    """Installs PyTorch, so the installer picks a CPU or CUDA build (``--torch-backend``)."""
    cuda_extra: str | None = None
    """Adapter extra that adds PyTorch with CUDA, so the engine can run on an NVIDIA GPU.
    The installer adds it when it finds one; without it the engine runs as it would
    otherwise (for example on ONNX Runtime)."""
    homepage: str | None = None
    size_estimate: int | None = None
    """Rough disk space of an install (environment and models), in bytes, before it is
    installed; once installed the measured size is shown instead."""
    size_estimate_gpu: int | None = None
    """The same with GPU support (CUDA PyTorch), when the installer would add it."""
    capabilities: Capabilities = field(default_factory=Capabilities)
    """What the engine can do, shown before it is installed; once installed, its worker's
    own ``EngineInfo.capabilities`` is used."""
    settings: EngineSettingsSchema = GENERIC_SETTINGS
    """The conversion settings the application offers for this engine."""


GB = 1_000_000_000

# Sizes measured on Linux x86-64 (environment + models, each file counted once).
# The CUDA stack (PyTorch with CUDA, nvidia-* libraries, Triton) adds about 5 GB.
# TODO: Windows and macOS figures.

_DOCUMENT_ENGINE = Capabilities(
    formulas=True, tables=True, ocr=True, layout=True, gpu=True, bbox=True, page_refs=True
)
# Marker can link pictures too, but its layout model found none in our test PDFs (fast and
# balanced profiles), so it is not advertised.
_DOCUMENT_ENGINE_WITH_IMAGES = _DOCUMENT_ENGINE.model_copy(update={"images": True})

ENGINE_SPECS: dict[str, EngineSpec] = {
    spec.id: spec
    for spec in [
        EngineSpec(
            id="fake",
            name="Fake (testing only)",
            module="dataopt.engines.fake",
            distribution="dataopt-engine-fake",
            testing=True,
            capabilities=Capabilities(
                page_refs=True, formats=("pdf", "pptx", "docx", "xlsx", "html", "epub")
            ),
        ),
        EngineSpec(
            id="docling",
            name="Docling",
            module="dataopt.engines.docling",
            distribution="dataopt-engine-docling",
            uses_torch=True,
            homepage="https://github.com/docling-project/docling",
            size_estimate=int(2.5 * GB),
            size_estimate_gpu=int(7.4 * GB),
            # Presentations, Word documents, workbooks, pages and books go through Docling's own
            # backends, without models.
            capabilities=_DOCUMENT_ENGINE_WITH_IMAGES.model_copy(
                update={"formats": ("pdf", "pptx", "docx", "xlsx", "html", "epub")}
            ),
            settings=DOCLING_SETTINGS,
        ),
        EngineSpec(
            id="mineru",
            name="MinerU",
            module="dataopt.engines.mineru",
            distribution="dataopt-engine-mineru",
            # ONNX Runtime and llama.cpp; MinerU adds torch itself only on Apple Silicon.
            # Its ONNX models reach a GPU only through DirectML (Windows) or WebGPU
            # (Linux, not in WSL), so with an NVIDIA GPU it gets PyTorch with CUDA.
            uses_torch=False,
            cuda_extra="cuda",
            homepage="https://github.com/opendatalab/MinerU",
            size_estimate=int(4.0 * GB),
            size_estimate_gpu=int(9.3 * GB),
            # Presentations, Word documents, workbooks, pages and books go through MinerU's own
            # readers, without models.
            capabilities=_DOCUMENT_ENGINE_WITH_IMAGES.model_copy(
                update={"formats": ("pdf", "pptx", "docx", "xlsx", "html", "epub")}
            ),
            settings=MINERU_SETTINGS,
        ),
        EngineSpec(
            id="marker",
            name="Marker",
            module="dataopt.engines.marker",
            distribution="dataopt-engine-marker",
            # Marker 2 runs its models on ONNX Runtime and a llama.cpp server, not torch.
            uses_torch=False,
            homepage="https://github.com/datalab-to/marker",
            size_estimate=int(2.4 * GB),
            # Presentations are drawn into a PDF (python-pptx and WeasyPrint), a page per
            # slide with the notes after it, then read as one; Word documents through
            # Marker's own route (mammoth and WeasyPrint); workbooks drawn into a PDF
            # (openpyxl and WeasyPrint), a page per sheet, up to max_cells cells; web pages as the
            # cleaned copy drawn into a PDF, up to max_pages pages, and books section by section.
            capabilities=_DOCUMENT_ENGINE.model_copy(
                update={"formats": ("pdf", "pptx", "docx", "xlsx", "html", "epub")}
            ),
            settings=MARKER_SETTINGS,
        ),
    ]
}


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


def engine_home(data_dir: Path, engine_id: str) -> Path:
    """Everything the application keeps for one engine: venv, models, install record."""
    return data_dir / "engines" / engine_id


def managed_venv_dir(data_dir: Path, engine_id: str) -> Path:
    return engine_home(data_dir, engine_id) / "venv"


def models_dir(data_dir: Path, engine_id: str) -> Path:
    """Passed to the worker as ``DATAOPT_ENGINE_MODELS_DIR``, whichever Python runs it."""
    return engine_home(data_dir, engine_id) / "models"


def uv_cache_dir(data_dir: Path) -> Path:
    """uv's cache for engine installs, kept apart from the user's own uv cache.

    uv hardlinks installed files to its cache, so a file shared with it takes no
    extra space. With a private cache, deleting an engine can also delete the cache
    files no other engine still uses, and so free about the engine's size.
    """
    return data_dir / "engines" / ".uv-cache"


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

    if module_importable(spec.module):
        return EngineLocation(python=Path(sys.executable), source=LocationSource.CURRENT)
    return None


def module_importable(name: str) -> bool:
    """Whether ``name`` can be imported here; ``False`` also when a parent package is missing
    (``find_spec`` raises then: a packaged server has no ``dataopt.engines`` at all)."""
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False
