"""Reading conversion results back from an output folder's workspace."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.pipeline import JobOptions, run_job
from dataopt.core.results import (
    ExportState,
    ResultError,
    SourceState,
    check_result,
    checked_relative_path,
    list_results,
    load_result,
    result_asset,
    source_document,
)
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.segments import segment_markdown
from dataopt.core.testing import Slide, build_pdf, build_pptx
from dataopt.core.testing_docx import Para, build_docx
from dataopt.core.workspace import workspace_for
from dataopt.engine_sdk.models import Block, BlockType

TEXT = "Some lecture text that is long enough to count as a text layer."


def _block(page: int | None, text: str, **metadata: object) -> Block:
    return Block(
        id=f"b{page}-{text[:5]}",
        type=BlockType.PARAGRAPH,
        page=page,
        text=text,
        metadata=dict(metadata),
    )


def _join(segments: list) -> str:  # type: ignore[type-arg]
    return "".join(s.markdown for s in segments)


# --- segment_markdown -----------------------------------------------------------------


def test_segments_split_at_page_starts() -> None:
    markdown = "# Title\n\nFirst page text here.\n\n## Second\n\nSecond page text.\n"
    blocks = [
        _block(1, "# Title"),
        _block(1, "First page text here."),
        _block(2, "## Second"),
        _block(2, "Second page text."),
    ]
    segments, mapping = segment_markdown(markdown, blocks)
    assert [s.page for s in segments] == [1, 2]
    assert segments[1].markdown.startswith("## Second")
    assert _join(segments) == markdown
    assert mapping.located_blocks == 4
    assert mapping.pages_with_content == [1, 2]


def test_text_before_the_first_block_has_no_page() -> None:
    markdown = "Engine preamble\n\nBody on page three.\n"
    segments, _ = segment_markdown(markdown, [_block(3, "Body on page three.")])
    assert [(s.page, s.markdown) for s in segments] == [
        (None, "Engine preamble\n\n"),
        (3, "Body on page three.\n"),
    ]


def test_leading_blank_lines_join_the_first_page() -> None:
    segments, _ = segment_markdown("\n\nBody text here.\n", [_block(1, "Body text here.")])
    assert [(s.page, s.markdown) for s in segments] == [(1, "\n\nBody text here.\n")]


def test_hidden_and_missing_blocks_are_counted_not_guessed() -> None:
    markdown = "Alpha paragraph one.\n\nGamma paragraph three.\n"
    blocks = [
        _block(1, "Alpha paragraph one."),
        _block(2, "Repeated slide overlay", in_markdown=False),
        _block(2, "Text that the engine lost somewhere"),
        _block(3, "Gamma paragraph three."),
    ]
    segments, mapping = segment_markdown(markdown, blocks)
    assert [s.page for s in segments] == [1, 3]
    assert (mapping.located_blocks, mapping.unlocated_blocks, mapping.hidden_blocks) == (2, 1, 1)


def test_going_back_to_an_earlier_page_never_splits() -> None:
    markdown = "Page one body.\n\nPage two body.\n\nFootnote of page one.\n\nPage three.\n"
    blocks = [
        _block(1, "Page one body."),
        _block(2, "Page two body."),
        _block(1, "Footnote of page one."),
        _block(3, "Page three."),
    ]
    segments, _ = segment_markdown(markdown, blocks)
    assert [s.page for s in segments] == [1, 2, 3]
    assert "Footnote" in segments[1].markdown
    assert _join(segments) == markdown


def test_markup_is_ignored_when_matching() -> None:
    markdown = "### 1. Introduction\n\n- first item of the list\n"
    blocks = [_block(1, "## 1. Introduction"), _block(2, "* first item of the list")]
    segments, _ = segment_markdown(markdown, blocks)
    assert [s.page for s in segments] == [1, 2]


def test_short_needles_match_only_nearby() -> None:
    filler = "x" * 5000
    markdown = f"Long first paragraph.\n\n{filler}\n\nProof.\n"
    blocks = [_block(1, "Long first paragraph."), _block(2, "Proof.")]
    _, mapping = segment_markdown(markdown, blocks)
    assert mapping.unlocated_blocks == 1


def test_two_pages_on_one_line_stay_with_the_first() -> None:
    markdown = "Ends page one. Starts page two.\n"
    blocks = [_block(1, "Ends page one."), _block(2, "Starts page two.")]
    segments, _ = segment_markdown(markdown, blocks)
    assert [s.page for s in segments] == [1]


def test_empty_markdown() -> None:
    segments, mapping = segment_markdown("", [_block(1, "Missing text")])
    assert [(s.page, s.markdown) for s in segments] == [(None, "")]
    assert mapping.unlocated_blocks == 1


def test_segments_are_not_thrown_off_by_the_same_words_far_ahead() -> None:
    """A block the Markdown writes differently must not match its words in a later chapter."""
    texts = [[f"Chapter {page} has its own line {i} here." for i in range(80)] for page in (1, 2)]
    blocks = [_block(1, "An example of the Media_Overlay document")]
    blocks += [_block(page, text) for page in (1, 2) for text in texts[page - 1]]
    markdown = "\n\n".join(
        [
            r"An example of the Media\_Overlay document",
            *texts[0],
            *texts[1],
            "An example of the Media_Overlay document",
        ]
    )
    segments, mapping = segment_markdown(markdown, blocks)
    assert (mapping.located_blocks, mapping.unlocated_blocks) == (160, 1)
    assert [s.page for s in segments] == [None, 1, 2]


def test_segments_follow_a_long_passage_no_block_has() -> None:
    blocks = [_block(1, "The first paragraph of all."), _block(2, "The paragraph after it all.")]
    markdown = f"The first paragraph of all.\n\n{'filler ' * 2000}\n\nThe paragraph after it all."
    segments, mapping = segment_markdown(markdown, blocks)
    assert mapping.unlocated_blocks == 0 and [s.page for s in segments] == [1, 2]


@pytest.mark.parametrize(
    "path",
    [
        *("", "/abs.pdf", "../x.pdf", "a/../b.pdf", "a//b.pdf", "./a.pdf", "a/./b.pdf"),
        *("a\\b.pdf", "C:/x.pdf", "x\0.pdf"),
    ],
)
def test_unsafe_relative_paths_are_rejected(path: str) -> None:
    with pytest.raises(ResultError) as info:
        checked_relative_path(path)
    assert info.value.code == "invalid_path"


# --- with a real job ------------------------------------------------------------------


def _data(output: Path) -> Path:
    """The app data directory of the ``converted`` fixture."""
    return output.parent / "data"


def _raw(output: Path, relative_path: str) -> Path:
    return workspace_for(_data(output), output).raw_dir(relative_path)


@pytest.fixture
def converted(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "University"
    (source / "Math").mkdir(parents=True)
    (source / "Lecture1.pdf").write_bytes(build_pdf([["# Lecture 1", TEXT], ["Second page"]]))
    (source / "Math" / "Calculus.pdf").write_bytes(build_pdf([[TEXT]]))
    (source / "Talk.pptx").write_bytes(
        build_pptx([Slide(title="Overview", body=[TEXT]), Slide(title="End")])
    )
    output = tmp_path / "University_MD"
    manager = EngineManager(
        tmp_path / "data",
        specs={
            "fake": EngineSpec(
                "fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True
            )
        },
    )
    run_job(scan_directory(source, output, ScanOptions()), JobOptions(engine="fake"), manager)
    return source, output


def test_list_results(converted: tuple[Path, Path]) -> None:
    _, output = converted
    results = list_results(_data(output), output)
    assert [r.relative_path for r in results] == [
        "Lecture1.pdf",
        "Math/Calculus.pdf",
        "Talk.pptx",
    ]
    first = results[0]
    assert first.output_relative_path == "Lecture1.md"
    assert first.raw_dir == str(_raw(output, "Lecture1.pdf").resolve())
    assert first.engine_id == "fake"
    assert first.page_count == 2
    assert first.profile == "balanced"
    assert (first.source_format, first.unit) == ("pdf", "page")
    talk = results[2]
    assert (talk.source_format, talk.unit, talk.page_count) == ("pptx", "slide", 2)


def test_list_results_of_an_unconverted_folder(tmp_path: Path) -> None:
    assert list_results(tmp_path / "data", tmp_path) == []
    with pytest.raises(ResultError) as info:
        list_results(tmp_path / "data", tmp_path / "nope")
    assert info.value.code == "output_not_found"


def test_load_result(converted: tuple[Path, Path]) -> None:
    source, output = converted
    detail = load_result(_data(output), output, "Lecture1.pdf")
    raw = (_raw(output, "Lecture1.pdf") / "raw.md").read_text(encoding="utf-8")
    assert _join(detail.segments) == raw
    assert detail.page_mapping.pages_with_content == [1, 2]
    assert detail.export_state is ExportState.SAME
    assert detail.source_state is SourceState.UNCHANGED
    assert detail.source_path == str((source / "Lecture1.pdf").resolve())
    assert source_document(_data(output), output, "Lecture1.pdf") == (
        (source / "Lecture1.pdf").resolve(),
        "application/pdf",
    )


def test_a_presentation_is_served_as_one(converted: tuple[Path, Path]) -> None:
    source, output = converted
    detail = load_result(_data(output), output, "Talk.pptx")
    assert (detail.source_format, detail.unit) == ("pptx", "slide")
    assert detail.source_state is SourceState.UNCHANGED
    path, media_type = source_document(_data(output), output, "Talk.pptx")
    assert path == (source / "Talk.pptx").resolve()
    assert media_type == (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    )


def test_a_word_document_is_served_whole(tmp_path: Path) -> None:
    source = tmp_path / "Reports"
    source.mkdir()
    (source / "Report.DOCX").write_bytes(build_docx([Para(TEXT)]))
    output = tmp_path / "Reports_MD"
    manager = EngineManager(
        tmp_path / "data",
        specs={
            "fake": EngineSpec(
                "fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True
            )
        },
    )
    run_job(scan_directory(source, output, ScanOptions()), JobOptions(engine="fake"), manager)
    detail = load_result(_data(output), output, "Report.DOCX")
    assert (detail.source_format, detail.unit) == ("docx", "document")
    path, media_type = source_document(_data(output), output, "Report.DOCX")
    assert path.read_bytes() == (source / "Report.DOCX").read_bytes()
    assert media_type == ("application/vnd.openxmlformats-officedocument.wordprocessingml.document")


def test_changes_after_conversion_are_reported(converted: tuple[Path, Path]) -> None:
    source, output = converted
    (output / "Lecture1.md").write_text("edited", encoding="utf-8")
    (source / "Lecture1.pdf").write_bytes(build_pdf([["Different"]]))
    detail = load_result(_data(output), output, "Lecture1.pdf")
    assert detail.export_state is ExportState.DIFFERS
    assert detail.source_state is SourceState.MODIFIED

    (output / "Lecture1.md").unlink()
    (source / "Lecture1.pdf").unlink()
    detail = load_result(_data(output), output, "Lecture1.pdf")
    assert detail.export_state is ExportState.MISSING
    assert detail.source_state is SourceState.MISSING
    with pytest.raises(ResultError) as info:
        source_document(_data(output), output, "Lecture1.pdf")
    assert info.value.code == "source_missing"


def test_without_the_job_report_the_source_is_unknown(converted: tuple[Path, Path]) -> None:
    _, output = converted
    for report in workspace_for(_data(output), output).reports_dir.iterdir():
        report.unlink()
    detail = load_result(_data(output), output, "Lecture1.pdf")
    assert detail.source_state is SourceState.UNKNOWN
    assert detail.source_path is None
    with pytest.raises(ResultError) as info:
        source_document(_data(output), output, "Lecture1.pdf")
    assert info.value.code == "source_unknown"


def test_unknown_and_unsafe_results(converted: tuple[Path, Path], tmp_path: Path) -> None:
    _, output = converted
    with pytest.raises(ResultError) as info:
        load_result(_data(output), output, "Nope.pdf")
    assert info.value.code == "result_not_found"

    outside = tmp_path / "elsewhere"
    outside.mkdir()
    os.symlink(outside, _raw(output, "Escape.pdf"))
    with pytest.raises(ResultError) as info:
        load_result(_data(output), output, "Escape.pdf")
    assert info.value.code == "invalid_path"


def test_broken_run_record(converted: tuple[Path, Path]) -> None:
    _, output = converted
    (_raw(output, "Lecture1.pdf") / "run.json").write_text("{", encoding="utf-8")
    assert [r.relative_path for r in list_results(_data(output), output)] == [
        "Math/Calculus.pdf",
        "Talk.pptx",
    ]
    with pytest.raises(ResultError) as info:
        load_result(_data(output), output, "Lecture1.pdf")
    assert info.value.code == "result_invalid"


def test_assets_are_images_inside_the_result(converted: tuple[Path, Path]) -> None:
    _, output = converted
    raw_dir = _raw(output, "Lecture1.pdf")
    (raw_dir / "images").mkdir()
    (raw_dir / "images" / "fig 1.PNG").write_bytes(b"png")
    path, media_type = result_asset(_data(output), output, "Lecture1.pdf", "images/fig 1.PNG")
    assert path == (raw_dir / "images" / "fig 1.PNG").resolve()
    assert media_type == "image/png"

    for asset, code in [
        ("raw.md", "invalid_path"),
        ("../Math/Calculus.pdf/raw.md", "invalid_path"),
        ("images/none.png", "asset_not_found"),
        ("images/drawing.svg", "invalid_path"),
    ]:
        with pytest.raises(ResultError) as info:
            result_asset(_data(output), output, "Lecture1.pdf", asset)
        assert info.value.code == code, asset

    os.symlink(output / "Lecture1.md", raw_dir / "escape.png")
    with pytest.raises(ResultError) as info:
        result_asset(_data(output), output, "Lecture1.pdf", "escape.png")
    assert info.value.code == "invalid_path"


def test_quality_is_listed_and_can_be_checked_again(converted: tuple[Path, Path]) -> None:
    _, output = converted
    first = list_results(_data(output), output)[0]
    assert first.quality is not None
    assert first.quality.checks == {
        "text_coverage": "unverifiable",
        "numbers": "unverifiable",
        "formulas": "pass",
        "tables": "pass",
        "code": "pass",
    }
    detail = load_result(_data(output), output, "Lecture1.pdf")
    assert detail.quality_report is not None
    assert detail.quality_report.summary() == first.quality

    # Converted before quality checks existed: nothing to show until it is checked.
    (_raw(output, "Lecture1.pdf") / "quality.json").unlink()
    assert list_results(_data(output), output)[0].quality is None
    assert load_result(_data(output), output, "Lecture1.pdf").quality_report is None

    report = check_result(_data(output), output, "Lecture1.pdf")
    assert report.status == "unverifiable"  # page 2 has no text layer
    assert load_result(_data(output), output, "Lecture1.pdf").quality_report == report


def test_checking_a_broken_or_unknown_result(converted: tuple[Path, Path]) -> None:
    _, output = converted
    with pytest.raises(ResultError) as info:
        check_result(_data(output), output, "Nope.pdf")
    assert info.value.code == "result_not_found"
    (_raw(output, "Lecture1.pdf") / "document.json").write_text("{", encoding="utf-8")
    with pytest.raises(ResultError) as info:
        check_result(_data(output), output, "Lecture1.pdf")
    assert info.value.code == "result_invalid"
