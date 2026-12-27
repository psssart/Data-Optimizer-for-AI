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
from urllib.parse import quote

from dataopt.core.engines.client import WorkerCancelled, WorkerError
from dataopt.core.engines.manager import UnknownEngineError
from dataopt.core.engines.registry import ENGINE_SPECS
from dataopt.core.formats import SourceFormat, inspect_document
from dataopt.core.fsutil import atomic_write_bytes, atomic_write_text
from dataopt.core.inspection import (
    BaselineSource,
    DocumentProperties,
    InspectionResult,
    InspectionStatus,
)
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
from dataopt.core.qa.framework import page_list_text
from dataopt.core.scanner import output_relative_path
from dataopt.core.tokens import TokenCounts, TokenInputError, Tokenizer, count_tokens
from dataopt.core.workspace import Workspace, valid_variant
from dataopt.engine_sdk.engine import ErrorCode
from dataopt.engine_sdk.images import image_links, normalize_destination, rewrite_image_links
from dataopt.engine_sdk.models import (
    RESERVED_WORKDIR_NAMES,
    Asset,
    ConvertedDocument,
    ConvertRequest,
    EngineInfo,
)

RAW_MARKDOWN = "raw.md"
DOCUMENT_JSON = "document.json"
BASELINE_JSON = "baseline.json"
RUN_JSON = "run.json"
EXPORT_JSON = "export.json"
"""What the last export wrote to the output folder, so a new one can replace it."""
ASSETS_SUFFIX = ".assets"
"""``Name.md`` gets its pictures from ``Name.assets/``, next to it."""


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
    manifest: Manifest,
    entry: ManifestEntry,
    existing_output: ExistingOutput,
    workspace: Workspace,
    engine_id: str,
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
    target = choose_output(manifest, workspace, entry, engine_id, existing_output)
    if isinstance(target, str):
        return FileStatus.SKIPPED, None, target
    return None


@dataclass(frozen=True)
class OutputTarget:
    """Where the Markdown of one conversion goes."""

    output_relative_path: str
    variant: str | None = None
    """The engine id of ``Name (engine).md``; ``None`` for ``Name.md``."""


SKIP_REASONS: dict[str, str] = {
    "output_exists": "The Markdown of this engine already exists.",
    "output_exists_unknown_engine": "The Markdown already exists and the app has no record "
    "of the engine that made it.",
    "variant_exists_unknown_engine": "The Markdown already exists, made by another engine, "
    "and so does a file with the name for this engine's copy, which the app has no record "
    "of.",
    "variant_name_taken": "The Markdown already exists, made by another engine, and the name "
    "for this engine's copy belongs to another source file.",
}
"""Why a file was skipped, by ``skip_reason``."""


def recorded_engine(
    workspace: Workspace, relative_path: str, variant: str | None = None
) -> str | None:
    """The engine of the stored conversion of a file, from its ``run.json``."""
    try:
        record = RunRecord.model_validate_json(
            (workspace.raw_dir(relative_path, variant) / RUN_JSON).read_bytes()
        )
    except (OSError, ValueError):
        return None
    return record.engine_id


def choose_output(
    manifest: Manifest,
    workspace: Workspace,
    entry: ManifestEntry,
    engine_id: str,
    existing_output: ExistingOutput,
) -> OutputTarget | str:
    """The output of a conversion by ``engine_id``, or why there is none (a skip reason).

    ``Name.md`` unless it exists. An existing one is overwritten only when asked to; a
    conversion by another engine goes to ``Name (engine).md``, next to it. Which engine
    made ``Name.md`` is read from the app's record of it: without one, the file is
    skipped, as nothing says that this engine's result would differ. An earlier
    ``Name (engine).md`` of the same engine is reused (overwritten or skipped).
    """
    base = OutputTarget(entry.output_relative_path)
    variant_rel = output_relative_path(entry.relative_path, engine_id)
    taken = valid_variant(engine_id) and _is_other_output(manifest, entry, variant_rel)
    usable = valid_variant(engine_id) and not taken
    variant = OutputTarget(variant_rel, engine_id) if usable else None
    variant_path = manifest.output_root.joinpath(*variant_rel.split("/"))

    if (
        variant is not None
        and variant_path.exists()
        and recorded_engine(workspace, entry.relative_path, engine_id)
    ):
        return variant if existing_output is ExistingOutput.OVERWRITE else "output_exists"
    if existing_output is ExistingOutput.OVERWRITE or not manifest.output_path(entry).exists():
        return base
    made_by = recorded_engine(workspace, entry.relative_path)
    if made_by is None:
        return "output_exists_unknown_engine"
    if made_by == engine_id:
        return "output_exists"
    if variant is None:
        return "variant_name_taken"
    if variant_path.exists():
        return "variant_exists_unknown_engine"
    return variant


def _is_other_output(manifest: Manifest, entry: ManifestEntry, output_rel: str) -> bool:
    """Another source file of the input folder maps to this output path (any letter case)."""
    wanted = output_rel.casefold()
    return any(
        e.output_relative_path.casefold() == wanted
        for e in manifest.entries
        if e.relative_path != entry.relative_path
    )


# --- stage 3: inspect -----------------------------------------------------------------


def inspect_entry(entry: ManifestEntry, options: JobOptions) -> InspectionResult:
    return inspect_document(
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


@dataclass
class FileEngines:
    """The engines of one file: the job's chain minus those that cannot read its format."""

    chain: list[str]
    skipped: list[EngineAttempt]
    """One attempt, failed with ``unsupported_format``, per engine left out."""

    def failure(self, fmt: SourceFormat) -> FileError:
        """The error of a file no engine in the chain reads."""
        tried = ", ".join(repr(a.engine_id) for a in self.skipped)
        readers = [
            spec.name
            for spec in ENGINE_SPECS.values()
            if not spec.testing and fmt.id in spec.capabilities.formats
        ]
        hint = (
            f" Engines that read them: {', '.join(readers)}."
            if readers
            else " No installable engine reads them yet."
        )
        return FileError(
            stage=Stage.SELECT_ENGINE,
            code=ErrorCode.UNSUPPORTED_FORMAT.value,
            message=f"None of the selected engines ({tried}) reads {fmt.name} files.{hint}",
        )


def engines_for(plan: EnginePlan, fmt: SourceFormat | None) -> FileEngines:
    """Keep the engines that read ``fmt``, in order. Without a format, keep them all."""
    if fmt is None:
        return FileEngines(chain=list(plan.chain), skipped=[])
    chain: list[str] = []
    skipped: list[EngineAttempt] = []
    for engine_id in plan.chain:
        info = plan.infos[engine_id]
        if fmt.id in info.capabilities.formats:
            chain.append(engine_id)
            continue
        skipped.append(
            EngineAttempt(
                engine_id=engine_id,
                duration_s=0.0,
                error=FileError(
                    stage=Stage.SELECT_ENGINE,
                    code=ErrorCode.UNSUPPORTED_FORMAT.value,
                    message=f"{info.name} cannot read {fmt.name} files",
                    engine_id=engine_id,
                ),
            )
        )
    return FileEngines(chain=chain, skipped=skipped)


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


TRACKED_CHANGES_WARNING = PipelineWarning(
    code="tracked_changes",
    message="The document has tracked changes. Its text was checked as if all of them "
    "were accepted (insertions kept, deletions left out); the engine may have read them "
    "differently. Accept or reject them in Word to be sure.",
)


def formulas_without_value_warning(props: DocumentProperties) -> PipelineWarning | None:
    """A warning for a workbook with formulas saved without a computed value, or ``None``.

    A program that writes workbooks without calculating them (a script, a converter)
    leaves only the formula: neither the baseline nor the engines have a value to read.
    """
    sheets = [p.sheet for p in props.pages if p.sheet and p.sheet.formulas_without_value]
    if not sheets:
        return None
    count = sum(sheet.formulas_without_value for sheet in sheets)
    names = ", ".join(sheet.name for sheet in sheets)
    return PipelineWarning(
        code="formulas_without_value",
        message=f"{count} formula{'s' if count != 1 else ''} in the workbook "
        f"({'sheet' if len(sheets) == 1 else 'sheets'} {names}) "
        f"{'were' if count != 1 else 'was'} saved without a computed value, so "
        f"{'those cells are' if count != 1 else 'that cell is'} empty in the output and "
        "can't be checked. Open the workbook in Excel and save it to store the values.",
    )


_LISTED_SECTIONS = 5
"""Unreadable sections a warning names; the inspection lists all."""


def html_warnings(props: DocumentProperties) -> list[PipelineWarning]:
    """What a reader should know about an HTML page's text: hidden text left out, an
    uncertain encoding, content a script may build."""
    page = props.html
    if page is None:
        return []
    warnings = []
    if page.hidden_chars:
        warnings.append(
            PipelineWarning(
                code="hidden_text",
                message=f"The page has hidden text ({page.hidden_chars:,} characters), such as "
                "closed menus and dialogs. It does not count as content, and the engine may "
                "have left it out.",
            )
        )
    if not page.encoding_certain:
        warnings.append(
            PipelineWarning(
                code="encoding_uncertain",
                message=f"The page does not say its character encoding, or its text does not fit "
                f"it. It was read as {page.encoding}, so some characters may be wrong.",
            )
        )
    if page.script_built:
        warnings.append(
            PipelineWarning(
                code="script_built_page",
                message="The page has almost no text but runs scripts, so its content may only "
                "appear in a browser. Open it there, wait until it has loaded, save it as a "
                "complete web page and convert that file.",
            )
        )
    return warnings


def book_warnings(props: DocumentProperties) -> list[PipelineWarning]:
    """What a reader should know about a book's text: sections that can't be read, hidden text
    left out, an uncertain encoding, pages that may be pictures."""
    book = props.book
    if book is None:
        return []
    warnings = []
    if book.unreadable:
        listed = "; ".join(
            f"section {s.number} ({s.name}): {s.problem}"
            for s in book.unreadable[:_LISTED_SECTIONS]
        )
        if (more := len(book.unreadable) - _LISTED_SECTIONS) > 0:
            listed += f"; and {more} more"
        warnings.append(
            PipelineWarning(
                code="unreadable_sections",
                message=f"{len(book.unreadable)} of the book's {props.page_count} sections can't "
                f"be read and are missing from the Markdown: {listed}.",
            )
        )
    if book.hidden_chars:
        warnings.append(
            PipelineWarning(
                code="hidden_text",
                message=f"The book has hidden text other than notes ({book.hidden_chars:,} "
                "characters). It does not count as content.",
            )
        )
    if book.encoding_uncertain:
        numbers = page_list_text(book.encoding_uncertain, "section")
        warnings.append(
            PipelineWarning(
                code="encoding_uncertain",
                message=f"{numbers}: the text does not fit its character encoding, so some "
                "characters may be wrong.",
            )
        )
    if book.picture_book:
        warnings.append(
            PipelineWarning(
                code="picture_book",
                message="The book has almost no text but has pictures, so its pages may be "
                "images. Text in images is not read from books.",
            )
        )
    return warnings


def whole_file_options(
    options: JobOptions, fmt: SourceFormat | None
) -> tuple[JobOptions, PipelineWarning | None]:
    """A file of a format without numbered units is converted whole: a page range has
    nothing to select there, and engines would read it differently (some ignore it,
    others would return nothing). The range is dropped for the file and the reader told."""
    if fmt is None or fmt.unit.numbered:
        return options, None
    ranges = [options.convert.pages, *(o.pages for o in options.fallback_convert.values())]
    if all(pages is None for pages in ranges):
        return options, None
    whole = options.model_copy(
        update={
            "convert": options.convert.model_copy(update={"pages": None}),
            "fallback_convert": {
                engine_id: o.model_copy(update={"pages": None})
                for engine_id, o in options.fallback_convert.items()
            },
        }
    )
    note = PipelineWarning(
        code="pages_ignored",
        message=f"The page range was ignored: the {fmt.name} file is one "
        f"{fmt.unit.value} with no pages, so all of it was converted.",
    )
    return whole, note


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
    blocks, ``baseline.json`` the source's own text (``source`` says which kind) and
    ``run.json`` the provenance.
    An existing raw directory is replaced only after the new one is complete.
    """
    (workdir / RAW_MARKDOWN).write_text(document.markdown, encoding="utf-8")
    (workdir / DOCUMENT_JSON).write_text(
        document.model_dump_json(exclude={"markdown"}, indent=2), encoding="utf-8"
    )
    baseline: dict[str, object] = {
        "source": inspection.baseline_source or BaselineSource.PDF_TEXT_LAYER,
        "pages": [p.model_dump() for p in inspection.baseline_text or []],
    }
    if inspection.properties.html is not None:
        baseline["left_out"] = inspection.properties.html.left_out_chars
    if inspection.properties.book is not None:
        baseline["left_out"] = inspection.properties.book.left_out_chars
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


def exported_assets(raw_dir: Path) -> list[str]:
    """Files the last export of this raw output wrote, relative to the output root.

    Read before a new raw output replaces the directory. Unreadable means none.
    """
    try:
        data = json.loads((raw_dir / EXPORT_JSON).read_text(encoding="utf-8"))
        assets = data["assets"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [a for a in assets if isinstance(a, str)] if isinstance(assets, list) else []


def export_output(
    output_root: Path,
    output_path: Path,
    markdown: str,
    raw_dir: Path,
    assets: Sequence[Asset],
    *,
    previous: Sequence[str] = (),
    overwrite: bool = False,
) -> list[str]:
    """Export the Markdown with the pictures it links to.

    Each asset the Markdown links to is copied from the raw output to
    ``Name.assets/<asset path>`` next to ``Name.md``, and its links are pointed there.
    Links to anything else are left alone. Files of the previous export (``previous``)
    that are no longer linked are removed; nothing else in the folder is. A file there
    that this app did not write is replaced only with ``overwrite``.

    Returns the exported files, relative to the output root, and records them in the
    raw output's ``export.json``.
    """
    root = output_root.resolve()
    target = output_path.parent.resolve() / output_path.name
    folder_name = f"{PurePosixPath(output_path.name).stem}{ASSETS_SUFFIX}"
    folder = target.parent / folder_name
    raw_root = raw_dir.resolve()
    ours = set(previous)

    sources: dict[str, Path] = {}
    for asset in assets:
        path = normalize_destination(asset.path)
        source = (raw_root / PurePosixPath(path)).resolve()
        if (
            source.is_relative_to(raw_root)
            and source != raw_root
            and path not in RESERVED_WORKDIR_NAMES
            and source.is_file()
        ):
            sources[path] = source
    linked = [path for path in dict.fromkeys(image_links(markdown)) if path in sources]

    if linked and folder.exists() and not folder.is_dir():
        raise UnsafeOutputPathError(f"{folder} exists and is not a folder.")
    written: list[str] = []
    for path in linked:
        destination = (folder / PurePosixPath(path)).resolve()
        if not destination.is_relative_to(folder.resolve()) or not destination.is_relative_to(root):
            raise UnsafeOutputPathError(f"Refusing to write {destination} (outside {folder}).")
        if destination.is_dir():
            raise UnsafeOutputPathError(f"{destination} is a directory.")
        relative = destination.relative_to(root).as_posix()
        data = sources[path].read_bytes()
        if (
            destination.exists()
            and relative not in ours
            and not overwrite
            and destination.read_bytes() != data
        ):
            raise UnsafeOutputPathError(
                f"{destination} already exists and was not written by this app."
            )
        atomic_write_bytes(destination, data)
        written.append(relative)

    prefix = quote(folder_name) + "/"
    exported = set(linked)
    export_markdown(
        output_root,
        output_path,
        rewrite_image_links(
            markdown, lambda dest: prefix + quote(dest) if dest in exported else None
        ),
    )
    _remove_stale(root, folder, ours - set(written))
    atomic_write_text(
        raw_dir / EXPORT_JSON,
        json.dumps(
            {"markdown": target.relative_to(root).as_posix(), "assets": written},
            ensure_ascii=False,
            indent=2,
        ),
    )
    return written


def _remove_stale(root: Path, folder: Path, stale: set[str]) -> None:
    """Delete files of an earlier export inside ``folder``, then its emptied folders."""
    folder = folder.resolve()
    for relative in sorted(stale):
        path = (root / PurePosixPath(relative)).resolve()
        if not path.is_relative_to(folder) or path == folder:
            continue
        if path.is_file():
            path.unlink()
        parent = path.parent
        while parent.is_relative_to(folder):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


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
