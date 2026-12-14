"""Quality checks: the framework and the text-coverage check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dataopt.core.qa import (
    QUALITY_JSON,
    CheckResult,
    CheckStatus,
    QaInput,
    QaInputError,
    check_raw_dir,
    load_input,
    read_report,
    run_checks,
)
from dataopt.core.qa.coverage import TextCoverageCheck, baseline_words, markdown_text
from dataopt.core.qa.framework import page_list_text
from dataopt.engine_sdk import Block, BlockType

INTRO = (
    "The Euclidean algorithm computes the greatest common divisor of two positive "
    "integers by repeated division with remainder until the remainder becomes zero."
)
PROOF = (
    "Suppose that every common divisor of both numbers also divides their difference, "
    "then the invariant holds after each step and the algorithm terminates correctly."
)
EXAMPLE = (
    "Consider twelve and eighteen: dividing eighteen by twelve leaves six, dividing "
    "twelve by six leaves nothing, therefore the answer is six."
)


def _input(
    markdown: str,
    pages: dict[int, str],
    *,
    blocks: list[Block] | None = None,
    without_text: set[int] | None = None,
    converted: set[int] | None = None,
) -> QaInput:
    return QaInput(
        markdown=markdown,
        blocks=blocks or [],
        baseline=pages,
        page_count=max(pages) if pages else 1,
        pages_without_text=frozenset(without_text or ()),
        converted_pages=frozenset(converted) if converted is not None else None,
    )


def _coverage(data: QaInput) -> CheckResult:
    return TextCoverageCheck().run(data)


def test_everything_found_passes() -> None:
    result = _coverage(_input(f"# Euclid\n\n{INTRO}\n\n{PROOF}\n", {1: f"{INTRO}\n{PROOF}"}))
    assert result.status is CheckStatus.PASS
    assert result.metrics["coverage"] == 1.0 and result.metrics["words_missing"] == 0
    assert result.findings == []
    assert result.summary.startswith("100.0% of the PDF text found")


def test_missing_paragraph_is_reported_with_page_and_excerpt() -> None:
    data = _input(f"{INTRO}\n\n{EXAMPLE}\n", {1: INTRO, 2: f"{PROOF}\n{EXAMPLE}"})
    result = _coverage(data)
    assert result.status is CheckStatus.FAIL
    statuses = {p.page: p.status for p in result.pages}
    assert statuses == {1: CheckStatus.PASS, 2: CheckStatus.FAIL}
    codes = [(f.code, f.page) for f in result.findings]
    assert codes == [("low_page_coverage", 2), ("missing_passage", 2)]
    passage = result.findings[1]
    assert passage.excerpt is not None
    assert passage.excerpt.startswith("Suppose that every common divisor")
    assert passage.excerpt.endswith("terminates correctly")
    assert 0 < result.metrics["coverage"] < 1


def test_a_few_missing_words_warn() -> None:
    sentence = "the remainder becomes zero."
    markdown = INTRO.replace(sentence, "") + "\n\n" + PROOF
    result = _coverage(_input(markdown, {1: f"{INTRO}\n{PROOF}"}))
    assert result.status is CheckStatus.WARN
    assert result.metrics["words_missing"] == 4  # "the remainder becomes zero"
    assert [f.code for f in result.findings] == ["low_page_coverage"]


def test_layout_and_markdown_syntax_do_not_count() -> None:
    # Hard line breaks, hyphenation at line ends, soft hyphens (PDFium: U+FFFE),
    # ligatures and letter case in the text layer ...
    baseline = (
        "THE EUCLIDEAN algorithm computes the great-\nest common divisor of two posi￾"
        "tive\nintegers by repeated division with remainder until the remainder becomes "
        "zero. See the ﬁgure online."
    )
    # ... and emphasis, links, images, HTML and escapes in the Markdown.
    markdown = (
        "**The *Euclidean* algorithm** computes the greatest common divisor of two "
        "positive integers by repeated division with remainder until the remainder "
        "becomes zero. ![a figure](images/fig.png) See the "
        '<span class="x">figure</span> [online](https://example.org).'
    )
    result = _coverage(_input(markdown, {1: baseline}))
    assert result.metrics["words_missing"] == 0, result.findings
    assert result.status is CheckStatus.PASS


def test_formula_words_are_matched_and_notation_ignored() -> None:
    baseline = "gcd(13a + 8b, 5a + 3b) = gcd(a, b) for every a, b ∈ Z+ holds always"
    markdown = (
        "$$\n\\operatorname* { g c d } ( 1 3 a + 8 b , 5 a + 3 b ) = "
        "\\operatorname* { g c d } ( a , b ) { \\mathrm { ~ f o r ~ e v e r y ~ } } "
        "a , b \\in \\mathbb { Z } ^ { + }\n$$\n\nholds always"
    )
    text = markdown_text("$\\gcd(a, b) \\cdot \\frac{x}{y} \\text{ i f }$")
    assert [w for w in text.replace("|", " ").split() if w.isalpha()] == ["gcd", "if"]
    result = _coverage(_input(markdown, {1: baseline}))
    assert result.metrics["words_missing"] == 0, result.findings


def test_reordered_columns_are_found() -> None:
    result = _coverage(_input(f"{PROOF}\n\n{INTRO}\n", {1: f"{INTRO}\n{PROOF}"}))
    assert result.status is CheckStatus.PASS


def test_scattered_words_are_not_enough() -> None:
    """Every word occurs somewhere, but not as the text says: not found."""
    words = PROOF.split()
    shuffled = " ".join(words[::-1])
    result = _coverage(_input(shuffled, {1: PROOF}))
    assert result.status is CheckStatus.FAIL


def test_hidden_blocks_are_excluded_not_missing() -> None:
    header = "Introduction to discrete mathematics lecture notes autumn semester"
    blocks = [
        Block(
            id="b0",
            type=BlockType.PAGE_HEADER,
            page=1,
            text=header,
            metadata={"in_markdown": False},
        ),
        Block(id="b1", type=BlockType.PARAGRAPH, page=1, text=INTRO),
    ]
    result = _coverage(_input(INTRO, {1: f"{header}\n{INTRO}"}, blocks=blocks))
    assert result.status is CheckStatus.PASS
    assert result.metrics["words_excluded"] == len(baseline_words(header)[1])
    assert result.metrics["words_missing"] == 0


def test_pages_without_text_layer_are_unverifiable() -> None:
    data = _input(INTRO, {1: INTRO, 2: "", 3: "", 4: ""}, without_text={2, 3, 4})
    result = _coverage(data)
    assert result.status is CheckStatus.UNVERIFIABLE
    assert result.metrics["pages_checked"] == 1 and result.metrics["pages_unverifiable"] == 3
    assert result.findings[0].code == "no_text_layer"
    assert "Pages 2-4 have no text layer" in result.findings[0].message
    assert "3 page(s) without a text layer not checked" in result.summary


def test_scanned_document_is_unverifiable() -> None:
    result = _coverage(_input("Some OCR text", {1: ""}, without_text={1}))
    assert result.status is CheckStatus.UNVERIFIABLE
    assert result.summary == "No page has a text layer to compare with."


def test_missing_baseline_is_unverifiable() -> None:
    data = QaInput(markdown=INTRO, blocks=[], baseline={}, page_count=2)
    result = _coverage(data)
    assert result.status is CheckStatus.UNVERIFIABLE
    assert "was not stored" in result.findings[0].message


def test_only_converted_pages_are_checked() -> None:
    data = _input(INTRO, {1: INTRO, 2: PROOF}, converted={1})
    result = _coverage(data)
    assert result.status is CheckStatus.PASS
    assert [p.page for p in result.pages] == [1]


def test_findings_are_capped() -> None:
    pages = {n: f"{PROOF} {n}\n" for n in range(1, 131)}
    result = _coverage(_input("Nothing of it.", pages))
    assert result.status is CheckStatus.FAIL
    assert len(result.findings) == 100
    assert result.findings_truncated == 160


# --- framework -------------------------------------------------------------------------


class _Crashing:
    id = "crashing"
    title = "Crashing"

    def run(self, data: QaInput) -> CheckResult:
        raise ValueError("boom")


def test_crashing_check_is_unverifiable_and_others_still_run() -> None:
    report = run_checks(_input(INTRO, {1: INTRO}), [_Crashing(), TextCoverageCheck()])
    crashed, coverage = report.checks
    assert crashed.status is CheckStatus.UNVERIFIABLE
    assert crashed.findings[0].code == "check_crashed" and "boom" in crashed.findings[0].message
    assert coverage.status is CheckStatus.PASS
    assert report.status is CheckStatus.UNVERIFIABLE
    assert report.summary().checks == {"crashing": "unverifiable", "text_coverage": "pass"}


def _write_raw(raw: Path, markdown: str, pages: list[str], **run: object) -> None:
    raw.mkdir(parents=True)
    (raw / "raw.md").write_text(markdown, encoding="utf-8")
    blocks = [{"id": "b0", "type": "paragraph", "page": 1, "text": markdown}]
    (raw / "document.json").write_text(json.dumps({"blocks": blocks}), encoding="utf-8")
    baseline = {
        "source": "pdf_text_layer",
        "pages": [{"number": i + 1, "text": t, "monospace": []} for i, t in enumerate(pages)],
    }
    (raw / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    record = {"page_count": len(pages), "pages_without_text": [], **run}
    (raw / "run.json").write_text(json.dumps(record), encoding="utf-8")


def test_check_raw_dir_writes_a_reproducible_report(tmp_path: Path) -> None:
    raw = tmp_path / "raw" / "a.pdf"
    _write_raw(
        raw,
        INTRO,
        [INTRO, PROOF],
        pages_without_text=[],
        options={"convert": {"pages": {"first": 1, "last": 1}}},
    )
    report = check_raw_dir(raw)
    assert report.status is CheckStatus.PASS
    assert [p.page for p in report.checks[0].pages] == [1]
    stored = read_report(raw)
    assert stored == report
    again = check_raw_dir(raw)
    assert again.model_dump(exclude={"checked_at"}) == report.model_dump(exclude={"checked_at"})


def test_unreadable_raw_dir(tmp_path: Path) -> None:
    with pytest.raises(QaInputError):
        load_input(tmp_path / "missing")
    raw = tmp_path / "bad"
    _write_raw(raw, INTRO, [INTRO])
    (raw / "run.json").write_text("{}", encoding="utf-8")
    with pytest.raises(QaInputError, match="malformed"):
        load_input(raw)
    assert read_report(raw) is None
    (raw / QUALITY_JSON).write_text("not json", encoding="utf-8")
    assert read_report(raw) is None


def test_missing_baseline_file_is_tolerated(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    _write_raw(raw, INTRO, [INTRO])
    (raw / "baseline.json").unlink()
    assert check_raw_dir(raw).status is CheckStatus.UNVERIFIABLE


@pytest.mark.parametrize(
    "pages, unit, expected",
    [
        ([3], "page", "Page 3"),
        ([2, 3, 4, 7], "page", "Pages 2-4, 7"),
        ([1, 2], "slide", "Slides 1-2"),
        ([1], "document", "The document"),
    ],
)
def test_page_list_text(pages: list[int], unit: str, expected: str) -> None:
    assert page_list_text(pages, unit) == expected
