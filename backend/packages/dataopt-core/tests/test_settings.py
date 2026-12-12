from __future__ import annotations

import json
from pathlib import Path

import pytest

from dataopt.core.scanner import ScanOptions
from dataopt.core.settings import (
    SCHEMA_VERSION,
    InspectionSettings,
    Settings,
    SettingsError,
    load_settings,
    save_settings,
)


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    settings = load_settings(tmp_path / "settings.json")
    assert settings == Settings()
    assert settings.scan.extensions is None, "every supported format"
    assert ".pdf" in settings.scan.effective_extensions


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "settings.json"
    original = Settings(
        scan=ScanOptions(follow_symlinks=True, skip_hidden=False),
        inspection=InspectionSettings(min_chars_per_page=5),
    )
    assert save_settings(original, path) == path
    assert load_settings(path) == original
    assert list(path.parent.iterdir()) == [path], "no temp files left behind"


def test_extensions_are_normalized() -> None:
    assert ScanOptions(extensions=frozenset({"PDF", ".Pdf"})).extensions == frozenset({".pdf"})
    with pytest.raises(ValueError):
        ScanOptions(extensions=frozenset())
    with pytest.raises(ValueError, match=r"unsupported extensions: \.txt"):
        ScanOptions(extensions=frozenset({".pdf", ".txt"}))


def _write(path: Path, data: dict[str, object]) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_version_2_pdf_only_default_becomes_every_format(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "settings.json",
        {"schema_version": 2, "scan": {"extensions": [".pdf"], "follow_symlinks": True}},
    )
    settings = load_settings(path)
    assert settings.schema_version == SCHEMA_VERSION
    assert settings.scan.extensions is None
    assert settings.scan.follow_symlinks, "other scan settings are kept"


def test_version_2_without_scan_section_loads(tmp_path: Path) -> None:
    settings = load_settings(_write(tmp_path / "settings.json", {"schema_version": 2}))
    assert settings.scan == ScanOptions()


def test_saved_defaults_keep_extensions_open(tmp_path: Path) -> None:
    path = save_settings(Settings(), tmp_path / "settings.json")
    assert json.loads(path.read_text(encoding="utf-8"))["scan"]["extensions"] is None


@pytest.mark.parametrize(
    "content, message",
    [
        ("{not json", "not valid JSON"),
        (json.dumps({"schema_version": 999}), "schema_version"),
        (json.dumps([1, 2]), "schema_version"),
        (json.dumps({"schema_version": SCHEMA_VERSION, "typo_key": 1}), "invalid"),
        (
            json.dumps({"schema_version": SCHEMA_VERSION, "inspection": {"min_chars_per_page": 0}}),
            "invalid",
        ),
    ],
)
def test_broken_files_raise_instead_of_resetting(
    tmp_path: Path, content: str, message: str
) -> None:
    path = tmp_path / "settings.json"
    path.write_text(content)
    with pytest.raises(SettingsError, match=message):
        load_settings(path)
    assert path.read_text(encoding="utf-8") == content, (
        "a broken settings file must not be overwritten"
    )
