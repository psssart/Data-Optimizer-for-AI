"""Run a conversion job: the stages in order, for every selected file."""

from __future__ import annotations

import secrets
import shutil
import threading
import time
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from dataopt.core.engines.client import WorkerClient
from dataopt.core.engines.manager import EngineManager
from dataopt.core.formats import format_of
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.manifest import Manifest, ManifestEntry
from dataopt.core.pipeline.models import (
    ExistingOutput,
    FileError,
    FileFinished,
    FileProgress,
    FileResult,
    FileStarted,
    FileStatus,
    JobEvent,
    JobFinished,
    JobOptions,
    JobReport,
    JobStarted,
    JobSummary,
    PipelineWarning,
    RunRecord,
    Stage,
)
from dataopt.core.pipeline.stages import (
    SKIP_REASONS,
    TRACKED_CHANGES_WARNING,
    EnginePlan,
    UnsafeOutputPathError,
    book_warnings,
    check_assets,
    check_quality,
    choose_output,
    convert_with_fallback,
    count_output,
    engines_for,
    export_output,
    exported_assets,
    formulas_without_value_warning,
    html_warnings,
    inspect_entry,
    inspection_error,
    new_staging_dir,
    optimize_output,
    plan_engines,
    precheck_entry,
    result_for,
    save_raw,
    whole_file_options,
)
from dataopt.core.tokens import Tokenizer, TokenizerError, TokenizerManager
from dataopt.core.workspace import Workspace, workspace_for
from dataopt.engine_sdk.models import ConvertedDocument, ConvertRequest, EngineInfo

EventHandler = Callable[[JobEvent], None]


def dataopt_version() -> str:
    try:
        return version("dataopt-core")
    except PackageNotFoundError:
        return "0.0.0"


def new_job_id() -> str:
    return f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


class WorkerPool:
    """One worker per engine, reused across files and restarted after a crash."""

    def __init__(self, manager: EngineManager) -> None:
        self.manager = manager
        self._workers: dict[str, WorkerClient] = {}
        self._infos: dict[str, EngineInfo] = {}

    def worker(self, engine_id: str) -> WorkerClient:
        current = self._workers.get(engine_id)
        if current is not None and current.alive:
            return current
        if current is not None:
            current.close()
        worker = self.manager.open_worker(engine_id)
        self._workers[engine_id] = worker
        return worker

    def info(self, engine_id: str) -> EngineInfo:
        if engine_id not in self._infos:
            self._infos[engine_id] = self.worker(engine_id).info()
        return self._infos[engine_id]

    def close(self) -> None:
        for worker in self._workers.values():
            worker.close()
        self._workers.clear()


@dataclass
class _Job:
    job_id: str
    manifest: Manifest
    options: JobOptions
    plan: EnginePlan
    pool: WorkerPool
    workspace: Workspace
    cancel: threading.Event
    emit: EventHandler
    total: int
    tokenizer: Tokenizer | None
    tokenizer_error: str | None


def run_job(
    manifest: Manifest,
    options: JobOptions,
    manager: EngineManager,
    *,
    entries: Sequence[ManifestEntry] | None = None,
    cancel: threading.Event | None = None,
    on_event: EventHandler | None = None,
    job_id: str | None = None,
) -> JobReport:
    """Convert the selected entries (all by default) and write a job report.

    Raises ``EngineSelectionError`` before touching any file if the requested engine
    cannot be used. Failures of single files are recorded in the report; they never
    stop the job. Source files are only read. ``job_id`` defaults to a new id.
    """
    selected = list(manifest.entries if entries is None else entries)
    cancel = cancel or threading.Event()
    emit = on_event or (lambda _event: None)
    started_at = datetime.now(UTC)
    pool = WorkerPool(manager)
    workspace = workspace_for(manager.data_dir, manifest.output_root)
    tokenizer, tokenizer_error = _load_tokenizer(manager.data_dir, options.tokenizer)
    results: list[FileResult] = []
    try:
        plan = plan_engines(options, pool.info)
        job = _Job(
            job_id=job_id or new_job_id(),
            manifest=manifest,
            options=options,
            plan=plan,
            pool=pool,
            workspace=workspace,
            cancel=cancel,
            emit=emit,
            total=len(selected),
            tokenizer=tokenizer,
            tokenizer_error=tokenizer_error,
        )
        workspace.ensure()
        emit(JobStarted(job_id=job.job_id, total_files=job.total))
        for index, entry in enumerate(selected):
            if cancel.is_set():
                result = result_for(entry, FileStatus.CANCELLED, time.monotonic())
            else:
                emit(FileStarted(index=index, total=job.total, relative_path=entry.relative_path))
                result = _process_safely(job, index, entry)
            results.append(result)
            emit(FileFinished(index=index, result=result))
    finally:
        pool.close()
        shutil.rmtree(workspace.tmp_dir, ignore_errors=True)

    summary = JobSummary.of(results)
    report = JobReport(
        job_id=job.job_id,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        input_root=manifest.input_root,
        output_root=manifest.output_root,
        options=options.for_report(),
        engines=plan.notes,
        files=results,
        cancelled=cancel.is_set(),
        summary=summary,
        dataopt_version=dataopt_version(),
    )
    report_path = write_report(workspace, report)
    emit(
        JobFinished(
            job_id=job.job_id,
            summary=summary,
            cancelled=report.cancelled,
            report_path=report_path,
        )
    )
    return report


def _load_tokenizer(data_dir: Path, tokenizer_id: str) -> tuple[Tokenizer | None, str | None]:
    try:
        return TokenizerManager(data_dir).get(tokenizer_id), None
    except TokenizerError as exc:
        return None, exc.message


def write_report(workspace: Workspace, report: JobReport) -> Path | None:
    """Store the report in the workspace. Returns ``None`` if nothing could be written."""
    path = workspace.reports_dir / f"{report.job_id}.json"
    try:
        atomic_write_text(path, report.model_dump_json(indent=2))
    except OSError:
        return None
    return path


def _process_safely(job: _Job, index: int, entry: ManifestEntry) -> FileResult:
    """Run the stages for one file. An unexpected error fails the file, not the job."""
    started = time.monotonic()
    stage = [Stage.PREPARE]
    try:
        return _process(job, index, entry, started, stage)
    except Exception as exc:
        return result_for(
            entry,
            FileStatus.FAILED,
            started,
            error=FileError(
                stage=stage[0],
                code="internal",
                message=f"{type(exc).__name__}: {exc}",
                details=traceback.format_exc(),
            ),
        )


def _process(
    job: _Job, index: int, entry: ManifestEntry, started: float, stage: list[Stage]
) -> FileResult:
    manifest, options = job.manifest, job.options

    stage[0] = Stage.SELECT_ENGINE
    fmt = format_of(entry.source_path)
    engines = engines_for(job.plan, fmt)
    if not engines.chain:
        assert fmt is not None
        return result_for(
            entry,
            FileStatus.FAILED,
            started,
            attempts=engines.skipped,
            error=engines.failure(fmt),
        )

    stage[0] = Stage.PREPARE
    precheck = precheck_entry(
        manifest, entry, options.existing_output, job.workspace, engines.chain[0]
    )
    if precheck is not None:
        status, error, skip_reason = precheck
        return result_for(entry, status, started, error=error, skip_reason=skip_reason)

    stage[0] = Stage.INSPECT
    inspection = inspect_entry(entry, options)
    props = inspection.properties
    failure = inspection_error(inspection)
    if failure is not None:
        return result_for(entry, FileStatus.FAILED, started, error=failure)
    known = {"page_count": props.page_count, "text_layer": props.text_layer}
    options, pages_note = whole_file_options(options, fmt)

    stage[0] = Stage.CONVERT
    staging = new_staging_dir(job.workspace)
    try:
        request = ConvertRequest(
            input_path=entry.source_path,
            workdir=staging,
            options=options.convert,
            source_format=fmt.id if fmt else None,
        )

        def convert(engine_id: str, req: ConvertRequest) -> ConvertedDocument:
            def on_progress(current: int, total: int | None, message: str | None) -> None:
                job.emit(
                    FileProgress(
                        index=index,
                        relative_path=entry.relative_path,
                        engine_id=engine_id,
                        current=current,
                        total=total,
                        message=message,
                    )
                )

            req = req.model_copy(update={"options": options.convert_for(engine_id)})
            return job.pool.worker(engine_id).convert(
                req, on_progress=on_progress, cancel=job.cancel
            )

        outcome = convert_with_fallback(request, engines.chain, convert)
        attempts = [*engines.skipped, *outcome.attempts]
        if outcome.cancelled:
            return result_for(entry, FileStatus.CANCELLED, started, attempts=attempts, **known)
        document, engine_id = outcome.document, outcome.engine_id
        if document is None or engine_id is None:
            return result_for(
                entry,
                FileStatus.FAILED,
                started,
                attempts=attempts,
                error=outcome.last_error,
                **known,
            )

        fallback_used = engine_id != job.plan.primary
        target = choose_output(manifest, job.workspace, entry, engine_id, options.existing_output)
        if isinstance(target, str):
            # Only a fallback engine can get here: the requested one was checked first.
            note = PipelineWarning(
                code="fallback_output_exists",
                message=f"Converted with fallback engine {engine_id!r}, but nothing was "
                f"written: {SKIP_REASONS.get(target, target)}",
            )
            return result_for(
                entry,
                FileStatus.SKIPPED,
                started,
                attempts=attempts,
                engine_id=engine_id,
                fallback_used=True,
                skip_reason=target,
                warnings=[note],
                **known,
            )
        placed: dict[str, object] = {
            "output_relative_path": target.output_relative_path,
            "variant": target.variant,
        }
        warnings = check_assets(document, staging)
        if props.tracked_changes:
            warnings.append(TRACKED_CHANGES_WARNING)
        if formulas_note := formulas_without_value_warning(props):
            warnings.append(formulas_note)
        warnings.extend(html_warnings(props))
        warnings.extend(book_warnings(props))
        if pages_note is not None:
            warnings.append(pages_note)
        if fallback_used:
            first = attempts[0].error
            reason = f"{first.code}: {first.message}" if first else "unknown"
            warnings.append(
                PipelineWarning(
                    code="fallback_used",
                    message=f"Converted with fallback engine {engine_id!r} because "
                    f"{job.plan.primary!r} failed ({reason}).",
                )
            )
        raw_dir = job.workspace.raw_dir(entry.relative_path, target.variant)
        # Read before the new raw output replaces the old one.
        previous_assets = exported_assets(raw_dir)

        engine_version = job.plan.infos[engine_id].version
        record = RunRecord(
            job_id=job.job_id,
            converted_at=datetime.now(UTC),
            dataopt_version=dataopt_version(),
            source_relative_path=entry.relative_path,
            source_sha256=props.sha256,
            source_size_bytes=props.size_bytes,
            source_modified_at=entry.modified_at,
            page_count=props.page_count,
            text_layer=props.text_layer,
            pages_without_text=inspection.pages_text_unknown,
            requested_engine=job.plan.primary,
            engine_id=engine_id,
            engine_version=engine_version,
            fallback_used=fallback_used,
            attempts=attempts,
            options=options.for_report(),
            effective_engine_options=document.effective_options,
        )
        converted: dict[str, object] = {
            "attempts": attempts,
            "engine_id": engine_id,
            "engine_version": engine_version,
            "fallback_used": fallback_used,
            "engine_warnings": document.warnings,
            "warnings": warnings,
            **known,
            **placed,
        }

        stage[0] = Stage.SAVE_RAW
        try:
            save_raw(staging, raw_dir, document, inspection, record)
        except OSError as exc:
            error = FileError(stage=Stage.SAVE_RAW, code="write_failed", message=str(exc))
            return result_for(entry, FileStatus.FAILED, started, error=error, **converted)

        stage[0] = Stage.OPTIMIZE
        optimized, optimization, optimization_warning = optimize_output(
            raw_dir, options.optimization
        )
        if optimization_warning is not None:
            warnings.append(optimization_warning)
        converted["optimization"] = optimization

        stage[0] = Stage.QUALITY
        quality, quality_warning = check_quality(raw_dir)
        if quality_warning is not None:
            warnings.append(quality_warning)
        converted["quality"] = quality

        stage[0] = Stage.TOKENS
        tokens, tokens_warning = count_output(raw_dir, job.tokenizer, job.tokenizer_error)
        if tokens_warning is not None:
            warnings.append(tokens_warning)
        converted["tokens"] = tokens

        stage[0] = Stage.EXPORT
        try:
            export_output(
                manifest.output_root,
                manifest.output_root.joinpath(*target.output_relative_path.split("/")),
                document.markdown if optimized is None else optimized,
                raw_dir,
                document.assets,
                previous=previous_assets,
                overwrite=options.existing_output is ExistingOutput.OVERWRITE,
            )
        except (OSError, UnsafeOutputPathError) as exc:
            error = FileError(stage=Stage.EXPORT, code="write_failed", message=str(exc))
            return result_for(
                entry, FileStatus.FAILED, started, error=error, raw_dir=str(raw_dir), **converted
            )
        return result_for(entry, FileStatus.CONVERTED, started, raw_dir=str(raw_dir), **converted)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
