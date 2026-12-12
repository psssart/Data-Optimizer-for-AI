"""Rule-based optimization: headers and footers, heading levels, duplicates, verification."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.inspection import BaselineSource
from dataopt.core.optimize import (
    RULE_BASED_RULES,
    Change,
    ChangeEffect,
    OptimizationMode,
    OptimizeInput,
    RuleBasedOptimizer,
    VerificationStatus,
    optimize_markdown,
    read_optimization,
    verify,
)
from dataopt.core.pipeline import FileStatus, JobOptions, run_job
from dataopt.core.results import ExportState, load_result
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.testing import build_pdf
from dataopt.engine_sdk.models import Block, BlockType


def _document(pages: list[list[str]], baseline: dict[int, str] | None = None) -> OptimizeInput:
    """One paragraph per line, one block per paragraph; the PDF text layer as the lines."""
    blocks = [
        Block(id=f"b{p}-{i}", type=BlockType.PARAGRAPH, page=p, text=line)
        for p, lines in enumerate(pages, start=1)
        for i, line in enumerate(lines)
    ]
    markdown = "\n\n".join(b.text for b in blocks) + "\n"
    if baseline is None:
        baseline = {p: "\n".join(lines) for p, lines in enumerate(pages, start=1)}
    return OptimizeInput(markdown, blocks, baseline)


def _optimize(data: OptimizeInput) -> tuple[str, list[Change], list[tuple[str, int, int | None]]]:
    result = RuleBasedOptimizer().optimize(data)
    # Every result passes the independent verification and is stable.
    verification = verify(data.markdown, result.text, result.changes)
    assert verification.status is VerificationStatus.VERIFIED, verification.message
    again = RuleBasedOptimizer().optimize(OptimizeInput(result.text, data.blocks, data.baseline))
    assert again.text == result.text
    return result.text, result.changes, [(f.rule, f.line, f.page) for f in result.flags]


def _body(page: int) -> str:
    """Text of its own on each page, without digits."""
    name = "".join("abcdefghij"[int(d)] for d in str(page))
    return f"Body text about {name}, long enough to be a real paragraph."


def _pages(count: int) -> list[list[str]]:
    return [["Course Notes", _body(p), str(p)] for p in range(1, count + 1)]


# --- headers and footers --------------------------------------------------------------


def test_verified_headers_and_page_numbers_are_removed() -> None:
    data = _document(_pages(4))
    text, changes, flags = _optimize(data)
    assert text == "\n\n".join(_body(p) for p in range(1, 5)) + "\n"
    removals = [c for c in changes if c.rule == "repeated_header_footer"]
    assert [(c.line, c.page, c.before) for c in removals] == [
        (1, 1, "Course Notes"),
        (5, 1, "1"),
        (7, 2, "Course Notes"),
        (11, 2, "2"),
        (13, 3, "Course Notes"),
        (17, 3, "3"),
        (19, 4, "Course Notes"),
        (23, 4, "4"),
    ]
    assert all(c.effect is ChangeEffect.REMOVE_LINE for c in removals)
    assert "page header repeated on 4 pages" in removals[0].message
    assert "at the top of page 1" in removals[0].message
    assert "page footer" in removals[1].message and "bottom of page 1" in removals[1].message
    assert flags == []


def test_formatting_changes_keep_raw_line_numbers() -> None:
    data = _document(_pages(3))
    markdown = data.markdown.replace(_body(2), _body(2) + "  \t")
    text, changes, _ = _optimize(OptimizeInput(markdown, data.blocks, data.baseline))
    assert "\t" not in text
    # Line 9 of raw.md, although lines 1, 5 and 7 are gone before formatting.
    trailing = [c for c in changes if c.rule == "trailing_whitespace"]
    assert [(c.line, c.page) for c in trailing] == [(9, 2)]
    blank = [c for c in changes if c.rule == "blank_lines"]
    assert blank and all(c.page is not None for c in blank)
    order = list(RULE_BASED_RULES)
    assert changes == sorted(changes, key=lambda c: (c.line, order.index(c.rule)))


def test_headers_the_pdf_does_not_confirm_are_kept_and_flagged() -> None:
    pages = _pages(4)
    baseline = {p: "\n".join(lines) for p, lines in enumerate(pages, start=1)}
    baseline[2] = _body(2)  # the PDF has no header or number on page 2
    del baseline[3]  # page 3 has no text layer
    text, changes, flags = _optimize(_document(pages, baseline))
    assert text.count("Course Notes") == 2
    assert {(c.page, c.before) for c in changes if c.rule == "repeated_header_footer"} == {
        (1, "Course Notes"),
        (1, "1"),
        (4, "Course Notes"),
        (4, "4"),
    }
    assert flags == [
        ("header_footer_kept", 7, 2),
        ("header_footer_kept", 11, 2),
        ("header_footer_kept", 13, 3),
        ("header_footer_kept", 17, 3),
    ]
    result = RuleBasedOptimizer().optimize(_document(pages, baseline))
    assert "does not have it at the top or bottom of page 2" in result.flags[0].message
    assert "page 3 has no PDF text layer" in result.flags[2].message
    assert result.flags[0].text == "Course Notes"


def test_slide_text_cannot_confirm_headers() -> None:
    """Slide text is in drawing order with the notes appended: no top or bottom."""
    data = replace(_document(_pages(4)), source=BaselineSource.PPTX_TEXT)
    result = RuleBasedOptimizer().optimize(data)
    assert not [c for c in result.changes if c.rule == "repeated_header_footer"]
    kept = [f for f in result.flags if f.rule == "header_footer_kept"]
    assert len(kept) == 8
    assert kept[0].message == (
        "Possible page header, repeated on 4 pages; kept: the slide text has no page "
        "layout to confirm it."
    )


def test_header_found_anywhere_in_a_longer_pdf_edge_line() -> None:
    pages = _pages(3)
    baseline = {p: f"Course Notes — Spring term\n{_body(p)}\n{p}" for p in (1, 2, 3)}
    text, _, _ = _optimize(_document(pages, baseline))
    assert text == "\n\n".join(_body(p) for p in range(1, 4)) + "\n"
    # A short text such as "3" has to be a whole line of the PDF.
    baseline[3] = f"Course Notes\n{_body(3)}\nPage 3"
    text, _, flags = _optimize(_document(pages, baseline))
    assert text.endswith(f"{_body(3)}\n\n3\n") and [f[2] for f in flags] == [3]


def test_too_few_pages_or_repeats_change_nothing() -> None:
    text, changes, flags = _optimize(_document(_pages(2)))
    assert "Course Notes" in text and changes == [] and flags == []
    # Repeated on 3 of 40 pages: under a tenth of them.
    pages = [[_body(p)] for p in range(1, 41)]
    for p in (1, 2, 3):
        pages[p - 1].insert(0, "Course Notes")
    text, changes, _ = _optimize(_document(pages))
    assert text.count("Course Notes") == 3 and changes == []


def test_repeated_headings_and_inline_content_are_kept() -> None:
    pages = [["# Chapter One", _body(p), f"`x` {p}"] for p in range(1, 4)]
    data = _document(pages)
    text, changes, flags = _optimize(data)
    assert text.count("# Chapter One") == 3 and text.count("`x`") == 3
    assert changes == []
    assert [f[0] for f in flags] == ["header_footer_kept"] * 3
    result = RuleBasedOptimizer().optimize(data)
    assert "it is a heading" in result.flags[0].message


def test_numbered_lines_count_only_when_they_follow_the_pages() -> None:
    # Printed page numbers start at 11: one offset for every page.
    pages = [[f"Exercise {5 - p}", _body(p), f"- {p + 10} -"] for p in range(1, 5)]
    text, changes, flags = _optimize(_document(pages))
    removed = [c.before for c in changes if c.rule == "repeated_header_footer"]
    assert removed == ["- 11 -", "- 12 -", "- 13 -", "- 14 -"]
    assert text.count("Exercise") == 4 and flags == []
    # The same chapter header over several pages counts per text.
    pages = [[f"Chapter {1 + (p > 3)}", _body(p)] for p in range(1, 7)]
    text, changes, _ = _optimize(_document(pages))
    assert "Chapter" not in text
    assert len([c for c in changes if c.rule == "repeated_header_footer"]) == 6


# --- heading levels -------------------------------------------------------------------


def test_skipped_heading_levels_are_closed() -> None:
    markdown = "# A\n\n### B\n\n#### C\n\n## D\n\n# E\n\n### F\n"
    text, changes, _ = _optimize(OptimizeInput(markdown))
    assert text == "# A\n\n## B\n\n### C\n\n## D\n\n# E\n\n## F\n"
    assert [(c.line, c.before, c.after) for c in changes] == [
        (3, "### B", "## B"),
        (5, "#### C", "### C"),
        (11, "### F", "## F"),
    ]
    assert all(c.effect is ChangeEffect.HEADING_LEVEL for c in changes)
    assert changes[0].message == "Level 3 heading under a level 1 heading: now level 2."


def test_heading_levels_without_gaps_are_kept() -> None:
    for markdown in ("## A\n\n## B\n\n### C\n", "### A\n\n# B\n\n## C\n", "```\n# a\n### b\n```\n"):
        text, changes, _ = _optimize(OptimizeInput(markdown))
        assert (text, changes) == (markdown, [])


def test_heading_levels_with_heading_spacing() -> None:
    text, changes, _ = _optimize(OptimizeInput("# A\n\n###   B\n"))
    assert text == "# A\n\n## B\n"
    assert [(c.rule, c.before, c.after) for c in changes] == [
        ("heading_levels", "###   B", "##   B"),
        ("heading_spacing", "##   B", "## B"),
    ]


# --- duplicates -----------------------------------------------------------------------


def test_duplicate_paragraphs_are_flagged_not_removed() -> None:
    long = "This paragraph is long enough to count as a real duplicate of another."
    wrapped = long.replace(" long", "\nlong")
    markdown = f"{long}\n\nShort.\n\n{long.upper()}\n\nShort.\n\n{wrapped}\n"
    result = RuleBasedOptimizer().optimize(OptimizeInput(markdown))
    assert result.text == markdown and result.changes == []
    assert [(f.rule, f.line) for f in result.flags] == [
        ("duplicate_paragraph", 5),
        ("duplicate_paragraph", 9),
    ]
    assert result.flags[0].message == "Same text as the paragraph at line 1; both kept."
    assert result.flags[1].text == long


# --- verification and the record ------------------------------------------------------


def _removal(line: int, before: str) -> Change:
    return Change(
        rule="repeated_header_footer",
        line=line,
        page=None,
        message="",
        before=before,
        effect=ChangeEffect.REMOVE_LINE,
    )


def test_verify_accounts_only_for_recorded_content_changes() -> None:
    source = "Header\n\nText\n\n```\ncode\n```\n"
    assert verify(source, "Text\n\n```\ncode\n```\n").status is VerificationStatus.FAILED
    recorded = verify(source, "Text\n\n```\ncode\n```\n", [_removal(1, "Header")])
    assert recorded.status is VerificationStatus.VERIFIED and recorded.content_changes == 1
    assert "apart from 1 recorded content change" in recorded.message
    # The recorded line is not the line removed.
    wrong = verify(source, "Text\n\n```\ncode\n```\n", [_removal(1, "Other")])
    assert wrong.status is VerificationStatus.FAILED and "does not match" in wrong.message
    # Protected lines are never removed.
    code = verify(source, "Header\n\nText\n\n```\n```\n", [_removal(6, "code")])
    assert code.status is VerificationStatus.FAILED
    # A heading change may only change the markers.
    heading = Change(
        rule="heading_levels",
        line=1,
        page=None,
        message="",
        before="### Title",
        after="## Titel",
        effect=ChangeEffect.HEADING_LEVEL,
    )
    assert verify("### Title\n", "## Titel\n", [heading]).status is VerificationStatus.FAILED
    heading.after = "## Title"
    assert verify("### Title\n", "## Title\n", [heading]).status is VerificationStatus.VERIFIED


def test_record_has_flags_and_pages() -> None:
    pages = _pages(3)
    long = "A paragraph repeated on two pages, long enough to be flagged as such."
    pages[2].insert(1, long)
    pages[1].insert(1, long)
    text, record = optimize_markdown(_document(pages), OptimizationMode.RULES)
    assert text is not None and text.count(long) == 2
    assert record.verification.status is VerificationStatus.VERIFIED
    assert record.verification.content_changes == 6
    assert record.rules["repeated_header_footer"] == 6
    assert [(f.rule, f.page) for f in record.flags] == [("duplicate_paragraph", 3)]
    summary = record.summary()
    assert summary.flags == 1 and summary.mode is OptimizationMode.RULES


# --- pipeline -------------------------------------------------------------------------


@pytest.fixture
def handouts(tmp_path: Path) -> tuple[Path, Path, EngineManager]:
    source = tmp_path / "Handouts"
    source.mkdir()
    pages = [["Linear Algebra Handout", _body(p), f"Page {p}"] for p in (1, 2, 3)]
    (source / "Matrices.pdf").write_bytes(build_pdf(pages))
    manager = EngineManager(
        tmp_path / "data",
        specs={
            "fake": EngineSpec(
                "fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True
            )
        },
    )
    return source, tmp_path / "Handouts_MD", manager


def test_pipeline_exports_rule_based_result(
    handouts: tuple[Path, Path, EngineManager], tmp_path: Path
) -> None:
    source, output, manager = handouts
    report = run_job(
        scan_directory(source, output, ScanOptions()),
        JobOptions(engine="fake", optimization=OptimizationMode.RULES),
        manager,
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.warnings == []
    assert result.optimization is not None
    assert result.optimization.status is VerificationStatus.VERIFIED
    assert result.optimization.rules["repeated_header_footer"] == 6
    exported = (output / "Matrices.md").read_text(encoding="utf-8")
    assert exported == "\n\n".join(_body(p) for p in (1, 2, 3)) + "\n"

    assert result.raw_dir is not None
    raw = (Path(result.raw_dir) / "raw.md").read_text(encoding="utf-8")
    assert "Linear Algebra Handout" in raw and "Page 3" in raw
    record = read_optimization(Path(result.raw_dir))
    assert record is not None and record.mode is OptimizationMode.RULES
    assert {c.page for c in record.changes if c.rule == "repeated_header_footer"} == {1, 2, 3}

    detail = load_result(tmp_path / "data", output, "Matrices.pdf")
    assert detail.export_state is ExportState.SAME
    assert detail.optimized_segments is not None
    assert [s.page for s in detail.optimized_segments] == [1, 2, 3]
