"""Run an optimization mode on a stored conversion and keep its result next to it.

The raw Markdown (``raw.md``) is never changed. A mode writes ``optimized.md`` and
``optimization.json`` (every change, with line and source page) into the same raw
directory. Each result is verified independently of the rules that made it: when the
non-whitespace characters or a protected part (code, mathematics, HTML, inline spans)
differ, the result is discarded, the failure recorded, and the raw Markdown exported.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from dataopt.core.fsutil import atomic_write_text
from dataopt.core.optimize.lossless import LosslessFormatter
from dataopt.core.optimize.models import (
    Change,
    OptimizationMode,
    OptimizationRecord,
    Verification,
    VerificationStatus,
)
from dataopt.core.optimize.structure import analyse
from dataopt.core.segments import segment_markdown
from dataopt.engine_sdk.models import Block

OPTIMIZED_MARKDOWN = "optimized.md"
OPTIMIZATION_JSON = "optimization.json"

_RAW_MARKDOWN = "raw.md"
_DOCUMENT_JSON = "document.json"


class Optimizer(Protocol):
    """One optimization mode. Deterministic: the same Markdown gives the same result."""

    mode: OptimizationMode
    version: int

    def optimize(self, markdown: str) -> tuple[str, list[Change]]:
        """The optimized Markdown and every change made, by line of the input."""
        ...


OPTIMIZERS: dict[OptimizationMode, Optimizer] = {
    OptimizationMode.LOSSLESS: LosslessFormatter(),
}


class OptimizeInputError(RuntimeError):
    """The stored conversion cannot be read."""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _comparable(markdown: str) -> str:
    """The Markdown as the rules see it: no byte order mark, LF line endings."""
    return markdown.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n")


def verify(before: str, after: str) -> Verification:
    """Compare a result with its input, without trusting the rules that made it."""
    source = _comparable(before)
    content = "".join(source.split()) == "".join(after.split())
    protected = analyse(source).protected == analyse(after).protected
    if content and protected:
        message = "Every non-whitespace character and every protected part is unchanged."
    elif not content:
        message = "Non-whitespace characters differ: the result was discarded."
    else:
        message = "Code, mathematics or HTML differ: the result was discarded."
    return Verification(
        status=VerificationStatus.VERIFIED if content and protected else VerificationStatus.FAILED,
        content_preserved=content,
        protected_preserved=protected,
        message=message,
    )


def _line_pages(markdown: str, blocks: list[Block]) -> list[int | None]:
    """Source page of every line (index 0 = line 1)."""
    pages: list[int | None] = []
    for segment in segment_markdown(markdown, blocks)[0]:
        lines = segment.markdown.count("\n") + (0 if segment.markdown.endswith("\n") else 1)
        pages += [segment.page] * lines
    return pages


def optimize_markdown(
    markdown: str, blocks: list[Block], mode: OptimizationMode
) -> tuple[str | None, OptimizationRecord]:
    """Optimize Markdown; the text is ``None`` when it failed verification."""
    optimizer = OPTIMIZERS.get(mode)
    if optimizer is None:
        raise ValueError(f"No optimizer for mode {mode.value!r}.")
    text, changes = optimizer.optimize(markdown)
    verification = verify(markdown, text)
    pages = _line_pages(_comparable(markdown), blocks)
    rules: dict[str, int] = {}
    for change in changes:
        if 0 < change.line <= len(pages):
            change.page = pages[change.line - 1]
        rules[change.rule] = rules.get(change.rule, 0) + change.count
    kept = verification.status is VerificationStatus.VERIFIED
    record = OptimizationRecord(
        mode=mode,
        optimizer_version=optimizer.version,
        optimized_at=datetime.now(UTC),
        raw_sha256=_sha256(markdown),
        optimized_sha256=_sha256(text) if kept else None,
        verification=verification,
        rules=rules,
        changes=changes,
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
    text, record = optimize_markdown(markdown, blocks, mode)
    if text is not None:
        atomic_write_text(raw_dir / OPTIMIZED_MARKDOWN, text)
    # The record last: a result counts only when its record names it.
    atomic_write_text(raw_dir / OPTIMIZATION_JSON, record.model_dump_json(indent=2))
    return text, record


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
