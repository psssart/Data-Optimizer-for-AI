"""Persistent application settings.

Stored as JSON in the platform's user config directory. Settings only hold values
that are actually used. New sections are added together with the features that read
them, and ``schema_version`` is bumped when a migration is needed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import platformdirs
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from dataopt.core.ai.providers import AISettings
from dataopt.core.engines.conversion_settings import EngineConversionSettings, normalize
from dataopt.core.engines.registry import ENGINE_SPECS
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import DEFAULT_MIN_CHARS_PER_PAGE
from dataopt.core.optimize.models import OptimizationMode
from dataopt.core.scanner import ScanOptions
from dataopt.core.tokens import DEFAULT_TOKENIZER, known_tokenizer
from dataopt.engine_sdk.models import ConvertOptions

APP_NAME = "data-optimizer-for-ai"
SETTINGS_FILE_NAME = "settings.json"
SCHEMA_VERSION = 3
"""2: profile, OCR, images and device are stored per engine (``engine_settings``).
3: ``scan.extensions`` is ``null`` (every supported format) unless the user narrowed it."""


class SettingsError(RuntimeError):
    """The settings file exists but cannot be used. It is never silently reset."""


class InspectionSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    min_chars_per_page: int = Field(default=DEFAULT_MIN_CHARS_PER_PAGE, ge=1)


class ConversionDefaults(BaseModel):
    """What the UI pre-selects for a new job. Every job stores its own options."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    engine: str | None = None
    """``None`` until the user picks one: no engine is assumed to be the best."""
    fallback_engines: list[str] = []
    engine_settings: dict[str, EngineConversionSettings] = {}
    """Each engine's own profile, OCR, images and device. An engine missing here uses its
    defaults; values its schema does not offer are replaced (see ``normalize``)."""
    overwrite: bool = False
    """Replace Markdown files that already exist in the output tree."""
    optimization: OptimizationMode = OptimizationMode.NONE
    """Export the raw Markdown, or an optimized copy (the raw output is always kept)."""

    @field_validator("engine_settings")
    @classmethod
    def _offered(
        cls, value: dict[str, EngineConversionSettings]
    ) -> dict[str, EngineConversionSettings]:
        # Settings of an engine the application no longer knows are kept as they are.
        return {
            engine_id: normalize(ENGINE_SPECS[engine_id].settings, settings)
            if engine_id in ENGINE_SPECS
            else settings
            for engine_id, settings in value.items()
        }

    def settings_for(self, engine_id: str) -> EngineConversionSettings:
        if engine_id in self.engine_settings:
            return self.engine_settings[engine_id]
        spec = ENGINE_SPECS.get(engine_id)
        return spec.settings.defaults if spec else EngineConversionSettings()

    def convert_options(self, engine_id: str) -> ConvertOptions:
        return ConvertOptions(**self.settings_for(engine_id).model_dump())


class TokenSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tokenizer: str = DEFAULT_TOKENIZER
    """Tokenizer of the token estimates of new jobs and of the reports."""

    @field_validator("tokenizer")
    @classmethod
    def _known(cls, value: str) -> str:
        return known_tokenizer(value)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = SCHEMA_VERSION
    scan: ScanOptions = ScanOptions()
    inspection: InspectionSettings = InspectionSettings()
    conversion: ConversionDefaults = ConversionDefaults()
    tokens: TokenSettings = TokenSettings()
    ai: AISettings = AISettings()
    """Language-model providers for AI-assisted optimization; none by default."""


def default_settings_path() -> Path:
    return platformdirs.user_config_path(APP_NAME, appauthor=False) / SETTINGS_FILE_NAME


DATA_DIR_ENV_VAR = "DATAOPT_DATA_DIR"


def default_data_dir() -> Path:
    """Where engines, models, the job database and logs live.

    ``DATAOPT_DATA_DIR`` overrides the platform default (tests, portable setups).
    """
    override = os.environ.get(DATA_DIR_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return platformdirs.user_data_path(APP_NAME, appauthor=False)


def load_settings(path: Path | None = None) -> Settings:
    """Load settings, or return defaults if the file does not exist yet."""
    path = path or default_settings_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Settings()
    except OSError as exc:
        raise SettingsError(f"Cannot read settings file {path}: {exc}") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SettingsError(f"Settings file {path} is not valid JSON: {exc}") from exc

    version = data.get("schema_version") if isinstance(data, dict) else None
    if version == 1:
        data = _migrate_v1(data)
        version = 2
    if version == 2:
        data = _migrate_v2(data)
        version = 3
    if version != SCHEMA_VERSION:
        raise SettingsError(
            f"Settings file {path} has schema_version {version!r}; expected {SCHEMA_VERSION}."
        )
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise SettingsError(f"Settings file {path} is invalid:\n{exc}") from exc


_PER_ENGINE_V1 = ("profile", "ocr", "images", "device")


def _migrate_v1(data: dict[str, Any]) -> dict[str, Any]:
    """Version 1 had one profile, OCR, images and device for every engine: each engine
    starts from them (``normalize`` then drops what it does not offer)."""
    conversion = dict(data.get("conversion") or {})
    shared = {key: conversion.pop(key) for key in _PER_ENGINE_V1 if key in conversion}
    if shared:
        conversion["engine_settings"] = {
            spec.id: {**spec.settings.defaults.model_dump(mode="json"), **shared}
            for spec in ENGINE_SPECS.values()
            if not spec.testing
        }
    return {**data, "schema_version": 2, "conversion": conversion}


def _migrate_v2(data: dict[str, Any]) -> dict[str, Any]:
    """Version 2 saved the scan extensions even when left at the default, PDF only, which
    would hide every format added since. The old default becomes ``null`` (every supported
    format); a list the user changed is kept."""
    scan = dict(data.get("scan") or {})
    extensions = scan.get("extensions")
    if isinstance(extensions, list) and {str(e).lower() for e in extensions} <= {".pdf", "pdf"}:
        scan.pop("extensions")
    return {**data, "schema_version": 3, "scan": scan}


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    """Write settings atomically (temp file + rename) and return the path."""
    path = path or default_settings_path()
    atomic_write_text(path, settings.model_dump_json(indent=2) + "\n")
    return path
