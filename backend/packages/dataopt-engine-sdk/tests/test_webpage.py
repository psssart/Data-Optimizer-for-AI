from __future__ import annotations

import pytest

from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.webpage import LeftOut, TextKind


def _read(html: str, *, xml: bool = False) -> list[tuple[str, str]]:
    root = webpage.parse(html, xml=xml)
    webpage.mark_left_out(root)
    return [(block.kind.value, block.text) for block in webpage.read_blocks(root)]


def _text(html: str, *, xml: bool = False) -> str:
    return "\n".join(text for _, text in _read(html, xml=xml))


def _left_out(html: str) -> dict[LeftOut, int]:
    return webpage.mark_left_out(webpage.parse(html))


# --- encoding ---


@pytest.mark.parametrize(
    "data, encoding, certain",
    [
        ("<p>é</p>".encode(), "utf-8", True),
        (b"\xef\xbb\xbf" + "<p>é</p>".encode(), "utf-8", True),
        ("\ufeff<p>é</p>".encode("utf-16-le"), "utf-16-le", True),
        ("<p>é</p>".encode("utf-16-be"), "utf-16-be", True),
        ("<p>é</p>".encode("cp1252"), "cp1252", False),
        ('<meta charset="iso-8859-1"><p>é</p>'.encode("latin-1"), "cp1252", True),
        ("<meta charset=utf-16><p>é</p>".encode(), "utf-8", True),
        ('<meta charset="unicode_escape"><p>é</p>'.encode(), "utf-8", True),
        ('<meta charset="no-such"><p>é</p>'.encode(), "utf-8", True),
        # The declaration is wrong, but the page is valid UTF-8.
        ('<meta charset="shift_jis"><p>é</p>'.encode() + b"\xef\xbc\xa0", "utf-8", True),
    ],
)
def test_decode(data: bytes, encoding: str, certain: bool) -> None:
    decoded = webpage.decode(data)
    assert (decoded.encoding, decoded.certain) == (encoding, certain)
    assert "é" in decoded.text


@pytest.mark.parametrize(
    "declaration",
    [
        '<meta charset="windows-1251">',
        '<meta http-equiv="Content-Type" content="text/html; charset=windows-1251">',
        '<!-- <meta charset="utf-8"> --><meta charset=windows-1251>',
    ],
)
def test_decode_reads_the_declaration(declaration: str) -> None:
    decoded = webpage.decode(f"{declaration}<p>Привет</p>".encode("cp1251"))
    assert decoded.certain and "Привет" in decoded.text


def test_decode_reads_the_xml_declaration() -> None:
    page = '<?xml version="1.0" encoding="windows-1251"?><p>Привет</p>'
    assert "Привет" in webpage.decode(page.encode("cp1251")).text


def test_bytes_that_do_not_fit_the_encoding_are_uncertain() -> None:
    decoded = webpage.decode(b'<meta charset="utf-8"><p>ok \xff</p>')
    assert not decoded.certain and "ok \ufffd" in decoded.text


# --- blocks ---


def test_blocks_in_reading_order() -> None:
    html = """<!DOCTYPE html><html><head><title>Tab</title><style>p{}</style></head><body>
    <h1>Main  <em>title</em></h1>
    <p>One &amp; two<br>three</p>loose
    <ul><li>first<li>second <b>bold</b><ul><li>inner</ul></ul>
    <dl><dt>Term<dd>Meaning</dl>
    <details><summary>More</summary><p>Collapsed</p></details>
    <script>var no = 1</script><noscript>no</noscript><template>no</template></body></html>
    after"""
    assert _read(html) == [
        ("heading", "Main title"),
        ("paragraph", "One & two\nthree"),
        ("paragraph", "loose"),
        ("list_item", "first"),
        ("list_item", "second bold"),
        ("list_item", "inner"),
        ("paragraph", "Term"),
        ("paragraph", "Meaning"),
        ("paragraph", "More"),
        ("paragraph", "Collapsed"),
        ("paragraph", "after"),
    ]


def test_preformatted_text_keeps_its_layout() -> None:
    html = "<pre><code>\ndef f():\n    return <b>1</b>\n\n</code></pre><p>Run <code>f</code></p>"
    root = webpage.parse(html)
    code, prose = webpage.read_blocks(root)
    assert code.kind is TextKind.CODE
    assert code.lines == ["def f():", "    return 1"]
    assert prose.text == "Run f"


def test_code_with_an_element_per_line() -> None:
    assert _read("<pre><div>a = 1</div><div>  b = 2</div></pre>") == [("code", "a = 1\n  b = 2")]


def test_a_data_table_has_a_line_per_row() -> None:
    html = """<table><caption>Sales</caption><thead><tr><th>Year<th>Value</thead>
    <tbody><tr><td rowspan=2>2024</td><td><p>1</p><p>2</p></td></tr>
    <tr hidden><td>no</td></tr><tr><td>3</td></tr></tbody></table>"""
    root = webpage.parse(html)
    webpage.mark_left_out(root)
    caption, table = webpage.read_blocks(root)
    assert caption.text == "Sales"
    assert table.rows == [["Year", "Value"], ["2024", "1 2"], ["3"]]
    assert table.text == "Year\tValue\n2024\t1 2\n3"


def test_cells_without_a_row_get_one() -> None:
    assert _read("<table><td>a<td>b<tr><td>c<td>d</table>") == [("table", "a\tb\nc\td")]


@pytest.mark.parametrize(
    "html",
    [
        "<table role=presentation><tr><td>a</td><td>b</td></tr></table>",
        "<table><tr><td><h2>a</h2></td><td>b</td></tr></table>",
        "<table><tr><td><pre>a</pre></td><td>b</td></tr></table>",
        "<table><tr><td><table><tr><td>a</td></tr></table></td><td>b</td></tr></table>",
    ],
)
def test_a_table_that_arranges_the_page_is_read_as_blocks(html: str) -> None:
    blocks = _read(html)
    assert [text for _, text in blocks] == ["a", "b"]
    assert "table" not in [kind for kind, _ in blocks]


def test_formulas_and_drawings() -> None:
    html = """<p>So <math><semantics><mrow><mi>x</mi> <mo>=</mo> <mn>2</mn></mrow>
    <annotation>x = 2 tex</annotation></semantics></math>.</p>
    <svg><title>no</title><rect/><text>Label</text></svg>"""
    assert _text(html) == "So x=2.\nLabel"


def test_pictures_and_fields_separate_words() -> None:
    assert _text("a<img alt=no>b<button>c</button>d<wbr>e") == "a b c de"


@pytest.mark.parametrize(
    "html",
    [
        # KaTeX
        "<span><span><math><mi>x</mi></math></span><span aria-hidden=true>x</span></span>",
        # MathJax
        "<mjx-container><mjx-math aria-hidden=true>x</mjx-math>"
        "<mjx-assistive-mml><math><mi>x</mi></math></mjx-assistive-mml></mjx-container>",
        # Wikipedia
        "<span><span style='display:none'><math><mi>x</mi></math></span>"
        "<img alt=x aria-hidden=true></span>",
    ],
)
def test_a_formula_saved_twice_is_read_once(html: str) -> None:
    assert _text(html) == "x"
    assert _left_out(html) == {}


def test_form_values_are_not_text() -> None:
    html = "<form><label>Name</label><input value=x><select><option>o</select><button>Go</button>"
    assert _text(html) == "Name Go"


# --- broken markup ---


def test_wrongly_nested_and_unclosed_tags_lose_no_text() -> None:
    assert _text("<div><b>a<p>b</b>c</div>d</div></span>e").split() == ["a", "bc", "de"]
    assert _text("<p>a<div>b</p>c").split() == ["a", "bc"]
    assert _text("<table><tr><td>a</div></td><td>b</table>c").split() == ["a", "b", "c"]
    assert _text("5 < 6 and <3 &unknown; <p").startswith("5 < 6 and <3 &unknown;")


def test_conditional_sections_are_skipped() -> None:
    word = "<p><![if !supportLists]>1.<![endif]>Item</p><!--[if mso]><p>no</p><![endif]--><p>b"
    assert _text(word) == "1.Item\nb"


def test_xhtml_empty_elements_and_cdata() -> None:
    html = '<div hidden=""/><p>a<a id="x"/>b</p><script src="x"/><p><![CDATA[1 < 2]]></p>'
    assert _text(html, xml=True) == "ab\n1 < 2"
    # In HTML the slash means nothing: the hidden element stays open, as in browsers.
    assert _text("<div hidden/><p>a</p>") == ""


def test_very_deep_nesting_keeps_the_text() -> None:
    depth = 20_000
    html = "<div>" * depth + "deep" + "</div>" * depth + "<p>after</p>"
    assert _text(html).split() == ["deep", "after"]


# --- what is not content ---


def test_clutter_is_left_out_and_counted() -> None:
    html = """<header>Site <nav>Menu</nav></header><aside>Side</aside>
    <main><h1>T</h1><nav>Toc</nav><article><header>By me</header><aside>Remark</aside>
    <p>Body</p><footer>Tags</footer></article></main>
    <div role=contentinfo>Foot</div><div class=menu>Kept</div>"""
    root = webpage.parse(html)
    counts = webpage.mark_left_out(root)
    assert counts == {
        # A menu in the page header is counted with the header.
        LeftOut.NAVIGATION: 3,
        LeftOut.SIDEBAR: 4,
        LeftOut.HEADER: 8,
        LeftOut.FOOTER: 4,
    }
    assert [b.text for b in webpage.read_blocks(root)] == [
        "T",
        "By me",
        "Remark",
        "Body",
        "Tags",
        "Kept",
    ]


def test_a_page_header_with_the_title_is_content() -> None:
    html = "<header><nav>Menu</nav><h1>Title</h1><p>Intro</p></header><p>Body</p>"
    assert _text(html) == "Title\nIntro\nBody"
    assert _left_out(html) == {LeftOut.NAVIGATION: 4}
    assert _text("<header><nav><h1>Logo</h1></nav>x</header><p>Body</p>") == "Body"


def test_a_hidden_title_does_not_make_the_header_content() -> None:
    assert _text("<header><h1 hidden>Title</h1>Site</header><p>Body</p>") == "Body"
    assert _text("<header><h1><img alt=Logo></h1>Site</header><p>Body</p>") == "Body"


def test_many_nested_headers_are_read_in_one_pass() -> None:
    # Searching each header for a title would take minutes here.
    assert _text("<header>" * 200_000 + "x") == "x"


def test_a_remark_is_not_a_sidebar() -> None:
    assert _text("<p>a</p><aside role=note>b</aside>") == "a\nb"


def test_a_page_that_is_all_menu_is_content() -> None:
    html = "<nav><a>One</a><p hidden>No</p></nav><footer>Two</footer>"
    assert _text(html) == "One\nTwo"
    assert _left_out(html) == {LeftOut.HIDDEN: 2}


@pytest.mark.parametrize(
    "tag, hidden",
    [
        ("<p hidden>", True),
        ('<p style="color:red; DISPLAY : none !important">', True),
        ('<p style="visibility:hidden">', True),
        ("<dialog>", True),
        ("<dialog open>", False),
        ('<p hidden="until-found">', False),
        ('<p aria-hidden="true">', False),
        ('<p style="display:block">', False),
    ],
)
def test_hidden_text(tag: str, hidden: bool) -> None:
    html = f"{tag}secret</{tag.strip('<>').split()[0]}><p>shown</p>"
    assert _text(html) == ("shown" if hidden else "secret\nshown")
    assert _left_out(html) == ({LeftOut.HIDDEN: 6} if hidden else {})


def test_hidden_text_in_a_menu_counts_as_hidden() -> None:
    assert _left_out("<p>x</p><nav>ab<i hidden>cde</i></nav>") == {
        LeftOut.NAVIGATION: 2,
        LeftOut.HIDDEN: 3,
    }


def test_title_is_the_pages_own() -> None:
    root = webpage.parse("<svg><title>Icon</title></svg><title> The\n page </title>")
    assert webpage.title(root) == "The page"
    assert webpage.title(webpage.parse("<p>x")) is None
