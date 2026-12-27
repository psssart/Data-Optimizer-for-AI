# ruff: noqa: RUF001
from __future__ import annotations

import pytest

from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.mathml import to_tex


def _math(markup: str) -> webpage.Element:
    root = webpage.parse(f"<p><math>{markup}</math></p>", xml=True)
    return next(e for e in root.elements() if e.tag == "math")


A, B, N2 = "<mi>a</mi>", "<mi>b</mi>", "<mn>2</mn>"


@pytest.mark.parametrize(
    "markup, tex, text",
    [
        (f"<mfrac>{N2}<mn>15</mn></mfrac>{B}", r"\frac{2}{15}b", "2 15 b"),
        (f'<mfrac linethickness="0">{A}{B}</mfrac>', r"{a \atop b}", "a b"),
        ("<msup><mn>10</mn><mn>5</mn></msup><mn>3</mn>", "10^{5}3", "10 5 3"),
        (f"<msup>{A}<mo>′</mo></msup>", r"a^{\prime}", "a ′"),
        (f"<msubsup>{A}<mn>12</mn>{N2}</msubsup>", "a_{12}^{2}", "a 12 2"),
        (f"<msub><mrow>{A}{B}</mrow>{N2}</msub>", "{ab}_{2}", "ab 2"),
        (f"<msqrt>{A}<mo>+</mo>{B}</msqrt>", r"\sqrt{a+b}", "a+b"),
        ("<mroot><mi>x</mi><mn>3</mn></mroot>", r"\sqrt[3]{x}", "x 3"),
        (
            "<munderover><mo>∑</mo><mrow><mi>k</mi><mo>=</mo><mn>1</mn></mrow><mi>m</mi>"
            "</munderover><mi>k</mi>",
            "∑_{k=1}^{m}k",
            "∑ k=1 m k",
        ),
        (f"<munder><mi>lim</mi>{A}</munder>", r"\lim_{a}", "lim a"),
        (f'<mover accent="true">{A}<mo>^</mo></mover>', r"\hat{a}", "a ^"),
        (f"<mover><mrow>{A}{B}</mrow><mo>¯</mo></mover>", r"\overline{ab}", "ab ¯"),
        (f"<mover><mo>=</mo><mtext>def</mtext></mover>{B}", r"\overset{\text{def}}{=}b", "= def b"),
        (f"<munder>{A}{B}</munder>", r"\underset{b}{a}", "a b"),
        ("<mi>sin</mi><mi>x</mi>", r"\sin x", "sin x"),
        ("<mi>RREF</mi><mo>=</mo>", r"\mathrm{RREF}=", "RREF ="),
        ('<mi mathvariant="double-struck">C</mi>', r"\mathbb{C}", "C"),
        ("<mn>1,234.5</mn><mo>−</mo><mi>α</mi>", "1{,}234.5-α", "1,234.5−α"),
        (
            f"<mo>[</mo><mtable><mtr><mtd>{A}</mtd><mtd>{B}</mtd></mtr>"
            "<mtr><mtd><mn>1</mn></mtd><mtd><mn>2</mn></mtd></mtr></mtable><mo>]</mo>",
            r"[\begin{matrix}a & b \\ 1 & 2\end{matrix}]",
            "[ a b 1 2 ]",
        ),
        (f"<mfenced><mn>1</mn>{N2}<mn>3</mn></mfenced>", "(1, 2, 3)", "(1, 2, 3)"),
        (f'<mfenced open="{{" close="" separators=";">{A}{B}</mfenced>', r"\{a; b", "{a; b"),
        (f'{A}<mspace width="1em"/>{B}<mspace width="0.1em"/>{A}', r"a\quad ba", "a ba"),
        (f"{A}<mtext>if $x_1$</mtext>", r"a\text{if \textdollar{}x\_1\textdollar{}}", "a if $x_1$"),
        (f"<mi>f</mi><mo>&#x2061;</mo>{A}<mo>%</mo>", r"fa\%", None),
        (
            f"<mmultiscripts><mi>C</mi>{N2}<none/><mprescripts/>{A}{B}</mmultiscripts>",
            "{}_{a}^{b}C_{2}",
            "C 2 a b",
        ),
        (f'<menclose notation="box">{A}</menclose><mphantom>{B}</mphantom>', r"\boxed{a}", "a"),
        (
            f"<mstyle>{A}</mstyle><semantics>{B}<annotation>no</annotation></semantics>",
            "ab",
            "ab",
        ),
        (
            f'<mtable><mtr><mtd>{A}<mspace width="2em"/></mtd><mtd></mtd><mtd>{B}</mtd>'
            '<mtd><mspace width="2em"/></mtd></mtr></mtable>',
            r"\begin{matrix}a &  & b\end{matrix}",
            "a b",
        ),
        (f"<unknown>{A}</unknown>", "a", "a"),
        (f"<mfrac>{A}</mfrac>", "a", "a"),
        ("<mi> </mi>", None, ""),
    ],
)
def test_formula(markup: str, tex: str | None, text: str | None) -> None:
    math = _math(markup)
    assert to_tex(math) == tex
    if text is not None:
        assert webpage.math_text(math) == text


def test_deep_nesting_does_not_fail() -> None:
    math = webpage.Element("math")
    inner = math
    for _ in range(5000):
        inner.children.append(webpage.Element("msqrt"))
        child = inner.children[0]
        assert isinstance(child, webpage.Element)
        inner = child
    inner.children.append(webpage.Element("mi", children=["x"]))
    assert to_tex(math) is None
    assert webpage.math_text(math) == "x"
