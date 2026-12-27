from __future__ import annotations

from pathlib import Path

import pytest

from dataopt.core.epub_preview import (
    BookSection,
    BookUnreadable,
    NoSuchSection,
    book_sections,
    section_preview,
)
from dataopt.core.testing import Chapter, build_epub

PNG = b"\x89PNG\r\n\x1a\npicture"


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "book.epub"
    path.write_bytes(data)
    return path


def _body(path: Path, number: int = 1) -> str:
    preview = section_preview(path, number)
    head, body = preview.html.split("</head><body>")
    assert "default-src &#x27;none&#x27;" in head
    return body.removesuffix("</body></html>")


def test_sections_are_listed_with_their_headings(tmp_path: Path) -> None:
    chapters: list[Chapter | str] = [
        "<p>No heading</p>",
        f"<h2> The <i>first</i>\n chapter</h2><h1>{'x' * 200}</h1>",
        Chapter(f"<h1>{'x' * 200}</h1>", linear=False),
        Chapter("", in_archive=False),
    ]
    found = book_sections(_write(tmp_path, build_epub(chapters)))
    assert found == [
        BookSection(number=1),
        BookSection(number=2, title="The first chapter"),
        BookSection(number=3, title="x" * 119 + "…", auxiliary=True),
        BookSection(number=4, problem="the file is missing"),
    ]


def test_a_section_is_shown_safely_with_the_books_images(tmp_path: Path) -> None:
    body = (
        '<p onclick="x()">Text<a href="#n">1</a> <a href="ch2.xhtml">next</a></p>'
        '<script>x()</script><img src="a.png"/><img src="gone.png"/>'
    )
    path = _write(tmp_path, build_epub([body], files={"OEBPS/a.png": PNG}))
    before = path.read_bytes()
    shown = _body(path)
    assert shown.startswith(
        '<p>Text<a href="#n">1</a> <a>next</a></p><img src="data:image/png;base64,'
    )
    preview = section_preview(path, 1)
    assert preview.images_left_out == 1
    assert "<script>x()</script>" in preview.source and preview.source.startswith("<?xml")
    assert path.read_bytes() == before


def test_navigation_and_hidden_notes_are_shown(tmp_path: Path) -> None:
    body = '<nav>Menu</nav><aside epub:type="footnote" hidden="">Note</aside><p hidden="">Gone</p>'
    shown = _body(_write(tmp_path, build_epub([body])))
    assert shown == ('<nav>Menu</nav><aside epub:type="footnote">Note</aside><p hidden="">Gone</p>')


def test_a_cover_drawn_as_svg_is_shown(tmp_path: Path) -> None:
    cover = '<svg><image xlink:href="a.png"/></svg>'
    shown = _body(_write(tmp_path, build_epub([cover], files={"OEBPS/a.png": PNG})))
    assert shown.startswith('<div><img src="data:image/png;base64,')


def test_what_cannot_be_shown(tmp_path: Path) -> None:
    path = _write(tmp_path, build_epub(["<p>a</p>", Chapter("", in_archive=False)]))
    with pytest.raises(BookUnreadable, match="missing"):
        section_preview(path, 2)
    for number in (0, 3):
        with pytest.raises(NoSuchSection):
            section_preview(path, number)
    path.write_bytes(b"no book")
    with pytest.raises(BookUnreadable):
        book_sections(path)
