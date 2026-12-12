"""Data exchanged between the application and conversion engines.

Every engine returns the same normalized document: the engine's own Markdown plus a
list of blocks with page references. Later stages (header/footer removal, quality
checks, provenance) work on the blocks and never need engine-specific code.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BlockType(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    TABLE = "table"
    FORMULA = "formula"
    CODE = "code"
    IMAGE = "image"
    CAPTION = "caption"
    PAGE_HEADER = "page_header"
    PAGE_FOOTER = "page_footer"
    FOOTNOTE = "footnote"
    OTHER = "other"


class BBox(BaseModel):
    """Block position in PDF points, origin at the top-left corner of the page."""

    model_config = ConfigDict(frozen=True)

    x0: float
    y0: float
    x1: float
    y1: float


class Block(BaseModel):
    """One unit of extracted content, in reading order."""

    id: str
    type: BlockType
    page: int | None = Field(default=None, ge=1)
    """1-based source page, or ``None`` when the engine cannot tell."""
    text: str
    """The block's content as Markdown (a LaTeX formula, a Markdown table, ...)."""
    level: int | None = Field(default=None, ge=1)
    """Heading level, when ``type`` is ``heading``."""
    bbox: BBox | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    metadata: dict[str, Any] = {}


class Asset(BaseModel):
    """A file the engine wrote, such as an extracted image."""

    path: str
    """POSIX path relative to the work directory, e.g. ``assets/page-3-figure-1.png``."""
    kind: str = "image"
    page: int | None = Field(default=None, ge=1)


class EngineWarning(BaseModel):
    """Something the engine noticed but could not fix. Reported, never hidden."""

    code: str
    message: str
    page: int | None = Field(default=None, ge=1)


class ConvertedDocument(BaseModel):
    engine_id: str
    engine_version: str
    page_count: int = Field(ge=0)
    markdown: str
    """The engine's Markdown, unmodified. This is the raw conversion result."""
    blocks: list[Block] = []
    assets: list[Asset] = []
    warnings: list[EngineWarning] = []
    effective_options: dict[str, Any] = {}
    """The engine settings actually used, after applying the profile."""


class Capabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    formulas: bool = False
    """Recognizes formulas and outputs LaTeX."""
    tables: bool = False
    """Recognizes table structure."""
    ocr: bool = False
    """Can read pages without a text layer."""
    layout: bool = False
    """Detects multi-column layout and reading order."""
    images: bool = False
    """Saves detected pictures as image files and links them from the Markdown."""
    gpu: bool = False
    bbox: bool = False
    """Blocks carry bounding boxes."""
    page_refs: bool = False
    """Blocks carry page numbers."""
    formats: tuple[str, ...] = ("pdf",)
    """Source formats the engine reads, by the application's format ids (``pdf``,
    ``pptx``, ...). Engines that predate this field read PDF only."""


class EngineInfo(BaseModel):
    id: str
    name: str
    version: str
    license: str
    """SPDX expression for the engine code."""
    model_licenses: list[str] = []
    """Licenses of the model weights the engine downloads, if any."""
    homepage: str | None = None
    capabilities: Capabilities = Capabilities()
    devices: list[str] = ["cpu"]
    """Devices usable right now, e.g. ``["cpu", "cuda"]``."""
    available: bool = True
    """False when the engine is installed but cannot run (missing models, broken setup)."""
    problems: list[str] = []
    """Why the engine is not available, or what limits it."""
    models_ready: bool = True
    """False when ``prepare`` must download (again) the models conversions need."""


class ConversionProfile(StrEnum):
    FAST = "fast"
    BALANCED = "balanced"
    HIGH_ACCURACY = "high_accuracy"
    MATHEMATICS = "mathematics"


class OcrMode(StrEnum):
    AUTO = "auto"
    """OCR only pages without a usable text layer (engine decides)."""
    FORCE = "force"
    OFF = "off"


class ImageMode(StrEnum):
    """How pictures (figures, photos, charts) appear in the Markdown.

    Only the Markdown changes: the engine detects pictures the same way in every mode,
    so the text around them, and captions, stay the same.
    """

    FILES = "files"
    """Pictures are saved as image files and linked from the Markdown."""
    PLACEHOLDER = "placeholder"
    """Each picture is marked with ``<!-- image -->``; no image files."""
    OFF = "off"
    """Pictures are left out of the Markdown; no image files."""


class PageRange(BaseModel):
    model_config = ConfigDict(frozen=True)

    first: int = Field(default=1, ge=1)
    last: int | None = Field(default=None, ge=1)
    """Inclusive. ``None`` means the last page."""

    @model_validator(mode="after")
    def _ordered(self) -> PageRange:
        if self.last is not None and self.last < self.first:
            raise ValueError("last page must not be before the first page")
        return self

    def pages(self, page_count: int) -> range:
        """1-based page numbers in this range, clipped to the document."""
        last = page_count if self.last is None else min(self.last, page_count)
        return range(self.first, last + 1)


class ConvertOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    profile: ConversionProfile = ConversionProfile.BALANCED
    ocr: OcrMode = OcrMode.AUTO
    images: ImageMode = ImageMode.FILES
    pages: PageRange | None = None
    device: str = "auto"
    """``auto``, ``cpu``, ``cuda``, ``mps``. Engines fall back to CPU and warn."""
    languages: list[str] = []
    """OCR language hints (ISO 639-1). Empty means engine default."""
    password: str | None = Field(default=None, repr=False)
    """Never written to reports; see ``for_report``."""
    engine_options: dict[str, Any] = {}
    """Engine-specific settings, validated by the engine itself."""

    def for_report(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["password"] = None if self.password is None else "***"
        return data


class ConvertRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    input_path: Path
    workdir: Path
    """Empty directory for the engine's assets. Raw Markdown links resolve against it."""
    options: ConvertOptions = ConvertOptions()
    source_format: str | None = None
    """Format id of the input (one of ``Capabilities.formats``). ``None`` from callers
    that predate it: the input is a PDF. See ``source_format_of``."""


def source_format_of(request: ConvertRequest) -> str:
    """The input's format id: the request's, else ``pdf`` (callers that predate it)."""
    return request.source_format or "pdf"


RESERVED_WORKDIR_NAMES = frozenset(
    {"raw.md", "document.json", "run.json", "baseline.json", "quality.json", "export.json"}
)
"""Names in the work directory written by the application. Engines must not use them."""
