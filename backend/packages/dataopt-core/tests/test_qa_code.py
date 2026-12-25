"""Quality checks: code listings."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dataopt.core.inspection import BaselineSource
from dataopt.core.qa import CheckResult, CheckStatus, QaInput
from dataopt.core.qa.code import CodeCheck
from dataopt.core.qa.framework import load_input
from dataopt.core.testing import Code
from dataopt.engine_sdk import Block, BlockType

INTRO = "The function below sorts records by key."
PYTHON = [
    'def sort_records(records, key="age"):',
    "    result = sorted(records, key=lambda r: r[key])",
    "    for record in result:",
    "        print(record[key])",
    "    return result",
]
OUTRO = "It returns the sorted list."
PDF: list[str | Code] = [INTRO, *(Code(line) for line in PYTHON), OUTRO]


def _fence(lines: list[str], language: str = "python") -> str:
    return f"```{language}\n" + "\n".join(lines) + "\n```"


def _input(
    markdown: str,
    pages: dict[int, list[str | Code]],
    *,
    blocks: list[Block] | None = None,
    monospace: bool = True,
) -> QaInput:
    """``pages`` as ``build_pdf`` takes them: Courier lines become monospace lines at
    72 pt plus 6 pt per leading space."""
    baseline = {
        n: "\n".join((x.text if isinstance(x, Code) else x).strip() for x in lines)
        for n, lines in pages.items()
    }
    mono = {
        n: {
            i: (72.0 + 6 * (len(x.text) - len(x.text.lstrip())), 6.0)
            for i, x in enumerate(lines)
            if isinstance(x, Code)
        }
        for n, lines in pages.items()
    }
    if blocks is None:
        blocks = [Block(id="b0", type=BlockType.PARAGRAPH, page=1, text=markdown.split("\n")[0])]
    return QaInput(
        markdown=markdown,
        blocks=blocks,
        baseline=baseline,
        page_count=max(pages),
        monospace=mono if monospace else None,
    )


def _check(data: QaInput) -> CheckResult:
    return CodeCheck().run(data)


def _codes(result: CheckResult) -> list[str]:
    return [f.code for f in result.findings]


def test_fenced_listing_with_its_indentation_passes() -> None:
    result = _check(_input(f"{INTRO}\n\n{_fence(PYTHON)}\n\n{OUTRO}\n", {1: PDF}))
    assert result.status is CheckStatus.PASS, result.findings
    assert result.summary == "1 code listing in the PDF (5 lines): 1 in code blocks."
    assert result.metrics["code_listings_fenced"] == 1
    assert result.metrics["markdown_code_blocks"] == 1


def test_tabs_and_a_different_indent_width_are_the_same_indentation() -> None:
    lines = [line.replace("    ", "\t") for line in PYTHON]
    assert _check(_input(_fence(lines), {1: PDF})).status is CheckStatus.PASS
    lines = [line.replace("    ", "  ") for line in PYTHON]
    assert _check(_input(_fence(lines), {1: PDF})).status is CheckStatus.PASS


def test_lost_indentation() -> None:
    result = _check(_input(_fence([line.strip() for line in PYTHON]), {1: PDF}))
    assert result.status is CheckStatus.WARN
    assert _codes(result) == ["code_indentation_lost"]
    assert "are indented by up to 8 characters, in the Markdown not at all" in (
        result.findings[0].message
    )
    assert result.summary.endswith("Indentation wrong in 1 listing.")


def test_different_indentation() -> None:
    lines = [*PYTHON[:3], "    print(record[key])", PYTHON[4]]
    result = _check(_input(_fence(lines), {1: PDF}))
    assert _codes(result) == ["code_indentation_differs"]
    assert result.findings[0].message.endswith(
        "“print(record[key])” is indented by 8 characters there, by 4 in the Markdown."
    )


def test_changed_and_missing_lines_in_a_code_block() -> None:
    lines = [PYTHON[0].replace(":", ""), *PYTHON[1:3], PYTHON[4]]
    result = _check(_input(_fence(lines), {1: PDF}))
    assert result.status is CheckStatus.WARN
    assert _codes(result) == ["code_differs", "code_differs"]
    assert result.findings[0].message == (
        'This line of code differs from the PDF: “def sort_records(records, key="age"):” is '
        '“def sort_records(records, key="age")” in the Markdown.'
    )
    assert result.findings[1].message == (
        "This line of code is missing from the Markdown: “print(record[key])”."
    )
    assert result.metrics["code_lines_differing"] == 2


def test_lines_joined_inside_a_code_block() -> None:
    lines = [PYTHON[0], "    " + " ".join(x.strip() for x in PYTHON[1:3]), *PYTHON[3:]]
    result = _check(_input(_fence(lines), {1: PDF}))
    assert _codes(result) == ["code_lines_joined"]
    assert "1 line of the PDF is joined to the line before" in result.findings[0].message


def test_code_as_ordinary_text_with_escapes_and_a_lost_brace() -> None:
    c = ["int main(void) {", "    int n_items = 2 * 3;", "    return n_items;", "}"]
    markdown = "Intro.\n\nint main(void) { int n\\_items = 2 \\* 3; return n\\_items;\n\nAfter.\n"
    result = _check(_input(markdown, {1: ["Intro.", *(Code(x) for x in c), "After."]}))
    assert result.status is CheckStatus.WARN
    assert _codes(result) == ["code_not_fenced", "code_differs"]
    assert result.findings[0].message.endswith(
        "is ordinary text in the Markdown, not a code block; 2 lines are joined to the line "
        "before, so the line breaks are lost."
    )
    assert result.findings[1].message == "This line of code is missing from the Markdown: “}”."
    assert result.summary == (
        "1 code listing in the PDF (4 lines): 0 in code blocks, 1 as ordinary text. "
        "1 line differs; 2 lines joined to the line before."
    )


def test_code_in_separate_paragraphs_is_not_fenced() -> None:
    sql = ["SELECT dept, COUNT(*)", "FROM employees", "GROUP BY dept;"]
    markdown = "\n\n".join(sql)
    result = _check(_input(markdown, {1: [Code(x) for x in sql]}))
    assert _codes(result) == ["code_not_fenced"]
    assert result.findings[0].message.endswith(
        "is ordinary text in the Markdown, not a code block."
    )


def test_missing_listing_fails_the_page() -> None:
    result = _check(_input(f"{INTRO}\n\n{OUTRO}\n", {1: PDF}))
    assert result.status is CheckStatus.FAIL
    assert [(f.code, f.status) for f in result.findings] == [("code_missing", CheckStatus.FAIL)]
    assert result.summary.endswith("0 in code blocks, 1 missing. Page 1 lost much of their code.")
    assert result.pages[0].metrics == {"code_listings": 1, "code_lines_lost": 5}


def test_listing_the_engine_hid() -> None:
    hidden = Block(
        id="b1",
        type=BlockType.PAGE_FOOTER,
        page=1,
        text="\n".join(PYTHON),
        metadata={"in_markdown": False},
    )
    blocks = [Block(id="b0", type=BlockType.PARAGRAPH, page=1, text=INTRO), hidden]
    result = _check(_input(f"{INTRO}\n\n{OUTRO}\n", {1: PDF}, blocks=blocks))
    assert _codes(result) == ["code_hidden"]


def test_single_monospace_lines() -> None:
    pages: dict[int, list[str | Code]] = {
        1: ["See", Code("setup.py"), "and run", Code("pip install -r requirements.txt && make")]
    }
    # A file name alone is no listing; a long command is, and inline code is enough for it.
    markdown = "See `setup.py` and run `pip install -r requirements.txt && make`."
    result = _check(_input(markdown, pages))
    assert result.status is CheckStatus.PASS
    assert result.metrics["code_listings"] == 1
    markdown = "See setup.py and run pip install -r requirements.txt && make."
    assert _codes(_check(_input(markdown, pages))) == ["code_not_fenced"]


def test_running_monospace_footer_is_not_code() -> None:
    pages: dict[int, list[str | Code]] = {
        n: [f"Words on page {n}.", Code(f"report.txt | build 42 | page {n}")] for n in range(1, 4)
    }
    result = _check(_input("Words on page 1.", pages))
    assert result.metrics["code_listings"] == 0
    result = _check(_input("Words on page 1.", {1: pages[1]}))
    assert result.metrics["code_listings"] == 1


def test_without_font_information_the_check_cannot_run() -> None:
    result = _check(_input(_fence(PYTHON), {1: PDF}, monospace=False))
    assert result.status is CheckStatus.UNVERIFIABLE
    assert "Convert the file again" in result.summary


def test_a_workbook_has_no_code_to_compare() -> None:
    data = replace(
        _input(_fence(PYTHON), {1: PDF}, monospace=False), source=BaselineSource.XLSX_TEXT
    )
    result = _check(data)
    assert result.status is CheckStatus.PASS
    assert "cells record no fonts" in result.summary


def test_no_code() -> None:
    result = _check(_input("Words only.", {1: ["Words only."]}))
    assert result.status is CheckStatus.PASS
    assert result.summary == "No code in the PDF or the Markdown."
    result = _check(_input(_fence(["x = 1"]), {1: ["x = 1"]}))
    assert result.status is CheckStatus.PASS
    assert result.summary == (
        "No code in the PDF text (set in a monospace font); 1 code block in the "
        "Markdown not compared."
    )


def test_monospace_lines_are_loaded_from_the_baseline(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "raw.md").write_text("x", encoding="utf-8")
    (raw / "document.json").write_text(json.dumps({"blocks": []}), encoding="utf-8")
    (raw / "run.json").write_text(json.dumps({"page_count": 1}), encoding="utf-8")
    page = {"number": 1, "text": "a\nb", "monospace": [{"line": 1, "x": 78.0, "advance": 6.0}]}
    (raw / "baseline.json").write_text(json.dumps({"pages": [page]}), encoding="utf-8")
    assert load_input(raw).monospace == {1: {1: (78.0, 6.0)}}
    del page["monospace"]
    (raw / "baseline.json").write_text(json.dumps({"pages": [page]}), encoding="utf-8")
    assert load_input(raw).monospace is None


def _listings(markdown: str, listings: list[list[str]]) -> CheckResult:
    """An HTML page of these ``<pre>`` listings and nothing between them."""
    lines = [line for listing in listings for line in listing]
    starts, position = set(), 0
    for listing in listings:
        starts.add(position)
        position += len(listing)
    data = QaInput(
        markdown=markdown,
        blocks=[],
        baseline={1: "\n".join(lines)},
        page_count=1,
        source=BaselineSource.HTML_TEXT,
        monospace={1: {i: (float(len(x) - len(x.lstrip())), 1.0) for i, x in enumerate(lines)}},
        listing_starts={1: frozenset(starts)},
    )
    return CodeCheck().run(data)


def test_neighbouring_listings_of_a_page_are_compared_apart() -> None:
    first, second = ["run(first)", "  step(one)"], ["run(second)", "  step(two)"]
    markdown = f"{_fence(first)}\n\n{_fence(second)}\n"
    result = _listings(markdown, [first, second])
    assert result.status is CheckStatus.PASS, result.findings
    assert result.summary.startswith("2 code listings")
    lost = _listings(_fence(first), [first, second])
    assert [f.code for f in lost.findings] == ["code_missing"]


def test_line_numbers_beside_a_listing_are_not_code() -> None:
    code = ["run(first)", "  step(one)"]
    assert _listings(_fence(code), [["1", "2"], code]).status is CheckStatus.PASS


def test_a_listing_that_is_part_of_a_longer_one() -> None:
    short = ["table {", "  border: 2px;"]
    long = ["table {", "  color: red;", "  border: 2px;", "}"]
    result = _listings(f"{_fence(long)}\n\n{_fence(short)}\n", [long, short])
    assert result.status is CheckStatus.PASS, result.findings


def test_code_blocks_that_start_a_list_item() -> None:
    code = ["run(first)", "  step(one)"]
    markdown = "1. ```sh\n   run(first)\n     step(one)\n   ```\n"
    assert _listings(markdown, [code]).status is CheckStatus.PASS
