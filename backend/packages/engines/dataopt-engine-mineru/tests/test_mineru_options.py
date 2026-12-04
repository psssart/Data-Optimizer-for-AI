from __future__ import annotations

import pytest
from pydantic import ValidationError

from dataopt.engine_sdk import ConversionProfile, ConvertOptions, OcrMode
from dataopt.engines.mineru.options import DEFAULT_WINDOW_SIZE, InvalidOptions, resolve_settings


@pytest.mark.parametrize(
    ("profile", "tier"),
    [
        (ConversionProfile.FAST, "flash"),
        (ConversionProfile.BALANCED, "basic"),
        (ConversionProfile.HIGH_ACCURACY, "standard"),
        (ConversionProfile.MATHEMATICS, "standard"),
    ],
)
def test_profiles(profile: ConversionProfile, tier: str) -> None:
    settings = resolve_settings(ConvertOptions(profile=profile))
    assert settings.tier == tier
    assert settings.parse_mode == "auto" and not settings.image_analysis
    assert settings.window_size == DEFAULT_WINDOW_SIZE and settings.device == "auto"


@pytest.mark.parametrize(("ocr", "mode"), [(OcrMode.FORCE, "ocr"), (OcrMode.OFF, "txt")])
def test_ocr_modes(ocr: OcrMode, mode: str) -> None:
    assert resolve_settings(ConvertOptions(ocr=ocr)).parse_mode == mode


def test_overrides() -> None:
    settings = resolve_settings(
        ConvertOptions(
            profile=ConversionProfile.FAST,
            device="cpu",
            engine_options={"tier": "advanced", "image_analysis": True, "window_size": 2},
        )
    )
    assert settings.tier == "advanced" and settings.image_analysis
    assert settings.window_size == 2 and settings.device == "cpu"


@pytest.mark.parametrize("device", ["cuda", "mps", "gpu"])
def test_gpu_devices_mean_auto(device: str) -> None:
    assert resolve_settings(ConvertOptions(device=device)).device == "auto"


def test_invalid_options() -> None:
    with pytest.raises(InvalidOptions, match="advanced tier"):
        resolve_settings(ConvertOptions(engine_options={"image_analysis": True}))
    with pytest.raises(InvalidOptions, match="Unknown device"):
        resolve_settings(ConvertOptions(device="tpu"))
    with pytest.raises(ValidationError):
        resolve_settings(ConvertOptions(engine_options={"tier": "turbo"}))
    with pytest.raises(ValidationError):
        resolve_settings(ConvertOptions(engine_options={"window_size": 0}))
    with pytest.raises(ValidationError):
        resolve_settings(ConvertOptions(engine_options={"backend": "vlm"}))
