"""End-to-end pipeline runs with the fake engines in real worker processes."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.manifest import Manifest
from dataopt.core.optimize import OptimizationMode, optimize_raw_dir
from dataopt.core.pipeline import (
    EngineSelectionError,
    ExistingOutput,
    FileProgress,
    FileStatus,
    JobEvent,
    JobFinished,
    JobOptions,
    JobReport,
    JobStarted,
    Stage,
    run_job,
)
from dataopt.core.qa.framework import read_report
from dataopt.core.results import list_results, load_result
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.testing import (
    Cell,
    Chapter,
    PageSpec,
    Para,
    Raw,
    Sheet,
    Slide,
    Table,
    build_docx,
    build_epub,
    build_pdf,
    build_pptx,
    build_xlsx,
)
from dataopt.core.workspace import output_key, workspace_for
from dataopt.engine_sdk import ConvertOptions, ImageMode, PageRange
from dataopt.engine_sdk.testing_book import encryption

SPECS = {
    spec.id: spec
    for spec in [
        EngineSpec("fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True),
        EngineSpec(
            "fake-alt", "Fake alt", "dataopt.engines.fake.alt", "dataopt-engine-fake", testing=True
        ),
        EngineSpec("missing", "Missing", "dataopt.engines.does_not_exist", "nothing"),
    ]
}
TEXT = "Some lecture text that is long enough to count as a text layer."
DOCUMENTS: dict[str, list[PageSpec]] = {
    "Lecture1.pdf": [["# Lecture 1", TEXT]],
    "Math/Calculus.pdf": [[TEXT], ["Integrals"]],
    "Math/Algebra/Linear.pdf": [None, ["Matrices", TEXT]],
}


@pytest.fixture
def university(tmp_path: Path) -> Path:
    root = tmp_path / "University"
    for rel, pages in DOCUMENTS.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_pdf(pages))
    return root


@pytest.fixture
def manager(tmp_path: Path) -> EngineManager:
    return EngineManager(tmp_path / "data", specs=SPECS, cancel_grace=2.0)


def _scan(university: Path) -> Manifest:
    return scan_directory(university, university.parent / "University_MD", ScanOptions())


def _options(engine: str = "fake", **engine_options: Any) -> JobOptions:
    return JobOptions(engine=engine, convert=ConvertOptions(engine_options=engine_options))


def _exported(output_root: Path) -> list[str]:
    """Every file in the output folder: only exported Markdown belongs there."""
    return sorted(
        p.relative_to(output_root).as_posix() for p in output_root.rglob("*") if p.is_file()
    )


def _snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in root.rglob("*")
        if p.is_file()
    }


def test_converts_tree_and_keeps_sources(university: Path, manager: EngineManager) -> None:
    before = _snapshot(university)
    manifest = _scan(university)
    events: list[JobEvent] = []
    report = run_job(manifest, _options(), manager, on_event=events.append)
    out = manifest.output_root

    assert _snapshot(university) == before
    assert report.summary.converted == 3 and report.summary.failed == 0
    assert report.summary.pages == 5
    assert (out / "Lecture1.md").read_text(encoding="utf-8") == "# Lecture 1\n\n" + TEXT + "\n"
    assert (out / "Math/Calculus.md").read_text(encoding="utf-8") == f"{TEXT}\n\nIntegrals\n"
    assert (out / "Math/Algebra/Linear.md").read_text(encoding="utf-8") == f"Matrices\n\n{TEXT}\n"

    linear = next(f for f in report.files if f.relative_path == "Math/Algebra/Linear.pdf")
    assert linear.engine_id == "fake" and not linear.fallback_used
    assert [(w.code, w.page) for w in linear.engine_warnings] == [("no_text_layer", 1)]
    workspace = workspace_for(manager.data_dir, out)
    assert linear.raw_dir == str(workspace.raw_dir("Math/Algebra/Linear.pdf"))
    assert linear.raw_dir.startswith(str(manager.data_dir))
    # The output folder belongs to the user: nothing but the exported Markdown.
    assert sorted(p.relative_to(out).as_posix() for p in out.rglob("*")) == [
        "Lecture1.md",
        "Math",
        "Math/Algebra",
        "Math/Algebra/Linear.md",
        "Math/Calculus.md",
    ]
    marker = json.loads((workspace.root / "output.json").read_text(encoding="utf-8"))
    assert marker["output_root"] == str(out.resolve())

    raw = Path(linear.raw_dir)
    assert sorted(p.name for p in raw.iterdir()) == [
        "baseline.json",
        "document.json",
        "export.json",
        "quality.json",
        "raw.md",
        "run.json",
        "tokens.json",
    ]
    # Page 1 is scanned: its text cannot be compared, so the file is not fully verified.
    assert linear.quality is not None
    assert linear.quality.status == "unverifiable"
    assert linear.quality.checks == {
        "text_coverage": "unverifiable",
        "numbers": "unverifiable",
        "formulas": "pass",
        "tables": "pass",
        "code": "pass",
    }
    lecture = next(f for f in report.files if f.relative_path == "Lecture1.pdf")
    assert lecture.quality is not None and lecture.quality.status == "pass"
    quality = json.loads((raw / "quality.json").read_text(encoding="utf-8"))
    coverage = quality["checks"][0]
    assert coverage["id"] == "text_coverage"
    assert [(p["page"], p["status"]) for p in coverage["pages"]] == [
        (1, "unverifiable"),
        (2, "pass"),
    ]
    run = json.loads((raw / "run.json").read_text(encoding="utf-8"))
    assert run["engine_id"] == "fake" and run["page_count"] == 2
    assert run["source_relative_path"] == "Math/Algebra/Linear.pdf"
    assert run["pages_without_text"] == [1]
    document = json.loads((raw / "document.json").read_text(encoding="utf-8"))
    assert "markdown" not in document and document["blocks"][0]["page"] == 2
    baseline = json.loads((raw / "baseline.json").read_text(encoding="utf-8"))
    assert [p["number"] for p in baseline["pages"]] == [1, 2]

    assert not workspace.tmp_dir.exists()
    assert isinstance(events[0], JobStarted)
    assert any(isinstance(e, FileProgress) for e in events)
    finished = events[-1]
    assert isinstance(finished, JobFinished) and finished.report_path is not None
    assert finished.report_path.parent == workspace.reports_dir
    stored = JobReport.model_validate_json(finished.report_path.read_text(encoding="utf-8"))
    assert stored.summary == report.summary


def test_skip_then_overwrite(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    run_job(manifest, _options(), manager)
    target = manifest.output_root / "Lecture1.md"
    target.write_text("edited by hand")

    skipped = run_job(_scan(university), _options(), manager)
    assert skipped.summary.skipped == 3
    assert {f.skip_reason for f in skipped.files} == {"output_exists"}
    assert target.read_text(encoding="utf-8") == "edited by hand"

    overwrite = _options().model_copy(update={"existing_output": ExistingOutput.OVERWRITE})
    redone = run_job(_scan(university), overwrite, manager)
    assert redone.summary.converted == 3
    assert target.read_text(encoding="utf-8").startswith("# Lecture 1")


def _lecture(manifest: Manifest) -> list[Any]:
    return [e for e in manifest.entries if e.relative_path == "Lecture1.pdf"]


def _overwrite(engine: str = "fake") -> JobOptions:
    return _options(engine).model_copy(update={"existing_output": ExistingOutput.OVERWRITE})


def test_other_engine_writes_a_variant(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    run_job(manifest, _options(), manager, entries=_lecture(manifest))
    base = manifest.output_root / "Lecture1.md"
    base.write_text("kept")

    report = run_job(manifest, _options("fake-alt"), manager, entries=_lecture(manifest))
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED
    assert result.variant == "fake-alt"
    assert result.output_relative_path == "Lecture1 (fake-alt).md"
    assert base.read_text(encoding="utf-8") == "kept"
    assert (
        (manifest.output_root / "Lecture1 (fake-alt).md")
        .read_text(encoding="utf-8")
        .startswith("# Lecture 1")
    )
    workspace = workspace_for(manager.data_dir, manifest.output_root)
    assert result.raw_dir is not None
    assert Path(result.raw_dir).is_relative_to(workspace.variants_root / "fake-alt")
    assert (
        json.loads((workspace.raw_dir("Lecture1.pdf") / "run.json").read_text(encoding="utf-8"))[
            "engine_id"
        ]
        == "fake"
    )

    again = run_job(manifest, _options("fake-alt"), manager, entries=_lecture(manifest))
    assert again.files[0].skip_reason == "output_exists"

    variant = manifest.output_root / "Lecture1 (fake-alt).md"
    variant.write_text("edited")
    redone = run_job(manifest, _overwrite("fake-alt"), manager, entries=_lecture(manifest))
    assert redone.files[0].variant == "fake-alt"
    assert variant.read_text(encoding="utf-8").startswith("# Lecture 1")
    assert base.read_text(encoding="utf-8") == "kept"

    summaries = list_results(manager.data_dir, manifest.output_root)
    assert [(s.relative_path, s.variant) for s in summaries] == [
        ("Lecture1.pdf", None),
        ("Lecture1.pdf", "fake-alt"),
    ]
    detail = load_result(manager.data_dir, manifest.output_root, "Lecture1.pdf", "fake-alt")
    assert detail.variant == "fake-alt"
    assert detail.output_relative_path == "Lecture1 (fake-alt).md"


def test_overwrite_without_a_variant_replaces_the_base(
    university: Path, manager: EngineManager
) -> None:
    manifest = _scan(university)
    run_job(manifest, _options(), manager, entries=_lecture(manifest))
    report = run_job(manifest, _overwrite("fake-alt"), manager, entries=_lecture(manifest))
    assert report.files[0].variant is None
    assert not (manifest.output_root / "Lecture1 (fake-alt).md").exists()
    workspace = workspace_for(manager.data_dir, manifest.output_root)
    run = json.loads((workspace.raw_dir("Lecture1.pdf") / "run.json").read_text(encoding="utf-8"))
    assert run["engine_id"] == "fake-alt"


def test_output_of_unknown_origin_is_skipped(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    manifest.output_root.mkdir(parents=True)
    (manifest.output_root / "Lecture1.md").write_text("made by hand")
    report = run_job(manifest, _options(), manager, entries=_lecture(manifest))
    assert report.files[0].skip_reason == "output_exists_unknown_engine"
    assert not (manifest.output_root / "Lecture1 (fake).md").exists()


def test_hand_made_variant_is_not_overwritten(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    run_job(manifest, _options(), manager, entries=_lecture(manifest))
    hand = manifest.output_root / "Lecture1 (fake-alt).md"
    hand.write_text("mine")
    report = run_job(manifest, _options("fake-alt"), manager, entries=_lecture(manifest))
    assert report.files[0].skip_reason == "variant_exists_unknown_engine"
    assert hand.read_text(encoding="utf-8") == "mine"


def test_variant_name_of_another_source_is_not_used(
    university: Path, manager: EngineManager
) -> None:
    (university / "Lecture1 (fake-alt).pdf").write_bytes(build_pdf([["Other", TEXT]]))
    manifest = _scan(university)
    run_job(manifest, _options(), manager)
    report = run_job(manifest, _options("fake-alt"), manager, entries=_lecture(manifest))
    assert report.files[0].skip_reason == "variant_name_taken"
    assert (
        (manifest.output_root / "Lecture1 (fake-alt).md")
        .read_text(encoding="utf-8")
        .startswith("Other")
    )


def test_fallback_output_is_named_after_the_engine_that_ran(
    university: Path, manager: EngineManager
) -> None:
    manifest = _scan(university)
    run_job(manifest, _options("fake-alt"), manager, entries=_lecture(manifest))
    options = JobOptions(
        engine="fake",
        fallback_engines=["fake-alt"],
        convert=ConvertOptions(engine_options={"fail_engines": ["fake"]}),
    )
    report = run_job(manifest, options, manager, entries=_lecture(manifest))
    result = report.files[0]
    assert result.status is FileStatus.SKIPPED
    assert result.skip_reason == "output_exists"
    assert result.engine_id == "fake-alt" and result.fallback_used
    assert "fallback_output_exists" in [w.code for w in result.warnings]
    assert not (manifest.output_root / "Lecture1 (fake).md").exists()
    assert not (manifest.output_root / "Lecture1 (fake-alt).md").exists()


def test_one_bad_file_does_not_stop_the_job(university: Path, manager: EngineManager) -> None:
    (university / "Broken.pdf").write_bytes(b"%PDF-1.4 this is not really a pdf")
    report = run_job(_scan(university), _options(), manager)
    broken = next(f for f in report.files if f.relative_path == "Broken.pdf")
    assert broken.status is FileStatus.FAILED
    assert broken.error is not None and broken.error.stage is Stage.INSPECT
    assert report.summary.converted == 3
    assert not (report.output_root / "Broken.md").exists()


def test_engine_failure_is_reported(university: Path, manager: EngineManager) -> None:
    report = run_job(_scan(university), _options(fail=True), manager)
    assert report.summary.failed == 3
    error = report.files[0].error
    assert error is not None and error.stage is Stage.CONVERT
    assert error.code == "conversion_failed" and error.engine_id == "fake"
    assert _exported(report.output_root) == []


def test_crashing_engine_is_restarted(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    first, *rest = manifest.entries
    crashed = run_job(manifest, _options(crash=True), manager, entries=[first])
    assert crashed.files[0].error is not None
    assert crashed.files[0].error.code == "worker_crashed"
    report = run_job(manifest, _options(), manager, entries=rest)
    assert report.summary.converted == len(rest)


def test_fallback_is_used_and_reported(university: Path, manager: EngineManager) -> None:
    options = JobOptions(
        engine="fake",
        fallback_engines=["missing", "fake-alt"],
        convert=ConvertOptions(engine_options={"fail_engines": ["fake"]}),
    )
    report = run_job(_scan(university), options, manager)
    assert report.summary.converted == 3 and report.summary.fallbacks == 3
    assert [(n.engine_id, n.used) for n in report.engines] == [
        ("fake", True),
        ("missing", False),
        ("fake-alt", True),
    ]
    result = report.files[0]
    assert result.engine_id == "fake-alt" and result.fallback_used
    assert [a.engine_id for a in result.attempts] == ["fake", "fake-alt"]
    assert result.attempts[0].error is not None and result.attempts[1].error is None
    assert [w.code for w in result.warnings] == ["fallback_used"]
    assert result.raw_dir is not None
    run = json.loads((Path(result.raw_dir) / "run.json").read_text(encoding="utf-8"))
    assert run["requested_engine"] == "fake" and run["engine_id"] == "fake-alt"


DECK = [
    Slide(title="Overview", body=["First point"], notes="Say hello"),
    Slide(title="Backup", body=["Spare numbers 42"], hidden=True),
]


@pytest.fixture
def mixed(tmp_path: Path) -> Path:
    """A PDF and a presentation."""
    root = tmp_path / "Mixed"
    root.mkdir()
    (root / "Lecture1.pdf").write_bytes(build_pdf(DOCUMENTS["Lecture1.pdf"]))
    (root / "Talk.pptx").write_bytes(build_pptx(DECK))
    return root


def _scan_mixed(root: Path) -> Manifest:
    return scan_directory(root, root.parent / "Mixed_MD", ScanOptions())


def test_presentation_is_converted_by_an_engine_that_reads_it(
    mixed: Path, manager: EngineManager
) -> None:
    report = run_job(_scan_mixed(mixed), _options(), manager)
    assert report.summary.converted == 2
    lecture = next(f for f in report.files if f.relative_path == "Lecture1.pdf")
    assert (report.summary.pages, report.summary.slides) == (lecture.page_count, 2)
    talk = next(f for f in report.files if f.relative_path == "Talk.pptx")
    assert talk.engine_id == "fake" and not talk.fallback_used and talk.page_count == 2
    # Notes and hidden slides are content: they are in the Markdown.
    assert (mixed.parent / "Mixed_MD" / "Talk.md").read_text(encoding="utf-8") == (
        "# Overview\n\nFirst point\n\nSay hello\n\n# Backup\n\nSpare numbers 42\n"
    )
    assert talk.raw_dir is not None
    document = json.loads((Path(talk.raw_dir) / "document.json").read_text(encoding="utf-8"))
    assert [b["page"] for b in document["blocks"]] == [1, 1, 1, 2, 2]


def test_slides_are_checked_against_their_exact_text(
    tmp_path: Path, manager: EngineManager
) -> None:
    root = tmp_path / "Talks"
    root.mkdir()
    deck = [
        Slide(title="Overview", body=["Revenue grew 12.5 % in 2024"], notes="Say hello"),
        Slide(),
        Slide(title="Code", code=["def area(r):", "    return 3.14159 * r ** 2"]),
    ]
    (root / "Talk.pptx").write_bytes(build_pptx(deck))
    report = run_job(
        scan_directory(root, tmp_path / "Talks_MD", ScanOptions()), _options(), manager
    )
    talk = report.files[0]
    assert talk.status is FileStatus.CONVERTED and talk.raw_dir is not None
    raw = Path(talk.raw_dir)
    assert json.loads((raw / "baseline.json").read_text(encoding="utf-8"))["source"] == "pptx_text"
    # The empty slide is known to be empty: nothing about it is unverifiable.
    assert json.loads((raw / "run.json").read_text(encoding="utf-8"))["pages_without_text"] == []
    assert talk.quality is not None
    # The fake engine writes code as ordinary paragraphs: found by its font, and warned.
    assert talk.quality.checks == {
        "text_coverage": "pass",
        "numbers": "pass",
        "formulas": "pass",
        "tables": "pass",
        "code": "warn",
    }
    checks = {
        c["id"]: c for c in json.loads((raw / "quality.json").read_text(encoding="utf-8"))["checks"]
    }
    assert [(p["page"], p["status"]) for p in checks["text_coverage"]["pages"]] == [
        (1, "pass"),
        (2, "pass"),
        (3, "pass"),
    ]
    assert "slide text" in checks["text_coverage"]["summary"]
    assert checks["code"]["summary"].startswith("1 code listing in the slides (2 lines)")
    assert [f["code"] for f in checks["code"]["findings"]] == ["code_not_fenced"]
    tokens = json.loads((raw / "tokens.json").read_text(encoding="utf-8"))
    counts = [t["counts"] for t in tokens["tokenizers"].values()]
    assert counts and all(c["source_pages_without_text"] == 0 for c in counts)


def test_slide_text_cannot_confirm_a_repeated_line(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Talks"
    root.mkdir()
    deck = [Slide(body=["ACME Corp", f"Slide body number {n} with words"]) for n in "abc"]
    (root / "Talk.pptx").write_bytes(build_pptx(deck))
    report = run_job(
        scan_directory(root, tmp_path / "Talks_MD", ScanOptions()), _options(), manager
    )
    assert report.files[0].raw_dir is not None
    text, record = optimize_raw_dir(Path(report.files[0].raw_dir), OptimizationMode.RULES)
    assert record is not None and not record.changes
    assert text is not None and text.count("ACME Corp") == 3
    assert {f.message for f in record.flags if f.rule == "header_footer_kept"} == {
        "Possible page header, repeated on 3 pages; kept: the slide text has no page layout "
        "to confirm it."
    }


def test_word_document_is_one_unit_checked_against_its_text(
    tmp_path: Path, manager: EngineManager
) -> None:
    root = tmp_path / "Reports"
    root.mkdir()
    change = 'w:id="1" w:author="A" w:date="2026-01-05T00:00:00Z"'
    tracked = (
        '<w:p><w:r><w:t xml:space="preserve">Revenue grew </w:t></w:r>'
        f"<w:ins {change}><w:r><w:t>12.5 % in 2024</w:t></w:r></w:ins></w:p>"
    )
    document: list[Para | Table | Raw] = [
        Para("Annual report", style="Title"),
        Raw(tracked),
        Table([["Year", "Value"], ["2024", "12.5"]]),
        Para("Results are final.", footnote="Audited in March."),
    ]
    (root / "Report.docx").write_bytes(build_docx(document))
    report = run_job(
        scan_directory(root, tmp_path / "Reports_MD", ScanOptions()), _options(), manager
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.raw_dir is not None
    assert result.engine_id == "fake" and result.page_count == 1
    # One file, but no pages: a Word document has no numbered units to count.
    assert (report.summary.pages, report.summary.slides) == (0, 0)
    raw = Path(result.raw_dir)
    assert json.loads((raw / "baseline.json").read_text(encoding="utf-8"))["source"] == "docx_text"
    assert (tmp_path / "Reports_MD" / "Report.md").read_text(encoding="utf-8") == (
        "# Annual report\n\nRevenue grew 12.5 % in 2024\n\n"
        "| Year | Value |\n| --- | --- |\n| 2024 | 12.5 |\n\n"
        "Results are final.\n\nAudited in March.\n"
    )
    # Inserted text counts as accepted on both sides, and the reader is told.
    assert [w.code for w in result.warnings] == ["tracked_changes"]
    assert result.quality is not None
    assert set(result.quality.checks.values()) == {"pass"}, result.quality.checks
    checks = {
        c["id"]: c for c in json.loads((raw / "quality.json").read_text(encoding="utf-8"))["checks"]
    }
    assert [(p["page"], p["status"]) for p in checks["text_coverage"]["pages"]] == [(1, "pass")]


def test_web_page_is_converted_without_its_menus(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Pages"
    root.mkdir()
    html = """<meta charset="windows-1251"><nav>Главное меню сайта</nav>
    <h1>Отчёт</h1><p>Выручка выросла до 12.5 миллиона.</p>
    <table><tr><th>Год</th><th>Сумма</th></tr><tr><td>2024</td><td>12.5</td></tr></table>
    <pre>def total(x):
    return x + 1</pre><p hidden>Секрет</p><script>track()</script>"""
    (root / "Report.html").write_bytes(html.encode("cp1251"))
    report = run_job(
        scan_directory(root, tmp_path / "Pages_MD", ScanOptions()), _options(), manager
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.raw_dir is not None
    assert (report.summary.pages, result.page_count) == (0, 1)
    assert (tmp_path / "Pages_MD" / "Report.md").read_text(encoding="utf-8") == (
        "# Отчёт\n"
        "\n"
        "Выручка выросла до 12.5 миллиона.\n"
        "\n"
        "| Год | Сумма |\n| --- | --- |\n| 2024 | 12.5 |\n\n"
        "```\ndef total(x):\n    return x + 1\n```\n"
    )
    assert [w.code for w in result.warnings] == ["hidden_text", "script_built_page"]
    raw = Path(result.raw_dir)
    baseline = json.loads((raw / "baseline.json").read_text(encoding="utf-8"))
    assert (baseline["source"], baseline["left_out"]) == ("html_text", {"navigation": 16})
    assert result.quality is not None
    assert set(result.quality.checks.values()) == {"pass"}, result.quality.checks
    checks = {
        c["id"]: c for c in json.loads((raw / "quality.json").read_text(encoding="utf-8"))["checks"]
    }
    # Left-out menus are told, but are no loss.
    [note] = checks["text_coverage"]["findings"]
    assert (note["code"], note["status"]) == ("page_clutter_left_out", "pass")
    assert "menus 16" in note["message"]


def test_web_page_in_an_unknown_encoding_is_flagged(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Pages"
    root.mkdir()
    (root / "old.htm").write_bytes("<p>café</p>".encode("cp1252"))
    report = run_job(scan_directory(root, tmp_path / "out", ScanOptions()), _options(), manager)
    assert [w.code for w in report.files[0].warnings] == ["encoding_uncertain"]


def test_workbook_is_converted_sheet_by_sheet(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Budgets"
    root.mkdir()
    sheets = [
        Sheet(
            "Plan",
            [
                ["Item", "Share", "Price"],
                ["Tea", Cell(0.125, format="0.00%"), Cell(1234.5, format=7)],
                ["Total", None, Cell(formula="SUM(C2)")],
            ],
        ),
        Sheet("Archive", [["Year", "Revenue"], [2023, 980]], state="hidden"),
    ]
    (root / "Budget.xlsx").write_bytes(build_xlsx(sheets))
    report = run_job(
        scan_directory(root, tmp_path / "Budgets_MD", ScanOptions()), _options(), manager
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.raw_dir is not None
    assert result.page_count == 2
    assert (report.summary.pages, report.summary.slides, report.summary.sheets) == (0, 0, 2)
    raw = Path(result.raw_dir)
    assert json.loads((raw / "baseline.json").read_text(encoding="utf-8"))["source"] == "xlsx_text"
    assert (tmp_path / "Budgets_MD" / "Budget.md").read_text(encoding="utf-8") == (
        "## Plan\n\n| Item | Share | Price |\n| --- | --- | --- |\n"
        "| Tea | 12.50% | $1,234.50 |\n| Total |  |  |\n\n"
        "## Archive\n\n| Year | Revenue |\n| --- | --- |\n| 2023 | 980 |\n"
    )
    # The formula with no stored value can't be checked, and the reader is told.
    assert [w.code for w in result.warnings] == ["formulas_without_value"]
    assert "(sheet Plan)" in result.warnings[0].message
    assert result.quality is not None
    checks = result.quality.checks
    assert (checks["text_coverage"], checks["numbers"]) == ("pass", "pass"), checks


def test_book_is_converted_section_by_section(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Books"
    root.mkdir()
    nav = '<nav epub:type="toc"><a href="a.xhtml">One</a></nav>'
    chapters = [
        Chapter(nav, name="nav.xhtml", properties="nav"),
        Chapter("<h1>One</h1><p>" + "It began in 1984 with a long story. " * 10 + "</p>"),
        Chapter("", name="lost.xhtml", in_archive=False),
        Chapter("<h1>Two</h1><p>It ended.</p>"),
    ]
    (root / "Novel.epub").write_bytes(build_epub(chapters))
    report = run_job(
        scan_directory(root, tmp_path / "Books_MD", ScanOptions()), _options(), manager
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.raw_dir is not None
    assert (result.page_count, report.summary.sections, report.summary.pages) == (4, 4, 0)
    baseline = json.loads((Path(result.raw_dir) / "baseline.json").read_text(encoding="utf-8"))
    assert (baseline["source"], baseline["left_out"]) == ("epub_text", {"contents": 3})
    text = (tmp_path / "Books_MD" / "Novel.md").read_text(encoding="utf-8")
    assert text.startswith("# One\n\nIt began") and text.endswith("# Two\n\nIt ended.\n")
    assert "unreadable_sections" in [w.code for w in result.warnings]
    quality = read_report(Path(result.raw_dir))
    assert quality is not None
    coverage = next(c for c in quality.checks if c.id == "text_coverage")
    assert [f.message for f in coverage.findings] == [
        "3 characters around the book's content do not count as content, so they are not looked "
        "for in the Markdown (table of contents 3).",
        "Section 3 can't be read in the book, so the text there cannot be compared.",
    ]


def test_copy_protected_book_fails(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Books"
    root.mkdir()
    files = {"META-INF/encryption.xml": encryption({"OEBPS/ch1.xhtml": "aes"})}
    (root / "Novel.epub").write_bytes(build_epub(["<p>x</p>"], files=files))
    report = run_job(scan_directory(root, tmp_path / "out", ScanOptions()), _options(), manager)
    error = report.files[0].error
    assert error is not None and error.code == "copy_protected"


def test_page_range_is_dropped_for_a_word_document(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "Reports"
    root.mkdir()
    (root / "Report.docx").write_bytes(build_docx([Para("First."), Para("Second.")]))
    options = JobOptions(engine="fake", convert=ConvertOptions(pages=PageRange(first=2)))
    report = run_job(scan_directory(root, tmp_path / "Reports_MD", ScanOptions()), options, manager)
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.raw_dir is not None
    # Without the drop, the range would select nothing past the one unit.
    assert (tmp_path / "Reports_MD" / "Report.md").read_text(encoding="utf-8") == (
        "First.\n\nSecond.\n"
    )
    assert [w.code for w in result.warnings] == ["pages_ignored"]
    run = json.loads((Path(result.raw_dir) / "run.json").read_text(encoding="utf-8"))
    assert run["options"]["convert"]["pages"] is None
    assert result.quality is not None
    assert set(result.quality.checks.values()) == {"pass"}, result.quality.checks


def test_engine_that_cannot_read_a_format_fails_only_those_files(
    mixed: Path, manager: EngineManager
) -> None:
    report = run_job(_scan_mixed(mixed), _options("fake-alt"), manager)
    assert report.summary.converted == 1 and report.summary.failed == 1
    talk = next(f for f in report.files if f.relative_path == "Talk.pptx")
    assert talk.status is FileStatus.FAILED
    assert talk.error is not None
    assert talk.error.stage is Stage.SELECT_ENGINE and talk.error.code == "unsupported_format"
    assert "reads PowerPoint files" in talk.error.message
    assert "Engines that read them: Docling, MinerU, Marker." in talk.error.message
    assert [(a.engine_id, a.error.code if a.error else None) for a in talk.attempts] == [
        ("fake-alt", "unsupported_format")
    ]
    assert not (mixed.parent / "Mixed_MD" / "Talk.md").exists()


def test_fallback_that_reads_the_format_is_used_and_reported(
    mixed: Path, manager: EngineManager
) -> None:
    options = JobOptions(engine="fake-alt", fallback_engines=["fake"])
    report = run_job(_scan_mixed(mixed), options, manager)
    assert report.summary.converted == 2 and report.summary.fallbacks == 1
    lecture, talk = sorted(report.files, key=lambda f: f.relative_path)
    assert lecture.engine_id == "fake-alt" and not lecture.fallback_used
    assert talk.engine_id == "fake" and talk.fallback_used
    assert [a.engine_id for a in talk.attempts] == ["fake-alt", "fake"]
    (warning,) = talk.warnings
    assert warning.code == "fallback_used"
    assert "unsupported_format" in warning.message and "PowerPoint" in warning.message
    # A fallback writes its own copy next to the requested engine's name.
    assert talk.output_relative_path == "Talk.md"


def test_unusable_engine_stops_before_any_file(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    with pytest.raises(EngineSelectionError):
        run_job(manifest, _options("missing"), manager)
    assert not manifest.output_root.exists()


def test_cancel(university: Path, manager: EngineManager) -> None:
    cancel = threading.Event()

    def on_event(event: JobEvent) -> None:
        # Cancel during the second file (two pages, so the engine sees it mid-way).
        if isinstance(event, FileProgress) and event.relative_path == "Math/Calculus.pdf":
            cancel.set()

    manifest = _scan(university)
    order = ["Lecture1.pdf", "Math/Calculus.pdf", "Math/Algebra/Linear.pdf"]
    entries = sorted(manifest.entries, key=lambda e: order.index(e.relative_path))
    options = _options(delay_per_page=0.2)
    report = run_job(manifest, options, manager, entries=entries, cancel=cancel, on_event=on_event)
    assert report.cancelled
    status = {f.relative_path: f.status for f in report.files}
    assert status["Lecture1.pdf"] is FileStatus.CONVERTED
    assert status["Math/Calculus.pdf"] is FileStatus.CANCELLED
    assert status["Math/Algebra/Linear.pdf"] is FileStatus.CANCELLED
    assert _exported(report.output_root) == ["Lecture1.md"]


def _with_images(options: JobOptions, images: ImageMode) -> JobOptions:
    convert = options.convert.model_copy(update={"images": images})
    return options.model_copy(update={"convert": convert})


def test_linked_images_are_exported_next_to_the_markdown(
    university: Path, manager: EngineManager
) -> None:
    manifest = _scan(university)
    report = run_job(manifest, _options(emit_asset=True), manager, entries=_lecture(manifest))
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED
    assert result.warnings == []
    assert result.raw_dir is not None
    raw_dir = Path(result.raw_dir)
    assert (raw_dir / "assets" / "fake.png").is_file()
    assert _exported(manifest.output_root) == ["Lecture1.assets/assets/fake.png", "Lecture1.md"]
    assert (manifest.output_root / "Lecture1.assets" / "assets" / "fake.png").read_bytes() == (
        raw_dir / "assets" / "fake.png"
    ).read_bytes()
    markdown = (manifest.output_root / "Lecture1.md").read_text(encoding="utf-8")
    assert "![](Lecture1.assets/assets/fake.png)" in markdown
    # The raw Markdown keeps its own links.
    assert "![](assets/fake.png)" in (raw_dir / "raw.md").read_text(encoding="utf-8")
    assert json.loads((raw_dir / "export.json").read_text(encoding="utf-8"))["assets"] == [
        "Lecture1.assets/assets/fake.png"
    ]


@pytest.mark.parametrize("images", [ImageMode.PLACEHOLDER, ImageMode.OFF])
def test_image_modes_export_no_image_files(
    university: Path, manager: EngineManager, images: ImageMode
) -> None:
    manifest = _scan(university)
    options = _with_images(_options(emit_asset=True), images)
    report = run_job(manifest, options, manager, entries=_lecture(manifest))
    assert report.files[0].status is FileStatus.CONVERTED
    assert _exported(manifest.output_root) == ["Lecture1.md"]
    markdown = (manifest.output_root / "Lecture1.md").read_text(encoding="utf-8")
    assert "![" not in markdown
    assert ("<!-- image -->" in markdown) is (images is ImageMode.PLACEHOLDER)


def test_rerun_removes_images_it_exported_before(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    entries = _lecture(manifest)
    run_job(manifest, _overwrite_with(emit_asset=True), manager, entries=entries)
    assert (manifest.output_root / "Lecture1.assets" / "assets" / "fake.png").is_file()

    run_job(manifest, _overwrite_with(), manager, entries=entries)
    assert _exported(manifest.output_root) == ["Lecture1.md"]


def test_foreign_files_in_the_asset_folder_are_kept(
    university: Path, manager: EngineManager
) -> None:
    manifest = _scan(university)
    entries = _lecture(manifest)
    foreign = manifest.output_root / "Lecture1.assets" / "assets" / "fake.png"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"not ours")
    notes = manifest.output_root / "Lecture1.assets" / "notes.txt"
    notes.write_text("mine")

    report = run_job(manifest, _options(emit_asset=True), manager, entries=entries)
    assert report.files[0].status is FileStatus.FAILED
    assert foreign.read_bytes() == b"not ours"

    run_job(manifest, _overwrite_with(emit_asset=True), manager, entries=entries)
    assert foreign.read_bytes() != b"not ours"
    run_job(manifest, _overwrite_with(), manager, entries=entries)
    assert not foreign.exists()
    assert notes.read_text(encoding="utf-8") == "mine"


def test_variant_images_get_their_own_folder(university: Path, manager: EngineManager) -> None:
    manifest = _scan(university)
    entries = _lecture(manifest)
    run_job(manifest, _options(emit_asset=True), manager, entries=entries)
    report = run_job(manifest, _options("fake-alt", emit_asset=True), manager, entries=entries)
    assert report.files[0].output_relative_path == "Lecture1 (fake-alt).md"
    assert (manifest.output_root / "Lecture1 (fake-alt).assets" / "assets" / "fake.png").is_file()
    markdown = (manifest.output_root / "Lecture1 (fake-alt).md").read_text(encoding="utf-8")
    assert "![](Lecture1%20%28fake-alt%29.assets/assets/fake.png)" in markdown


def _overwrite_with(**engine_options: Any) -> JobOptions:
    return _options(**engine_options).model_copy(
        update={"existing_output": ExistingOutput.OVERWRITE}
    )


def test_quality_check_problems_never_fail_a_file(
    university: Path, manager: EngineManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(raw_dir: Path) -> None:
        raise RuntimeError("checks are broken")

    monkeypatch.setattr("dataopt.core.pipeline.stages.check_raw_dir", broken)
    report = run_job(_scan(university), _options(), manager)
    assert report.summary.converted == 3
    for result in report.files:
        assert result.quality is None
        assert [w.code for w in result.warnings] == ["quality_not_checked"]
        assert "checks are broken" in result.warnings[0].message


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="needs case-sensitive FS")
def test_output_collision_fails_only_those_files(tmp_path: Path, manager: EngineManager) -> None:
    root = tmp_path / "in"
    root.mkdir()
    (root / "a.pdf").write_bytes(build_pdf([["a"]]))
    (root / "A.PDF").write_bytes(build_pdf([["A"]]))
    (root / "b.pdf").write_bytes(build_pdf([["b"]]))
    manifest = scan_directory(root, tmp_path / "out", ScanOptions())
    report = run_job(manifest, _options(), manager)
    by_status = {f.relative_path: f.status for f in report.files}
    assert by_status["b.pdf"] is FileStatus.CONVERTED
    assert by_status["a.pdf"] is FileStatus.FAILED and by_status["A.PDF"] is FileStatus.FAILED
    collided = [f for f in report.files if f.status is FileStatus.FAILED]
    assert all(f.error is not None and f.error.stage is Stage.PREPARE for f in collided)


def test_workspace_key_is_stable_per_folder(tmp_path: Path) -> None:
    folder = tmp_path / "University_MD"
    folder.mkdir()
    assert output_key(folder) == output_key(tmp_path / "x" / ".." / "University_MD")
    assert output_key(folder) != output_key(tmp_path / "Other_MD")
    assert workspace_for(tmp_path / "data", folder).root.parent == tmp_path / "data" / "outputs"
