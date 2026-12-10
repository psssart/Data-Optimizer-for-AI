"""Per-engine conversion settings: the schema's rules, normalization and migration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dataopt.core.engines.conversion_settings import (
    FIELD_ORDER,
    EngineConversionSettings,
    SettingField,
    normalize,
)
from dataopt.core.engines.registry import ENGINE_SPECS
from dataopt.core.pipeline.models import JobOptions
from dataopt.core.settings import ConversionDefaults, load_settings
from dataopt.engine_sdk.models import ConversionProfile, ConvertOptions, ImageMode, OcrMode

FAST = ConversionProfile.FAST
HIGH = ConversionProfile.HIGH_ACCURACY


@pytest.mark.parametrize("engine_id", sorted(ENGINE_SPECS))
def test_schemas_are_consistent(engine_id: str) -> None:
    schema = ENGINE_SPECS[engine_id].settings
    assert normalize(schema, schema.defaults) == schema.defaults, "defaults obey the rules"
    values = schema.defaults.model_dump(mode="json")
    for field in FIELD_ORDER:
        choices = [c.value for c in schema.choices(field)]
        assert choices and len(set(choices)) == len(choices)
        assert values[field] in choices
    for rule in schema.rules:
        position = FIELD_ORDER.index(rule.field)
        for field, accepted in rule.when.items():
            assert FIELD_ORDER.index(field) <= position, "a rule depends on earlier fields"
            assert set(accepted) <= {c.value for c in schema.choices(field)}
        if rule.allow is not None:
            assert rule.allow and set(rule.allow) <= {c.value for c in schema.choices(rule.field)}


def test_duplicate_profiles_are_not_offered() -> None:
    def profiles(engine_id: str) -> list[str]:
        return [c.value for c in ENGINE_SPECS[engine_id].settings.profiles]

    assert profiles("marker") == ["fast", "high_accuracy"]
    assert profiles("mineru") == ["fast", "balanced", "high_accuracy"]
    assert len(profiles("docling")) == 4


def test_marker_high_accuracy_needs_ocr_and_never_offers_image_files() -> None:
    schema = ENGINE_SPECS["marker"].settings
    stored = EngineConversionSettings(profile=HIGH, ocr=OcrMode.OFF, images=ImageMode.FILES)
    assert normalize(schema, stored) == EngineConversionSettings(
        profile=HIGH, ocr=OcrMode.AUTO, images=ImageMode.PLACEHOLDER
    )
    # Fast keeps the text-layer-only mode.
    fast = EngineConversionSettings(profile=FAST, ocr=OcrMode.OFF, images=ImageMode.OFF)
    assert normalize(schema, fast) == fast


def test_values_not_offered_fall_back() -> None:
    mineru = ENGINE_SPECS["mineru"].settings
    math = EngineConversionSettings(profile=ConversionProfile.MATHEMATICS, device="cuda")
    assert normalize(mineru, math) == EngineConversionSettings(
        profile=ConversionProfile.BALANCED, device="auto"
    )
    marker = ENGINE_SPECS["marker"].settings
    balanced = EngineConversionSettings(profile=ConversionProfile.BALANCED)
    assert normalize(marker, balanced).profile is FAST


def test_notes_do_not_limit_choices() -> None:
    schema = ENGINE_SPECS["mineru"].settings
    note = next(r for r in schema.rules if r.field is SettingField.OCR)
    assert note.allow is None
    stored = EngineConversionSettings(profile=HIGH, ocr=OcrMode.OFF)
    assert normalize(schema, stored) == stored


def test_stored_settings_are_normalized_per_engine() -> None:
    defaults = ConversionDefaults(
        engine="marker",
        engine_settings={
            "marker": EngineConversionSettings(profile=ConversionProfile.MATHEMATICS),
            "gone": EngineConversionSettings(profile=ConversionProfile.MATHEMATICS),
        },
    )
    assert defaults.engine_settings["marker"].profile is FAST
    assert defaults.engine_settings["gone"].profile is ConversionProfile.MATHEMATICS
    assert defaults.settings_for("mineru") == ENGINE_SPECS["mineru"].settings.defaults
    assert defaults.convert_options("marker").images is ImageMode.PLACEHOLDER


def test_version_1_settings_are_migrated(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    conversion = {"engine": "mineru", "profile": "mathematics", "ocr": "off", "images": "files"}
    path.write_text(json.dumps({"schema_version": 1, "conversion": conversion}))
    settings = load_settings(path).conversion
    assert settings.engine == "mineru"
    assert settings.engine_settings["mineru"] == EngineConversionSettings(
        profile=ConversionProfile.BALANCED, ocr=OcrMode.OFF, images=ImageMode.FILES
    )
    assert settings.engine_settings["docling"].profile is ConversionProfile.MATHEMATICS
    assert settings.engine_settings["marker"] == EngineConversionSettings(
        profile=FAST, ocr=OcrMode.OFF, images=ImageMode.PLACEHOLDER
    )
    assert "fake" not in settings.engine_settings


def test_fallback_engines_get_their_own_options() -> None:
    own = ConvertOptions(profile=FAST)
    options = JobOptions(
        engine="docling",
        fallback_engines=["marker", "mineru"],
        convert=ConvertOptions(profile=HIGH, password="secret"),
        fallback_convert={"marker": own},
    )
    assert options.convert_for("docling").profile is HIGH
    assert options.convert_for("marker") == own
    assert options.convert_for("mineru").profile is HIGH
    assert options.for_report()["fallback_convert"]["marker"]["profile"] == "fast"
