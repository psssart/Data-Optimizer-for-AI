"""Text and math of Markdown as the checks read them."""

from __future__ import annotations

import pytest

from dataopt.core.qa.coverage import markdown_text
from dataopt.core.qa.latex import math_spans, outside_code
from dataopt.core.qa.markdown import HTML_TAG
from dataopt.core.qa.numbers import markdown_number_text


@pytest.mark.parametrize(
    "markdown, text",
    [
        ("a <b>c</b> `<table>` &lt;", "a  c  <table> <"),
        ("```html\n<td>1</td> &amp; $x $y\n```", "\n<td>1</td> &amp; $x $y\n"),
        ("- ```\n  <a 10>\n  ```\n<i>b</i>", "\n  <a 10>\n\n b "),
        ("``a ` <b>`` <i>", "a ` <b>  "),
    ],
)
def test_code_is_text_as_it_is(markdown: str, text: str) -> None:
    assert markdown_text(markdown) == text


def test_numbers_in_code_are_kept() -> None:
    text = markdown_number_text("`<Response [200]>` <i id=300> `&#127462;`")
    assert "200" in text and "127462" in text and "300" not in text


def test_code_is_hidden_from_the_transform() -> None:
    assert outside_code("a `b` c", str.upper) == "A b C"
    assert outside_code("plain", str.upper) == "PLAIN"


@pytest.mark.parametrize(
    "markdown",
    [
        "[[18]](https://e.org/a) x",
        "[18](https://e.org/Set_(maths)) x",
        '[18](</a b> "Title") x',
        "[\\[18\\]](/a) x",
        "![18](a_(1).png) x",
    ],
)
def test_addresses_are_no_text(markdown: str) -> None:
    text = markdown_text(markdown)
    assert text.endswith(" x") and "e.org" not in text and "maths" not in text and "png" not in text


@pytest.mark.parametrize(
    "markdown, count",
    [
        ("\\[x^2\\]", 1),
        ("so \\[ a_1 + b \\] holds", 1),
        ("&lt;string\\[\\]&gt;](u) and string\\[\\]", 0),
        ("text\\[18\\] and \\[18\\]", 0),
        ("f(a\\[, b\\])", 0),
    ],
)
def test_escaped_brackets_are_not_math(markdown: str, count: int) -> None:
    assert len(math_spans(markdown)) == count


def test_a_number_or_symbol_in_angle_brackets_is_no_tag() -> None:
    tags = "<br><br/></b><!-- x --><https://e.org>"
    tags += "<td colspan=2 class=\"a > b\" id='1' hidden>"
    text = " <1776> <31F7, 309A> <LETTER KA, COMBINING> 1 < 2 > 1"
    assert HTML_TAG.sub("", tags + text) == text
