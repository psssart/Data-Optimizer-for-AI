"""The quality report of an output folder."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.formats import PageUnit
from dataopt.core.pipeline import JobOptions, run_job
from dataopt.core.qa import (
    QA_VERSION,
    CheckResult,
    CheckStatus,
    Finding,
    QualityReport,
    write_report,
)
from dataopt.core.quality_report import export_report, folder_quality, render_markdown, unit_count
from dataopt.core.results import ResultError, stored_report
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.testing import Slide, build_pdf, build_pptx
from dataopt.core.workspace import workspace_for

TEXT = "Some lecture text that is long enough to count as a text layer."


@pytest.fixture
def converted(tmp_path: Path) -> tuple[Path, Path]:
    """Output folder and app data directory of three converted files."""
    source = tmp_path / "University"
    (source / "Math").mkdir(parents=True)
    (source / "Lecture1.pdf").write_bytes(build_pdf([[TEXT], [TEXT]]))
    (source / "Lecture2.pdf").write_bytes(build_pdf([[TEXT]]))
    (source / "Math" / "Calculus.pdf").write_bytes(build_pdf([[TEXT]]))
    output = tmp_path / "University_MD"
    data = tmp_path / "data"
    manager = EngineManager(
        data,
        specs={
            "fake": EngineSpec(
                "fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True
            )
        },
    )
    run_job(scan_directory(source, output, ScanOptions()), JobOptions(engine="fake"), manager)
    return output, data


def _raw(converted: tuple[Path, Path], relative_path: str) -> Path:
    output, data = converted
    return workspace_for(data, output).raw_dir(relative_path)


def _report(*checks: CheckResult, version: int = QA_VERSION) -> QualityReport:
    statuses = [c.status for c in checks]
    order = [CheckStatus.PASS, CheckStatus.UNVERIFIABLE, CheckStatus.WARN, CheckStatus.FAIL]
    return QualityReport(
        qa_version=version,
        checked_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
        status=max(statuses, key=order.index),
        checks=list(checks),
    )


COVERAGE_FAIL = CheckResult(
    id="text_coverage",
    title="Text coverage",
    status=CheckStatus.FAIL,
    summary="61.0% of the PDF text found.",
    findings=[
        Finding(
            code="page_text_missing",
            status=CheckStatus.FAIL,
            message="Page 2: most of the text is missing.",
            page=2,
            excerpt="Some lecture   text\nthat is long",
        )
    ],
    findings_truncated=3,
)
NUMBERS_WARN = CheckResult(
    id="numbers",
    title="Numbers",
    status=CheckStatus.WARN,
    summary="1 number differs.",
    findings=[
        Finding(code="number_missing", status=CheckStatus.WARN, message="3.14 | is missing."),
        Finding(code="number_missing", status=CheckStatus.WARN, message="2.72 is missing."),
    ],
)
NUMBERS_PASS = CheckResult(id="numbers", title="Numbers", status=CheckStatus.PASS, summary="ok")
COVERAGE_PASS = CheckResult(
    id="text_coverage", title="Text coverage", status=CheckStatus.PASS, summary="ok"
)


def test_folder_totals(converted: tuple[Path, Path]) -> None:
    output, data = converted
    write_report(_raw(converted, "Lecture1.pdf"), _report(COVERAGE_FAIL, NUMBERS_WARN))
    write_report(_raw(converted, "Lecture2.pdf"), _report(COVERAGE_PASS, NUMBERS_PASS, version=1))
    (_raw(converted, "Math/Calculus.pdf") / "quality.json").unlink()

    folder = folder_quality(data, output)
    assert [f.relative_path for f in folder.files] == [
        "Lecture1.pdf",
        "Lecture2.pdf",
        "Math/Calculus.pdf",
    ]
    first, second, third = folder.files
    assert first.status is CheckStatus.FAIL
    assert first.findings == {"text_coverage": 4, "numbers": 2}
    assert first.checks == {"text_coverage": "fail", "numbers": "warn"}
    assert second.outdated and not first.outdated
    assert third.status is None and third.checks == {} and not third.outdated

    assert folder.statuses == {"fail": 1, "warn": 0, "unverifiable": 0, "pass": 1}
    assert folder.not_checked == 1
    assert folder.outdated == 1
    assert folder.pages == 4
    assert folder.findings == 6
    assert folder.status is CheckStatus.FAIL
    coverage, numbers = folder.checks
    assert (coverage.id, coverage.title) == ("text_coverage", "Text coverage")
    assert coverage.files == {"fail": 1, "warn": 0, "unverifiable": 0, "pass": 1}
    assert coverage.findings == 4
    assert coverage.codes == {"page_text_missing": 1}
    assert numbers.codes == {"number_missing": 2}


def test_presentations_count_slides(tmp_path: Path) -> None:
    source = tmp_path / "Talks"
    source.mkdir()
    (source / "Talk.pptx").write_bytes(
        build_pptx([Slide(title="Overview", body=[TEXT]), Slide(title="End", body=["9.5 %"])])
    )
    output, data = tmp_path / "Talks_MD", tmp_path / "data"
    manager = EngineManager(
        data,
        specs={
            "fake": EngineSpec(
                "fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True
            )
        },
    )
    run_job(scan_directory(source, output, ScanOptions()), JobOptions(engine="fake"), manager)
    write_report(workspace_for(data, output).raw_dir("Talk.pptx"), _report(NUMBERS_WARN))

    folder = folder_quality(data, output)
    [talk] = folder.files
    assert (talk.page_count, talk.unit) == (2, "slide")
    assert (folder.pages, folder.slides) == (0, 2)
    markdown = render_markdown(data, output)
    assert "`Talk.md`, 2 slides, engine fake" in markdown
    assert "- 1 converted files, 2 slides, " in markdown


@pytest.mark.parametrize(
    "count, unit, expected",
    [
        (1, PageUnit.PAGE, "1 page"),
        (3, PageUnit.SLIDE, "3 slides"),
        (2, PageUnit.SHEET, "2 sheets"),
        (1, PageUnit.DOCUMENT, None),
    ],
)
def test_count_names_numbered_units_only(count: int, unit: PageUnit, expected: str | None) -> None:
    assert unit_count(count, unit) == expected


def test_folder_without_checks(converted: tuple[Path, Path], tmp_path: Path) -> None:
    output, data = converted
    for name in ("Lecture1.pdf", "Lecture2.pdf", "Math/Calculus.pdf"):
        (_raw(converted, name) / "quality.json").unlink()
    folder = folder_quality(data, output)
    assert folder.status is None and folder.checks == [] and folder.not_checked == 3

    empty = tmp_path / "empty"
    empty.mkdir()
    assert folder_quality(data, empty).files == []
    assert "Nothing has been converted" in render_markdown(data, empty)
    with pytest.raises(ResultError) as info:
        folder_quality(data, tmp_path / "nope")
    assert info.value.code == "output_not_found"


def test_markdown_report(converted: tuple[Path, Path]) -> None:
    output, data = converted
    write_report(_raw(converted, "Lecture1.pdf"), _report(COVERAGE_FAIL, NUMBERS_WARN))
    write_report(_raw(converted, "Lecture2.pdf"), _report(COVERAGE_PASS, NUMBERS_PASS, version=1))
    (_raw(converted, "Math/Calculus.pdf") / "quality.json").unlink()

    text = render_markdown(data, output)
    assert text.startswith("# Quality report\n")
    assert "not that the conversion is proven lossless" in text
    assert "| fail | 1 |" in text and "| not checked | 1 |" in text
    assert "1 files were checked by an older version" in text
    assert "| Text coverage | 1 | 0 | 0 | 1 | 4 |" in text
    assert "| Lecture2.pdf | pass (outdated) | pass | pass | 0 |" in text
    assert "| Math/Calculus.pdf | not checked | not checked | not checked | 0 |" in text
    # Findings: only for files that have any, with pages, excerpts on one line, and the
    # findings left out of the stored report counted.
    findings = text.split("## Findings\n", 1)[1]
    assert "### Lecture1.pdf (fail)" in findings
    assert "Lecture2.pdf" not in findings
    assert "**Text coverage** (fail): 61.0% of the PDF text found." in findings
    assert "- p. 2, fail: Page 2: most of the text is missing.\n  > Some lecture text that" in (
        findings
    )
    assert "- …and 3 more findings not stored." in findings
    assert "- —, warn: 3.14 | is missing." in findings


def test_export(converted: tuple[Path, Path], tmp_path: Path) -> None:
    output, data = converted
    path = export_report(data, output, tmp_path / "report.md")
    assert path.read_text(encoding="utf-8") == render_markdown(data, output).replace(
        # Generated a moment apart.
        render_markdown(data, output).splitlines()[3],
        path.read_text(encoding="utf-8").splitlines()[3],
    )
    path = export_report(data, output, tmp_path / "report.JSON")
    exported = json.loads(path.read_text(encoding="utf-8"))
    assert [f["relative_path"] for f in exported["files"]] == [
        "Lecture1.pdf",
        "Lecture2.pdf",
        "Math/Calculus.pdf",
    ]

    before = (output / "Lecture1.md").read_bytes()
    for destination in (
        Path("report.md"),
        tmp_path / "report.txt",
        tmp_path / "missing" / "report.md",
        output / "Math",
        output / "Lecture1.md",
        output / "Math" / ".." / "Math" / "Calculus.md",
    ):
        with pytest.raises(ResultError) as info:
            export_report(data, output, destination)
        assert info.value.code == "invalid_destination", destination
    assert (output / "Lecture1.md").read_bytes() == before
    # Next to the converted files is allowed, under a name of its own.
    assert export_report(data, output, output / "QUALITY.md").is_file()


def test_stored_report(converted: tuple[Path, Path]) -> None:
    output, data = converted
    assert stored_report(data, output, "Lecture1.pdf").qa_version == QA_VERSION
    (_raw(converted, "Lecture1.pdf") / "quality.json").unlink()
    with pytest.raises(ResultError) as info:
        stored_report(data, output, "Lecture1.pdf")
    assert info.value.code == "not_checked"
    with pytest.raises(ResultError) as info:
        stored_report(data, output, "../x.pdf")
    assert info.value.code == "invalid_path"
