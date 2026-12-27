"""Read conversion results back, for previews and the file explorer.

Everything here only reads. The record of an output folder is its workspace in the app
data directory (``dataopt.core.workspace``): ``run.json`` (provenance), ``raw.md``,
``document.json``, the optimized copy (``optimized.md``, ``optimization.json``) and the
job reports written by the pipeline. Nothing is taken from
the job database, so results converted by the CLI show up as well.

The source document of a result is found through the job report named in ``run.json`` (its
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

from dataopt.core.epub_preview import (
    BookSection,
    BookUnreadable,
    NoSuchSection,
    book_sections,
    section_preview,
)
from dataopt.core.formats import EPUB, HTML, XLSX, PageUnit, format_of
from dataopt.core.html_preview import PagePreview, PageUnreadable, page_preview
from dataopt.core.inspection import file_sha256
from dataopt.core.optimize import (
    OptimizationRecord,
    OptimizationSummary,
    read_optimization,
    read_optimized,
)
from dataopt.core.pipeline.models import (
    FileResult,
    JobReport,
    PipelineWarning,
    RunRecord,
)
from dataopt.core.pipeline.stages import DOCUMENT_JSON, RAW_MARKDOWN, RUN_JSON
from dataopt.core.qa import QaInputError, QualityReport, QualitySummary, check_raw_dir, read_report
from dataopt.core.scanner import output_relative_path
from dataopt.core.segments import MarkdownSegment, PageMapping, segment_markdown
from dataopt.core.workspace import Workspace, valid_variant, workspace_for
from dataopt.core.xlsx_inspection import SheetGrid, WorkbookUnreadable, read_sheet_grids
from dataopt.engine_sdk.models import Block, EngineWarning

_JOB_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")


class ResultError(Exception):
    """A result cannot be read. ``code`` is stable, ``str()`` is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class SourceState(StrEnum):
    UNCHANGED = "unchanged"
    """The source is the one that was converted (same SHA-256)."""
    MODIFIED = "modified"
    """The source changed after the conversion; the preview may not match."""
    MISSING = "missing"
    UNKNOWN = "unknown"
    """No job report, so the input folder is not known."""


class ExportState(StrEnum):
    SAME = "same"
    """The exported ``.md`` is what the pipeline exported: the optimized Markdown when an
    optimization result is stored, else the raw Markdown."""
    DIFFERS = "differs"
    """The exported file was changed afterwards (by hand or another program)."""
    MISSING = "missing"


class ResultSummary(BaseModel):
    """One converted file, as listed for an output folder."""

    relative_path: str
    """Source path relative to the input root (POSIX), e.g. ``Math/Calculus.pdf``."""
    source_format: str | None = None
    """The id of the source's format (``GET /formats``), from its extension; ``None`` when
    no registered format has that extension any more."""
    unit: PageUnit = PageUnit.PAGE
    """What ``page_count`` and the blocks' ``page`` count: pages, slides, sheets or sections."""
    variant: str | None = None
    """The engine id of ``Name (engine).md``, a conversion kept next to another engine's;
    ``None`` for ``Name.md``. A result is named by its source path and variant."""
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
    optimization: OptimizationSummary | None = None
    """``None`` when the raw Markdown was exported without an optimization mode."""


class ResultDetail(ResultSummary):
    segments: list[MarkdownSegment]
    page_mapping: PageMapping
    export_state: ExportState
    engine_warnings: list[EngineWarning]
    pipeline_warnings: list[PipelineWarning]
    """From the job report; empty when the report is gone."""
    source_path: str | None
    """Absolute path of the source document, when the job report names the input folder."""
    source_state: SourceState
    effective_engine_options: dict[str, Any]
    quality_report: QualityReport | None
    optimized_segments: list[MarkdownSegment] | None
    """The optimized Markdown split by source page; ``None`` when there is none."""
    optimization_record: OptimizationRecord | None
    """Every change the optimization made, and its verification."""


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


def checked_variant(variant: str | None) -> str | None:
    if variant is not None and not valid_variant(variant):
        raise ResultError("invalid_path", f"Not an engine id: {variant!r}")
    return variant


def _raw_dir(workspace: Workspace, relative: PurePosixPath, variant: str | None = None) -> Path:
    variant = checked_variant(variant)
    root = workspace.raw_root if variant is None else workspace.variants_root / variant
    base = root.resolve()
    path = base.joinpath(*relative.parts)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise ResultError(
            "result_not_found",
            f"{_name(relative, variant)} has not been converted into {workspace.output_root}.",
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
    return [summary for summary, _ in results_with_reports(data_dir, output_root)]


def results_with_reports(
    data_dir: Path, output_root: Path
) -> list[tuple[ResultSummary, QualityReport | None]]:
    """:func:`list_results` with each file's full quality report (``None``: never checked)."""
    workspace = _workspace(data_dir, output_root)
    roots: list[tuple[Path, str | None]] = [(workspace.raw_root, None)]
    if workspace.variants_root.is_dir():
        roots += [
            (path, path.name)
            for path in sorted(workspace.variants_root.iterdir())
            if path.is_dir() and valid_variant(path.name)
        ]
    results: list[tuple[ResultSummary, QualityReport | None]] = []
    for base, variant in roots:
        results += _walk_results(base, variant)
    results.sort(key=lambda r: (r[0].relative_path, r[0].variant or ""))
    return results


def _walk_results(
    base: Path, variant: str | None
) -> list[tuple[ResultSummary, QualityReport | None]]:
    if not base.is_dir():
        return []
    results: list[tuple[ResultSummary, QualityReport | None]] = []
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
        quality = read_report(Path(directory))
        summary = _summary(relative, record, Path(directory), quality, variant=variant)
        results.append((summary, quality))
    return results


def _name(relative: PurePosixPath, variant: str | None) -> str:
    return str(relative) if variant is None else f"{relative} ({variant})"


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
    optimization: OptimizationRecord | None = None,
    *,
    variant: str | None = None,
) -> ResultSummary:
    # A fallback engine converts with its own options when the job gave it some.
    convert = record.options.get("fallback_convert", {}).get(
        record.engine_id
    ) or record.options.get("convert", {})
    profile = convert.get("profile")
    if quality is None:
        quality = read_report(raw_dir)
    if optimization is None:
        optimization = read_optimization(raw_dir)
    fmt = format_of(relative.name)
    return ResultSummary(
        relative_path=str(relative),
        source_format=fmt.id if fmt else None,
        unit=fmt.unit if fmt else PageUnit.PAGE,
        variant=variant,
        output_relative_path=output_relative_path(str(relative), variant),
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
        optimization=optimization.summary() if optimization else None,
    )


# --- one result -----------------------------------------------------------------------


def load_result(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> ResultDetail:
    """The raw Markdown of one converted file, split by source page, with its provenance."""
    workspace = _workspace(data_dir, output_root)
    relative = checked_relative_path(relative_path)
    raw_dir = _raw_dir(workspace, relative, variant)
    record = _read_run(raw_dir)
    try:
        markdown = (raw_dir / RAW_MARKDOWN).read_text(encoding="utf-8")
        document = json.loads((raw_dir / DOCUMENT_JSON).read_text(encoding="utf-8"))
        blocks = [Block.model_validate(b) for b in document.get("blocks", [])]
        engine_warnings = [EngineWarning.model_validate(w) for w in document.get("warnings", [])]
    except (OSError, ValueError, ValidationError) as exc:
        raise ResultError("result_invalid", f"Cannot read the result in {raw_dir}: {exc}") from exc

    quality = read_report(raw_dir)
    optimization = read_optimization(raw_dir)
    optimized = read_optimized(raw_dir, optimization)
    summary = _summary(relative, record, raw_dir, quality, optimization, variant=variant)
    report = _read_report(workspace, record.job_id)
    file_result = _file_result(report, summary.relative_path, variant)
    source = _source_path(report, relative)
    segments, mapping = segment_markdown(markdown, blocks)
    return ResultDetail(
        **summary.model_dump(),
        segments=segments,
        page_mapping=mapping,
        export_state=_export_state(
            workspace.output_root,
            summary.output_relative_path,
            markdown if optimized is None else optimized,
        ),
        engine_warnings=engine_warnings,
        pipeline_warnings=file_result.warnings if file_result else [],
        source_path=str(source) if source else None,
        source_state=_source_state(source, record),
        effective_engine_options=record.effective_engine_options,
        quality_report=quality,
        optimized_segments=segment_markdown(optimized, blocks)[0] if optimized else None,
        optimization_record=optimization,
    )


def result_dir(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> Path:
    """The raw directory of one converted file (with a readable ``run.json``)."""
    workspace = _workspace(data_dir, output_root)
    raw_dir = _raw_dir(workspace, checked_relative_path(relative_path), variant)
    _read_run(raw_dir)
    return raw_dir


def check_result(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> QualityReport:
    """Run the quality checks again on a stored conversion (and store the new report).

    Checks only read the stored raw output, so this works for results converted before
    the checks existed or changed, without the engine or the PDF.
    """
    workspace = _workspace(data_dir, output_root)
    raw_dir = _raw_dir(workspace, checked_relative_path(relative_path), variant)
    _read_run(raw_dir)
    try:
        return check_raw_dir(raw_dir)
    except (QaInputError, OSError) as exc:
        raise ResultError("result_invalid", str(exc)) from exc


def stored_report(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> QualityReport:
    """The stored quality report of a converted file, without checking it again."""
    workspace = _workspace(data_dir, output_root)
    relative = checked_relative_path(relative_path)
    raw_dir = _raw_dir(workspace, relative, variant)
    _read_run(raw_dir)
    report = read_report(raw_dir)
    if report is None:
        raise ResultError("not_checked", f"{_name(relative, variant)} has not been checked yet.")
    return report


def source_document(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> tuple[Path, str]:
    """The source document of a converted file, as recorded by its job report, and its
    media type (``application/octet-stream`` for an extension no format registers)."""
    workspace = _workspace(data_dir, output_root)
    relative = checked_relative_path(relative_path)
    record = _read_run(_raw_dir(workspace, relative, variant))
    source = _source_path(_read_report(workspace, record.job_id), relative)
    if source is None:
        raise ResultError(
            "source_unknown",
            f"The job report {record.job_id} is missing, so the source of {relative} is unknown.",
        )
    if not source.is_file():
        raise ResultError("source_missing", f"The source document no longer exists: {source}")
    fmt = format_of(source.name)
    return source, fmt.media_type if fmt else "application/octet-stream"


def source_sheets(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> list[SheetGrid]:
    """The sheets of a converted workbook's source, as grids of displayed cells for the
    preview (``read_sheet_grids``)."""
    source, _ = source_document(data_dir, output_root, relative_path, variant)
    fmt = format_of(source.name)
    if fmt is None or fmt.id != XLSX.id:
        raise ResultError("not_a_workbook", f"{source.name} is not an Excel workbook.")
    try:
        return read_sheet_grids(source)
    except WorkbookUnreadable as exc:
        raise ResultError("source_invalid", f"{source.name}: {exc}") from exc


def source_page(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> PagePreview:
    """A converted HTML page's source, made safe to show in the preview (``page_preview``)."""
    source, _ = source_document(data_dir, output_root, relative_path, variant)
    fmt = format_of(source.name)
    if fmt is None or fmt.id != HTML.id:
        raise ResultError("not_a_web_page", f"{source.name} is not an HTML page.")
    try:
        return page_preview(source)
    except PageUnreadable as exc:
        raise ResultError("source_invalid", f"{source.name}: {exc}") from exc


def source_sections(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None = None
) -> list[BookSection]:
    """The sections of a converted book's source, to choose from in the preview."""
    source = _source_book(data_dir, output_root, relative_path, variant)
    try:
        return book_sections(source)
    except BookUnreadable as exc:
        raise ResultError("source_invalid", f"{source.name}: {exc}") from exc


def source_section(
    data_dir: Path,
    output_root: Path,
    relative_path: str,
    section: int,
    variant: str | None = None,
) -> PagePreview:
    """A section of a converted book's source, made safe to show (``section_preview``)."""
    source = _source_book(data_dir, output_root, relative_path, variant)
    try:
        return section_preview(source, section)
    except NoSuchSection as exc:
        raise ResultError("section_not_found", f"{source.name}: {exc}") from exc
    except BookUnreadable as exc:
        raise ResultError("source_invalid", f"{source.name}: {exc}") from exc


def _source_book(
    data_dir: Path, output_root: Path, relative_path: str, variant: str | None
) -> Path:
    source, _ = source_document(data_dir, output_root, relative_path, variant)
    fmt = format_of(source.name)
    if fmt is None or fmt.id != EPUB.id:
        raise ResultError("not_a_book", f"{source.name} is not an EPUB book.")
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
    data_dir: Path, output_root: Path, relative_path: str, asset: str, variant: str | None = None
) -> tuple[Path, str]:
    """An image the raw Markdown links to, relative to its raw directory, and its type."""
    workspace = _workspace(data_dir, output_root)
    raw_dir = _raw_dir(workspace, checked_relative_path(relative_path), variant)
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


def _file_result(
    report: JobReport | None, relative_path: str, variant: str | None
) -> FileResult | None:
    if report is None:
        return None
    return next(
        (f for f in report.files if (f.relative_path, f.variant) == (relative_path, variant)),
        None,
    )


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


def _export_state(root: Path, output_relative: str, expected: str) -> ExportState:
    path = root.joinpath(*output_relative.split("/"))
    try:
        exported = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ExportState.MISSING
    return ExportState.SAME if exported == expected else ExportState.DIFFERS
