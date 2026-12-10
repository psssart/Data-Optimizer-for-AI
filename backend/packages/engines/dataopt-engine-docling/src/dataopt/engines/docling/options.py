"""From application options to Docling pipeline settings. No Docling imports here.

Profiles switch Docling features that exist in the pinned release:

============== ================ ============ ========== ============
profile        PDF backend      tables       formulas   code blocks
============== ================ ============ ========== ============
fast           pypdfium2        fast mode    off        off
balanced       docling-parse    accurate     off        off
high_accuracy  docling-parse    accurate     on         on
mathematics    docling-parse    accurate     on         off
============== ================ ============ ========== ============

"Formulas on" runs Docling's CodeFormula model, which turns formula regions into
LaTeX. With it off, formulas come out as ``<!-- formula-not-decoded -->``; the
adapter reports every such page. ``engine_options`` (see ``DoclingOptions``) override
single settings of the profile.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dataopt.engine_sdk import ConversionProfile, ConvertOptions, ImageMode, OcrMode

Backend = Literal["docling_parse", "pypdfium2"]
TableMode = Literal["fast", "accurate"]
Device = Literal["auto", "cpu", "cuda", "mps"]


class DoclingOptions(BaseModel):
    """``engine_options`` accepted by the Docling adapter. ``None`` keeps the profile's value."""

    model_config = ConfigDict(extra="forbid")

    backend: Backend | None = None
    """``docling_parse`` (better text cells) or ``pypdfium2`` (faster)."""
    tables: bool | None = None
    """Recognize table structure (TableFormer)."""
    table_mode: TableMode | None = None
    formulas: bool | None = None
    """Decode formulas to LaTeX (CodeFormula model; slow, GPU recommended)."""
    code: bool | None = None
    """Recognize code blocks (same model as formulas)."""
    num_threads: int | None = Field(default=None, ge=1, le=256)
    """CPU threads for the models. Docling's default is 4."""
    document_timeout: float | None = Field(default=None, gt=0)
    """Seconds after which Docling stops and returns the pages it has (partial result)."""


class DoclingSettings(BaseModel):
    """Everything that shapes a Docling converter. Equal settings share a converter."""

    model_config = ConfigDict(frozen=True)

    profile: ConversionProfile
    backend: Backend
    tables: bool
    table_mode: TableMode
    formulas: bool
    code: bool
    ocr: bool
    ocr_full_page: bool
    device: Device
    picture_images: bool = False
    """Render each picture so it can be saved as a file (the ``files`` image mode)."""
    num_threads: int | None = None
    document_timeout: float | None = None


_PROFILES: dict[ConversionProfile, dict[str, object]] = {
    ConversionProfile.FAST: {
        "backend": "pypdfium2",
        "tables": True,
        "table_mode": "fast",
        "formulas": False,
        "code": False,
    },
    ConversionProfile.BALANCED: {
        "backend": "docling_parse",
        "tables": True,
        "table_mode": "accurate",
        "formulas": False,
        "code": False,
    },
    ConversionProfile.HIGH_ACCURACY: {
        "backend": "docling_parse",
        "tables": True,
        "table_mode": "accurate",
        "formulas": True,
        "code": True,
    },
    ConversionProfile.MATHEMATICS: {
        "backend": "docling_parse",
        "tables": True,
        "table_mode": "accurate",
        "formulas": True,
        "code": False,
    },
}

_DEVICES: tuple[Device, ...] = ("auto", "cpu", "cuda", "mps")


class InvalidOptions(ValueError):
    pass


def resolve_settings(options: ConvertOptions) -> DoclingSettings:
    """Apply the profile, then the overrides. Raises ``InvalidOptions`` or ``ValidationError``."""
    overrides = DoclingOptions.model_validate(options.engine_options)
    if options.device not in _DEVICES:
        raise InvalidOptions(
            f"Unknown device {options.device!r}; Docling supports {', '.join(_DEVICES)}."
        )
    values: dict[str, object] = dict(_PROFILES[options.profile])
    values.update(overrides.model_dump(exclude_none=True))
    return DoclingSettings.model_validate(
        {
            **values,
            "profile": options.profile,
            "ocr": options.ocr is not OcrMode.OFF,
            "ocr_full_page": options.ocr is OcrMode.FORCE,
            "device": options.device,
            "picture_images": options.images is ImageMode.FILES,
        }
    )
