"""Adapter behaviour that does not need Docling installed."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
    ConversionContext,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    hardware,
)
from dataopt.engine_sdk.hardware import NvidiaGpu
from dataopt.engines.docling import engine as engine_module
from dataopt.engines.docling.engine import (
    MODEL_LICENSES,
    PREPARED_MARKER,
    DoclingEngine,
    _device_used,
    _device_warnings,
    _error_text,
    _models_problem,
)

HAS_DOCLING = importlib.util.find_spec("docling") is not None


@pytest.mark.skipif(HAS_DOCLING, reason="checks the report without Docling")
def test_info_without_docling() -> None:
    info = DoclingEngine().get_info()
    assert info.id == "docling" and not info.available
    assert info.problems == ["The docling package is not installed in this environment."]
    assert info.model_licenses == MODEL_LICENSES
    assert info.capabilities.formulas and info.capabilities.page_refs
    assert info.capabilities.formats == ("pdf", "pptx", "docx", "xlsx")


def test_format_it_cannot_read_fails_before_docling_is_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATAOPT_ENGINE_MODELS_DIR", raising=False)
    request = ConvertRequest(
        input_path=tmp_path / "in.html", workdir=tmp_path, source_format="html"
    )
    with pytest.raises(EngineError) as caught:
        DoclingEngine().convert(request, ConversionContext(workdir=tmp_path))
    assert caught.value.code == ErrorCode.UNSUPPORTED_FORMAT


def test_models_problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATAOPT_ENGINE_MODELS_DIR", raising=False)
    assert _models_problem("2.0.0") is None  # outside the application

    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path))
    problem = _models_problem("2.0.0")
    assert problem == "Models are not downloaded yet."

    (tmp_path / PREPARED_MARKER).write_text(json.dumps({"docling": "1.0.0"}))
    problem = _models_problem("2.0.0")
    assert problem and "Docling 1.0.0" in problem
    assert _models_problem("1.0.0") is None


def test_invalid_options_fail_before_docling_is_needed(tmp_path: Path) -> None:
    request = ConvertRequest(
        input_path=tmp_path / "in.pdf",
        workdir=tmp_path,
        options=ConvertOptions(engine_options={"table_mode": "slow"}),
    )
    with pytest.raises(EngineError) as caught:
        DoclingEngine().convert(request, ConversionContext(workdir=tmp_path))
    assert caught.value.code == ErrorCode.INVALID_OPTIONS


def test_error_text() -> None:
    assert _error_text("", "broken page") == "broken page"
    assert _error_text("layout", "broken page") == "layout: broken page"


def test_device_used_is_reported_as_requested() -> None:
    assert _device_used("cpu") == {"device_used": "cpu"}
    assert _device_used("cuda") == {"device_used": "cuda"}


@pytest.mark.skipif(importlib.util.find_spec("torch") is not None, reason="needs no torch")
def test_device_used_without_torch() -> None:
    assert _device_used("auto") == {"device_used": "cpu", "device_reason": "torch is not installed"}


def test_device_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hardware, "detect_nvidia_gpus", lambda: [NvidiaGpu("RTX 3070 Ti", 8192)])
    on_cpu = {"device_used": "cpu", "device_reason": "this PyTorch build has no CUDA support"}
    assert _device_warnings({"device_used": "cuda"}, "auto") == []
    assert _device_warnings(on_cpu, "cpu") == []
    monkeypatch.setattr(engine_module, "_torch_cuda_build", lambda: False)
    [warning] = _device_warnings(on_cpu, "auto")
    assert warning.code == "gpu_unused" and "dataopt engines install docling" in warning.message
