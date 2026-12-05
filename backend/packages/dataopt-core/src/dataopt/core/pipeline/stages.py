"""Pipeline stages. Each function does one step and can be tested on its own.

Stages 1-2 (scan, manifest) live in ``dataopt.core.scanner``; the modes of stage 7
in ``dataopt.core.optimize``; the checks of stage 8 in ``dataopt.core.qa``.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from dataopt.core.engines.client import WorkerCancelled, WorkerError
from dataopt.core.engines.manager import UnknownEngineError
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import InspectionResult, InspectionStatus, inspect_pdf
from dataopt.core.manifest import EntryIssue, Manifest, ManifestEntry
from dataopt.core.optimize import (
    OptimizationMode,
    OptimizationSummary,
    VerificationStatus,
    optimize_raw_dir,
)
from dataopt.core.pipeline.models import (
    EngineAttempt,
    EngineNote,
    ExistingOutput,
    FileError,
    FileResult,
    FileStatus,
    JobOptions,
    PipelineWarning,
    RunRecord,
    Stage,
)
from dataopt.core.qa import QaInputError, QualitySummary, check_raw_dir
from dataopt.core.tokens import TokenCounts, TokenInputError, Tokenizer, count_tokens
from dataopt.core.workspace import Workspace
from dataopt.engine_sdk.models import (
    RESERVED_WORKDIR_NAMES,
    ConvertedDocument,
    ConvertRequest,
    EngineInfo,
)

RAW_MARKDOWN = "raw.md"
DOCUMENT_JSON = "document.json"
BASELINE_JSON = "baseline.json"
RUN_JSON = "run.json"


class EngineSelectionError(RuntimeError):
    """The requested engine cannot be used; nothing was converted."""


class UnsafeOutputPathError(RuntimeError):
    """An output path would land outside the output tree."""


# --- layout ---------------------------------------------------------------------------


def new_staging_dir(workspace: Workspace) -> Path:
    """A fresh directory next to the raw results, so commits are renames."""
    path = workspace.tmp_dir / uuid.uuid4().hex
    path.mkdir(parents=True)
    return path


# --- prepare --------------------------------------------------------------------------


def precheck_entry(
    manifest: Manifest, entry: ManifestEntry, existing_output: ExistingOutput
) -> tuple[FileStatus, FileError | None, str | None] | None:
    """Decide whether an entry needs no conversion. ``None`` means: convert it."""
    if EntryIssue.OUTPUT_COLLISION in entry.issues:
        return (
            FileStatus.FAILED,
            FileError(
                stage=Stage.PREPARE,
                code=EntryIssue.OUTPUT_COLLISION,
                message="Another file maps to the same output path (names differ only "
                "in letter case). Rename one of them.",
            ),
            None,
        )
    if existing_output is ExistingOutput.SKIP and manifest.output_path(entry).exists():
        return FileStatus.SKIPPED, None, "output_exists"
    return None


# --- stage 3: inspect -----------------------------------------------------------------


def inspect_entry(entry: ManifestEntry, options: JobOptions) -> InspectionResult:
    return inspect_pdf(
        entry.source_path,
        extract_text=True,
        min_chars_per_page=options.min_chars_per_page,
        password=options.convert.password,
    )


def inspection_error(result: InspectionResult) -> FileError | None:
    props = result.properties
    if props.status is InspectionStatus.OK:
        return None
    return FileError(
        stage=Stage.INSPECT,
        code=props.status.value,
        message=props.error or props.status.value.replace("_", " "),
    )


# --- stage 4: select engine -----------------------------------------------------------


@dataclass
class EnginePlan:
    chain: list[str]
    """Requested engine first, then usable fallbacks."""
    infos: dict[str, EngineInfo]
    notes: list[EngineNote]

    @property
    def primary(self) -> str:
        return self.chain[0]


def plan_engines(options: JobOptions, info_of: Callable[[str], EngineInfo]) -> EnginePlan:
    """Check engines before any file is touched.

    The requested engine must be usable. Unusable fallbacks are dropped and reported.
    """
    chain: list[str] = []
    infos: dict[str, EngineInfo] = {}
    notes: list[EngineNote] = []
    for position, engine_id in enumerate([options.engine, *options.fallback_engines]):
        if engine_id in infos or any(n.engine_id == engine_id for n in notes):
            continue
        problem: str | None = None
        info: EngineInfo | None = None
        try:
            info = info_of(engine_id)
        except (WorkerError, UnknownEngineError) as exc:
            problem = str(exc)
        else:
            if not info.available:
                problem = "; ".join(info.problems) or "the engine reports it is unavailable"
        if problem is not None:
            if position == 0:
                raise EngineSelectionError(f"Engine {engine_id!r} cannot be used: {problem}")
            notes.append(EngineNote(engine_id=engine_id, used=False, reason=problem))
            continue
        assert info is not None
        chain.append(engine_id)
        infos[engine_id] = info
        notes.append(EngineNote(engine_id=engine_id, version=info.version, used=True))
    return EnginePlan(chain=chain, infos=infos, notes=notes)


# --- stage 5: convert -----------------------------------------------------------------

ConvertFn = Callable[[str, ConvertRequest], ConvertedDocument]


@dataclass
class ConversionOutcome:
    document: ConvertedDocument | None = None
    engine_id: str | None = None
    attempts: list[EngineAttempt] = field(default_factory=list)
    cancelled: bool = False

    @property
    def last_error(self) -> FileError | None:
        return self.attempts[-1].error if self.attempts else None


def convert_with_fallback(
    request: ConvertRequest, chain: Sequence[str], convert: ConvertFn
) -> ConversionOutcome:
    """Try each engine in order until one succeeds. Cancellation stops immediately."""
    outcome = ConversionOutcome()
    for engine_id in chain:
        _reset_dir(request.workdir)
        started = time.monotonic()
        try:
            document = convert(engine_id, request)
        except WorkerCancelled as exc:
            outcome.attempts.append(_failed_attempt(engine_id, started, exc))
            outcome.cancelled = True
            return outcome
        except WorkerError as exc:
            outcome.attempts.append(_failed_attempt(engine_id, started, exc))
            continue
        outcome.attempts.append(EngineAttempt(engine_id=engine_id, duration_s=_since(started)))
        outcome.document = document
        outcome.engine_id = engine_id
        return outcome
    return outcome


def _failed_attempt(engine_id: str, started: float, exc: WorkerError) -> EngineAttempt:
    return EngineAttempt(
        engine_id=engine_id,
        duration_s=_since(started),
        error=FileError(
            stage=Stage.CONVERT,
            code=exc.code,
            message=exc.message,
            engine_id=engine_id,
            details=exc.details,
        ),
    )


def check_assets(document: ConvertedDocument, workdir: Path) -> list[PipelineWarning]:
    """Assets must be files inside the work directory. Problems are reported, not fixed."""
    warnings: list[PipelineWarning] = []
    root = workdir.resolve()
    for asset in document.assets:
        pure = PurePosixPath(asset.path)
        target = (root / pure).resolve()
        if pure.is_absolute() or not target.is_relative_to(root) or target == root:
            warnings.append(
                PipelineWarning(
                    code="asset_outside_workdir",
                    message=f"Engine listed asset {asset.path!r} outside its work directory.",
                )
            )
        elif str(pure) in RESERVED_WORKDIR_NAMES:
            warnings.append(
                PipelineWarning(
                    code="asset_reserved_name",
                    message=f"Engine used the reserved name {asset.path!r}; it is overwritten.",
                )
            )
        elif not target.is_file():
            warnings.append(
                PipelineWarning(
                    code="asset_missing", message=f"Engine listed {asset.path!r} but no such file."
                )
            )
    return warnings


# --- stage 6: save raw output ---------------------------------------------------------


def save_raw(
    workdir: Path,
    raw_dir: Path,
    document: ConvertedDocument,
    inspection: InspectionResult,
    record: RunRecord,
) -> None:
    """Write the raw result next to the engine's assets, then move it into place.

    ``raw.md`` is the engine's Markdown, byte for byte. ``document.json`` holds the
    blocks, ``baseline.json`` the PDF text layer and ``run.json`` the provenance.
    An existing raw directory is replaced only after the new one is complete.
    """
    (workdir / RAW_MARKDOWN).write_text(document.markdown, encoding="utf-8")
    (workdir / DOCUMENT_JSON).write_text(
        document.model_dump_json(exclude={"markdown"}, indent=2), encoding="utf-8"
    )
    baseline = {
        "source": "pdf_text_layer",
        "pages": [p.model_dump() for p in inspection.baseline_text or []],
    }
    (workdir / BASELINE_JSON).write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (workdir / RUN_JSON).write_text(record.model_dump_json(indent=2), encoding="utf-8")
    _replace_dir(workdir, raw_dir)


def _replace_dir(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    previous: Path | None = None
    if target.exists():
        previous = target.with_name(f".{target.name}.old-{uuid.uuid4().hex[:8]}")
        os.rename(target, previous)
    try:
        os.rename(source, target)
    except OSError:
        if previous is not None:
            os.rename(previous, target)
        raise
    if previous is not None:
        shutil.rmtree(previous, ignore_errors=True)


# --- stage 7: optimize ---------------------------------------------------------------


def optimize_output(
    raw_dir: Path, mode: OptimizationMode
) -> tuple[str | None, OptimizationSummary | None, PipelineWarning | None]:
    """Run the optimization mode on a saved raw output.

    Returns the Markdown to export (``None``: the raw Markdown). Like the checks, a
    problem never fails the file: it is a warning, and the raw Markdown is exported.
    """
    if mode is OptimizationMode.NONE:
        return None, None, None
    try:
        text, record = optimize_raw_dir(raw_dir, mode)
    except Exception as exc:
        return (
            None,
            None,
            PipelineWarning(
                code="optimization_failed",
                message=f"Optimization did not run ({type(exc).__name__}: {exc}); "
                "the raw Markdown was exported.",
            ),
        )
    assert record is not None
    if record.verification.status is VerificationStatus.FAILED:
        return (
            None,
            record.summary(),
            PipelineWarning(
                code="optimization_unverified",
                message=f"{record.verification.message} The raw Markdown was exported.",
            ),
        )
    return text, record.summary(), None


# --- stage 8: quality checks ---------------------------------------------------------


def check_quality(raw_dir: Path) -> tuple[QualitySummary | None, PipelineWarning | None]:
    """Run the quality checks on a saved raw output and store ``quality.json``.

    Checks only report. A problem running them never fails the file: it is returned
    as a warning, and the result has no quality summary.
    """
    try:
        report = check_raw_dir(raw_dir)
    except QaInputError as exc:
        message = str(exc)
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
    else:
        return report.summary(), None
    return None, PipelineWarning(
        code="quality_not_checked", message=f"Quality checks did not run: {message}"
    )


# --- token estimates (after the checks, part of stage 9: the report) -------------------


def count_output(
    raw_dir: Path, tokenizer: Tokenizer | None, unavailable: str | None = None
) -> tuple[TokenCounts | None, PipelineWarning | None]:
    """Estimate the tokens of a saved raw output (cached in ``tokens.json``).

    ``tokenizer`` is ``None`` when the job's tokenizer could not be loaded, and
    ``unavailable`` says why. Like the checks, this never fails the file.
    """
    if tokenizer is None:
        return None, PipelineWarning(
            code="tokens_not_counted", message=f"Tokens were not counted: {unavailable}"
        )
    try:
        return count_tokens(raw_dir, tokenizer), None
    except TokenInputError as exc:
        message = str(exc)
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
    return None, PipelineWarning(
        code="tokens_not_counted", message=f"Tokens were not counted: {message}"
    )


# --- stage 10: export -----------------------------------------------------------------


def export_markdown(output_root: Path, output_path: Path, markdown: str) -> None:
    """Write the final Markdown atomically, refusing paths outside the output tree."""
    root = output_root.resolve()
    target = output_path.parent.resolve() / output_path.name
    if not target.is_relative_to(root):
        raise UnsafeOutputPathError(f"Refusing to write {output_path} (outside {output_root}).")
    if target.is_dir():
        raise UnsafeOutputPathError(f"{output_path} is a directory.")
    atomic_write_text(target, markdown)


# --- helpers --------------------------------------------------------------------------


def _reset_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)


def _since(started: float) -> float:
    return round(time.monotonic() - started, 3)


def result_for(
    entry: ManifestEntry, status: FileStatus, started: float, **fields: object
) -> FileResult:
    return FileResult.model_validate(
        {
            "relative_path": entry.relative_path,
            "output_relative_path": entry.output_relative_path,
            "status": status,
            "duration_s": _since(started),
            **fields,
        }
    )
