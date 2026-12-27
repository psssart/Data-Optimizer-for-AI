"""Quality checks: independent units that compare a conversion with its source.

Every check reads the same :class:`QaInput`, built only from files the pipeline
stores with the raw output (``raw.md``, ``document.json``, ``baseline.json``,
``run.json``). Checks can therefore be re-run at any time, without the engine and
without the source file, and give the same result.

Checks never change the Markdown. They report ``pass``, ``warn``, ``fail`` or
``unverifiable`` and leave the decision to people.
"""

from __future__ import annotations

import json
import traceback
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from dataopt.core.formats import PageUnit
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import BaselineSource
from dataopt.core.qa.models import CheckResult, CheckStatus, Finding, QualityReport, worst
from dataopt.core.segments import MarkdownSegment, segment_markdown
from dataopt.engine_sdk.models import Block, PageRange

QA_VERSION = 8
"""Bump when a check changes its results, so stored reports can be told apart."""

QUALITY_JSON = "quality.json"

_RAW_MARKDOWN = "raw.md"
_DOCUMENT_JSON = "document.json"
_BASELINE_JSON = "baseline.json"
_RUN_JSON = "run.json"


@dataclass(frozen=True)
class QaInput:
    markdown: str
    """The engine's Markdown, exactly as converted."""
    blocks: list[Block]
    baseline: dict[int, str]
    """The source's own text per 1-based page (the PDF text layer, a slide's text...).
    Empty when it was not extracted."""
    page_count: int
    pages_without_text: frozenset[int] = frozenset()
    """Pages whose text the baseline cannot give (``RunRecord.pages_without_text``)."""
    source: BaselineSource = BaselineSource.PDF_TEXT_LAYER
    """What the baseline is; findings are worded after it."""
    converted_pages: frozenset[int] | None = None
    """Pages the engine was asked to convert; ``None`` means all of them."""
    monospace: dict[int, dict[int, tuple[float, float]]] | None = None
    """Lines of the text layer set in a monospace font, per page: ``{line index: (x,
    advance)}`` (``dataopt.core.inspection.MonospaceLine``). ``None`` when the baseline
    records no fonts (a presentation) or predates font information."""
    listing_starts: dict[int, frozenset[int]] = field(default_factory=dict)
    """Lines, per page, the source marks as the first of a code listing
    (``MonospaceLine.starts``)."""
    left_out: dict[str, int] = field(default_factory=dict)
    """Characters of a web page's menus, sidebars, header and footer, by kind: text of the
    source that is not in the baseline (``left_out_chars`` of ``HtmlInfo`` and ``BookInfo``)."""
    hidden_blocks: list[Block] = field(init=False)
    """Blocks the engine left out of the Markdown on purpose (``in_markdown: false``)."""

    def __post_init__(self) -> None:
        hidden = [b for b in self.blocks if b.metadata.get("in_markdown") is False]
        object.__setattr__(self, "hidden_blocks", hidden)

    def pages_to_check(self) -> list[int]:
        """Pages the conversion was asked to cover, in order."""
        pages = range(1, self.page_count + 1)
        return [p for p in pages if self.converted_pages is None or p in self.converted_pages]

    @cached_property
    def segments(self) -> list[MarkdownSegment]:
        """The Markdown split by source page (``dataopt.core.segments``)."""
        return segment_markdown(self.markdown, self.blocks)[0]


class QualityCheck(Protocol):
    id: str
    title: str

    def run(self, data: QaInput) -> CheckResult: ...


class QaInputError(RuntimeError):
    """The stored raw output is missing or unreadable."""


def run_checks(data: QaInput, checks: Sequence[QualityCheck]) -> QualityReport:
    """Run every check. A check that crashes becomes ``unverifiable``; the rest still run."""
    results: list[CheckResult] = []
    for check in checks:
        try:
            results.append(check.run(data))
        except Exception as exc:
            results.append(
                CheckResult(
                    id=check.id,
                    title=check.title,
                    status=CheckStatus.UNVERIFIABLE,
                    summary="The check could not run.",
                    findings=[
                        Finding(
                            code="check_crashed",
                            status=CheckStatus.UNVERIFIABLE,
                            message=f"{type(exc).__name__}: {exc}",
                            excerpt=traceback.format_exc(limit=3)[-500:],
                        )
                    ],
                )
            )
    return QualityReport(
        qa_version=QA_VERSION,
        checked_at=datetime.now(UTC),
        status=worst([r.status for r in results]),
        checks=results,
    )


def default_checks() -> list[QualityCheck]:
    from dataopt.core.qa.code import CodeCheck
    from dataopt.core.qa.coverage import TextCoverageCheck
    from dataopt.core.qa.formulas import FormulaCheck
    from dataopt.core.qa.numbers import NumericCheck
    from dataopt.core.qa.tables import TableCheck

    return [TextCoverageCheck(), NumericCheck(), FormulaCheck(), TableCheck(), CodeCheck()]


# --- stored raw output ----------------------------------------------------------------


def load_input(raw_dir: Path) -> QaInput:
    """Build the check input from a raw output directory."""
    try:
        markdown = (raw_dir / _RAW_MARKDOWN).read_text(encoding="utf-8")
        document = json.loads((raw_dir / _DOCUMENT_JSON).read_text(encoding="utf-8"))
        run = json.loads((raw_dir / _RUN_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise QaInputError(f"Cannot read the raw output in {raw_dir}: {exc}") from exc
    try:
        baseline_data = json.loads((raw_dir / _BASELINE_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        baseline_data = {"pages": []}
    try:
        blocks = [Block.model_validate(b) for b in document.get("blocks", [])]
        pages = baseline_data.get("pages", [])
        baseline = {int(p["number"]): str(p["text"]) for p in pages}
        monospace = (
            {
                int(p["number"]): {
                    int(m["line"]): (float(m["x"]), float(m["advance"]))
                    for m in p.get("monospace", [])
                }
                for p in pages
            }
            if pages and all(p.get("monospace") is not None for p in pages)
            else None
        )
        source = BaselineSource(baseline_data.get("source", BaselineSource.PDF_TEXT_LAYER))
        starts = {
            int(p["number"]): frozenset(
                int(m["line"]) for m in p.get("monospace") or [] if m.get("starts")
            )
            for p in pages
        }
        left_out = {str(k): int(n) for k, n in baseline_data.get("left_out", {}).items()}
        page_count = int(run["page_count"])
        pages_without_text = frozenset(int(p) for p in run.get("pages_without_text", []))
        page_range = ((run.get("options") or {}).get("convert") or {}).get("pages")
        converted = (
            frozenset(PageRange.model_validate(page_range).pages(page_count))
            if page_range
            else None
        )
    except (AttributeError, KeyError, TypeError, ValueError, ValidationError) as exc:
        raise QaInputError(f"The raw output in {raw_dir} is malformed: {exc}") from exc
    return QaInput(
        markdown=markdown,
        blocks=blocks,
        baseline=baseline,
        page_count=page_count,
        pages_without_text=pages_without_text,
        source=source,
        converted_pages=converted,
        monospace=monospace,
        listing_starts=starts,
        left_out=left_out,
    )


def check_raw_dir(raw_dir: Path, checks: Sequence[QualityCheck] | None = None) -> QualityReport:
    """Check a stored conversion and write ``quality.json`` next to it."""
    report = run_checks(load_input(raw_dir), default_checks() if checks is None else checks)
    write_report(raw_dir, report)
    return report


def write_report(raw_dir: Path, report: QualityReport) -> None:
    atomic_write_text(raw_dir / QUALITY_JSON, report.model_dump_json(indent=2))


def read_report(raw_dir: Path) -> QualityReport | None:
    """The stored report, or ``None`` when there is none or it cannot be read."""
    try:
        return QualityReport.model_validate_json((raw_dir / QUALITY_JSON).read_bytes())
    except (OSError, ValueError):
        return None


def unknown_text(pages: list[int], source: BaselineSource) -> tuple[str, str]:
    """The finding code and the reason that these pages have no text to compare with."""
    where, one = page_list_text(pages, source.unit), len(pages) == 1
    if source.exact:
        return "source_unreadable", f"{where} can't be read in the {source.document}"
    verb = "has" if one else "have"
    return "no_text_layer", f"{where} {verb} no text layer (scanned or image-only)"


def page_list_text(pages: list[int], unit: str = "page") -> str:
    """``Page 3`` or ``Pages 2-4, 7`` (``pages`` ascending; ``unit`` names them).

    A source that is one unit as a whole (``document``) has no numbers to list: it is
    ``The document``.
    """
    if unit == PageUnit.DOCUMENT:
        return "The document"
    name = unit.capitalize()
    if len(pages) == 1:
        return f"{name} {pages[0]}"
    ranges: list[str] = []
    start = prev = pages[0]
    for page in [*pages[1:], None]:
        if page is not None and page == prev + 1:
            prev = page
            continue
        ranges.append(str(start) if start == prev else f"{start}-{prev}")
        if page is not None:
            start = prev = page
    return f"{name}s " + ", ".join(ranges)
