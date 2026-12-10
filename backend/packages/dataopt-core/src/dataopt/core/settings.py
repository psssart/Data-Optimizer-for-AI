"""Persistent application settings.

Stored as JSON in the platform's user config directory. Settings only hold values
that are actually used. New sections are added together with the features that read
them, and ``schema_version`` is bumped when a migration is needed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import platformdirs
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from dataopt.core.ai.providers import AISettings
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import DEFAULT_MIN_CHARS_PER_PAGE
from dataopt.core.optimize.models import OptimizationMode
from dataopt.core.scanner import ScanOptions
from dataopt.core.tokens import DEFAULT_TOKENIZER, known_tokenizer
from dataopt.engine_sdk.models import ConversionProfile, ImageMode, OcrMode

APP_NAME = "data-optimizer-for-ai"
SETTINGS_FILE_NAME = "settings.json"
SCHEMA_VERSION = 1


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
    profile: ConversionProfile = ConversionProfile.BALANCED
    ocr: OcrMode = OcrMode.AUTO
    images: ImageMode = ImageMode.FILES
    """Pictures in the Markdown: linked image files, placeholders, or left out."""
    device: str = "auto"
    overwrite: bool = False
    """Replace Markdown files that already exist in the output tree."""
    optimization: OptimizationMode = OptimizationMode.NONE
    """Export the raw Markdown, or an optimized copy (the raw output is always kept)."""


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
    if version != SCHEMA_VERSION:
        raise SettingsError(
            f"Settings file {path} has schema_version {version!r}; expected {SCHEMA_VERSION}."
        )
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise SettingsError(f"Settings file {path} is invalid:\n{exc}") from exc


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    """Write settings atomically (temp file + rename) and return the path."""
    path = path or default_settings_path()
    atomic_write_text(path, settings.model_dump_json(indent=2) + "\n")
    return path
