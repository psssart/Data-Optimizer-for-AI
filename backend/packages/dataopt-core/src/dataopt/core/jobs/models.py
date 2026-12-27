"""Jobs as the application keeps them: status, per-file state, live progress, events."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from dataopt.core.pipeline.models import (
    FileResult,
    FileStatus,
    JobOptions,
    JobSummary,
    converted_units,
)
from dataopt.core.tokens import TokenMethod


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    """Every selected file was processed. Some may have failed: see the summary."""
    CANCELLED = "cancelled"
    FAILED = "failed"
    """The job could not run at all (for example, the engine is not usable)."""
    INTERRUPTED = "interrupted"
    """The application stopped while the job was queued or running."""

    @property
    def active(self) -> bool:
        return self in (JobStatus.QUEUED, JobStatus.RUNNING)


class JobFileStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    CONVERTED = FileStatus.CONVERTED.value
    SKIPPED = FileStatus.SKIPPED.value
    FAILED = FileStatus.FAILED.value
    CANCELLED = FileStatus.CANCELLED.value


class CurrentFile(BaseModel):
    """The file a running job is converting, with the engine's latest progress."""

    index: int
    relative_path: str
    engine_id: str | None = None
    current: int = 0
    total: int | None = None
    message: str | None = None


class Job(BaseModel):
    id: str
    status: JobStatus
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    input_root: Path
    output_root: Path
    options: JobOptions
    summary: JobSummary
    """Counts so far; ``total`` is the number of selected files from the start."""
    current: CurrentFile | None = None
    """Only while running; never stored."""
    cancel_requested: bool = False
    error: str | None = None
    """Why the job failed or was interrupted. Problems with single files are in their results."""
    report_path: Path | None = None


class JobFile(BaseModel):
    index: int
    relative_path: str
    output_relative_path: str
    status: JobFileStatus = JobFileStatus.PENDING
    result: FileResult | None = None


class JobDetail(Job):
    files: list[JobFile]


class TokenTotals(BaseModel):
    """Estimated tokens of converted files, by one tokenizer (not measured API usage).

    Each output file counts once, with its latest conversion.
    """

    tokenizer: str
    method: TokenMethod
    files: int
    raw: int
    exported: int
    saved: int
    """``raw - exported``: the estimated reduction by optimization."""
    reduction_percent: float


class JobStats(BaseModel):
    """Totals over the stored job history (files are counted once per job)."""

    jobs: int = 0
    files_processed: int = 0
    """Converted, skipped or failed. Cancelled files were not processed."""
    converted: int = 0
    skipped: int = 0
    failed: int = 0
    cancelled: int = 0
    pages_converted: int = 0
    """Pages of converted PDFs."""
    slides_converted: int = 0
    """Slides of converted presentations. Word documents have no numbered units."""
    sheets_converted: int = 0
    """Sheets of converted workbooks."""
    sections_converted: int = 0
    """Sections of converted books."""
    tokens: list[TokenTotals] = []
    """Converted files with token estimates, per tokenizer (counts by different
    tokenizers cannot be added up). Most files first."""


def summary_of(files: list[JobFile]) -> JobSummary:
    """Live counts. Unlike ``JobSummary.of``, ``total`` includes files not processed yet."""

    def count(status: JobFileStatus) -> int:
        return sum(f.status is status for f in files)

    results = [f.result for f in files if f.result is not None]
    units = converted_units(results)
    return JobSummary(
        total=len(files),
        converted=count(JobFileStatus.CONVERTED),
        skipped=count(JobFileStatus.SKIPPED),
        failed=count(JobFileStatus.FAILED),
        cancelled=count(JobFileStatus.CANCELLED),
        fallbacks=sum(r.fallback_used for r in results),
        pages=units.pages,
        slides=units.slides,
        sheets=units.sheets,
        sections=units.sections,
    )


# --- events for the UI (server-sent events) -------------------------------------------


class SnapshotEvent(BaseModel):
    """First event of every stream: recent jobs, newest first, with live progress."""

    type: Literal["snapshot"] = "snapshot"
    seq: int
    jobs: list[Job]


class JobUpdatedEvent(BaseModel):
    type: Literal["job_updated"] = "job_updated"
    seq: int
    job: Job


class FileUpdatedEvent(BaseModel):
    type: Literal["file_updated"] = "file_updated"
    seq: int
    job_id: str
    file: JobFile


class JobRemovedEvent(BaseModel):
    type: Literal["job_removed"] = "job_removed"
    seq: int
    job_id: str


JobStreamEvent = Annotated[
    SnapshotEvent | JobUpdatedEvent | FileUpdatedEvent | JobRemovedEvent,
    Field(discriminator="type"),
]
