"""The quality report of an output folder: every converted file's checks, totalled.

Built only from the stored ``quality.json`` reports (``dataopt.core.qa``) and ``run.json``
records of the folder's workspace, so it is cheap and changes nothing. Files never
checked, or checked by an older version of the checks, are counted, not checked here:
re-checking is a separate, explicit step.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from dataopt.core.formats import PageUnit, UnitTotals
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.qa import QA_VERSION, CheckStatus, QualityReport
from dataopt.core.qa.models import worst
from dataopt.core.results import ResultError, ResultSummary, results_with_reports
from dataopt.core.token_report import FolderTokenReport, markdown_section

STATUS_ORDER = [
    CheckStatus.FAIL,
    CheckStatus.WARN,
    CheckStatus.UNVERIFIABLE,
    CheckStatus.PASS,
]
"""Most severe first, as reports list them."""


class FileQuality(BaseModel):
    """One converted file in the folder report."""

    relative_path: str
    variant: str | None = None
    """The engine id of ``Name (engine).md``; ``None`` for ``Name.md``."""
    output_relative_path: str
    engine_id: str
    page_count: int
    unit: PageUnit = PageUnit.PAGE
    """What ``page_count`` counts: pages, slides, sheets or sections."""
    converted_at: datetime
    status: CheckStatus | None
    """``None`` when the file was never checked."""
    qa_version: int | None
    outdated: bool
    """Checked by an older version of the checks: results may differ when checked again."""
    checks: dict[str, CheckStatus] = {}
    findings: dict[str, int] = {}
    """Findings per check, including those left out of the stored report."""


class CheckTotals(BaseModel):
    """One check across the folder."""

    id: str
    title: str
    files: dict[CheckStatus, int]
    """Checked files by this check's status (every status present, zeros included)."""
    findings: int
    codes: dict[str, int]
    """Listed findings by code, most frequent first (findings left out are not counted)."""


class FolderQualityReport(BaseModel):
    output_root: str
    generated_at: datetime
    qa_version: int
    """The current version of the checks; files checked by an older one are ``outdated``."""
    files: list[FileQuality]
    """Sorted by source path."""
    statuses: dict[CheckStatus, int]
    """Checked files by overall status (every status present)."""
    not_checked: int
    outdated: int
    pages: int
    """Pages of the converted PDFs."""
    slides: int = 0
    """Slides of the converted presentations. Word documents have no numbered units."""
    sheets: int = 0
    """Sheets of the converted workbooks."""
    sections: int = 0
    """Sections of the converted books."""
    findings: int
    checks: list[CheckTotals]
    """In the order the checks run."""
    status: CheckStatus | None
    """Worst status of all checked files; ``None`` when no file was checked."""
    tokens: FolderTokenReport | None = None
    """Token estimates, in exported reports when asked for (the folder report has none)."""


def folder_quality(data_dir: Path, output_root: Path) -> FolderQualityReport:
    """The quality report of every converted file in an output folder."""
    return _build(output_root, results_with_reports(data_dir, output_root))


def _file(summary: ResultSummary, report: QualityReport | None) -> FileQuality:
    return FileQuality(
        relative_path=summary.relative_path,
        variant=summary.variant,
        output_relative_path=summary.output_relative_path,
        engine_id=summary.engine_id,
        page_count=summary.page_count,
        unit=summary.unit,
        converted_at=summary.converted_at,
        status=report.status if report else None,
        qa_version=report.qa_version if report else None,
        outdated=report is not None and report.qa_version < QA_VERSION,
        checks={c.id: c.status for c in report.checks} if report else {},
        findings={c.id: len(c.findings) + c.findings_truncated for c in report.checks}
        if report
        else {},
    )


def _build(
    output_root: Path, results: list[tuple[ResultSummary, QualityReport | None]]
) -> FolderQualityReport:
    files = [_file(summary, report) for summary, report in results]
    reports = [report for _, report in results if report is not None]

    titles: dict[str, str] = {}
    for report in reports:
        for check in report.checks:
            titles.setdefault(check.id, check.title)
    totals: list[CheckTotals] = []
    for check_id, title in titles.items():
        statuses = Counter[CheckStatus]()
        codes = Counter[str]()
        findings = 0
        for report in reports:
            result = next((c for c in report.checks if c.id == check_id), None)
            if result is None:
                continue
            statuses[result.status] += 1
            codes.update(f.code for f in result.findings)
            findings += len(result.findings) + result.findings_truncated
        totals.append(
            CheckTotals(
                id=check_id,
                title=title,
                files={s: statuses[s] for s in STATUS_ORDER},
                findings=findings,
                codes=dict(codes.most_common()),
            )
        )

    overall = Counter(report.status for report in reports)
    units = UnitTotals.of((f.unit, f.page_count) for f in files)
    return FolderQualityReport(
        output_root=str(output_root),
        generated_at=datetime.now(UTC),
        qa_version=QA_VERSION,
        files=files,
        statuses={s: overall[s] for s in STATUS_ORDER},
        not_checked=sum(f.status is None for f in files),
        outdated=sum(f.outdated for f in files),
        pages=units.pages,
        slides=units.slides,
        sheets=units.sheets,
        sections=units.sections,
        findings=sum(sum(f.findings.values()) for f in files),
        checks=totals,
        status=worst([r.status for r in reports]) if reports else None,
    )


# --- Markdown -------------------------------------------------------------------------


def render_markdown(
    data_dir: Path, output_root: Path, tokens: FolderTokenReport | None = None
) -> str:
    """The folder report as Markdown, with every finding of the files that have any."""
    results = results_with_reports(data_dir, output_root)
    reports = {summary.output_relative_path: r for summary, r in results if r is not None}
    folder = _build(output_root, results).model_copy(update={"tokens": tokens})
    return markdown_report(folder, reports)


def export_report(
    data_dir: Path,
    output_root: Path,
    destination: Path,
    tokens: FolderTokenReport | None = None,
) -> Path:
    """Write the folder report to ``destination``: Markdown (``.md``) or JSON (``.json``).

    ``tokens``, when given, adds the folder's token estimates.

    The destination is chosen by the user; it must not be one of the converted Markdown
    files of the folder, which the report would replace.
    """
    suffix = destination.suffix.lower()
    if not destination.is_absolute() or suffix not in (".md", ".json"):
        raise ResultError(
            "invalid_destination",
            f"Save the report as an absolute .md or .json path: {destination}",
        )
    parent = destination.parent
    if not parent.is_dir():
        raise ResultError("invalid_destination", f"No such folder: {parent}")
    if destination.is_dir():
        raise ResultError("invalid_destination", f"{destination} is a folder.")
    results = results_with_reports(data_dir, output_root)
    target = destination.resolve()
    root = output_root.expanduser().resolve()
    for summary, _ in results:
        if root.joinpath(*summary.output_relative_path.split("/")).resolve() == target:
            raise ResultError(
                "invalid_destination",
                f"{destination} is the converted Markdown of {summary.relative_path}; "
                "choose another name for the report.",
            )
    folder = _build(output_root, results).model_copy(update={"tokens": tokens})
    if suffix == ".json":
        text = folder.model_dump_json(indent=2) + "\n"
    else:
        reports = {summary.output_relative_path: r for summary, r in results if r is not None}
        text = markdown_report(folder, reports)
    try:
        atomic_write_text(destination, text)
    except OSError as exc:
        raise ResultError("invalid_destination", f"Cannot write {destination}: {exc}") from exc
    return destination


def _label(file: FileQuality) -> str:
    """The source path, with the engine of a ``Name (engine).md`` copy."""
    return file.relative_path if file.variant is None else f"{file.relative_path} ({file.variant})"


def _cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def _code(text: str) -> str:
    fence = "``" if "`" in text else "`"
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _status(status: CheckStatus | None) -> str:
    return "not checked" if status is None else status.value


def unit_count(number: int, unit: PageUnit) -> str | None:
    """``3 pages``; ``None`` for a unit that is the whole file, whose count says nothing."""
    if not unit.numbered:
        return None
    return f"{number} {unit}" if number == 1 else f"{number} {unit}s"


def markdown_report(folder: FolderQualityReport, reports: dict[str, QualityReport]) -> str:
    lines: list[str] = [
        "# Quality report",
        "",
        f"- Output folder: {_code(folder.output_root)}",
        f"- Generated: {folder.generated_at.strftime('%Y-%m-%d %H:%M UTC')}, "
        f"checks version {folder.qa_version}",
        f"- {len(folder.files)} converted files, "
        f"{UnitTotals(folder.pages, folder.slides, folder.sheets, folder.sections).describe()}, "
        f"{folder.findings} findings",
        "",
        "Each conversion is compared with its file's own text (a PDF's text layer, a "
        "presentation's slide text and notes, a Word document's text and notes). Findings "
        "are for people to review: nothing in the Markdown was changed. PDF pages without a "
        "text layer (scanned pages) cannot be verified. A pass means the checks found "
        "nothing, not that the conversion is proven lossless.",
        "",
    ]
    if not folder.files:
        lines.append("Nothing has been converted into this folder yet.")
        return "\n".join(lines) + "\n"

    lines += ["## Files by status", "", "| Status | Files |", "|---|---:|"]
    lines += [f"| {s.value} | {n} |" for s, n in folder.statuses.items()]
    lines.append(f"| not checked | {folder.not_checked} |")
    lines.append("")
    if folder.outdated:
        lines += [
            f"{folder.outdated} files were checked by an older version of the checks; check "
            "them again for current results.",
            "",
        ]

    if folder.checks:
        lines += [
            "## Checks",
            "",
            "| Check | " + " | ".join(s.value for s in STATUS_ORDER) + " | Findings |",
            "|---|" + "---:|" * (len(STATUS_ORDER) + 1),
        ]
        for check in folder.checks:
            counts = " | ".join(str(check.files[s]) for s in STATUS_ORDER)
            lines.append(f"| {_cell(check.title)} | {counts} | {check.findings} |")
        lines.append("")

    titles = {c.id: c.title for c in folder.checks}
    lines += [
        "## Files",
        "",
        "| File | Status | " + " | ".join(_cell(t) for t in titles.values()) + " | Findings |",
        "|---|---|" + "---|" * len(titles) + "---:|",
    ]
    for file in folder.files:
        status = _status(file.status) + (" (outdated)" if file.outdated else "")
        checks = " | ".join(_status(file.checks.get(c)) for c in titles)
        lines.append(
            f"| {_cell(_label(file))} | {status} | {checks} | {sum(file.findings.values())} |"
        )
    lines.append("")
    if folder.tokens is not None:
        lines += markdown_section(folder.tokens)

    severity = {s: i for i, s in enumerate(STATUS_ORDER)}
    flagged = sorted(
        (f for f in folder.files if f.output_relative_path in reports and any(f.findings.values())),
        key=lambda f: (severity[f.status] if f.status else 0, f.relative_path, f.variant or ""),
    )
    if flagged:
        lines += ["## Findings", ""]
    for file in flagged:
        report = reports[file.output_relative_path]
        lines += [
            f"### {_label(file)} ({_status(file.status)})",
            "",
            ", ".join(
                part
                for part in (
                    f"Markdown: {_code(file.output_relative_path)}",
                    unit_count(file.page_count, file.unit),
                    f"engine {file.engine_id}",
                    f"checked {report.checked_at.strftime('%Y-%m-%d %H:%M UTC')}",
                )
                if part
            ),
            "",
        ]
        for result in report.checks:
            if not result.findings and not result.findings_truncated:
                continue
            lines += [f"**{result.title}** ({result.status.value}): {result.summary}", ""]
            for finding in result.findings:
                where = f"p. {finding.page}" if finding.page is not None else "—"
                lines.append(f"- {where}, {finding.status.value}: {finding.message}")
                if finding.excerpt:
                    excerpt = " ".join(finding.excerpt.split())
                    lines.append(f"  > {excerpt}")
            if result.findings_truncated:
                lines.append(f"- …and {result.findings_truncated} more findings not stored.")
            lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"
