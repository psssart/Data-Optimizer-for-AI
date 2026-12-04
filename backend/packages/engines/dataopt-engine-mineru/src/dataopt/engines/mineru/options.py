"""From application options to MinerU parser settings. No MinerU imports here.

Profiles pick one of MinerU's tiers, which decide the models that run:

============== ========= =====================================================
profile        tier      models
============== ========= =====================================================
fast           flash     layout + OCR only where needed; no formula or table
                         models, text-layer pages need no models at all
balanced       basic     layout, OCR, formula (LaTeX) and table models (ONNX)
high_accuracy  standard  basic + the MinerU2.5 VLM (1.2B, llama.cpp) for text,
                         formulas and tables
mathematics    standard  same as high_accuracy: the VLM is MinerU's most
                         accurate formula recognizer
============== ========= =====================================================

MinerU's ``advanced`` tier (two-step VLM extraction, optionally with image
descriptions) is available through ``engine_options``. Image descriptions are
generated text, not extracted content, so they are off unless asked for.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dataopt.engine_sdk import ConversionProfile, ConvertOptions, OcrMode

Tier = Literal["flash", "basic", "standard", "advanced"]
ParseMode = Literal["auto", "txt", "ocr"]
Device = Literal["auto", "cpu"]


class MinerUOptions(BaseModel):
    """``engine_options`` accepted by the MinerU adapter. ``None`` keeps the profile's value."""

    model_config = ConfigDict(extra="forbid")

    tier: Tier | None = None
    """MinerU tier; overrides the profile's."""
    image_analysis: bool | None = None
    """Describe images with the VLM (advanced tier only). Adds generated text."""
    window_size: int | None = Field(default=None, ge=1, le=512)
    """Pages processed together. Smaller windows report progress more often."""


class MinerUSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile: ConversionProfile
    tier: Tier
    parse_mode: ParseMode
    image_analysis: bool
    window_size: int
    device: Device


_PROFILES: dict[ConversionProfile, Tier] = {
    ConversionProfile.FAST: "flash",
    ConversionProfile.BALANCED: "basic",
    ConversionProfile.HIGH_ACCURACY: "standard",
    ConversionProfile.MATHEMATICS: "standard",
}

_PARSE_MODES: dict[OcrMode, ParseMode] = {
    OcrMode.AUTO: "auto",
    OcrMode.FORCE: "ocr",
    OcrMode.OFF: "txt",
}

DEFAULT_WINDOW_SIZE = 8
"""MinerU's default is 64 pages; smaller windows give progress and cancellation points."""

GPU_DEVICES = frozenset({"cuda", "mps", "gpu"})
"""Accepted and mapped to ``auto``: MinerU picks its own GPU backend."""


class InvalidOptions(ValueError):
    pass


def resolve_settings(options: ConvertOptions) -> MinerUSettings:
    """Apply the profile, then the overrides. Raises ``InvalidOptions`` or ``ValidationError``."""
    overrides = MinerUOptions.model_validate(options.engine_options)
    if options.device not in ("auto", "cpu", *GPU_DEVICES):
        raise InvalidOptions(f"Unknown device {options.device!r}; MinerU supports auto and cpu.")
    tier = overrides.tier or _PROFILES[options.profile]
    image_analysis = bool(overrides.image_analysis)
    if image_analysis and tier != "advanced":
        raise InvalidOptions("image_analysis needs the advanced tier.")
    return MinerUSettings(
        profile=options.profile,
        tier=tier,
        parse_mode=_PARSE_MODES[options.ocr],
        image_analysis=image_analysis,
        window_size=overrides.window_size or DEFAULT_WINDOW_SIZE,
        device="cpu" if options.device == "cpu" else "auto",
    )
