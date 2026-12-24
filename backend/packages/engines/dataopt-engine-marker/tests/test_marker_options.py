from __future__ import annotations

import pytest
from pydantic import ValidationError

from dataopt.engine_sdk import ConversionProfile, ConvertOptions, OcrMode
from dataopt.engines.marker.options import (
    DEFAULT_MAX_CELLS,
    DEFAULT_PDFTEXT_WORKERS,
    InvalidOptions,
    resolve_settings,
)


@pytest.mark.parametrize(
    ("profile", "mode"),
    [
        (ConversionProfile.FAST, "fast"),
        (ConversionProfile.BALANCED, "fast"),
        (ConversionProfile.HIGH_ACCURACY, "balanced"),
        (ConversionProfile.MATHEMATICS, "balanced"),
    ],
)
def test_profiles(profile: ConversionProfile, mode: str) -> None:
    settings = resolve_settings(ConvertOptions(profile=profile))
    assert settings.mode == mode and not settings.force_ocr
    assert settings.uses_vlm == (mode == "balanced")
    assert settings.pdftext_workers == DEFAULT_PDFTEXT_WORKERS and settings.device == "auto"
    assert settings.llama_server is None and settings.max_cells == DEFAULT_MAX_CELLS == 20_000


def test_ocr_modes() -> None:
    assert resolve_settings(ConvertOptions(ocr=OcrMode.FORCE)).force_ocr
    off = resolve_settings(ConvertOptions(ocr=OcrMode.OFF, profile=ConversionProfile.HIGH_ACCURACY))
    assert off.mode == "no_ocr" and not off.uses_vlm and not off.force_ocr


def test_overrides() -> None:
    settings = resolve_settings(
        ConvertOptions(
            device="cpu",
            engine_options={
                "mode": "vllm",
                "llama_server": "/opt/llama-server",
                "pdftext_workers": 1,
                "max_cells": 500,
            },
        )
    )
    assert settings.mode == "vllm" and settings.force_ocr and settings.uses_vlm
    assert settings.llama_server == "/opt/llama-server"
    assert settings.pdftext_workers == 1 and settings.device == "cpu"
    assert settings.max_cells == 500


@pytest.mark.parametrize("device", ["cuda", "mps", "gpu"])
def test_gpu_devices_mean_auto(device: str) -> None:
    assert resolve_settings(ConvertOptions(device=device)).device == "auto"


def test_invalid_options() -> None:
    with pytest.raises(InvalidOptions, match="OCR is off"):
        resolve_settings(ConvertOptions(ocr=OcrMode.OFF, engine_options={"mode": "fast"}))
    with pytest.raises(InvalidOptions, match="Unknown device"):
        resolve_settings(ConvertOptions(device="tpu"))
    for bad in (
        {"mode": "no_ocr"},
        {"pdftext_workers": 0},
        {"max_cells": 0},
        {"llama_server": ""},
        {"use_llm": True},
    ):
        with pytest.raises(ValidationError):
            resolve_settings(ConvertOptions(engine_options=bad))
