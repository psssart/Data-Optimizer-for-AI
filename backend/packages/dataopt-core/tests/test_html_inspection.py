from __future__ import annotations

from pathlib import Path

import pytest

from dataopt.core import html_inspection
from dataopt.core.html_inspection import inspect_html
from dataopt.core.inspection import (
    BaselineSource,
    HtmlInfo,
    InspectionResult,
    InspectionStatus,
    TextLayer,
)

LONG = "Enough words to be a page that no script has to build. " * 5


def _inspect(
    tmp_path: Path, html: str | bytes, name: str = "page.html", *, extract_text: bool = True
) -> InspectionResult:
    path = tmp_path / name
    path.write_bytes(html.encode() if isinstance(html, str) else html)
    return inspect_html(path, extract_text=extract_text)


def _info(result: InspectionResult) -> HtmlInfo:
    assert result.properties.html is not None
    return result.properties.html


def test_page_is_one_unit_with_exact_text(tmp_path: Path) -> None:
    html = """<html><head><title>My page</title><meta name="Author" content="Ann">
    <meta name="description" content="About"></head><body><h1>Head</h1><p>Text here.</p>
    <table><tr><td>a</td><td>1</td></tr></table></body></html>"""
    result = _inspect(tmp_path, html)
    props = result.properties
    assert props.status is InspectionStatus.OK
    assert (props.page_count, props.text_layer) == (1, TextLayer.FULL)
    assert props.metadata == {"Title": "My page", "Author": "Ann", "Subject": "About"}
    assert props.size_bytes == len(html.encode()) and props.sha256
    assert _info(result) == HtmlInfo(encoding="utf-8")
    assert result.baseline_source is BaselineSource.HTML_TEXT
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "Head\nText here.\na\t1"
    assert props.pages[0].char_count == 15


def test_readings_are_put_in_brackets(tmp_path: Path) -> None:
    result = _inspect(tmp_path, "<p><ruby>山<rt>やま</ruby>を</p>")
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == "山(やま)を"


def test_listings_are_monospace_with_their_indentation(tmp_path: Path) -> None:
    html = "<p>Use <code>x</code> so:</p><pre>if x:\n    y()</pre><p><code>npm i</code></p>"
    result = _inspect(tmp_path, html)
    assert result.baseline_text is not None
    assert [(m.line, m.x) for m in result.baseline_text[0].monospace or []] == [
        (1, 0.0),
        (2, 4.0),
    ]


def test_each_listing_has_its_start(tmp_path: Path) -> None:
    result = _inspect(tmp_path, "<pre>a\nb</pre><pre>c</pre><p>d</p>")
    assert result.baseline_text is not None
    lines = result.baseline_text[0].monospace or []
    assert [(m.line, m.starts) for m in lines] == [(0, True), (1, False), (2, True)]


def test_left_out_text_is_counted(tmp_path: Path) -> None:
    html = f"<nav>Menu</nav><p>{LONG}</p><p hidden>secret</p><footer>End</footer>"
    result = _inspect(tmp_path, html)
    info = _info(result)
    assert info.left_out_chars == {"navigation": 4, "footer": 3}
    assert info.hidden_chars == 6
    assert result.baseline_text is not None
    assert result.baseline_text[0].text == LONG.strip()


@pytest.mark.parametrize(
    "html, built",
    [
        ('<div id="root"></div><script src="app.js"></script>', True),
        ('<p>Loading</p><script type="module">run()</script>', True),
        ('<p>Short</p><script type="application/ld+json">{}</script>', False),
        ("<p>Short</p>", False),
        (f"<p>{LONG}</p><script>track()</script>", False),
    ],
)
def test_page_a_script_may_build(tmp_path: Path, html: str, built: bool) -> None:
    assert _info(_inspect(tmp_path, html)).script_built is built


def test_uncertain_encoding_is_reported(tmp_path: Path) -> None:
    info = _info(_inspect(tmp_path, "<p>café</p>".encode("cp1252")))
    assert (info.encoding, info.encoding_certain) == ("cp1252", False)


def test_xhtml_is_read_as_xml(tmp_path: Path) -> None:
    html = "<div hidden=''/><p>Text</p>"
    by_name = _inspect(tmp_path, html, "page.xhtml")
    by_declaration = _inspect(tmp_path, "<?xml version='1.0'?>" + html, "page.html")
    for result in (by_name, by_declaration):
        assert result.baseline_text is not None
        assert result.baseline_text[0].text == "Text"


def test_page_without_text(tmp_path: Path) -> None:
    result = _inspect(tmp_path, b"")
    assert result.properties.status is InspectionStatus.OK
    assert result.properties.text_layer is TextLayer.NONE
    assert result.pages_text_unknown == []


def test_text_only_on_request(tmp_path: Path) -> None:
    result = _inspect(tmp_path, "<p>Text</p>", extract_text=False)
    assert result.baseline_text is None
    assert result.properties.pages[0].char_count == 4


def test_unreadable_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = _inspect(tmp_path, b"\x89PNG\r\n\0\0\0\rIHDR").properties
    assert binary.status is InspectionStatus.INVALID and "binary" in (binary.error or "")
    missing = inspect_html(tmp_path / "missing.html").properties
    assert missing.status is InspectionStatus.UNREADABLE
    monkeypatch.setattr(html_inspection, "MAX_BYTES", 3)
    large = _inspect(tmp_path, "<p>Text</p>").properties
    assert large.status is InspectionStatus.INVALID and "larger" in (large.error or "")
