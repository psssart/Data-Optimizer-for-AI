"""Compare benchmark runs side by side, as Markdown.

There is deliberately no overall score: which engine is "best" depends on what the
documents contain, so the report shows every metric per category and per document.
Means are taken over the documents that **every** run converted, so all columns describe
the same documents; failures are counted separately.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from dataopt.core.bench.runner import BenchmarkRun, DocumentResult
from dataopt.core.pipeline.models import FileStatus

NONE = "n/a"
"""A cell for documents with nothing of that kind."""

Getter = Callable[[DocumentResult], float | None]


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    get: Getter
    lower_is_better: bool = False
    percent: bool = True
    ranked: bool = True
    """False when neither direction is better on its own."""


def _scores(get: Callable[..., float | None]) -> Getter:
    return lambda d: None if d.scores is None else get(d.scores)


METRICS: list[Metric] = [
    Metric("text.recall", "Text recall", _scores(lambda s: s.text.recall)),
    Metric("text.precision", "Text precision", _scores(lambda s: s.text.precision)),
    Metric("text.order", "Reading order", _scores(lambda s: s.text.order)),
    Metric(
        "formulas.inline_exact", "Inline formulas exact", _scores(lambda s: s.formulas.inline_exact)
    ),
    Metric(
        "formulas.inline_similarity",
        "Inline formula similarity",
        _scores(lambda s: s.formulas.inline_similarity),
    ),
    Metric(
        "formulas.display_exact",
        "Display formulas exact",
        _scores(lambda s: s.formulas.display_exact),
    ),
    Metric(
        "formulas.display_similarity",
        "Display formula similarity",
        _scores(lambda s: s.formulas.display_similarity),
    ),
    Metric("numbers.recall", "Number recall", _scores(lambda s: s.numbers.recall)),
    Metric(
        "numbers.spurious",
        "Spurious numbers",
        _scores(lambda s: s.numbers.spurious),
        lower_is_better=True,
        percent=False,
    ),
    Metric(
        "tables.found",
        "Tables found",
        _scores(lambda s: s.tables.found / s.tables.total if s.tables.total else None),
    ),
    Metric("tables.cell_recall", "Table cell recall", _scores(lambda s: s.tables.cell_recall)),
    Metric("tables.row_exact", "Table rows exact", _scores(lambda s: s.tables.row_exact)),
    Metric("code.in_blocks", "Code lines in code blocks", _scores(lambda s: s.code.in_blocks)),
    Metric("code.anywhere", "Code lines anywhere", _scores(lambda s: s.code.anywhere)),
    Metric("headings.recall", "Heading recall", _scores(lambda s: s.headings.recall)),
    Metric(
        "tokens.ratio",
        "Tokens / ground truth",
        _scores(lambda s: s.tokens.ratio if s.tokens else None),
        percent=False,
        ranked=False,
    ),
    Metric(
        "seconds_per_page",
        "Seconds per page (median)",
        lambda d: d.seconds_per_page,
        lower_is_better=True,
        percent=False,
    ),
]
_BY_KEY = {m.key: m for m in METRICS}
DOCUMENT_METRICS = [
    "text.recall",
    "text.order",
    "formulas.display_similarity",
    "formulas.inline_similarity",
    "numbers.recall",
    "tables.cell_recall",
    "code.in_blocks",
    "headings.recall",
    "tokens.ratio",
    "seconds_per_page",
]


def render_report(runs: Sequence[BenchmarkRun]) -> str:
    if not runs:
        raise ValueError("no benchmark runs to report")
    labels = _labels(runs)
    common = _common_documents(runs)
    lines = ["# Benchmark report", ""]
    lines += _warnings(runs)
    lines += ["## Runs", ""]
    lines += _table(
        ["Run", "Engine version", "Started", "Machine", "Converted", "Failed", "Time"],
        [
            [
                label,
                run.engine_version or "?",
                f"{run.started_at:%Y-%m-%d %H:%M} UTC",
                _machine(run),
                f"{_count(run, FileStatus.CONVERTED)}/{len(run.documents)}",
                str(len(run.documents) - _count(run, FileStatus.CONVERTED)),
                f"{sum(d.total_s for d in run.documents):.1f} s",
            ]
            for label, run in zip(labels, runs, strict=True)
        ],
    )
    lines += [
        "",
        f"Dataset `{runs[0].dataset_sha256[:12]}` ({runs[0].tex}). "
        "Means below are over the documents every run converted "
        f"({len(common)} of {len({d.id for r in runs for d in r.documents})}); "
        "`n/a` means the documents have nothing of that kind. "
        "Speed includes loading the engine on the first document, hence medians. "
        "Token ratios are local estimates, not measured API usage.",
        "",
    ]

    lines += ["## All documents", ""]
    lines += _metric_table(runs, labels, common, METRICS)

    categories = sorted(
        {c for r in runs for d in r.documents if d.id in common for c in d.categories}
    )
    for category in categories:
        ids = {d.id for d in runs[0].documents if d.id in common and category in d.categories}
        lines += [f"## Category: {category}", "", f"Documents: {', '.join(sorted(ids))}.", ""]
        lines += _metric_table(runs, labels, ids, METRICS)

    lines += ["## Per document", ""]
    all_ids = list(dict.fromkeys(d.id for r in runs for d in r.documents))
    for key in DOCUMENT_METRICS:
        metric = _BY_KEY[key]
        rows = []
        for doc_id in all_ids:
            cells = [_document_cell(run, doc_id, metric) for run in runs]
            if any(c != NONE for c in cells):
                rows.append([doc_id, *cells])
        if rows:
            lines += [f"### {metric.label}", ""]
            lines += _table(["Document", *labels], rows)
            lines.append("")

    failures = [
        f"- {label}: `{d.id}` {d.status}" + (f" ({d.error})" if d.error else "")
        for label, run in zip(labels, runs, strict=True)
        for d in run.documents
        if d.status is not FileStatus.CONVERTED
    ]
    fallbacks = [
        f"- {label}: `{d.id}` converted by {d.engine_id}, not {run.engine}"
        for label, run in zip(labels, runs, strict=True)
        for d in run.documents
        if d.fallback_used
    ]
    if failures or fallbacks:
        lines += ["## Failures and fallbacks", "", *failures, *fallbacks, ""]
    return "\n".join(lines).rstrip() + "\n"


def _labels(runs: Sequence[BenchmarkRun]) -> list[str]:
    labels = [run.label for run in runs]
    seen: dict[str, int] = {}
    for label in labels:
        seen[label] = seen.get(label, 0) + 1
    return [
        f"{label} ({run.run_id})" if seen[label] > 1 else label
        for label, run in zip(labels, runs, strict=True)
    ]


def _common_documents(runs: Sequence[BenchmarkRun]) -> set[str]:
    sets = [{d.id for d in run.documents if d.scores is not None} for run in runs]
    return set.intersection(*sets)


def _count(run: BenchmarkRun, status: FileStatus) -> int:
    return sum(d.status is status for d in run.documents)


def _machine(run: BenchmarkRun) -> str:
    gpu = ", ".join(run.machine.gpus) if run.machine.gpus else "no NVIDIA GPU"
    return f"{run.machine.cpu} ({run.machine.cpu_count} threads), {gpu}"


def _warnings(runs: Sequence[BenchmarkRun]) -> list[str]:
    warnings = []
    if len({r.dataset_sha256 for r in runs}) > 1:
        warnings.append(
            "**Warning:** the runs used different datasets; their scores are not comparable."
        )
    if len({(r.machine.cpu, tuple(r.machine.gpus)) for r in runs}) > 1:
        warnings.append(
            "**Note:** the runs come from different machines: compare speeds carefully."
        )
    if len({r.options.get("tokenizer") for r in runs}) > 1:
        warnings.append("**Note:** the runs used different tokenizers: token ratios differ.")
    for run in runs:
        if run.cancelled:
            warnings.append(f"**Note:** {run.label} was cancelled before it finished.")
        if run.tokenizer_error:
            warnings.append(f"**Note:** {run.label}: no token ratios ({run.tokenizer_error}).")
    return [*warnings, ""] if warnings else []


def _metric_table(
    runs: Sequence[BenchmarkRun], labels: list[str], ids: set[str], metrics: list[Metric]
) -> list[str]:
    rows = []
    for metric in metrics:
        values = [_aggregate(run, ids, metric) for run in runs]
        if all(v is None for v in values):
            continue
        best = _best(values, metric) if len(runs) > 1 else None
        cells = [
            NONE
            if v is None
            else (f"**{_format(v, metric)}**" if v == best else _format(v, metric))
            for v in values
        ]
        rows.append([f"{metric.label} ({_direction(metric)})", *cells])
    return [*_table(["Metric", *labels], rows), ""]


def _aggregate(run: BenchmarkRun, ids: set[str], metric: Metric) -> float | None:
    values = [v for d in run.documents if d.id in ids if (v := metric.get(d)) is not None]
    if not values:
        return None
    if metric.key == "seconds_per_page":
        return statistics.median(values)
    return sum(values) / len(values)


def _direction(metric: Metric) -> str:
    if not metric.ranked:
        return "below 1: fewer tokens, possibly lost content"
    return "lower is better" if metric.lower_is_better else "higher is better"


def _best(values: list[float | None], metric: Metric) -> float | None:
    present = [v for v in values if v is not None]
    if not metric.ranked or len(set(present)) < 2:
        return None
    return min(present) if metric.lower_is_better else max(present)


def _format(value: float, metric: Metric) -> str:
    if metric.percent:
        return f"{value * 100:.1f}%"
    if metric.key == "numbers.spurious":
        return f"{value:.1f}"
    return f"{value:.2f}"


def _document_cell(run: BenchmarkRun, doc_id: str, metric: Metric) -> str:
    document = next((d for d in run.documents if d.id == doc_id), None)
    if document is None:
        return "not run"
    if document.status is not FileStatus.CONVERTED or document.scores is None:
        if metric.key == "seconds_per_page" and document.seconds_per_page is not None:
            return _format(document.seconds_per_page, metric)
        return str(document.status)
    value = metric.get(document)
    return NONE if value is None else _format(value, metric)


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    def line(cells: list[str]) -> str:
        return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"

    return [line(header), "|" + "|".join(["---"] * len(header)) + "|", *map(line, rows)]
