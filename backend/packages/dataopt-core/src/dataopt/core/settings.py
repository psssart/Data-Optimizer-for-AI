"""Persistent application settings.

Stored as JSON in the platform's user config directory. Settings only hold values
that are actually used. New sections are added together with the features that read
them, and ``schema_version`` is bumped when a migration is needed.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import platformdirs
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dataopt.core.inspection import DEFAULT_MIN_CHARS_PER_PAGE
from dataopt.core.scanner import ScanOptions

APP_NAME = "data-optimizer-for-ai"
SETTINGS_FILE_NAME = "settings.json"
SCHEMA_VERSION = 1


class SettingsError(RuntimeError):
    """The settings file exists but cannot be used. It is never silently reset."""


class InspectionSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    min_chars_per_page: int = Field(default=DEFAULT_MIN_CHARS_PER_PAGE, ge=1)


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: int = SCHEMA_VERSION
    scan: ScanOptions = ScanOptions()
    inspection: InspectionSettings = InspectionSettings()


def default_settings_path() -> Path:
    return platformdirs.user_config_path(APP_NAME, appauthor=False) / SETTINGS_FILE_NAME


def default_data_dir() -> Path:
    """Where engines, models, the job database and logs will live."""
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
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = settings.model_dump_json(indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".settings-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return path
