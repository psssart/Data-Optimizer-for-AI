from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
    Asset,
    Block,
    BlockType,
    ConversionCancelled,
    ConversionContext,
    ConvertedDocument,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    EngineWarning,
    ErrorCode,
    book_copy,
)
from dataopt.engine_sdk.book import Book
from dataopt.engine_sdk.book_copy import BookContent, convert_book, section_copy
from dataopt.engine_sdk.testing_book import Chapter, build_epub, encryption
from dataopt.engine_sdk.webpage_copy import CleanedCopy

PNG = b"\x89PNG\r\n\x1a\npicture"
SVG_COVER = (
    '<svg xmlns:xlink="http://www.w3.org/1999/xlink"><image xlink:href="../img/a.png"/></svg>'
)


def _markup(tmp_path: Path, data: bytes, **options: object) -> tuple[str, CleanedCopy]:
    path = tmp_path / "book.epub"
    path.write_bytes(data)
    with (
        Book(path) as book,
        section_copy(book, book.sections[0], tmp_path, **options) as copy,  # type: ignore[arg-type]
    ):
        return copy.path.read_text(encoding="utf-8"), copy


def _convert(
    tmp_path: Path,
    data: bytes,
    convert: Callable[[CleanedCopy, int], ConvertedDocument],
    **options: object,
) -> ConvertedDocument:
    path, workdir = tmp_path / "book.epub", tmp_path / "work"
    path.write_bytes(data)
    workdir.mkdir()
    request = ConvertRequest(
        input_path=path, workdir=workdir, options=ConvertOptions.model_validate(options)
    )
    document = convert_book(
        request, ConversionContext(workdir=workdir), convert, engine_id="x", engine_version="1"
    )
    assert list(workdir.iterdir()) == []  # the copies are gone
    return document


def _engine(copy: CleanedCopy, number: int) -> ConvertedDocument:
    """An engine that writes the copy itself as its Markdown."""
    text = copy.path.read_text(encoding="utf-8").partition("<body>")[2].partition("</body>")[0]
    return ConvertedDocument(
        engine_id="x",
        engine_version="1",
        page_count=1,
        markdown=text + "\n",
        blocks=[Block(id="b0", type=BlockType.PARAGRAPH, page=1, text=text)],
        assets=[Asset(path=f"images/{number}.png", page=1)] if copy.has_images else [],
        warnings=[EngineWarning(code="odd", message="Odd.", page=1)] if "odd" in text else [],
    )


def test_copy_has_the_books_images_and_no_links_into_the_book(tmp_path: Path) -> None:
    body = (
        '<aside epub:type="footnote" hidden="">Note</aside><nav>Menu</nav>'
        '<img src="../img/a.png"/><img src="../../../x.png"/>'
        '<a href="ch2.xhtml#n">in</a> <a href="#n">here</a> <a href="https://x.org/a">out</a>'
        ' <a href="mailto:a@x.org">mail</a>'
    )
    data = build_epub([Chapter(body, name="text/ch1.xhtml")], files={"OEBPS/img/a.png": PNG})
    markup, copy = _markup(tmp_path, data)
    assert "Note" in markup and "Menu" not in markup
    assert markup.count('src="data:image/png;base64,') == 1
    assert "<a>in</a> <a>here</a>" in markup
    assert '<a href="https://x.org/a">out</a> <a href="mailto:a@x.org">mail</a>' in markup
    assert copy.has_text and copy.has_images
    assert copy.images_left_out == 1


def test_cover_drawn_as_svg_becomes_an_image(tmp_path: Path) -> None:
    data = build_epub([Chapter(SVG_COVER, name="text/cover.xhtml")], files={"OEBPS/img/a.png": PNG})
    markup, copy = _markup(tmp_path, data)
    assert '<img src="data:image/png;base64,' in markup and "<svg" not in markup
    assert copy.has_images and not copy.has_text
    drawing = "<svg><text>Label</text><image href='../img/a.png'/></svg>"
    assert "Label" in _markup(tmp_path, build_epub([drawing]))[0]


def test_sections_are_joined_under_their_numbers(tmp_path: Path) -> None:
    protected = {"OEBPS/p.png": "aes"}
    chapters: list[Chapter | str] = [
        Chapter('<nav epub:type="toc">Contents</nav>', name="nav.xhtml", properties="nav"),
        '<p>one</p><img src="a.png"/><img src="gone.png"/>',
        Chapter("", in_archive=False),
        '<p>odd</p><img src="a.png"/><img src="lost.png"/><img src="p.png"/>',
    ]
    files = {
        "OEBPS/a.png": PNG,
        "OEBPS/p.png": PNG,
        "META-INF/encryption.xml": encryption(protected),
    }
    given: list[int] = []

    def engine(copy: CleanedCopy, number: int) -> ConvertedDocument:
        given.append(number)
        return _engine(copy, number)

    document = _convert(tmp_path, build_epub(chapters, files=files), engine)
    # Contents and what can't be read are not given to the engine, but keep their numbers.
    assert given == [2, 4]
    assert document.page_count == 4
    assert [(b.id, b.page) for b in document.blocks] == [("b0", 2), ("b1", 4)]
    assert [(a.path, a.page) for a in document.assets] == [
        ("images/2.png", 2),
        ("images/4.png", 4),
    ]
    assert document.markdown.startswith("<p>one</p>") and "\n\n<p>odd</p>" in document.markdown
    assert [(w.code, w.page) for w in document.warnings] == [
        ("images_not_found", None),
        ("images_protected", None),
        ("odd", 4),
    ]
    assert "2 images are left out: not found in the book" in document.warnings[0].message


def test_page_range_selects_sections(tmp_path: Path) -> None:
    data = build_epub(["<p>a</p>", "<p>b</p>", "<p>c</p>"])
    document = _convert(tmp_path, data, _engine, pages={"first": 2, "last": 2})
    assert (document.markdown, document.page_count) == ("<p>b</p>\n", 3)
    (tmp_path / "work").rmdir()
    with pytest.raises(EngineError, match="the book has 3 section"):
        _convert(tmp_path, data, _engine, pages={"first": 4})


def test_book_without_text_or_images_is_empty(tmp_path: Path) -> None:
    document = _convert(tmp_path, build_epub(["<p> </p>"]), _engine)
    assert document.markdown.strip() == "" and document.page_count == 1
    assert [w.code for w in document.warnings] == ["empty_document"]


def test_an_error_names_its_section(tmp_path: Path) -> None:
    def fail(copy: CleanedCopy, number: int) -> ConvertedDocument:
        raise EngineError(ErrorCode.CONVERSION_FAILED, "Broken.")

    def cancel(copy: CleanedCopy, number: int) -> ConvertedDocument:
        raise ConversionCancelled()

    data = build_epub(["<p>a</p>"])
    with pytest.raises(EngineError, match=r"Section 1 \(ch1.xhtml\): Broken"):
        _convert(tmp_path, data, fail)
    (tmp_path / "work").rmdir()
    with pytest.raises(ConversionCancelled, match=r"^Conversion was cancelled"):
        _convert(tmp_path, data, cancel)
    (tmp_path / "work").rmdir()
    with pytest.raises(EngineError, match="Not a readable book"):
        _convert(tmp_path, b"no book", _engine)


def test_two_sections_never_write_the_same_file(tmp_path: Path) -> None:
    body = '<p>a</p><img src="a.png"/>'
    data = build_epub([body, body], files={"OEBPS/a.png": PNG})
    with pytest.raises(EngineError, match=r"wrote the file images/7.png"):
        _convert(tmp_path, data, lambda copy, _: _engine(copy, 7))


def _content(tmp_path: Path, data: bytes, **options: object) -> BookContent:
    path = tmp_path / "book.epub"
    path.write_bytes(data)
    return BookContent(
        ConvertRequest(
            input_path=path, workdir=tmp_path, options=ConvertOptions.model_validate(options)
        )
    )


def test_sections_read_together_share_their_marks(tmp_path: Path) -> None:
    chapters: list[Chapter | str] = [
        "<pre>one</pre>",
        Chapter('<nav epub:type="toc">Contents</nav>'),
        Chapter("", in_archive=False),
        "<p>dataoptmark</p><pre>two</pre><math><mi>x</mi></math>",
    ]
    with _content(tmp_path, build_epub(chapters)) as book:
        found = {number: content.body for number, content in book.sections()}
    assert book.section_count == 4 and list(found) == [1, 4]
    word = book.marks.word
    assert word != "dataoptmark"  # it is in a later section's text
    assert f"{word}c0x" in found[1] and f"{word}c1x" in found[4] and f"{word}f0x" in found[4]
    assert [code for _, code in book.marks.listings.values()] == ["one", "two"]


def test_sections_read_together_share_a_limit_for_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(book_copy, "MAX_BOOK_IMAGE_BYTES", len(PNG) + 1)
    data = build_epub(['<img src="a.png"/>'] * 2, files={"OEBPS/a.png": PNG})
    with _content(tmp_path, data) as book:
        bodies = [content.body for _, content in book.sections()]
    word = book.marks.word
    assert [f"{word}i0x" in body for body in bodies] == [True, False]
    assert len(book.marks.images) == 1
    assert book.problems.total() == 1
    with _content(tmp_path, data, images="off") as book:
        assert list(book.sections()) == []


def test_book_content_reports_why_it_cannot_be_read(tmp_path: Path) -> None:
    with pytest.raises(EngineError, match="Not a readable book"):
        _content(tmp_path, b"no book")
    with pytest.raises(EngineError, match="the book has 1 section"):
        _content(tmp_path, build_epub(["<p>a</p>"]), pages={"first": 2})
