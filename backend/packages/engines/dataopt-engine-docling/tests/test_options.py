from __future__ import annotations

import pytest
from pydantic import ValidationError

from dataopt.engine_sdk import ConversionProfile, ConvertOptions, ImageMode, OcrMode
from dataopt.engines.docling.options import InvalidOptions, resolve_settings


@pytest.mark.parametrize(
    ("profile", "backend", "table_mode", "formulas", "code"),
    [
        (ConversionProfile.FAST, "pypdfium2", "fast", False, False),
        (ConversionProfile.BALANCED, "docling_parse", "accurate", False, False),
        (ConversionProfile.HIGH_ACCURACY, "docling_parse", "accurate", True, True),
        (ConversionProfile.MATHEMATICS, "docling_parse", "accurate", True, False),
    ],
)
def test_profiles(
    profile: ConversionProfile, backend: str, table_mode: str, formulas: bool, code: bool
) -> None:
    settings = resolve_settings(ConvertOptions(profile=profile))
    assert (settings.backend, settings.table_mode, settings.formulas, settings.code) == (
        backend,
        table_mode,
        formulas,
        code,
    )
    assert settings.tables and settings.ocr and not settings.ocr_full_page
    assert settings.device == "auto"


def test_overrides_and_ocr_modes() -> None:
    options = ConvertOptions(
        profile=ConversionProfile.FAST,
        ocr=OcrMode.FORCE,
        device="cuda",
        engine_options={"formulas": True, "num_threads": 8, "backend": "docling_parse"},
    )
    settings = resolve_settings(options)
    assert settings.formulas and settings.num_threads == 8
    assert settings.backend == "docling_parse" and settings.table_mode == "fast"
    assert settings.ocr and settings.ocr_full_page and settings.device == "cuda"

    off = resolve_settings(ConvertOptions(ocr=OcrMode.OFF))
    assert not off.ocr and not off.ocr_full_page


def test_only_image_files_render_pictures() -> None:
    assert resolve_settings(ConvertOptions()).picture_images
    for mode in (ImageMode.PLACEHOLDER, ImageMode.OFF):
        assert not resolve_settings(ConvertOptions(images=mode)).picture_images


def test_equal_options_share_settings() -> None:
    first = resolve_settings(ConvertOptions(engine_options={"tables": False}))
    second = resolve_settings(ConvertOptions(engine_options={"tables": False}))
    assert first == second and hash(first) == hash(second)


def test_invalid_options() -> None:
    with pytest.raises(ValidationError):
        resolve_settings(ConvertOptions(engine_options={"unknown": 1}))
    with pytest.raises(ValidationError):
        resolve_settings(ConvertOptions(engine_options={"num_threads": 0}))
    with pytest.raises(InvalidOptions, match="Unknown device"):
        resolve_settings(ConvertOptions(device="tpu"))
