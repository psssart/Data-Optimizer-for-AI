"""Run one engine over the benchmark dataset and score every document.

The conversion is an ordinary job (``run_job``): the same stages, options and
optimization as in the app, so the scores describe what users get. The exported Markdown
is compared with the ground truth (``metrics.score``); nothing is written into the
benchmark root except, by the caller, the results file.

Speed is the successful engine attempt's time per page. The engine starts with the first
document, so that one also contains loading the models: the report uses medians.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from dataopt.core.bench.corpus import (
    CorpusError,
    DatasetEntry,
    DatasetManifest,
    load_manifest,
    verify_dataset,
)
from dataopt.core.bench.metrics import DocumentScores, score
from dataopt.core.engines.manager import EngineManager
from dataopt.core.pipeline.models import (
    ExistingOutput,
    FileResult,
    FileStatus,
    JobOptions,
)
from dataopt.core.pipeline.runner import EventHandler, dataopt_version, run_job
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.tokens import Tokenizer, TokenizerError, TokenizerManager
from dataopt.core.workspace import workspace_for

RESULTS_SCHEMA_VERSION = 1
RESULTS_DIR = "results"
PDF_DIR = "dataset/pdf"


class MachineInfo(BaseModel):
    platform: str
    python: str
    cpu: str
    cpu_count: int | None
    gpus: list[str]
    """From ``nvidia-smi``; empty when there is none (other GPUs are not detected)."""


class DocumentResult(BaseModel):
    id: str
    categories: list[str]
    pages: int
    status: FileStatus
    engine_id: str | None = None
    engine_version: str | None = None
    fallback_used: bool = False
    error: str | None = None
    convert_s: float | None = None
    """Time of the successful engine attempt (the first document includes start-up)."""
    seconds_per_page: float | None = None
    total_s: float
    """The whole pipeline for this file: inspection, conversion, checks, export."""
    effective_engine_options: dict[str, Any] | None = None
    scores: DocumentScores | None = None
    """``None`` when the document was not converted."""


class BenchmarkRun(BaseModel):
    schema_version: int = RESULTS_SCHEMA_VERSION
    run_id: str
    started_at: datetime
    finished_at: datetime
    dataset_sha256: str
    generator_version: int
    tex: str
    engine: str
    engine_version: str | None
    options: dict[str, Any]
    tokenizer_error: str | None = None
    """Why token ratios are missing, if they are."""
    machine: MachineInfo
    dataopt_version: str
    cancelled: bool
    documents: list[DocumentResult]

    @property
    def label(self) -> str:
        """Engine, profile and optimization: what tells runs apart in a report."""
        convert = self.options.get("convert", {})
        parts = [self.engine, str(convert.get("profile", ""))]
        if convert.get("ocr") not in (None, "auto"):
            parts.append(f"ocr={convert['ocr']}")
        if convert.get("images") not in (None, "files"):
            parts.append(f"images={convert['images']}")
        optimization = self.options.get("optimization", "none")
        if optimization != "none":
            parts.append(str(optimization))
        return " ".join(p for p in parts if p)


def run_benchmark(
    root: Path,
    options: JobOptions,
    manager: EngineManager,
    *,
    documents: Sequence[str] | None = None,
    keep_output: Path | None = None,
    cancel: threading.Event | None = None,
    on_event: EventHandler | None = None,
) -> BenchmarkRun:
    """Convert the dataset's PDFs (all, or ``documents`` by id) and score them.

    Raises ``CorpusError`` when the dataset is missing, changed since it was built, or a
    document id is unknown; ``EngineSelectionError``/``UnknownEngineError`` like
    ``run_job``. The Markdown is written to a temporary folder and removed with the
    raw output, unless ``keep_output`` names a folder to keep it in.
    """
    manifest = load_manifest(root)
    problems = verify_dataset(root, manifest)
    if problems:
        raise CorpusError("the dataset does not match its manifest:\n  " + "\n  ".join(problems))
    selected = _select(manifest, documents)
    options = options.model_copy(update={"existing_output": ExistingOutput.OVERWRITE})
    tokenizer, tokenizer_error = _tokenizer(manager.data_dir, options.tokenizer)

    with tempfile.TemporaryDirectory(prefix="dataopt-bench-") as tmp:
        output_root = keep_output or Path(tmp) / "output"
        scan = scan_directory(root / PDF_DIR, output_root, ScanOptions())
        by_name = {Path(e.relative_path).stem: e for e in scan.entries}
        missing = [d.id for d in selected if d.id not in by_name]
        if missing:
            raise CorpusError(f"not found in {PDF_DIR}: {', '.join(missing)}")
        try:
            report = run_job(
                scan,
                options,
                manager,
                entries=[by_name[d.id] for d in selected],
                cancel=cancel,
                on_event=on_event,
            )
            results = []
            for entry, result in zip(selected, report.files, strict=True):
                output = scan.output_path(by_name[entry.id])
                results.append(_document(root, entry, result, output, tokenizer))
        finally:
            if keep_output is None:
                shutil.rmtree(workspace_for(manager.data_dir, output_root).root, ignore_errors=True)

    note = next((n for n in report.engines if n.engine_id == options.engine), None)
    return BenchmarkRun(
        run_id=report.job_id,
        started_at=report.started_at,
        finished_at=report.finished_at,
        dataset_sha256=manifest.sha256(),
        generator_version=manifest.generator_version,
        tex=manifest.tex,
        engine=options.engine,
        engine_version=note.version if note else None,
        options=report.options,
        tokenizer_error=tokenizer_error,
        machine=machine_info(),
        dataopt_version=dataopt_version(),
        cancelled=report.cancelled,
        documents=results,
    )


def _select(manifest: DatasetManifest, documents: Sequence[str] | None) -> list[DatasetEntry]:
    if not documents:
        return list(manifest.documents)
    by_id = {d.id: d for d in manifest.documents}
    unknown = [d for d in documents if d not in by_id]
    if unknown:
        raise CorpusError(f"unknown document(s): {', '.join(unknown)} (known: {', '.join(by_id)})")
    return [by_id[d] for d in dict.fromkeys(documents)]


def _tokenizer(data_dir: Path, tokenizer_id: str) -> tuple[Tokenizer | None, str | None]:
    try:
        return TokenizerManager(data_dir).get(tokenizer_id), None
    except TokenizerError as exc:
        return None, exc.message


def _document(
    root: Path,
    entry: DatasetEntry,
    result: FileResult,
    output: Path,
    tokenizer: Tokenizer | None,
) -> DocumentResult:
    succeeded = [a for a in result.attempts if a.error is None]
    convert_s = succeeded[-1].duration_s if succeeded else None
    pages = result.page_count or entry.pages
    document = DocumentResult(
        id=entry.id,
        categories=entry.categories,
        pages=entry.pages,
        status=result.status,
        engine_id=result.engine_id,
        engine_version=result.engine_version,
        fallback_used=result.fallback_used,
        error=_error(result),
        convert_s=round(convert_s, 3) if convert_s is not None else None,
        seconds_per_page=round(convert_s / pages, 3) if convert_s is not None and pages else None,
        total_s=round(result.duration_s, 3),
        effective_engine_options=_effective_options(result),
    )
    if result.status is not FileStatus.CONVERTED:
        return document
    truth = (root / entry.truth).read_text(encoding="utf-8")
    try:
        markdown = output.read_text(encoding="utf-8")
    except OSError as exc:
        return document.model_copy(update={"error": f"exported Markdown unreadable: {exc}"})
    return document.model_copy(update={"scores": score(truth, markdown, tokenizer)})


def _error(result: FileResult) -> str | None:
    if result.error is not None:
        return f"{result.error.stage}: {result.error.message}"
    return result.skip_reason


def _effective_options(result: FileResult) -> dict[str, Any] | None:
    if result.raw_dir is None:
        return None
    try:
        record = json.loads((Path(result.raw_dir) / "run.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    options = record.get("effective_engine_options")
    return options if isinstance(options, dict) else None


def machine_info() -> MachineInfo:
    return MachineInfo(
        platform=platform.platform(),
        python=sys.version.split()[0],
        cpu=_cpu_name(),
        cpu_count=os.cpu_count(),
        gpus=_nvidia_gpus(),
    )


def _cpu_name() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def _nvidia_gpus() -> list[str]:
    command = shutil.which("nvidia-smi")
    if command is None:
        return []
    try:
        result = subprocess.run(
            [command, "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def default_results_path(root: Path, run: BenchmarkRun) -> Path:
    """``results/<date>-<engine>-<profile>[-<optimization>].json``, never overwriting."""
    stem = f"{run.started_at.astimezone(UTC):%Y%m%d}-" + "-".join(
        "".join(c if c.isalnum() or c in "-_=" else "_" for c in part) for part in run.label.split()
    )
    path = root / RESULTS_DIR / f"{stem}.json"
    counter = 2
    while path.exists():
        path = root / RESULTS_DIR / f"{stem}-{counter}.json"
        counter += 1
    return path


def load_run(path: Path) -> BenchmarkRun:
    try:
        return BenchmarkRun.model_validate_json(path.read_bytes())
    except OSError as exc:
        raise CorpusError(f"{path}: {exc.strerror or exc}") from exc
    except ValueError as exc:
        raise CorpusError(f"{path}: not a benchmark result: {exc}") from exc
