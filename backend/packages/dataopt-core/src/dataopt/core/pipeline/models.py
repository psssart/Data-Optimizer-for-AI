"""Job options, per-file results, reports and progress events."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from dataopt.core.formats import UnitTotals, unit_of
from dataopt.core.inspection import DEFAULT_MIN_CHARS_PER_PAGE, TextLayer
from dataopt.core.optimize.models import OptimizationMode, OptimizationSummary
from dataopt.core.qa.models import QualitySummary
from dataopt.core.tokens.counts import TokenCounts
from dataopt.core.tokens.tokenizers import DEFAULT_TOKENIZER, known_tokenizer
from dataopt.engine_sdk.models import ConvertOptions, EngineWarning


class ExistingOutput(StrEnum):
    SKIP = "skip"
    """Keep files that already exist in the output tree."""
    OVERWRITE = "overwrite"


class JobOptions(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    engine: str
    fallback_engines: list[str] = []
    """Tried in order when the engine fails on a file. Every fallback is reported."""
    convert: ConvertOptions = ConvertOptions()
    """Options of ``engine``, and of each fallback not in ``fallback_convert``."""
    fallback_convert: dict[str, ConvertOptions] = {}
    """A fallback engine's own options (each engine has its own settings in the app)."""
    existing_output: ExistingOutput = ExistingOutput.SKIP
    min_chars_per_page: int = Field(default=DEFAULT_MIN_CHARS_PER_PAGE, ge=1)
    optimization: OptimizationMode = OptimizationMode.NONE
    """What is exported: the raw Markdown (``none``) or an optimized copy of it."""
    tokenizer: str = DEFAULT_TOKENIZER
    """Tokenizer of the token estimates (see ``dataopt.core.tokens``)."""

    @field_validator("fallback_engines")
    @classmethod
    def _no_duplicates(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("fallback engines must not repeat")
        return value

    @field_validator("tokenizer")
    @classmethod
    def _known_tokenizer(cls, value: str) -> str:
        return known_tokenizer(value)

    def for_report(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data["convert"] = self.convert.for_report()
        data["fallback_convert"] = {
            engine_id: options.for_report() for engine_id, options in self.fallback_convert.items()
        }
        return data

    def convert_for(self, engine_id: str) -> ConvertOptions:
        if engine_id == self.engine:
            return self.convert
        return self.fallback_convert.get(engine_id, self.convert)


class Stage(StrEnum):
    PREPARE = "prepare"
    INSPECT = "inspect"
    SELECT_ENGINE = "select_engine"
    CONVERT = "convert"
    SAVE_RAW = "save_raw"
    OPTIMIZE = "optimize"
    QUALITY = "quality"
    TOKENS = "tokens"
    EXPORT = "export"


class FileStatus(StrEnum):
    CONVERTED = "converted"
    SKIPPED = "skipped"
    FAILED = "failed"
    CANCELLED = "cancelled"


class FileError(BaseModel):
    stage: Stage
    code: str
    message: str
    engine_id: str | None = None
    details: str | None = None
    """Traceback or worker stderr, for diagnostics."""


class EngineAttempt(BaseModel):
    engine_id: str
    duration_s: float
    error: FileError | None = None
    """``None`` when the attempt succeeded."""


class PipelineWarning(BaseModel):
    """A problem found by the pipeline itself (not by the engine)."""

    code: str
    message: str


class FileResult(BaseModel):
    relative_path: str
    output_relative_path: str
    """Where the Markdown went (or would have gone): ``Name.md`` or ``Name (engine).md``."""
    variant: str | None = None
    """The engine id of ``Name (engine).md``: a conversion kept next to another engine's."""
    status: FileStatus
    engine_id: str | None = None
    engine_version: str | None = None
    fallback_used: bool = False
    """True when the result comes from a fallback engine, not the requested one."""
    attempts: list[EngineAttempt] = []
    error: FileError | None = None
    skip_reason: str | None = None
    page_count: int | None = None
    text_layer: TextLayer | None = None
    engine_warnings: list[EngineWarning] = []
    warnings: list[PipelineWarning] = []
    raw_dir: str | None = None
    """Absolute path of the raw output directory, in the app data directory."""
    quality: QualitySummary | None = None
    """Quality checks of the raw output; ``None`` when they did not run."""
    optimization: OptimizationSummary | None = None
    """``None`` when no optimization was asked for or it could not run."""
    tokens: TokenCounts | None = None
    """Estimated tokens (not measured API usage); ``None`` when they were not counted."""
    duration_s: float = 0.0


class EngineNote(BaseModel):
    engine_id: str
    version: str | None = None
    used: bool
    """False when a fallback engine was dropped before the job started."""
    reason: str | None = None


class JobSummary(BaseModel):
    total: int = 0
    converted: int = 0
    skipped: int = 0
    failed: int = 0
    cancelled: int = 0
    fallbacks: int = 0
    pages: int = 0
    """Pages of converted PDFs."""
    slides: int = 0
    """Slides of converted presentations. Word documents have no numbered units."""
    sheets: int = 0
    """Sheets of converted workbooks."""
    sections: int = 0
    """Sections of converted books."""

    @classmethod
    def of(cls, files: list[FileResult]) -> JobSummary:
        def count(status: FileStatus) -> int:
            return sum(f.status is status for f in files)

        units = converted_units(files)
        return cls(
            total=len(files),
            converted=count(FileStatus.CONVERTED),
            skipped=count(FileStatus.SKIPPED),
            failed=count(FileStatus.FAILED),
            cancelled=count(FileStatus.CANCELLED),
            fallbacks=sum(f.fallback_used for f in files),
            pages=units.pages,
            slides=units.slides,
            sheets=units.sheets,
            sections=units.sections,
        )


def converted_units(results: list[FileResult]) -> UnitTotals:
    """Pages, slides, sheets and sections of the converted files."""
    return UnitTotals.of(
        (unit_of(r.relative_path), r.page_count)
        for r in results
        if r.status is FileStatus.CONVERTED
    )


class JobReport(BaseModel):
    job_id: str
    started_at: datetime
    finished_at: datetime
    input_root: Path
    output_root: Path
    options: dict[str, Any]
    engines: list[EngineNote]
    files: list[FileResult]
    cancelled: bool
    summary: JobSummary
    dataopt_version: str


class RunRecord(BaseModel):
    """Provenance of one raw output, stored as ``run.json`` next to ``raw.md``."""

    job_id: str
    converted_at: datetime
    dataopt_version: str
    source_relative_path: str
    source_sha256: str | None
    source_size_bytes: int | None
    source_modified_at: datetime
    page_count: int
    text_layer: TextLayer | None
    pages_without_text: list[int]
    """Pages whose text the baseline cannot give (no text layer). An empty page of an
    exact baseline (a blank slide) is not listed."""
    requested_engine: str
    engine_id: str
    engine_version: str
    fallback_used: bool
    attempts: list[EngineAttempt]
    options: dict[str, Any]
    effective_engine_options: dict[str, Any]


# --- progress events -------------------------------------------------------------------


class JobStarted(BaseModel):
    type: Literal["job_started"] = "job_started"
    job_id: str
    total_files: int


class FileStarted(BaseModel):
    type: Literal["file_started"] = "file_started"
    index: int
    """0-based position in the job."""
    total: int
    relative_path: str


class FileProgress(BaseModel):
    type: Literal["file_progress"] = "file_progress"
    index: int
    relative_path: str
    engine_id: str
    current: int
    total: int | None
    message: str | None


class FileFinished(BaseModel):
    type: Literal["file_finished"] = "file_finished"
    index: int
    result: FileResult


class JobFinished(BaseModel):
    type: Literal["job_finished"] = "job_finished"
    job_id: str
    summary: JobSummary
    cancelled: bool
    report_path: Path | None


JobEvent = Annotated[
    JobStarted | FileStarted | FileProgress | FileFinished | JobFinished,
    Field(discriminator="type"),
]
