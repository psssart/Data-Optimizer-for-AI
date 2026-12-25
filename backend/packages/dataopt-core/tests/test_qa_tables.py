"""Quality checks: table structure and rows."""

from __future__ import annotations

from dataclasses import replace

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa import CheckResult, CheckStatus, QaInput
from dataopt.core.qa.tables import TableCheck, markdown_tables
from dataopt.engine_sdk import Block, BlockType

INTRO = "Scaling methods by situation."
TABLE = """| Situation | Approach |
| --- | --- |
| Roughly Gaussian | Standardization |
| Bounded range | Min-max scaling |
| A few outliers | Robust scaling |
| Sparse data | Max-abs scaling |"""
PDF = """Scaling methods by situation.
Situation Approach
Roughly Gaussian Standardization
Bounded range Min-max scaling
A few outliers Robust scaling
Sparse data Max-abs scaling"""


def _input(
    markdown: str,
    pages: dict[int, str],
    *,
    blocks: list[Block] | None = None,
    without_text: set[int] | None = None,
) -> QaInput:
    if blocks is None:
        # Map the Markdown to page 1 so the table is compared with that page.
        blocks = [Block(id="b0", type=BlockType.PARAGRAPH, page=1, text=markdown.split("\n")[0])]
    return QaInput(
        markdown=markdown,
        blocks=blocks,
        baseline=pages,
        page_count=max(pages) if pages else 1,
        pages_without_text=frozenset(without_text or ()),
        converted_pages=None,
    )


def _check(data: QaInput) -> CheckResult:
    return TableCheck().run(data)


def test_tables_are_read_from_pipes_and_html_outside_code() -> None:
    markdown = (
        "| a \\| b | c |\n|:--|--:|\n| 1 | 2 |\n\n"
        "```\n| x | y |\n| - | - |\n```\n\n"
        '<table><tr><th colspan="2">h</th></tr><tr><td>p</td><td>q</td></tr></table>'
    )
    tables = markdown_tables(markdown)
    assert [t.kind for t in tables] == ["pipe", "html"]
    assert tables[0].rows == [["a \\| b", "c"], ["1", "2"]]
    assert tables[1].header
    assert tables[1].rows == [["h", "\x00"], ["p", "q"]]
    assert tables[1].ragged_rows == 0


def test_complete_table_passes() -> None:
    result = _check(_input(f"{INTRO}\n\n{TABLE}\n", {1: PDF}))
    assert result.status is CheckStatus.PASS, result.findings
    assert result.findings == []
    assert result.metrics["tables_compared"] == 1
    assert result.summary == "1 table: rows of 1 compared with the PDF text, none missing."


def test_formula_read_as_table() -> None:
    table = "| F = | ∑︂ RSS |\n|---|---|\n| | m \u2212 1 |\n| \\$n\\$ | |"
    result = _check(_input(f"{INTRO}\n\n{table}\n", {1: "F = RSS m \u2212 1 n"}))
    assert result.status is CheckStatus.WARN
    assert [f.code for f in result.findings] == ["table_from_formula"]
    assert result.metrics["tables_misread"] == 1
    assert result.metrics["tables_compared"] == 0
    assert "look like formulas or layouts read as tables (page 1)" in result.summary


def test_empty_table() -> None:
    result = _check(_input("| Begin | End |\n|---|---|\n| | |\n", {1: "Begin End"}))
    assert [f.code for f in result.findings] == ["table_empty"]


def test_sparse_table_is_a_layout() -> None:
    table = "| Begin | | Step | |\n|---|---|---|---|\n| | Fit | | |\n| | | | Stop |\n"
    result = _check(_input(table, {1: "Begin Step Fit Stop"}))
    assert [f.code for f in result.findings] == ["table_sparse"]
    assert result.findings[0].message.startswith("75% of the table's cells are empty")


def test_values_in_an_almost_empty_column() -> None:
    rows = ["| T | T | |", "| T | F | |", "| F | T | - |", "| F | - | F |", "| T | T | |"]
    table = "| P | Q | |\n|---|---|---|\n" + "\n".join(rows)
    pdf = "P Q\nT T\nT F\nF T\nF F\nT T"
    result = _check(_input(table, {1: pdf}))
    assert [f.code for f in result.findings] == ["table_stray_cells"]
    assert "(row 4)" in result.findings[0].message


def test_sheets_are_tables_however_sparse() -> None:
    def sheet(markdown: str, text: str) -> CheckResult:
        return _check(replace(_input(markdown, {1: text}), source=BaselineSource.XLSX_TEXT))

    # One row, mostly empty cells, a dollar sign, a value alone in its column: all normal.
    assert sheet("| Begin | End |\n|---|---|\n| | |\n", "Begin\tEnd").findings == []
    sparse = "| Begin | | Step | |\n|---|---|---|---|\n| | Fit | | |\n| | | | Stop |\n"
    assert sheet(sparse, "Begin\t\tStep\nFit\n\t\t\tStop").findings == []
    money = "| Item | Price |\n|---|---|\n| Lamp | \\$12.50 |\n| Desk | \\$1 |\n"
    assert sheet(money, "Item\tPrice\nLamp\t$12.50\nDesk\t$1").findings == []
    ragged = "| a | b |\n|---|---|\n| 1 | 2 | 3 |\n"
    assert [f.code for f in sheet(ragged, "a\tb\n1\t2\t3").findings] == ["table_malformed"]


def test_sheet_rows_are_compared_without_their_numbers() -> None:
    table = (
        "| Region | Revenue |\n|---|---|\n| North | 569108.1000000001 |\n"
        "| South | 247 |\n| East | 12 |\n"
    )
    text = "Region\tRevenue\nNorth\t569,108.10\nSouth\t247.000\nWest\t3\nEast\t12"
    result = _check(replace(_input(table, {1: text}), source=BaselineSource.XLSX_TEXT))
    assert result.metrics["tables_compared"] == 1
    assert [f.code for f in result.findings] == ["table_rows_missing"]
    assert "West" in result.findings[0].message


def test_ragged_rows_and_repeated_separator() -> None:
    table = TABLE.replace("| Bounded range | Min-max scaling |", "| Bounded range |\n|---|---|")
    result = _check(_input(f"{INTRO}\n\n{table}\n", {1: PDF}))
    assert result.findings[0].code == "table_malformed"
    assert result.findings[0].message == (
        "The table is malformed: 1 row has a different number of cells than the header; "
        "the header separator line is repeated inside the table."
    )


def test_lost_header_and_last_rows_fail_the_page() -> None:
    lines = TABLE.split("\n")
    table = "\n".join([lines[2], lines[1], *lines[3:4]])
    result = _check(_input(f"{INTRO}\n\n{table}\n", {1: PDF}))
    assert result.status is CheckStatus.FAIL
    assert [f.code for f in result.findings] == [
        "table_lines_missing_before",
        "table_lines_missing_after",
    ]
    assert all(f.status is CheckStatus.FAIL for f in result.findings)
    assert result.findings[0].message.endswith("Missing: “Situation Approach”")
    assert result.findings[1].message.startswith("2 lines of PDF text right after the table are")
    assert result.metrics["table_lines_missing"] == 3


def test_lost_inner_row() -> None:
    table = TABLE.replace("| Bounded range | Min-max scaling |\n", "")
    result = _check(_input(f"{INTRO}\n\n{table}\n", {1: PDF}))
    assert result.status is CheckStatus.WARN
    assert [f.code for f in result.findings] == ["table_rows_missing"]
    assert result.findings[0].message.endswith("Missing: “Bounded range Min-max scaling”")


def test_repeated_row_that_lost_a_copy_is_missing() -> None:
    table = "| P | Q | R |\n|---|---|---|\n| T | T | T |\n| T | F | T |\n| T | T | T |"
    pdf = "P Q R\nT T T\nT F T\nT T T\nT T T\nF F F"
    result = _check(_input(table, {1: pdf}))
    assert [f.code for f in result.findings] == ["table_lines_missing_after"]
    assert result.findings[0].message.endswith("Missing: “T T T / F F F”")


def test_dropped_footers_are_not_lost_rows() -> None:
    footer = "Prof. Smith Data Mining 10.09.2026 {} / 9"
    pages = {n: f"Page {n} words.\n{footer.format(n)}" for n in range(1, 4)}
    pages[1] = f"{PDF}\n{footer.format(1)}\nHidden note here"
    blocks = [
        Block(id="b0", type=BlockType.PARAGRAPH, page=1, text=INTRO),
        Block(
            id="b1",
            type=BlockType.PAGE_FOOTER,
            page=1,
            text="Hidden note here",
            metadata={"in_markdown": False},
        ),
        Block(id="b2", type=BlockType.PARAGRAPH, page=2, text="Page 2 words."),
        Block(id="b3", type=BlockType.PARAGRAPH, page=3, text="Page 3 words."),
    ]
    markdown = f"{INTRO}\n\n{TABLE}\n\nPage 2 words.\n\nPage 3 words.\n"
    result = _check(_input(markdown, pages, blocks=blocks))
    assert result.status is CheckStatus.PASS, result.findings


def test_pictures_and_preformatted_tables() -> None:
    picture = "![](images/page_1_table_0.jpg)"
    preformatted = "```\nP Q R\nT T T\nT F T\n```"
    blocks = [
        Block(id="b0", type=BlockType.TABLE, page=1, text=picture),
        Block(id="b1", type=BlockType.TABLE, page=1, text=preformatted),
        Block(
            id="b2",
            type=BlockType.TABLE,
            page=1,
            text=picture,
            metadata={"in_markdown": False},
        ),
    ]
    result = _check(
        _input(f"{picture}\n\n{preformatted}\n", {1: "P Q R\nT T T\nT F T"}, blocks=blocks)
    )
    assert result.status is CheckStatus.WARN
    assert [(f.code, f.status) for f in result.findings] == [
        ("table_picture", CheckStatus.WARN),
        ("table_as_text", CheckStatus.PASS),
    ]
    assert result.findings[0].message.startswith("1 table is a picture")
    assert result.metrics["table_pictures"] == 1
    assert result.metrics["tables_as_text"] == 1
    assert result.metrics["tables_compared"] == 1


def test_page_without_text_layer_is_unverifiable() -> None:
    result = _check(_input(f"{INTRO}\n\n{TABLE}\n", {1: ""}, without_text={1}))
    assert result.status is CheckStatus.UNVERIFIABLE
    assert result.summary == "1 table: none compared with the PDF text."


def test_table_not_in_text_layer_is_a_note() -> None:
    result = _check(_input(f"{INTRO}\n\n{TABLE}\n", {1: "Something else entirely."}))
    assert result.status is CheckStatus.PASS
    assert [(f.code, f.status) for f in result.findings] == [
        ("table_not_in_text_layer", CheckStatus.UNVERIFIABLE)
    ]


def test_findings_are_capped_per_page() -> None:
    empty = "| a | b |\n|---|---|\n| | |"
    markdown = "\n\n".join(empty.replace("a", f"a{i}") for i in range(7))
    result = _check(_input(markdown, {1: "a0 b"}))
    codes = [f.code for f in result.findings]
    assert codes == ["table_empty"] * 5 + ["more_table_findings"]
    assert result.findings[-1].message.startswith("2 more table findings")


def test_no_tables() -> None:
    result = _check(_input("Words only.", {1: "Words only."}))
    assert result.status is CheckStatus.PASS
    assert result.summary == "No tables in the Markdown."


def test_tables_of_a_web_page_are_not_judged_by_their_look() -> None:
    def page(markdown: str, text: str) -> list[str]:
        data = replace(_input(markdown, {1: text}), source=BaselineSource.HTML_TEXT)
        return [f.code for f in _check(data).findings]

    single = "| [in] | format | data format |\n|---|---|---|\n"
    assert page(single, "[in]\tformat\tdata format") == []
    # A cell over two rows is in the page's first row only.
    sparse = (
        "| Key | sign | wrap | derive |\n|---|---|---|---|\n"
        "| RSA one | x | | |\n| RSA two | | | |\n| ECDH | | | x |\n"
    )
    text = "Key\tsign\twrap\tderive\nRSA one\tx\t\t\ntwo\t\t\t\nECDH\t\t\tx"
    assert page(sparse, text) == []
    # One the engine made of something else is still flagged.
    assert page("| Begin | End |\n|---|---|\n| | |\n", "Begin End") == ["table_empty"]


def test_code_in_cells_is_read() -> None:
    [table] = markdown_tables("| `a|b` | [`<x>`](u) |\n|---|---|\n| ``c`` | d \\| e |\n")
    assert table.rows == [["`a|b`", "[`<x>`](u)"], ["``c``", "d \\| e"]]
