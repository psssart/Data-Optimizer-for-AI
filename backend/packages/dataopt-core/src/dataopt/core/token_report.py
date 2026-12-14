"""Token estimates of an output folder: every converted file's counts, totalled.

Counts come from each file's ``tokens.json`` cache when its texts have not changed, and
are made (and cached) otherwise. Nothing else is written; converted files and their
raw outputs are only read. Every number is an estimate, not measured API usage.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from dataopt.core.results import ResultError, ResultSummary, list_results, result_dir
from dataopt.core.tokens import (
    DEFAULT_TOKENIZER,
    TokenCounts,
    TokenInputError,
    Tokenizer,
    TokenizerError,
    TokenizerManager,
    TokenMethod,
    count_tokens,
    percent,
)

ESTIMATE_NOTE = (
    "Token counts are estimates made locally on the text alone, not usage measured by a "
    "provider's API: a request adds instructions and message formatting, and providers "
    "may count differently. Saved tokens compare the exported Markdown with the raw "
    "conversion. The source is the file's own text: a PDF's text layer, a presentation's "
    "slide text and speaker notes, a Word document's text with its notes; PDF pages "
    "without a text layer (scanned pages) add nothing to it."
)


class FileTokens(BaseModel):
    relative_path: str
    variant: str | None = None
    """The engine id of ``Name (engine).md``; ``None`` for ``Name.md``."""
    output_relative_path: str
    page_count: int
    counts: TokenCounts | None
    error: str | None = None
    """Why the file was not counted."""


class FolderTokenTotals(BaseModel):
    files: int
    """Files counted."""
    source: int
    """Source texts (PDF text layers, slide text) of the files that have one stored."""
    source_files: int
    source_pages_without_text: int
    raw: int
    optimized_files: int
    """Files with a verified optimized Markdown."""
    exported: int
    saved: int
    reduction_percent: float


class FolderTokenReport(BaseModel):
    output_root: str
    generated_at: datetime
    tokenizer: str
    tokenizer_name: str
    method: TokenMethod
    note: str = ESTIMATE_NOTE
    files: list[FileTokens]
    """Sorted by source path."""
    not_counted: int
    totals: FolderTokenTotals


def _file(summary: ResultSummary, tokenizer: Tokenizer) -> FileTokens:
    counts = error = None
    try:
        counts = count_tokens(Path(summary.raw_dir), tokenizer)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    return FileTokens(
        relative_path=summary.relative_path,
        variant=summary.variant,
        output_relative_path=summary.output_relative_path,
        page_count=summary.page_count,
        counts=counts,
        error=error,
    )


def totals(counts: list[TokenCounts]) -> FolderTokenTotals:
    raw = sum(c.raw for c in counts)
    exported = sum(c.exported for c in counts)
    sources = [c for c in counts if c.source is not None]
    return FolderTokenTotals(
        files=len(counts),
        source=sum(c.source or 0 for c in sources),
        source_files=len(sources),
        source_pages_without_text=sum(c.source_pages_without_text for c in sources),
        raw=raw,
        optimized_files=sum(c.optimized is not None for c in counts),
        exported=exported,
        saved=raw - exported,
        reduction_percent=percent(raw - exported, raw),
    )


def folder_tokens(
    data_dir: Path, output_root: Path, tokenizers: TokenizerManager, tokenizer_id: str
) -> FolderTokenReport:
    """Token estimates of every converted file in an output folder.

    Raises ``TokenizerError`` when the tokenizer is unknown or not downloaded, and
    ``ResultError`` when the folder has no results workspace.
    """
    tokenizer = tokenizers.get(tokenizer_id)
    spec = tokenizers.spec(tokenizer_id)
    files = [_file(summary, tokenizer) for summary in list_results(data_dir, output_root)]
    counted = [f.counts for f in files if f.counts is not None]
    return FolderTokenReport(
        output_root=str(output_root),
        generated_at=datetime.now(UTC),
        tokenizer=tokenizer.id,
        tokenizer_name=spec.name,
        method=tokenizer.method,
        files=files,
        not_counted=len(files) - len(counted),
        totals=totals(counted),
    )


def report_tokens(
    data_dir: Path, output_root: Path, tokenizers: TokenizerManager, tokenizer_id: str
) -> FolderTokenReport:
    """Token estimates for a quality report: with ``tokenizer_id``, or the approximation
    when that tokenizer cannot be loaded (the report names the one used).

    Raises ``ResultError`` when the folder has no results workspace.
    """
    try:
        return folder_tokens(data_dir, output_root, tokenizers, tokenizer_id)
    except TokenizerError:
        if tokenizer_id == DEFAULT_TOKENIZER:
            raise
    return folder_tokens(data_dir, output_root, tokenizers, DEFAULT_TOKENIZER)


def file_tokens(
    data_dir: Path,
    output_root: Path,
    relative_path: str,
    tokenizers: TokenizerManager,
    tokenizer_id: str,
    variant: str | None = None,
) -> TokenCounts:
    """Token estimates of one converted file (``ResultError(result_invalid)`` if unreadable)."""
    raw_dir = result_dir(data_dir, output_root, relative_path, variant)
    tokenizer = tokenizers.get(tokenizer_id)
    try:
        return count_tokens(raw_dir, tokenizer)
    except TokenInputError as exc:
        raise ResultError("result_invalid", str(exc)) from exc


def _number(value: int) -> str:
    return f"{value:,}"


def markdown_section(report: FolderTokenReport) -> list[str]:
    """The token statistics of a folder as Markdown lines (a ``##`` section)."""
    t = report.totals
    method = (
        "approximation, no tokenizer"
        if report.method is TokenMethod.APPROXIMATION
        else "local tokenizer"
    )
    lines = [
        "## Token estimates",
        "",
        f"Tokenizer: {report.tokenizer_name} ({method}). {report.note}",
        "",
    ]
    if not t.files:
        lines += ["No file could be counted.", ""]
        return lines
    source = _number(t.source) if t.source_files else "—"
    lines += [
        "| | Estimated tokens |",
        "|---|---:|",
        f"| Source text ({t.source_files} files) | {source} |",
        f"| Converted Markdown | {_number(t.raw)} |",
        f"| Exported Markdown ({t.optimized_files} optimized) | {_number(t.exported)} |",
        f"| Saved by optimization | {_number(t.saved)} ({t.reduction_percent:g} %) |",
        "",
    ]
    if t.source_pages_without_text:
        lines += [
            f"{t.source_pages_without_text} pages have no text layer: the source count "
            "leaves them out.",
            "",
        ]
    if report.not_counted:
        lines += [f"{report.not_counted} files could not be counted.", ""]
    lines += [
        "| File | Source | Converted | Exported | Saved |",
        "|---|---:|---:|---:|---:|",
    ]
    for file in report.files:
        label = (
            file.relative_path if file.variant is None else f"{file.relative_path} ({file.variant})"
        )
        name = label.replace("|", "\\|")
        c = file.counts
        if c is None:
            lines.append(f"| {name} | — | — | — | not counted |")
            continue
        src = "—" if c.source is None else _number(c.source)
        lines.append(
            f"| {name} | {src} | {_number(c.raw)} | {_number(c.exported)} | "
            f"{_number(c.saved)} ({c.reduction_percent:g} %) |"
        )
    lines.append("")
    return lines


def render_markdown(report: FolderTokenReport) -> str:
    lines = [
        "# Token estimates",
        "",
        f"- Output folder: `{report.output_root}`",
        f"- Generated: {report.generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
        f"- {len(report.files)} converted files",
        "",
        *markdown_section(report)[2:],
    ]
    return "\n".join(lines).rstrip("\n") + "\n"
