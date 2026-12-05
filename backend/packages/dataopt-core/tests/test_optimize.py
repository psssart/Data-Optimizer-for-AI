"""Optimization modes: lossless formatting, verification and the stored result."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.optimize import (
    LOSSLESS_RULES,
    OPTIMIZATION_JSON,
    OPTIMIZED_MARKDOWN,
    Change,
    LosslessFormatter,
    OptimizationMode,
    OptimizeInput,
    OptimizeInputError,
    OptimizeResult,
    VerificationStatus,
    optimize_markdown,
    optimize_raw_dir,
    optimizer,
    read_optimization,
    read_optimized,
    verify,
)
from dataopt.core.optimize.structure import LineKind, analyse, find_inline_spans
from dataopt.core.pipeline import ExistingOutput, FileStatus, JobOptions, run_job
from dataopt.core.results import ExportState, load_result
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.testing import build_pdf
from dataopt.engine_sdk import ConvertOptions
from dataopt.engine_sdk.models import Block, BlockType


def _format(markdown: str) -> tuple[str, list[Change]]:
    text, changes = LosslessFormatter().format(markdown)
    # Every result keeps the content, and formatting it again changes nothing.
    assert verify(markdown, text).status is VerificationStatus.VERIFIED, text
    assert LosslessFormatter().format(text) == (text, []), text
    return text, changes


def _rules(changes: list[Change]) -> list[tuple[str, int]]:
    return [(c.rule, c.line) for c in changes]


# --- rules ----------------------------------------------------------------------------


def test_clean_markdown_is_unchanged() -> None:
    markdown = "# Title\n\nText with  two spaces inside.\n\n- a\n- b\n\n| a | b |\n|---|---|\n"
    assert _format(markdown) == (markdown, [])
    assert _format("") == ("", [])


def test_byte_order_mark_and_line_endings() -> None:
    text, changes = _format("\ufeffa\r\nb\rc\r\n")
    assert text == "a\nb\nc\n"
    assert _rules(changes) == [("byte_order_mark", 1), ("line_endings", 1)]
    assert changes[1].count == 3


def test_trailing_whitespace() -> None:
    text, changes = _format("a \t\n   \nb\t\n")
    assert text == "a\n\nb\n"
    assert _rules(changes) == [("trailing_whitespace", n) for n in (1, 2, 3)]
    assert (changes[0].before, changes[0].after) == ("a \t", "a")
    assert changes[1].message == "Removed 3 whitespace characters from a blank line."


def test_hard_line_break_is_kept() -> None:
    markdown = "first line  \nsecond line  \n\nlast  \n"
    text, changes = _format(markdown)
    # A hard break before a line of the same paragraph renders; at a paragraph end not.
    assert text == "first line  \nsecond line\n\nlast\n"
    assert _rules(changes) == [("trailing_whitespace", 2), ("trailing_whitespace", 4)]


def test_heading_spacing() -> None:
    text, changes = _format("#\tTitle\n\n##   Part \n\n#NotAHeading\n")
    assert text == "# Title\n\n## Part\n\n#NotAHeading\n"
    assert _rules(changes) == [
        ("heading_spacing", 1),
        ("heading_spacing", 3),
        ("trailing_whitespace", 3),
    ]
    # Applied in this order: each change starts from the line the one before left.
    assert changes[2].before == changes[1].after == "## Part "


def test_blank_lines_and_edges() -> None:
    text, changes = _format("\n\n\na\n\n\n\nb\n\n\n")
    assert text == "a\n\nb\n"
    assert _rules(changes) == [
        ("edge_blank_lines", 1),
        ("blank_lines", 6),
        ("edge_blank_lines", 9),
    ]
    assert [c.count for c in changes] == [3, 2, 2]


def test_block_spacing() -> None:
    text, changes = _format("text\n# Heading\nmore\n```\ncode\n```\nafter\n")
    assert text == "text\n\n# Heading\n\nmore\n\n```\ncode\n```\n\nafter\n"
    assert _rules(changes) == [
        ("block_spacing", 2),
        ("block_spacing", 2),
        ("block_spacing", 4),
        ("block_spacing", 6),
    ]
    # Indented headings and fences belong to list items or quotes: left alone.
    nested = "- item\n  # not spaced\n  ```\n  x\n  ```\n  after\n"
    assert _format(nested) == (nested, [])


def test_final_newline() -> None:
    text, changes = _format("a\n\nb")
    assert text == "a\n\nb\n"
    assert _rules(changes) == [("final_newline", 3)]


def test_changes_are_ordered_by_line_and_rule() -> None:
    _, changes = _format("\ufeff#  A  \r\nx\r\n\r\n\r\n")
    assert [c.rule for c in changes] == [
        "byte_order_mark",
        "line_endings",
        "heading_spacing",
        "trailing_whitespace",
        "block_spacing",
        "edge_blank_lines",
    ]
    assert all(c.rule in LOSSLESS_RULES for c in changes)


# --- protected parts ------------------------------------------------------------------


@pytest.mark.parametrize(
    "block",
    [
        "```python\nx = 1   \n\n\n\ny = 2\t\n```",
        "~~~~\n#  not a heading  \n~~~~",
        "$$\na  \\\\  \n\n\nb\n$$",
        "\\[\nx  \n\\]",
        "\\begin{align}\na &= b  \\\\\n\n\nc &= d\n\\end{align}",
        "<pre>\n  keep   \n\n\n  this  \n</pre>",
        "<!--  \n\n\n  comment  \n-->",
        "<div>  \n<p>x</p>  \n</div>",
    ],
)
def test_protected_blocks_are_untouched(block: str) -> None:
    markdown = f"before \n\n\n{block}\n\n\n\nafter \n"
    text, _ = _format(markdown)
    assert f"\n{block}\n" in text
    assert text.startswith("before\n\n") and text.endswith("\n\nafter\n")


def test_unclosed_fence_protects_the_rest() -> None:
    markdown = "a \n```\ncode  \n\n\n\n#  x  \n"
    text, changes = _format(markdown)
    assert text == "a\n\n```\ncode  \n\n\n\n#  x  \n"
    assert _rules(changes) == [("trailing_whitespace", 1), ("block_spacing", 2)]


def test_indented_code_is_untouched() -> None:
    markdown = "text\n\n    code  \n\n\n\n    more\t\n\n\n\nafter \n"
    text, _ = _format(markdown)
    assert text == "text\n\n    code  \n\n\n\n    more\t\n\nafter\n"


def test_inline_spans_across_lines() -> None:
    markdown = "a `code  \nspan` b \nmath $x +  \ny$ end\n"
    text, changes = _format(markdown)
    assert text == "a `code  \nspan` b\nmath $x +  \ny$ end\n"
    assert _rules(changes) == [("trailing_whitespace", 2)]


def test_find_inline_spans() -> None:
    text = r"`a` $b$ $$c$$ \(d\) \$5 and $ 6 ``e`f`` $g"
    assert [text[s:e] for s, e in find_inline_spans(text)] == [
        "`a`",
        "$b$",
        "$$c$$",
        r"\(d\)",
        "``e`f``",
    ]


def test_analyse_kinds() -> None:
    structure = analyse("# H\n\ntext\n```\nc\n```\n$$\nm\n$$\n<div>\nx\n")
    assert structure.kinds == [
        LineKind.HEADING,
        LineKind.BLANK,
        LineKind.TEXT,
        LineKind.CODE,
        LineKind.CODE,
        LineKind.CODE,
        LineKind.MATH,
        LineKind.MATH,
        LineKind.MATH,
        LineKind.HTML,
        LineKind.HTML,
    ]
    assert structure.protected == ["```\nc\n```", "$$\nm\n$$", "<div>\nx"]


# --- verification ---------------------------------------------------------------------


def test_verify() -> None:
    assert verify("a  b\r\n", "a b\n").status is VerificationStatus.VERIFIED
    changed = verify("a b\n", "a c\n")
    assert changed.status is VerificationStatus.FAILED and not changed.content_preserved
    # The same characters, but whitespace inside code moved.
    moved = verify("```\na  b\n```\n", "```\na b\n```\n")
    assert moved.content_preserved and not moved.protected_preserved
    assert moved.status is VerificationStatus.FAILED
    inline = verify("x `a  b` y\n", "x `a b` y\n")
    assert not inline.protected_preserved


class _Breaking:
    """An optimizer with a bug: it changes a word."""

    mode = OptimizationMode.LOSSLESS
    version = 99

    def optimize(self, data: OptimizeInput) -> OptimizeResult:
        return OptimizeResult(data.markdown.replace("text", "test"), [])


def test_unverified_result_is_discarded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(optimizer.OPTIMIZERS, OptimizationMode.LOSSLESS, _Breaking())
    text, record = optimize_markdown(OptimizeInput("some text\n"), OptimizationMode.LOSSLESS)
    assert text is None
    assert record.optimized_sha256 is None and record.optimizer_version == 99
    assert record.verification.status is VerificationStatus.FAILED
    assert record.summary().status is VerificationStatus.FAILED


def test_changes_get_source_pages() -> None:
    markdown = "First page text  \n\n\n\nSecond page text \n"
    blocks = [
        Block(id="b0", type=BlockType.PARAGRAPH, page=1, text="First page text"),
        Block(id="b1", type=BlockType.PARAGRAPH, page=2, text="Second page text"),
    ]
    text, record = optimize_markdown(OptimizeInput(markdown, blocks), OptimizationMode.LOSSLESS)
    assert text == "First page text\n\nSecond page text\n"
    assert [(c.rule, c.line, c.page) for c in record.changes] == [
        ("trailing_whitespace", 1, 1),
        ("blank_lines", 3, 1),
        ("trailing_whitespace", 5, 2),
    ]
    assert record.rules == {"trailing_whitespace": 2, "blank_lines": 2}
    assert record.summary().changes == 4


# --- stored result --------------------------------------------------------------------


def _raw_dir(tmp_path: Path, markdown: str) -> Path:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / "raw.md").write_text(markdown, encoding="utf-8")
    block = {"id": "b0", "type": "paragraph", "page": 1, "text": markdown.strip()}
    (raw_dir / "document.json").write_text(json.dumps({"blocks": [block]}), encoding="utf-8")
    return raw_dir


def test_optimize_raw_dir(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path, "text \n\n\n")
    text, record = optimize_raw_dir(raw_dir, OptimizationMode.LOSSLESS)
    assert text == "text\n" and record is not None
    assert (raw_dir / "raw.md").read_text(encoding="utf-8") == "text \n\n\n"
    assert (raw_dir / OPTIMIZED_MARKDOWN).read_text(encoding="utf-8") == text
    assert read_optimization(raw_dir) == record
    assert read_optimized(raw_dir) == text

    # A changed optimized.md is no longer vouched for.
    (raw_dir / OPTIMIZED_MARKDOWN).write_text("edited\n", encoding="utf-8")
    assert read_optimized(raw_dir) is None

    # Mode none removes an earlier result.
    assert optimize_raw_dir(raw_dir, OptimizationMode.NONE) == (None, None)
    assert not (raw_dir / OPTIMIZED_MARKDOWN).exists()
    assert not (raw_dir / OPTIMIZATION_JSON).exists()
    assert read_optimization(raw_dir) is None and read_optimized(raw_dir) is None

    (raw_dir / "document.json").write_text("{", encoding="utf-8")
    with pytest.raises(OptimizeInputError):
        optimize_raw_dir(raw_dir, OptimizationMode.LOSSLESS)


# --- pipeline -------------------------------------------------------------------------

TEXT = "Some lecture text that is long enough to count as a text layer."


@pytest.fixture
def lectures(tmp_path: Path) -> tuple[Path, Path, EngineManager]:
    source = tmp_path / "Lectures"
    source.mkdir()
    (source / "One.pdf").write_bytes(build_pdf([[TEXT], [TEXT]]))
    manager = EngineManager(
        tmp_path / "data",
        specs={
            "fake": EngineSpec(
                "fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True
            )
        },
    )
    return source, tmp_path / "Lectures_MD", manager


def _options(
    optimization: OptimizationMode, existing: ExistingOutput = ExistingOutput.SKIP
) -> JobOptions:
    return JobOptions(
        engine="fake",
        optimization=optimization,
        existing_output=existing,
        convert=ConvertOptions(engine_options={"untidy": True}),
    )


def test_pipeline_exports_the_optimized_markdown(
    lectures: tuple[Path, Path, EngineManager], tmp_path: Path
) -> None:
    source, output, manager = lectures
    manifest = scan_directory(source, output, ScanOptions())
    report = run_job(manifest, _options(OptimizationMode.LOSSLESS), manager)
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.warnings == []
    assert result.optimization is not None
    assert result.optimization.status is VerificationStatus.VERIFIED
    assert result.optimization.rules["trailing_whitespace"] == 2

    assert result.raw_dir is not None
    raw_dir = Path(result.raw_dir)
    raw = (raw_dir / "raw.md").read_text(encoding="utf-8")
    exported = (output / "One.md").read_text(encoding="utf-8")
    assert raw != exported and " \t\n" in raw
    assert exported == (raw_dir / OPTIMIZED_MARKDOWN).read_text(encoding="utf-8")
    assert exported == f"{TEXT}\n\n{TEXT}\n"

    detail = load_result(tmp_path / "data", output, "One.pdf")
    assert detail.export_state is ExportState.SAME
    assert detail.optimization is not None and detail.optimization_record is not None
    assert detail.optimized_segments is not None
    assert [s.page for s in detail.optimized_segments] == [1, 2]
    assert "".join(s.markdown for s in detail.optimized_segments) == exported
    assert "".join(s.markdown for s in detail.segments) == raw
    assert [c.page for c in detail.optimization_record.changes if c.line == 1] == [1]

    # Converted again without a mode: the raw Markdown is exported, nothing optimized kept.
    run_job(manifest, _options(OptimizationMode.NONE, ExistingOutput.OVERWRITE), manager)
    assert (output / "One.md").read_text(encoding="utf-8") == raw
    detail = load_result(tmp_path / "data", output, "One.pdf")
    assert detail.optimization is None and detail.optimized_segments is None
    assert detail.export_state is ExportState.SAME


def test_pipeline_exports_raw_when_unverified(
    lectures: tuple[Path, Path, EngineManager], monkeypatch: pytest.MonkeyPatch
) -> None:
    source, output, manager = lectures
    monkeypatch.setitem(optimizer.OPTIMIZERS, OptimizationMode.LOSSLESS, _Breaking())
    report = run_job(
        scan_directory(source, output, ScanOptions()),
        _options(OptimizationMode.LOSSLESS),
        manager,
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED
    assert [w.code for w in result.warnings] == ["optimization_unverified"]
    assert result.optimization is not None
    assert result.optimization.status is VerificationStatus.FAILED
    assert result.raw_dir is not None
    raw = (Path(result.raw_dir) / "raw.md").read_text(encoding="utf-8")
    assert (output / "One.md").read_text(encoding="utf-8") == raw
    assert not (Path(result.raw_dir) / OPTIMIZED_MARKDOWN).exists()


def test_pipeline_survives_a_crashing_optimizer(
    lectures: tuple[Path, Path, EngineManager], monkeypatch: pytest.MonkeyPatch
) -> None:
    source, output, manager = lectures

    def broken(raw_dir: Path, mode: OptimizationMode) -> None:
        raise RuntimeError("optimizer is broken")

    monkeypatch.setattr("dataopt.core.pipeline.stages.optimize_raw_dir", broken)
    report = run_job(
        scan_directory(source, output, ScanOptions()),
        _options(OptimizationMode.LOSSLESS),
        manager,
    )
    result = report.files[0]
    assert result.status is FileStatus.CONVERTED and result.optimization is None
    assert [w.code for w in result.warnings] == ["optimization_failed"]
    assert "optimizer is broken" in result.warnings[0].message
    assert (output / "One.md").is_file()
