"""From application options to Marker settings. No Marker imports here.

Profiles pick one of Marker's modes, which decide the models that run:

============== ======== ========================================================
profile        mode     models
============== ======== ========================================================
fast           fast     Indra (ONNX): layout, reading order, OCR where the text
                        layer is missing or garbled, LaTeX for display math
balanced       fast     same: Indra already recognizes formulas and tables, and
                        Marker's next mode needs the Surya VLM
high_accuracy  balanced fast + the Surya VLM (llama.cpp) for tables, math and
                        scanned or garbled pages
mathematics    balanced same as high_accuracy: the VLM rereads every formula
============== ======== ========================================================

Marker's ``vllm`` mode (full-page VLM OCR on every page, which ignores the PDF's
text layer) is available through ``engine_options``. With OCR off the mode is
``no_ocr``: the text layer and Indra's layout only.

LLM-aided processing (``use_llm``, which calls a remote API) is never enabled.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dataopt.engine_sdk import ConversionProfile, ConvertOptions, OcrMode

Mode = Literal["no_ocr", "fast", "balanced", "vllm"]
Device = Literal["auto", "cpu"]

VLM_MODES: frozenset[Mode] = frozenset({"balanced", "vllm"})
"""Modes that run the Surya VLM in a llama.cpp server."""


class MarkerOptions(BaseModel):
    """``engine_options`` accepted by the Marker adapter. ``None`` keeps the default."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["fast", "balanced", "vllm"] | None = None
    """Marker mode; overrides the profile's. OCR off always means ``no_ocr``."""
    llama_server: str | None = Field(default=None, min_length=1)
    """Path to the ``llama-server`` binary for the VLM modes."""
    pdftext_workers: int | None = Field(default=None, ge=1, le=64)
    """Processes that read the PDF's text layer."""
    max_cells: int | None = Field(default=None, ge=1)
    """Most cells with a value a workbook may have; a larger one fails (see ``workbook``)."""
    max_pages: int | None = Field(default=None, ge=1)
    """Most A4 pages an HTML page or a book may take when drawn; a longer one fails (see
    ``page``)."""


class MarkerSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    profile: ConversionProfile
    mode: Mode
    force_ocr: bool
    device: Device
    llama_server: str | None
    pdftext_workers: int
    max_cells: int
    max_pages: int

    @property
    def uses_vlm(self) -> bool:
        return self.mode in VLM_MODES


_PROFILES: dict[ConversionProfile, Mode] = {
    ConversionProfile.FAST: "fast",
    ConversionProfile.BALANCED: "fast",
    ConversionProfile.HIGH_ACCURACY: "balanced",
    ConversionProfile.MATHEMATICS: "balanced",
}

DEFAULT_PDFTEXT_WORKERS = 4
"""Marker's default."""

DEFAULT_MAX_CELLS = 20_000
"""Cells with a value in a workbook that Marker reads; measured in docs/engines/marker.md."""
DEFAULT_MAX_PAGES = 250
"""About as many as the most cells of a workbook take."""

GPU_DEVICES = frozenset({"cuda", "mps", "gpu"})
"""Accepted and mapped to ``auto``: llama.cpp picks its own GPU backend."""


class InvalidOptions(ValueError):
    pass


def resolve_settings(options: ConvertOptions) -> MarkerSettings:
    """Apply the profile, then the overrides. Raises ``InvalidOptions`` or ``ValidationError``."""
    overrides = MarkerOptions.model_validate(options.engine_options)
    if options.device not in ("auto", "cpu", *GPU_DEVICES):
        raise InvalidOptions(f"Unknown device {options.device!r}; Marker supports auto and cpu.")
    mode: Mode
    if options.ocr is OcrMode.OFF:
        if overrides.mode is not None:
            raise InvalidOptions(f"Mode {overrides.mode!r} runs OCR, but OCR is off.")
        mode = "no_ocr"
    else:
        mode = overrides.mode or _PROFILES[options.profile]
    return MarkerSettings(
        profile=options.profile,
        mode=mode,
        # vllm mode always OCRs whole pages; Marker sets this itself.
        force_ocr=options.ocr is OcrMode.FORCE or mode == "vllm",
        device="cpu" if options.device == "cpu" else "auto",
        llama_server=overrides.llama_server,
        pdftext_workers=overrides.pdftext_workers or DEFAULT_PDFTEXT_WORKERS,
        max_cells=overrides.max_cells or DEFAULT_MAX_CELLS,
        max_pages=overrides.max_pages or DEFAULT_MAX_PAGES,
    )
