from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from dataopt.engine_sdk import webpage_copy
from dataopt.engine_sdk.webpage_copy import (
    CleanedCopy,
    cleaned_copy,
    readable_address,
    readable_links,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
EMBEDDED = f"data:image/png;base64,{base64.b64encode(PNG).decode()}"


def _copy(tmp_path: Path, html: str, name: str = "page.html", **options: Any) -> str:
    return _copied(tmp_path, html, name, **options)[1]


def _copied(
    tmp_path: Path, html: str, name: str = "page.html", **options: Any
) -> tuple[CleanedCopy, str]:
    """The copy and what is in its body."""
    source = tmp_path / "site" / name
    source.parent.mkdir(exist_ok=True)
    source.write_text(html, encoding="utf-8")
    workdir = tmp_path / "work"
    workdir.mkdir(exist_ok=True)
    with cleaned_copy(source, workdir, **options) as page:
        text = page.path.read_text(encoding="utf-8")
        assert page.path.is_relative_to(workdir)
    assert source.read_text(encoding="utf-8") == html
    assert list(workdir.iterdir()) == []  # nothing stays behind
    return page, text.split("<body>")[1].removesuffix("</body></html>\n")


def _site(tmp_path: Path) -> Path:
    folder = tmp_path / "site" / "my pics"
    folder.mkdir(parents=True)
    (folder / "a.png").write_bytes(PNG)
    (folder / "notes.png").write_bytes(b"not a picture")
    (tmp_path / "secret.png").write_bytes(PNG)
    return folder


def test_only_content_is_copied(tmp_path: Path) -> None:
    html = """<html lang="de"><head><title>T</title><style>p{}</style></head><body onload="x()">
<nav>Menu</nav><main class="story"><h1 id="top" style="color:red">Head</h1><script>x()</script>
<p onclick="x()">a &lt; b <a href="https://e.org/?a=1&amp;b=2">link</a> <a href="#top">up</a></p>
<p hidden>no</p><p aria-hidden="true">yes</p><my-box>box</my-box><iframe src="x"></iframe></main>"""
    body = _copy(tmp_path, html)
    assert "".join(body.split("\n")) == (
        "<div><h1>Head</h1><p>a &lt; b "
        '<a href="https://e.org/?a=1&amp;b=2">link</a> <a>up</a></p><p>yes</p>'
        "<div>box</div></div>"
    )


def test_copy_is_utf8_whatever_the_source_was(tmp_path: Path) -> None:
    source = tmp_path / "page.html"
    source.write_bytes('<html lang="ru"><meta charset="windows-1251"><p>Привет'.encode("cp1251"))
    with cleaned_copy(source, tmp_path) as page:
        text = page.path.read_text(encoding="utf-8")
    assert text.startswith('<!DOCTYPE html>\n<html lang="ru"><head><meta charset="utf-8">')
    assert "<p>Привет</p>" in text and page.has_text


def test_page_without_text(tmp_path: Path) -> None:
    assert not _copied(tmp_path, "<img src=x>")[0].has_text


def test_a_layout_table_becomes_blocks_and_a_data_table_stays(tmp_path: Path) -> None:
    data = "<table><tr><td>1</td><td colspan=2>2</td></tr></table>"
    html = f"<table><tr><td><h2>a</h2>{data}</td><td>b</td></tr></table>"
    assert _copy(tmp_path, html) == (
        "<div><div><div><h2>a</h2>"
        '<table><tr><td>1</td><td colspan="2">2</td></tr></table></div><div>b</div></div></div>'
    )


# --- images ---


def test_local_images_are_embedded(tmp_path: Path) -> None:
    _site(tmp_path)
    page, body = _copied(
        tmp_path,
        '<img src="my%20pics/a.png?v=1" alt="A"><img src="my pics\\a.png">'
        '<img data-src="./my pics/a.png">'
        f'<img src="{EMBEDDED}">',
    )
    assert body.count(f'src="{EMBEDDED}"') == 4
    assert 'alt="A"' in body
    assert page.warnings == [] and page.images_left_out == 0


@pytest.mark.parametrize(
    "address, code",
    [
        ("../secret.png", "images_outside_folder"),
        ("my pics/../../secret.png", "images_outside_folder"),
        ("%2e%2e/secret.png", "images_outside_folder"),
        ("/etc/secret.png", "images_outside_folder"),
        ("file:///etc/secret.png", "images_outside_folder"),
        ("C:\\secret.png", "images_outside_folder"),
        ("%5C%5Cserver\\share\\a.png", "images_outside_folder"),
        ("link.png", "images_outside_folder"),
        ("my pics/none.png", "images_not_found"),
        ("my pics", "images_not_found"),
        ("my pics/notes.png", "images_unsupported"),
        ("data:image/svg+xml,<svg/>", "images_unsupported"),
        ("https://example.org/a.png", "images_remote"),
        ("//example.org/a.png", "images_remote"),
        ("\\\\server\\a.png", "images_remote"),
    ],
)
def test_other_images_are_left_out_and_reported(tmp_path: Path, address: str, code: str) -> None:
    _site(tmp_path)
    if address == "link.png":
        try:
            (tmp_path / "site" / "link.png").symlink_to(tmp_path / "secret.png")
        except OSError:
            pytest.skip("no symbolic links here")
    page, body = _copied(tmp_path, f"<img alt='A' src='{address}'>")
    assert body == '<img alt="A">'
    assert [w.code for w in page.warnings] == [code]
    assert page.images_left_out == 1


def test_remote_addresses_are_kept_on_request(tmp_path: Path) -> None:
    html = '<img src="https://example.org/a.png"><img src="//example.org/b.png">'
    page, body = _copied(tmp_path, html, remote_links=True)
    assert body == '<img src="https://example.org/a.png"><img>'
    assert page.warnings[0].message.startswith("2 images are left out")


def test_a_remote_base_makes_relative_images_remote(tmp_path: Path) -> None:
    _site(tmp_path)
    html = '<base href="https://example.org/"><img src="my pics/a.png">'
    page, _ = _copied(tmp_path, html)
    assert [w.code for w in page.warnings] == ["images_remote"]


def test_image_sizes_are_limited(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _site(tmp_path)
    (folder / "b.png").write_bytes(PNG)
    html = '<img src="my pics/a.png"><img src="my pics/b.png">'
    monkeypatch.setattr(webpage_copy, "MAX_TOTAL_BYTES", len(PNG))
    page, body = _copied(tmp_path, html)
    assert body.count("src=") == 1 and [w.code for w in page.warnings] == ["images_too_large"]
    monkeypatch.setattr(webpage_copy, "MAX_IMAGE_BYTES", 5)
    assert _copied(tmp_path, html)[0].images_left_out == 2


def test_without_images_nothing_is_read_or_reported(tmp_path: Path) -> None:
    page, body = _copied(tmp_path, '<img src="../secret.png" alt="A">', images=False)
    assert body == '<img alt="A">' and page.warnings == []


# --- code and formulas ---


def test_listings_are_plain_dedented_text(tmp_path: Path) -> None:
    html = '<pre class="x language-py">\n  <b>if</b> a &lt; b:\n    c()\n</pre>'
    assert _copy(tmp_path, html) == (
        '<pre><code class="language-py">if a &lt; b:\n  c()</code></pre>'
    )


def test_mathml_is_kept_for_engines_that_read_it(tmp_path: Path) -> None:
    math = '<math><mi>x</mi><annotation encoding="application/x-tex">x_1</annotation></math>'
    assert _copy(tmp_path, math) == math


def test_marks_are_replaced_with_formulas_and_code(tmp_path: Path) -> None:
    html = """<p>dataoptmark <math><mi>y</mi></math> <math display="block"><mi>x</mi>
<annotation encoding="application/x-tex">x_1</annotation></math></p>
<ol><li>Run<pre class="lang-sh">a
  b</pre>then</li><li><pre>```</pre></li></ol><pre>top</pre>"""
    page, body = _copied(tmp_path, html, marks="in_items")
    word = page.marks.word
    assert word not in html
    assert f"dataoptmark {word}f0x {word}f1x" in body and f"Run {word}c0x then" in body
    assert "<pre><code>top</code></pre>" in body
    markdown = f"{word}f0x {word}f1x\n\n1. Run {word}c0x then\n    - {word}c1x"
    assert page.marks.restore(markdown) == (
        "$y$ $$x_1$$\n\n1. Run\n\n   ```sh\n   a\n     b\n   ```\n\n   then\n"
        "    - ````\n      ```\n      ````"
    )


def test_formulas_without_tex_are_written_as_latex(tmp_path: Path) -> None:
    html = "<p><math><mfrac><mn>2</mn><mn>15</mn></mfrac></math></p>"
    html += "<table><tr><td>n<td>v<tr><td>1<td><math><mo>|</mo><mi>x</mi><mo>|</mo></math></table>"
    page, _ = _copied(tmp_path, html, marks="in_items")
    word = page.marks.word
    assert page.marks.restore(f"{word}f0x {word}f1x") == r"$\frac{2}{15}$ $|x|$"
    # A "|" would end the cell.
    assert page.marks.restore(f"| 1 | {word}f1x |") == r"| 1 | $\vert x\vert $ |"


def test_marks_without_content_change_nothing(tmp_path: Path) -> None:
    page, _ = _copied(tmp_path, "<p>x</p>", marks="in_items")
    assert page.marks.restore("a\n\nb") == "a\n\nb"


def test_marks_for_all_code(tmp_path: Path) -> None:
    page, body = _copied(tmp_path, "<p>x</p><pre>a\n  b</pre>", marks="all")
    mark = f"{page.marks.word}c0x"
    assert body == f"<p>x</p><p>{mark}</p>"
    code = "```\na\n  b\n```"
    # An engine may read a mark as a heading or as bold text.
    for line in (mark, f"## {mark}", f"**{mark}**"):
        assert page.marks.restore(f"x\n\n{line}\n\ny") == f"x\n\n{code}\n\ny"


def test_lost_marks_are_reported(tmp_path: Path) -> None:
    html = """<pre>a</pre><pre>b</pre>
<math><annotation encoding="application/x-tex">x</annotation></math>"""
    page, body = _copied(tmp_path, html, marks="all")
    assert page.marks.missing_from(body) == []
    [warning] = page.marks.missing_from("nothing")
    assert warning.code == "content_not_in_markdown"
    assert "2 code listings and 1 formula out" in warning.message


def test_controls_become_plain_elements(tmp_path: Path) -> None:
    html = (
        "<form><fieldset><legend>a</legend><label>b</label><button>c</button></fieldset></form>"
        '<input type="checkbox" role="button"><input type="checkbox">'
    )
    assert _copy(tmp_path, html) == (
        '<div><div><div>a</div><span>b</span><span>c</span></div></div><input type="checkbox">'
    )


@pytest.mark.parametrize(
    "address, readable",
    [
        ("/wiki/%D0%AF%D0%B7%D1%8B%D0%BA_%28x%29", "/wiki/\u042f\u0437\u044b\u043a_%28x%29"),
        ("/a%20b?c=%C3%A9", "/a%20b?c=\u00e9"),
        ("/%E2%80%8B%E2%80%9C%C3%A9", "/%E2%80%8B%E2%80%9C\u00e9"),  # only letters
        ("/%E9t%E9", "/%E9t%E9"),  # not UTF-8
    ],
)
def test_addresses_have_letters_not_bytes(address: str, readable: str) -> None:
    assert readable_address(address) == readable


def test_links_in_markdown_become_readable_but_code_stays() -> None:
    link = "[a](/%C3%A9_%28b%29)"
    markdown = f"{link} `{link}` %C3%A9\n\n```\n{link}\n```\n| {link} |\n"
    readable = "[a](/\u00e9_%28b%29)"
    assert readable_links(markdown) == (
        f"{readable} `{link}` %C3%A9\n\n```\n{link}\n```\n| {readable} |\n"
    )
