"""Quality checks: formula preservation."""

from __future__ import annotations

from dataopt.core.qa import CheckResult, CheckStatus, QaInput
from dataopt.core.qa.formulas import FormulaCheck
from dataopt.core.qa.latex import math_spans, problems, symbols
from dataopt.engine_sdk import Block, BlockType

# A text layer has a formula's symbols, not its layout: scripts come out of order and
# Computer Modern's summation sign is the letter X.
PDF = "Prove that Xn k=0 (\u22121)k k 2 = (\u22121)n · n(n + 1) 2 for every n ∈ N."
SUM = r"$$\sum _ { k = 0 } ^ n ( - 1 ) ^ k k ^ 2 = ( - 1 ) ^ n \cdot \frac { n ( n + 1 ) } { 2 }$$"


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
    return FormulaCheck().run(data)


def test_symbols_are_what_the_formula_prints() -> None:
    assert symbols(r"\frac{n(n+1)}{2}").printed == ["n", "n", "1", "2"]
    assert symbols(r"\alpha_{i} \leq \log_2 x").printed == ["\u03b1", "i", "l", "o", "g", "2", "x"]
    assert symbols(r"\begin{array}{cc} a & b \end{array}").printed == ["a", "b"]
    assert symbols(r"\textcolor{red}{x} \label{eq1} \mathbb{N}").printed == ["x", "N"]
    assert symbols(r"\sum_i \sqrt{y}").stand_ins["X"] == 1
    assert symbols(r"\sum_i \sqrt{y}").printed == ["i", "y"]


def test_structural_problems() -> None:
    assert problems(r"\left\{ x \right.") == []
    assert problems(r"\begin{matrix} a \\ b \end{matrix}") == []
    assert problems(r"\left( x") == ["1 \\left without \\right"]
    assert problems(r"\left\{ a \right| b \right\}") == ["\\right has no matching \\left"]
    assert problems("a}") == ["a } closes a group that was never opened"]
    assert problems("{x") == ["1 { is never closed"]
    assert problems(r"\begin{a} x \end{b}") == ["\\begin{a} is closed by \\end{b}"]
    assert problems(r"{\left( x}\right)") == [
        "a group closes before its \\left is matched by \\right",
        "\\right has no matching \\left",
    ]
    assert problems("  ") == ["the formula is empty"]


def test_math_in_code_is_not_math() -> None:
    spans = math_spans("Use `$x$` for $y + 1$ and\n```\n$$z$$\n```\n\\[ w \\]")
    assert [s.source for s in spans] == ["$y + 1$", "\\[ w \\]"]
    assert [s.body for s in spans] == ["y + 1", " w "]
    assert spans[1].display


def test_formula_matching_the_text_layer_passes() -> None:
    result = _check(_input(f"Prove that\n\n{SUM}\n\nfor every $n$.", {1: PDF}))
    assert result.status is CheckStatus.PASS, result.findings
    assert result.findings == []
    assert result.metrics["formulas"] == 2
    assert result.metrics["formulas_matched"] == 1
    assert result.metrics["formulas_too_short"] == 1
    assert result.summary == "All 1 compared formulas match the PDF text."


def test_changed_symbol_is_reported() -> None:
    markdown = SUM.replace(r"\sum _ { k = 0 }", r"\sum _ { i = 0 }")
    result = _check(_input(markdown, {1: PDF}))
    assert result.status is CheckStatus.WARN
    assert [f.code for f in result.findings] == ["formula_differs"]
    finding = result.findings[0]
    assert finding.message.startswith(
        "The formula has i, which the PDF text here does not have; the PDF text has k."
    )
    assert finding.excerpt is not None and finding.excerpt.startswith(r"$$\sum _ { i = 0 }")
    assert result.summary == "1 of 1 compared formulas may differ from the PDF text."


def test_formula_goes_to_its_page() -> None:
    changed = SUM.replace("frac { n", "frac { m")
    blocks = [
        Block(id="b0", type=BlockType.PARAGRAPH, page=1, text="Words first."),
        Block(id="b1", type=BlockType.FORMULA, page=2, text=changed),
    ]
    markdown = f"Words first.\n\n{changed}\n"
    result = _check(_input(markdown, {1: "Words first.", 2: PDF}, blocks=blocks))
    assert [(f.code, f.page) for f in result.findings] == [("formula_differs", 2)]
    assert {p.page: p.status for p in result.pages} == {2: CheckStatus.WARN}


def test_latex_errors_are_reported() -> None:
    markdown = r"$$\left\{ m + \frac { n } { 2 } \right| m \in N , n \in Z \right\}$$"
    result = _check(_input(markdown, {1: "{m + n 2 | m ∈ N, n ∈ Z}"}))
    assert [f.code for f in result.findings] == ["formula_syntax"]
    assert result.findings[0].message == (
        "The formula is not valid LaTeX: \\right has no matching \\left."
    )
    assert result.metrics["formulas_with_errors"] == 1
    assert result.status is CheckStatus.WARN


def test_formula_pictures_are_reported_per_page() -> None:
    picture = "![](images/page_0_equation_4.jpg)"
    blocks = [
        Block(id="b0", type=BlockType.FORMULA, page=1, text=picture),
        Block(id="b1", type=BlockType.FORMULA, page=1, text=f"<span></span>{picture}"),
        Block(
            id="b2",
            type=BlockType.FORMULA,
            page=1,
            text=picture,
            metadata={"in_markdown": False},
        ),
    ]
    result = _check(_input(f"{picture}\n\n{picture}\n", {1: "x = 1"}, blocks=blocks))
    assert result.status is CheckStatus.WARN
    assert [(f.code, f.page) for f in result.findings] == [("formula_picture", 1)]
    assert result.findings[0].message.startswith("2 formulas are pictures")
    assert result.metrics["formula_pictures"] == 2
    assert result.summary == "2 formulas are pictures (page 1)."


def test_formula_not_in_the_text_layer_is_unverifiable() -> None:
    markdown = r"$$\alpha \beta \gamma = \delta + 7 \cdot 8$$"
    result = _check(_input(markdown, {1: "A page of plain words."}))
    assert result.status is CheckStatus.PASS
    assert [(f.code, f.status) for f in result.findings] == [
        ("formula_not_in_text_layer", CheckStatus.UNVERIFIABLE)
    ]
    assert result.metrics["formulas_unverified"] == 1


def test_page_without_text_layer_is_unverifiable() -> None:
    blocks = [Block(id="b0", type=BlockType.FORMULA, page=1, text=SUM)]
    result = _check(_input(SUM, {1: ""}, blocks=blocks, without_text={1}))
    assert result.status is CheckStatus.UNVERIFIABLE
    assert result.metrics["formulas_unverified"] == 1
    assert result.summary == (
        "1 formulas, none long enough to compare or with PDF text; 1 could not be compared."
    )


def test_many_broken_formulas_fail_the_page_and_are_capped() -> None:
    broken = "\n\n".join(rf"$$\left( x_{i} + y_{i}$$" for i in range(6))
    result = _check(_input(broken, {1: "x0 + y0"}))
    assert result.status is CheckStatus.FAIL
    codes = [f.code for f in result.findings]
    assert codes == ["formula_syntax"] * 5 + ["more_formula_findings"]
    assert all(f.status is CheckStatus.FAIL for f in result.findings)
    assert result.findings[-1].message.startswith("1 more formula findings")


def test_no_formulas() -> None:
    result = _check(_input("Words only.", {1: "Words only."}))
    assert result.status is CheckStatus.PASS
    assert result.summary == "No formulas in the Markdown."
