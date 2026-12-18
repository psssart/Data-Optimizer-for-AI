"""Run an optimization mode on a stored conversion and keep its result next to it.

The raw Markdown (``raw.md``) is never changed. A mode writes ``optimized.md`` and
``optimization.json`` (every change, with line and source page) into the same raw
directory. Each result is verified independently of the rules that made it: the
recorded content changes (line removals, heading levels, table delimiter rows) are
checked against the raw Markdown and applied to it, and when the non-whitespace
characters or a protected part (code, mathematics, HTML, inline spans) then differ from
the result, the result is discarded, the failure recorded, and the raw Markdown exported.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import BaselineSource
from dataopt.core.optimize.lossless import LosslessFormatter
from dataopt.core.optimize.models import (
    Change,
    ChangeEffect,
    Flag,
    OptimizationMode,
    OptimizationRecord,
    OptimizeInput,
    OptimizeResult,
    Verification,
    VerificationStatus,
    normalize_line_endings,
)
from dataopt.core.optimize.rules import RuleBasedOptimizer
from dataopt.core.optimize.structure import analyse, delimiter_alignment, is_heading
from dataopt.engine_sdk.models import Block

OPTIMIZED_MARKDOWN = "optimized.md"
OPTIMIZATION_JSON = "optimization.json"

_RAW_MARKDOWN = "raw.md"
_DOCUMENT_JSON = "document.json"
_BASELINE_JSON = "baseline.json"


class Optimizer(Protocol):
    """One optimization mode. Deterministic: the same Markdown gives the same result."""

    mode: OptimizationMode
    version: int

    def optimize(self, data: OptimizeInput) -> OptimizeResult:
        """The optimized Markdown, every change made and every flag, by line of the input."""
        ...


OPTIMIZERS: dict[OptimizationMode, Optimizer] = {
    OptimizationMode.LOSSLESS: LosslessFormatter(),
    OptimizationMode.RULES: RuleBasedOptimizer(),
}


class OptimizeInputError(RuntimeError):
    """The stored conversion cannot be read."""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _apply_content_changes(source: str, changes: Sequence[Change]) -> str | None:
    """``source`` with the recorded line removals, heading levels and delimiter rows applied.

    ``None`` when a change does not match the line it names, touches a protected line,
    changes more than a heading's ``#`` markers, or rewrites a line that is not a
    table's delimiter row into anything but a delimiter row with the same alignment.
    """
    edits = [c for c in changes if c.effect is not ChangeEffect.FORMAT]
    if not edits:
        return source
    structure = analyse(source)
    lines: list[str | None] = list(structure.lines)
    delimiters = {table.delimiter for table in structure.tables}
    for change in edits:
        index = change.line - 1
        if not 0 <= index < len(lines) or lines[index] != change.before:
            return None
        if structure.is_protected(index):
            return None
        if change.effect is ChangeEffect.REMOVE_LINE:
            lines[index] = None
            continue
        if change.effect is ChangeEffect.TABLE_DELIMITER:
            alignment = delimiter_alignment(change.after or "")
            if index not in delimiters or alignment != delimiter_alignment(change.before or ""):
                return None
            lines[index] = change.after
            continue
        old, new = is_heading(change.before or ""), is_heading(change.after or "")
        if old is None or new is None or (old[1], old[3], old[4]) != (new[1], new[3], new[4]):
            return None
        lines[index] = change.after
    return "".join(f"{line}\n" for line in lines if line is not None)


def verify(before: str, after: str, changes: Sequence[Change] = ()) -> Verification:
    """Compare a result with its input, without trusting the rules that made it.

    Content changes count only when recorded (``changes``) and of an accepted kind
    (:class:`ChangeEffect`); everything else must differ in whitespace alone.
    """
    source = normalize_line_endings(before)
    edits = sum(1 for c in changes if c.effect is not ChangeEffect.FORMAT)
    expected = _apply_content_changes(source, changes)
    if expected is None:
        return Verification(
            status=VerificationStatus.FAILED,
            content_preserved=False,
            protected_preserved=False,
            message="A recorded change does not match the raw Markdown: the result was discarded.",
            content_changes=edits,
        )
    content = "".join(expected.split()) == "".join(after.split())
    kept = analyse(source).protected
    protected = kept == analyse(expected).protected == analyse(after).protected
    if content and protected:
        message = "Every non-whitespace character and every protected part is unchanged"
        if edits:
            message += (
                f", apart from {edits} recorded content change{'s' if edits != 1 else ''} "
                "(removed lines, heading levels, table delimiter rows)."
            )
        else:
            message += "."
    elif not content:
        message = "Non-whitespace characters differ: the result was discarded."
    else:
        message = "Code, mathematics or HTML differ: the result was discarded."
    return Verification(
        status=VerificationStatus.VERIFIED if content and protected else VerificationStatus.FAILED,
        content_preserved=content,
        protected_preserved=protected,
        message=message,
        content_changes=edits,
    )


def optimize_markdown(
    data: OptimizeInput, mode: OptimizationMode
) -> tuple[str | None, OptimizationRecord]:
    """Optimize a conversion; the text is ``None`` when it failed verification."""
    optimizer = OPTIMIZERS.get(mode)
    if optimizer is None:
        raise ValueError(f"No optimizer for mode {mode.value!r}.")
    result = optimizer.optimize(data)
    text, changes = result.text, result.changes
    verification = verify(data.markdown, text, changes)
    rules: dict[str, int] = {}
    items: list[Change | Flag] = [*changes, *result.flags]
    for item in items:
        item.page = data.page_of(item.line)
    for change in changes:
        rules[change.rule] = rules.get(change.rule, 0) + change.count
    kept = verification.status is VerificationStatus.VERIFIED
    record = OptimizationRecord(
        mode=mode,
        optimizer_version=optimizer.version,
        optimized_at=datetime.now(UTC),
        raw_sha256=_sha256(data.markdown),
        optimized_sha256=_sha256(text) if kept else None,
        verification=verification,
        rules=rules,
        changes=changes,
        flags=result.flags,
    )
    return (text if kept else None), record


def clear_optimization(raw_dir: Path) -> None:
    for name in (OPTIMIZATION_JSON, OPTIMIZED_MARKDOWN):
        (raw_dir / name).unlink(missing_ok=True)


def optimize_raw_dir(
    raw_dir: Path, mode: OptimizationMode
) -> tuple[str | None, OptimizationRecord | None]:
    """Optimize a stored conversion and store the result next to ``raw.md``.

    Returns the Markdown to export (``None``: export the raw Markdown) and the record
    (``None`` for :attr:`OptimizationMode.NONE`). A previous result is removed first.
    """
    clear_optimization(raw_dir)
    if mode is OptimizationMode.NONE:
        return None, None
    try:
        markdown = (raw_dir / _RAW_MARKDOWN).read_text(encoding="utf-8")
        document = json.loads((raw_dir / _DOCUMENT_JSON).read_text(encoding="utf-8"))
        blocks = [Block.model_validate(b) for b in document.get("blocks", [])]
    except (OSError, ValueError, ValidationError) as exc:
        raise OptimizeInputError(f"Cannot read the conversion in {raw_dir}: {exc}") from exc
    baseline, source = _read_baseline(raw_dir)
    text, record = optimize_markdown(OptimizeInput(markdown, blocks, baseline, source), mode)
    if text is not None:
        atomic_write_text(raw_dir / OPTIMIZED_MARKDOWN, text)
    # The record last: a result counts only when its record names it.
    atomic_write_text(raw_dir / OPTIMIZATION_JSON, record.model_dump_json(indent=2))
    return text, record


def _read_baseline(raw_dir: Path) -> tuple[dict[int, str], BaselineSource]:
    """The source's own text per page (empty when it was not stored or cannot be read),
    and what that text is."""
    try:
        data = json.loads((raw_dir / _BASELINE_JSON).read_text(encoding="utf-8"))
        pages = {int(p["number"]): str(p["text"]) for p in data.get("pages", [])}
        source = BaselineSource(data.get("source", BaselineSource.PDF_TEXT_LAYER))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, BaselineSource.PDF_TEXT_LAYER
    return pages, source


def read_optimization(raw_dir: Path) -> OptimizationRecord | None:
    """The stored record, or ``None`` when there is none or it cannot be read."""
    try:
        return OptimizationRecord.model_validate_json((raw_dir / OPTIMIZATION_JSON).read_bytes())
    except (OSError, ValidationError):
        return None


def read_optimized(raw_dir: Path, record: OptimizationRecord | None = None) -> str | None:
    """The stored optimized Markdown, when its record vouches for it."""
    record = record or read_optimization(raw_dir)
    if record is None or record.optimized_sha256 is None:
        return None
    try:
        text = (raw_dir / OPTIMIZED_MARKDOWN).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return text if _sha256(text) == record.optimized_sha256 else None
