"""Quality checks: numeric value preservation."""

from __future__ import annotations

from dataclasses import replace

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa import CheckResult, CheckStatus, QaInput
from dataopt.core.qa.numbers import NumericCheck, markdown_number_text, numbers
from dataopt.engine_sdk import Block, BlockType

PRICES = "The ticket cost 125 euros in 2024 and 140 euros in 2025, a rise of 12 percent."
SAMPLE = "The survey asked 1,250 people; 37.5 percent answered within 48 hours."


def _paragraph(index: int, page: int, text: str) -> Block:
    return Block(id=f"b{index}", type=BlockType.PARAGRAPH, page=page, text=text)


def _input(
    markdown: str,
    pages: dict[int, str],
    *,
    blocks: list[Block] | None = None,
    without_text: set[int] | None = None,
) -> QaInput:
    return QaInput(
        markdown=markdown,
        blocks=blocks or [],
        baseline=pages,
        page_count=max(pages) if pages else 1,
        pages_without_text=frozenset(without_text or ()),
        converted_pages=None,
    )


def _check(data: QaInput) -> CheckResult:
    return NumericCheck().run(data)


def _keys(text: str) -> list[str]:
    return [n.key for n in numbers(text)]


def test_what_counts_as_a_number() -> None:
    assert _keys("On 24.09.2026 we paid 12,345.50 for 3 items, not 1,2 or 7") == [
        "24.09.2026",
        "12345.50",
    ]
    # NFKC: superscript and full-width digits are digits.
    assert _keys(markdown_number_text("x² = 1⁰⁵ and \uff17\uff17")) == ["105", "77"]


def test_markdown_is_read_as_printed() -> None:
    text = markdown_number_text(
        r"[see 42](https://example.org/99) ![x](img/77.png) \#12 &amp; $1 3 + 0 . 5 + 1{,}000$"
    )
    assert _keys(text) == ["42", "12", "13", "0.5", "1000"]
    # An unbraced script is one character: log base 5 of 125, not 5125.
    assert _keys(markdown_number_text(r"$\log _ 5 1 2 5$")) == ["125"]
    joined = markdown_number_text(r"$10^{5}$ and 5<sup>3</sup>", join_scripts=True)
    assert _keys(joined) == ["105", "53"]


def test_all_numbers_found_passes() -> None:
    result = _check(_input(f"# Prices\n\n{PRICES}\n\n{SAMPLE}\n", {1: PRICES, 2: SAMPLE}))
    assert result.status is CheckStatus.PASS
    assert result.findings == []
    assert result.metrics["numbers_total"] == 8 and result.metrics["numbers_missing"] == 0
    assert result.summary == "All 8 numbers in the PDF text found in the Markdown."


def test_missing_number_is_reported_with_page_and_excerpt() -> None:
    markdown = PRICES.replace(" and 140 euros in 2025", "")
    result = _check(_input(markdown, {1: PRICES}, blocks=[_paragraph(0, 1, markdown)]))
    assert result.status is CheckStatus.WARN
    assert [(f.code, f.page, f.status) for f in result.findings] == [
        ("missing_number", 1, CheckStatus.WARN),
        ("missing_number", 1, CheckStatus.WARN),
    ]
    first = result.findings[0]
    assert first.message == "140 was not found in the Markdown."
    assert first.excerpt is not None and "in 2024 and [140] euros in 2025" in first.excerpt
    assert result.metrics["numbers_missing"] == 2
    assert result.summary == "2 of 5 numbers in the PDF text not found in the Markdown."


def test_changed_digit_is_reported_as_possible_misread() -> None:
    markdown = PRICES.replace("140", "149")
    result = _check(_input(markdown, {1: PRICES}, blocks=[_paragraph(0, 1, markdown)]))
    assert [f.code for f in result.findings] == ["number_changed"]
    assert "140 was not found" in result.findings[0].message
    assert "149 here instead" in result.findings[0].message


def test_occurrences_are_counted() -> None:
    pdf = "Rooms 12 and 12 and 12 were booked."
    markdown = "Rooms 12 and 12 were booked."
    result = _check(_input(markdown, {1: pdf}))
    assert result.metrics["numbers_missing"] == 1
    # Reported at the last occurrence.
    assert result.findings[0].excerpt is not None
    assert "12 and 12 and [12] were" in result.findings[0].excerpt


def test_missing_number_goes_to_the_page_that_lost_it() -> None:
    page_two = "Section 12 repeats the 30 rules."
    markdown = f"{PRICES}\n\nSection repeats the 30 rules."
    blocks = [_paragraph(0, 1, PRICES), _paragraph(1, 2, "Section repeats the 30 rules.")]
    result = _check(_input(markdown, {1: PRICES, 2: page_two}, blocks=blocks))
    assert [(f.code, f.page) for f in result.findings] == [("missing_number", 2)]
    assert {p.page: p.status for p in result.pages} == {1: CheckStatus.PASS, 2: CheckStatus.WARN}


def test_many_missing_numbers_fail_the_page_and_are_capped() -> None:
    pdf = "Codes 11 22 33 47 58 61 79 83 and 95."
    result = _check(_input("Codes and more.", {1: pdf}))
    assert result.status is CheckStatus.FAIL
    codes = [f.code for f in result.findings]
    assert codes == ["missing_number"] * 5 + ["more_missing_numbers"]
    assert result.findings[-1].message.startswith("4 more missing numbers")


def test_formats_that_still_match() -> None:
    pdf = "There were 12,345 votes, 10⁵ samples and n = 13 trials."
    markdown = r"There were 12345 votes, $10^{5}$ samples and $n = 1 3$ trials."
    result = _check(_input(markdown, {1: pdf}))
    assert result.status is CheckStatus.PASS, result.findings


def test_hidden_footers_are_excluded_not_missing() -> None:
    footer = "Data Mining 24.09.2026 page 17 of 23"
    blocks = [
        _paragraph(0, 1, PRICES),
        Block(
            id="b1",
            type=BlockType.PAGE_FOOTER,
            page=1,
            text=footer,
            metadata={"in_markdown": False},
        ),
    ]
    result = _check(_input(PRICES, {1: f"{PRICES}\n{footer}"}, blocks=blocks))
    assert result.status is CheckStatus.PASS
    assert result.metrics["numbers_excluded"] == 3
    assert result.metrics["numbers_missing"] == 0


AXIS = "Sales by year -30 -20 -10 0 10 20 30 Revenue grew by 17 percent."


def test_axis_labels_of_a_chart_kept_as_picture_are_a_note() -> None:
    markdown = "Sales by year\n\n![](images/chart.png)\n\nRevenue grew by 17 percent."
    blocks = [
        _paragraph(0, 1, "Sales by year"),
        Block(id="b1", type=BlockType.IMAGE, page=1, text=""),
        _paragraph(2, 1, "Revenue grew by 17 percent."),
    ]
    result = _check(_input(markdown, {1: AXIS}, blocks=blocks))
    assert result.status is CheckStatus.PASS
    assert result.metrics["numbers_in_charts"] == 6 and result.metrics["numbers_missing"] == 0
    assert [(f.code, f.status) for f in result.findings] == [
        ("numbers_in_charts", CheckStatus.PASS)
    ]
    assert result.summary == (
        "All 1 numbers in the PDF text found in the Markdown "
        "(6 more probably in charts kept as pictures)."
    )


def test_axis_labels_in_a_document_without_pages_name_no_page() -> None:
    markdown = "Sales by year\n\n![](images/chart.png)\n\nRevenue grew by 17 percent."
    blocks = [
        _paragraph(0, 1, "Sales by year"),
        Block(id="b1", type=BlockType.IMAGE, page=1, text=""),
        _paragraph(2, 1, "Revenue grew by 17 percent."),
    ]
    data = replace(_input(markdown, {1: AXIS}, blocks=blocks), source=BaselineSource.DOCX_TEXT)
    [note] = _check(data).findings
    assert note.message.startswith("6 numbers on the document are not in the Markdown but ")
    assert "(evenly spaced values) where the engine kept a picture." in note.message


def test_axis_labels_of_a_dropped_chart_stay_missing_as_one_finding() -> None:
    markdown = "Sales by year\n\nRevenue grew by 17 percent."
    result = _check(_input(markdown, {1: AXIS}))
    assert result.status is CheckStatus.FAIL
    assert result.metrics["numbers_missing"] == 6
    assert [f.code for f in result.findings] == ["chart_labels_missing"]
    assert result.findings[0].excerpt is not None
    assert "[30 -20 -10 0 10 20 30]" in result.findings[0].excerpt


def test_numbers_in_a_list_are_not_axis_labels() -> None:
    pdf = "Rooms 12 15 21 40 are free."
    blocks = [Block(id="b0", type=BlockType.IMAGE, page=1, text="")]
    result = _check(_input("Rooms are free.", {1: pdf}, blocks=blocks))
    assert result.metrics["numbers_in_charts"] == 0
    assert result.metrics["numbers_missing"] == 4


def test_stored_values_of_a_workbook_match_by_value() -> None:
    sheet = (
        "Region\tRevenue\tShare\tMean\tCount\n"
        "North\t569,108.10\t(42.50)\t158.571\t247.000\n"
        "Big\t1.23456789012346E+16\t0.10\t158.571\t33"
    )
    markdown = (
        "| Region | Revenue | Share | Mean | Count |\n|---|---|---|---|---|\n"
        "| North | 569108.1000000001 | -42.5 | 158.5714285714286 | 247 |\n"
        "| Big | 1.234567890123457e+16 | 0.1 | 158.57 | 34 |\n"
    )
    data = replace(_input(markdown, {1: sheet}), source=BaselineSource.XLSX_TEXT)
    result = _check(data)
    # 158.57 lost a digit and 34 is another number: both missing, the rest by value.
    assert result.metrics["numbers_by_value"] == 6
    assert result.metrics["numbers_missing"] == 2
    assert [f.code for f in result.findings] == [
        "missing_number",
        "missing_number",
        "numbers_by_value",
    ]
    note = result.findings[-1]
    assert note.status is CheckStatus.PASS
    assert note.message.startswith("6 numbers on sheet 1 are in the Markdown with more digits")
    assert "569108.1000000001 for 569108.10" in note.message
    # Other sources compare digits as they are.
    assert _check(_input(markdown, {1: sheet})).metrics["numbers_missing"] == 8


def test_pages_without_text_layer_are_unverifiable() -> None:
    data = _input(PRICES, {1: PRICES, 2: ""}, without_text={2})
    result = _check(data)
    assert result.status is CheckStatus.UNVERIFIABLE
    assert [f.code for f in result.findings] == ["no_text_layer"]
    assert result.metrics["pages_unverifiable"] == 1
    assert result.summary.endswith("1 page(s) without a text layer not checked.")

    nothing = _check(_input("Scan", {1: ""}, without_text={1}))
    assert nothing.summary == "No page has a text layer to compare numbers with."


def test_no_numbers_at_all() -> None:
    result = _check(_input("Words only.", {1: "Words only, and 1 digit."}))
    assert result.status is CheckStatus.PASS
    assert result.summary == "No numbers of two or more digits in the PDF text."
