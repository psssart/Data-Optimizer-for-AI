"""Read conversion results back, for previews and the file explorer.

Everything here only reads. The record of an output folder is its workspace in the app
data directory (``dataopt.core.workspace``): ``run.json`` (provenance), ``raw.md``,
``document.json`` and the job reports written by the pipeline. Nothing is taken from
the job database, so results converted by the CLI show up as well.

The source PDF of a result is found through the job report named in ``run.json`` (its
``input_root``), never through a path supplied by the caller.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, ValidationError

from dataopt.core.inspection import file_sha256
from dataopt.core.pipeline.models import (
    FileResult,
    JobReport,
    PipelineWarning,
    RunRecord,
)
from dataopt.core.pipeline.stages import DOCUMENT_JSON, RAW_MARKDOWN, RUN_JSON
from dataopt.core.qa import QaInputError, QualityReport, QualitySummary, check_raw_dir, read_report
from dataopt.core.scanner import output_relative_path
from dataopt.core.workspace import Workspace, workspace_for
from dataopt.engine_sdk.models import Block, EngineWarning

_JOB_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


class ResultError(Exception):
    """A result cannot be read. ``code`` is stable, ``str()`` is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class SourceState(StrEnum):
    UNCHANGED = "unchanged"
    """The PDF is the one that was converted (same SHA-256)."""
    MODIFIED = "modified"
    """The PDF changed after the conversion; the preview may not match."""
    MISSING = "missing"
    UNKNOWN = "unknown"
    """No job report, so the input folder is not known."""


class ExportState(StrEnum):
    SAME = "same"
    """The exported ``.md`` is the raw Markdown (no optimization yet)."""
    DIFFERS = "differs"
    """The exported file was changed, by a later optimization or by hand."""
    MISSING = "missing"


class ResultSummary(BaseModel):
    """One converted file, as listed for an output folder."""

    relative_path: str
    """Source path relative to the input root (POSIX), e.g. ``Math/Calculus.pdf``."""
    output_relative_path: str
    raw_dir: str
    """Absolute path of the raw output directory, in the app data directory."""
    job_id: str
    converted_at: datetime
    requested_engine: str
    engine_id: str
    engine_version: str
    fallback_used: bool
    profile: str | None
    page_count: int
    source_size_bytes: int | None
    source_modified_at: datetime
    quality: QualitySummary | None = None
    """``None`` when the file was never checked (converted before quality checks existed)."""


class MarkdownSegment(BaseModel):
    """A run of the raw Markdown that starts with content from ``page``.

    Segments split the Markdown at line starts; joined in order they are the raw
    Markdown exactly. ``page`` is ``None`` for text before the first located block.
    """

    page: int | None
    markdown: str


class PageMapping(BaseModel):
    located_blocks: int
    """Blocks with a page whose text was found in the Markdown, in order."""
    unlocated_blocks: int
    """Blocks with a page and text that could not be found (reported, not guessed)."""
    hidden_blocks: int
    """Blocks the engine marked as not in the Markdown (``in_markdown: false``)."""
    pages_with_content: list[int]
    """Pages that start a segment, ascending."""


class ResultDetail(ResultSummary):
    segments: list[MarkdownSegment]
    page_mapping: PageMapping
    export_state: ExportState
    engine_warnings: list[EngineWarning]
    pipeline_warnings: list[PipelineWarning]
    """From the job report; empty when the report is gone."""
    source_path: str | None
    """Absolute path of the source PDF, when the job report names the input folder."""
    source_state: SourceState
    effective_engine_options: dict[str, Any]
    quality_report: QualityReport | None


# --- paths ----------------------------------------------------------------------------


def checked_relative_path(relative_path: str) -> PurePosixPath:
    """A source path relative to the input root, or ``ResultError(invalid_path)``."""
    pure = PurePosixPath(relative_path)
    if (
        not relative_path
        or "\\" in relative_path
        or "\0" in relative_path
        or pure.is_absolute()
        or any(part in ("", ".", "..") for part in relative_path.split("/"))
        or ":" in pure.parts[0]
    ):
        raise ResultError("invalid_path", f"Not a relative source path: {relative_path!r}")
    return pure


def _workspace(data_dir: Path, output_root: Path) -> Workspace:
    try:
        root = output_root.expanduser().resolve(strict=True)
    except OSError as exc:
        raise ResultError("output_not_found", f"No such folder: {output_root}") from exc
    if not root.is_dir():
        raise ResultError("output_not_found", f"Not a folder: {output_root}")
    return workspace_for(data_dir, root)


def _raw_dir(workspace: Workspace, relative: PurePosixPath) -> Path:
    base = workspace.raw_root.resolve()
    path = base.joinpath(*relative.parts)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ResultError(
            "result_not_found",
            f"{relative} has not been converted into {workspace.output_root}.",
        ) from exc
    if not resolved.is_relative_to(base) or resolved == base:
        raise ResultError("invalid_path", f"{relative} points outside the results folder.")
    return resolved


# --- listing --------------------------------------------------------------------------


def list_results(data_dir: Path, output_root: Path) -> list[ResultSummary]:
    """Every converted file in an output folder, sorted by source path.

    Unreadable or invalid ``run.json`` files are left out (a half-written result is
    never there: raw directories are moved into place complete).
    """
    workspace = _workspace(data_dir, output_root)
    base = workspace.raw_root
    if not base.is_dir():
        return []
    results: list[ResultSummary] = []
    for directory, dirnames, filenames in os.walk(base, followlinks=False):
        # Raw directories being replaced are hidden (".name.old-…"); sources never are.
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        if RUN_JSON not in filenames:
            continue
        dirnames[:] = []  # a raw directory's assets are not results
        relative = PurePosixPath(Path(directory).relative_to(base).as_posix())
        try:
            record = _read_run(Path(directory))
        except ResultError:
            continue
        results.append(_summary(relative, record, Path(directory)))
    results.sort(key=lambda r: r.relative_path)
    return results


def _read_run(raw_dir: Path) -> RunRecord:
    try:
        return RunRecord.model_validate_json((raw_dir / RUN_JSON).read_bytes())
    except (OSError, ValidationError) as exc:
        raise ResultError("result_invalid", f"Cannot read {raw_dir / RUN_JSON}: {exc}") from exc


def _summary(
    relative: PurePosixPath,
    record: RunRecord,
    raw_dir: Path,
    quality: QualityReport | None = None,
) -> ResultSummary:
    profile = record.options.get("convert", {}).get("profile")
    if quality is None:
        quality = read_report(raw_dir)
    return ResultSummary(
        relative_path=str(relative),
        output_relative_path=output_relative_path(str(relative)),
        raw_dir=str(raw_dir),
        job_id=record.job_id,
        converted_at=record.converted_at,
        requested_engine=record.requested_engine,
        engine_id=record.engine_id,
        engine_version=record.engine_version,
        fallback_used=record.fallback_used,
        profile=profile if isinstance(profile, str) else None,
        page_count=record.page_count,
        source_size_bytes=record.source_size_bytes,
        source_modified_at=record.source_modified_at,
        quality=quality.summary() if quality else None,
    )


# --- one result -----------------------------------------------------------------------


def load_result(data_dir: Path, output_root: Path, relative_path: str) -> ResultDetail:
    """The raw Markdown of one converted file, split by source page, with its provenance."""
    workspace = _workspace(data_dir, output_root)
    relative = checked_relative_path(relative_path)
    raw_dir = _raw_dir(workspace, relative)
    record = _read_run(raw_dir)
    try:
        markdown = (raw_dir / RAW_MARKDOWN).read_text(encoding="utf-8")
        document = json.loads((raw_dir / DOCUMENT_JSON).read_text(encoding="utf-8"))
        blocks = [Block.model_validate(b) for b in document.get("blocks", [])]
        engine_warnings = [EngineWarning.model_validate(w) for w in document.get("warnings", [])]
    except (OSError, ValueError, ValidationError) as exc:
        raise ResultError("result_invalid", f"Cannot read the result in {raw_dir}: {exc}") from exc

    quality = read_report(raw_dir)
    summary = _summary(relative, record, raw_dir, quality)
    report = _read_report(workspace, record.job_id)
    file_result = _file_result(report, summary.relative_path)
    source = _source_path(report, relative)
    segments, mapping = segment_markdown(markdown, blocks)
    return ResultDetail(
        **summary.model_dump(),
        segments=segments,
        page_mapping=mapping,
        export_state=_export_state(workspace.output_root, summary.output_relative_path, markdown),
        engine_warnings=engine_warnings,
        pipeline_warnings=file_result.warnings if file_result else [],
        source_path=str(source) if source else None,
        source_state=_source_state(source, record),
        effective_engine_options=record.effective_engine_options,
        quality_report=quality,
    )


def check_result(data_dir: Path, output_root: Path, relative_path: str) -> QualityReport:
    """Run the quality checks again on a stored conversion (and store the new report).

    Checks only read the stored raw output, so this works for results converted before
    the checks existed or changed, without the engine or the PDF.
    """
    workspace = _workspace(data_dir, output_root)
    raw_dir = _raw_dir(workspace, checked_relative_path(relative_path))
    _read_run(raw_dir)
    try:
        return check_raw_dir(raw_dir)
    except (QaInputError, OSError) as exc:
        raise ResultError("result_invalid", str(exc)) from exc


def source_pdf(data_dir: Path, output_root: Path, relative_path: str) -> Path:
    """The source PDF of a converted file, as recorded by its job report."""
    workspace = _workspace(data_dir, output_root)
    relative = checked_relative_path(relative_path)
    record = _read_run(_raw_dir(workspace, relative))
    source = _source_path(_read_report(workspace, record.job_id), relative)
    if source is None:
        raise ResultError(
            "source_unknown",
            f"The job report {record.job_id} is missing, so the source of {relative} is unknown.",
        )
    if not source.is_file():
        raise ResultError("source_missing", f"The source PDF no longer exists: {source}")
    return source


IMAGE_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
"""Assets the preview may load. SVG is left out: it can carry scripts."""


def result_asset(
    data_dir: Path, output_root: Path, relative_path: str, asset: str
) -> tuple[Path, str]:
    """An image the raw Markdown links to, relative to its raw directory, and its type."""
    workspace = _workspace(data_dir, output_root)
    raw_dir = _raw_dir(workspace, checked_relative_path(relative_path))
    asset_path = checked_relative_path(asset)
    media_type = IMAGE_TYPES.get(asset_path.suffix.lower())
    if media_type is None:
        raise ResultError("invalid_path", f"{asset} is not an image the preview can show.")
    try:
        resolved = raw_dir.joinpath(*asset_path.parts).resolve(strict=True)
    except OSError as exc:
        raise ResultError("asset_not_found", f"{asset} does not exist.") from exc
    if not resolved.is_relative_to(raw_dir):
        raise ResultError("invalid_path", f"{asset} points outside the result.")
    if not resolved.is_file():
        raise ResultError("asset_not_found", f"{asset} is not a file.")
    return resolved, media_type


def _read_report(workspace: Workspace, job_id: str) -> JobReport | None:
    if not _JOB_ID.match(job_id):
        return None
    path = workspace.reports_dir / f"{job_id}.json"
    try:
        return JobReport.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return None


def _file_result(report: JobReport | None, relative_path: str) -> FileResult | None:
    if report is None:
        return None
    return next((f for f in report.files if f.relative_path == relative_path), None)


def _source_path(report: JobReport | None, relative: PurePosixPath) -> Path | None:
    if report is None:
        return None
    input_root = report.input_root
    path = input_root.joinpath(*relative.parts)
    # The relative path is checked, but a symlinked folder could still lead elsewhere.
    try:
        if not path.resolve().is_relative_to(input_root.resolve()):
            return None
    except OSError:
        return None
    return path


def _source_state(source: Path | None, record: RunRecord) -> SourceState:
    if source is None:
        return SourceState.UNKNOWN
    try:
        size = source.stat().st_size
    except OSError:
        return SourceState.MISSING
    if record.source_size_bytes is not None and size != record.source_size_bytes:
        return SourceState.MODIFIED
    if record.source_sha256 is None:
        return SourceState.UNKNOWN
    try:
        digest = file_sha256(source)
    except OSError:
        return SourceState.MISSING
    return SourceState.UNCHANGED if digest == record.source_sha256 else SourceState.MODIFIED


def _export_state(root: Path, output_relative: str, raw_markdown: str) -> ExportState:
    path = root.joinpath(*output_relative.split("/"))
    try:
        exported = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ExportState.MISSING
    return ExportState.SAME if exported == raw_markdown else ExportState.DIFFERS


# --- page segments --------------------------------------------------------------------

_LEADING_MARKUP = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+|>\s*|\d+[.)]\s+|\|\s*|\$\$\s*)*")
_MIN_NEEDLE = 4
_MAX_NEEDLE = 80
_SHORT_NEEDLE = 16
_SHORT_WINDOW = 2000
"""Short needles ("Proof.") are common words; they may only match close to the cursor."""


def _needle(text: str) -> str | None:
    """The first line of a block's text with Markdown markers removed."""
    for line in text.splitlines():
        stripped = _LEADING_MARKUP.sub("", line).strip()
        if len(stripped) >= _MIN_NEEDLE:
            return stripped[:_MAX_NEEDLE]
    return None


def segment_markdown(
    markdown: str, blocks: list[Block]
) -> tuple[list[MarkdownSegment], PageMapping]:
    """Split Markdown where content from a later page starts.

    Blocks are found in reading order by the first line of their text. A new segment
    starts at the line holding the first block of a higher page; going back to an
    earlier page (a footnote, a float) never splits. Blocks that cannot be found are
    counted, not guessed.
    """
    cursor = 0
    current_page: int | None = None
    starts: list[tuple[int, int]] = []
    located = unlocated = hidden = 0
    for block in blocks:
        if block.page is None:
            continue
        if block.metadata.get("in_markdown") is False:
            hidden += 1
            continue
        needle = _needle(block.text)
        if needle is None:
            continue
        end = len(markdown) if len(needle) > _SHORT_NEEDLE else cursor + _SHORT_WINDOW
        position = markdown.find(needle, cursor, end + len(needle))
        if position < 0:
            unlocated += 1
            continue
        located += 1
        cursor = position + len(needle)
        if current_page is not None and block.page <= current_page:
            continue
        current_page = block.page
        line_start = markdown.rfind("\n", 0, position) + 1
        if starts and line_start <= starts[-1][0]:
            # Two pages begin on the same line: the line stays with the earlier page.
            continue
        starts.append((line_start, block.page))

    segments: list[MarkdownSegment] = []
    if not starts or starts[0][0] > 0:
        first_end = starts[0][0] if starts else len(markdown)
        segments.append(MarkdownSegment(page=None, markdown=markdown[:first_end]))
    for index, (start, page) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(markdown)
        segments.append(MarkdownSegment(page=page, markdown=markdown[start:end]))
    if len(segments) > 1 and segments[0].page is None and not segments[0].markdown.strip():
        # Only blank lines before the first page: give them to that page.
        blank = segments.pop(0).markdown
        segments[0] = MarkdownSegment(page=segments[0].page, markdown=blank + segments[0].markdown)
    mapping = PageMapping(
        located_blocks=located,
        unlocated_blocks=unlocated,
        hidden_blocks=hidden,
        pages_with_content=[page for _, page in starts],
    )
    return segments, mapping
