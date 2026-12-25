from __future__ import annotations

import base64
import re
from pathlib import Path

import pytest

from dataopt.core import html_preview
from dataopt.core.html_preview import PageUnreadable, page_preview

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


def _body(tmp_path: Path, html: str, name: str = "page.html") -> str:
    path = tmp_path / name
    path.write_text(html, encoding="utf-8")
    preview = page_preview(path)
    assert path.read_text(encoding="utf-8") == html
    head, body = preview.html.split("</head><body>")
    assert "default-src &#x27;none&#x27;" in head
    return body.removesuffix("</body></html>")


def test_the_original_page_is_kept(tmp_path: Path) -> None:
    html = (
        '<head><title>T</title><style>p > b { color: red }</style></head><nav id="n">Menu</nav>'
        '<p class="x" style="color:red">a &amp; <b>b</b><br></p><p hidden="">no</p>'
        '<a href="#n">up</a><my-box>c</my-box>'
    )
    assert _body(tmp_path, html) == html.replace("<head><title>T</title>", "").replace(
        "</head>", ""
    )


@pytest.mark.parametrize(
    "html, shown",
    [
        ("<script>x()</script>a", "a"),
        ("<p onclick='x()' ONLOAD='x()'>a</p>", "<p>a</p>"),
        ("<svg onload='x()'><script>x()</script><a xlink:href='javascript:x()'>a</a></svg>",
         "<svg><a>a</a></svg>"),
        ("<a href='https://e.org' target='_top' ping='https://e.org'>a</a>", "<a>a</a>"),
        ("<a href=' JavaScript:x()'>a</a>", "<a>a</a>"),
        ("<form action='https://e.org'><button formaction='https://e.org'>a</button></form>",
         "<form><button>a</button></form>"),
        ("<iframe src='https://e.org' srcdoc='x'>b</iframe><object data='x'>b</object>a", "a"),
        ("<embed src='x'><video src='x' poster='x'>b</video><link rel=stylesheet href='x'>a", "a"),
        ("<meta http-equiv='refresh' content='0;url=https://e.org'><base href='https://e.org'>a",
         "a"),
        ("<svg><image href='https://e.org/a.png' /><use href='https://e.org/a.svg#b' /></svg>",
         "<svg><image></image><use></use></svg>"),
        ("<table background='https://e.org/a.png'><tr><td>a</table>",
         "<table><tr><td>a</td></tr></table>"),
        ("<xmp>a</xmp>", "<pre>a</pre>"),
        ("<p a\"b='1' c='\"><script>x()</script>'>a</p>",
         "<p c=\"&quot;&gt;&lt;script&gt;x()&lt;/script&gt;\">a</p>"),
    ],
)  # fmt: skip
def test_what_runs_loads_or_leads_away_is_left_out(tmp_path: Path, html: str, shown: str) -> None:
    assert _body(tmp_path, html) == shown


def test_a_style_cannot_end_early(tmp_path: Path) -> None:
    html = "<style>&lt;/style>&lt;script>x()&lt;/script></style><p>a</p>"
    body = _body(tmp_path, html, "page.xhtml")
    assert re.findall(r"</?(?:style|script)>", body) == ["<style>", "</style>"]


def test_images_of_the_folder_only(tmp_path: Path) -> None:
    folder = tmp_path / "site"
    folder.mkdir()
    for path in (folder / "a.png", tmp_path / "b.png"):
        path.write_bytes(PNG)
    page = folder / "page.html"
    page.write_text(
        "<img src=a.png srcset='https://e.org/a.png 2x'><img src=../b.png>"
        "<img src=https://e.org/c.png>",
        encoding="utf-8",
    )
    preview = page_preview(page)
    embedded = f"data:image/png;base64,{base64.b64encode(PNG).decode()}"
    assert preview.html.endswith(f'<body><img src="{embedded}"><img><img></body></html>')
    assert preview.images_left_out == 2


def test_pages_that_cannot_be_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "page.html"
    with pytest.raises(PageUnreadable):
        page_preview(path)
    path.write_bytes(b"a\0b")
    with pytest.raises(PageUnreadable, match="binary"):
        page_preview(path)
    monkeypatch.setattr(html_preview, "MAX_BYTES", 2)
    with pytest.raises(PageUnreadable, match="larger"):
        page_preview(path)


def test_the_source_is_the_file_as_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    html = '<meta charset="windows-1251"><nav>\u041c\u0435\u043d\u044e</nav><script>x()</script>'
    path = tmp_path / "page.html"
    path.write_bytes(html.encode("cp1251"))
    preview = page_preview(path)
    assert (preview.source, preview.source_truncated) == (html, False)
    monkeypatch.setattr(html_preview, "MAX_SOURCE_CHARS", 5)
    preview = page_preview(path)
    assert (preview.source, preview.source_truncated) == ("<meta", True)
