from __future__ import annotations

from pathlib import Path

import pytest

from dataopt.core.epub_inspection import inspect_epub
from dataopt.core.inspection import (
    BaselineSource,
    BookInfo,
    InspectionResult,
    InspectionStatus,
    TextLayer,
    UnreadableSection,
)
from dataopt.core.pipeline.stages import book_warnings
from dataopt.core.testing import Chapter, build_epub
from dataopt.engine_sdk.testing_book import encryption

LONG = "<p>" + "Enough words to be a chapter. " * 10 + "</p>"


def _inspect(tmp_path: Path, data: bytes, *, extract_text: bool = True) -> InspectionResult:
    path = tmp_path / "book.epub"
    path.write_bytes(data)
    return inspect_epub(path, extract_text=extract_text)


def _info(result: InspectionResult) -> BookInfo:
    assert result.properties.book is not None
    return result.properties.book


def test_sections_are_numbered_units_with_exact_text(tmp_path: Path) -> None:
    data = build_epub(
        [
            "<h1>One</h1><pre>if x:\n    y()</pre>",
            Chapter("<table><tr><td>a</td><td>1</td></tr></table>", linear=False),
            '<img src="cover.jpg" alt="Cover"/>',
        ]
    )
    result = _inspect(tmp_path, data)
    props = result.properties
    assert props.status is InspectionStatus.OK
    assert (props.page_count, props.text_layer) == (3, TextLayer.PARTIAL)
    assert props.metadata == {"Title": "A book", "Author": "Ann Author", "Language": "en"}
    assert props.size_bytes == len(data) and props.sha256
    assert _info(result) == BookInfo(auxiliary=[2])
    assert result.baseline_source is BaselineSource.EPUB_TEXT
    assert result.baseline_text is not None
    assert [t.text for t in result.baseline_text] == ["One\nif x:\n    y()", "a\t1", ""]
    assert [(m.line, m.x, m.starts) for m in result.baseline_text[0].monospace or []] == [
        (1, 0.0, True),
        (2, 4.0, False),
    ]
    # A section without text is known to be empty.
    assert result.pages_text_unknown == []
    assert _inspect(tmp_path, data, extract_text=False).baseline_text is None


def test_what_is_left_out_is_counted(tmp_path: Path) -> None:
    nav = '<nav epub:type="toc"><a href="ch2.xhtml">One</a></nav>'
    body = LONG + '<span epub:type="pagebreak">7</span><p hidden="">Gone</p>'
    result = _inspect(
        tmp_path,
        build_epub([Chapter(nav, name="nav.xhtml", properties="nav", in_spine=False), body]),
    )
    assert _info(result) == BookInfo(
        hidden_chars=4, left_out_chars={"contents": 3, "page_number": 1}
    )
    assert [w.code for w in book_warnings(result.properties)] == ["hidden_text"]


def test_unreadable_sections_are_named_and_unknown(tmp_path: Path) -> None:
    missing = [Chapter("", name=f"m{n}.xhtml", in_archive=False) for n in range(6)]
    result = _inspect(tmp_path, build_epub([LONG, *missing]))
    assert result.properties.page_count == 7
    assert _info(result).unreadable[0] == UnreadableSection(
        number=2, name="m0.xhtml", problem="the file is missing"
    )
    assert result.pages_text_unknown == [2, 3, 4, 5, 6, 7]
    [warning] = book_warnings(result.properties)
    assert warning.code == "unreadable_sections"
    assert "6 of the book's 7 sections" in warning.message
    assert "section 2 (m0.xhtml): the file is missing" in warning.message
    assert warning.message.endswith("; and 1 more.")


def test_uncertain_encoding_and_picture_books_are_flagged(tmp_path: Path) -> None:
    data = build_epub(
        [Chapter("<p>caf\xe9</p>".encode("latin-1"))],
        files={"OEBPS/1.jpg": b"x"},
        media_types={"OEBPS/1.jpg": "image/jpeg"},
    )
    result = _inspect(tmp_path, data)
    assert _info(result) == BookInfo(encoding_uncertain=[1], picture_book=True)
    assert [w.code for w in book_warnings(result.properties)] == [
        "encoding_uncertain",
        "picture_book",
    ]


def test_a_comic_with_a_page_of_text_is_a_picture_book(tmp_path: Path) -> None:
    picture = '<img src="1.jpg"/>'
    assert _info(_inspect(tmp_path, build_epub([picture] * 3 + [LONG]))).picture_book
    assert not _info(_inspect(tmp_path, build_epub([picture, LONG]))).picture_book


@pytest.mark.parametrize(
    "data, status, message",
    [
        (b"text", InspectionStatus.INVALID, "not a zip archive"),
        (
            build_epub([Chapter("", in_archive=False)]),
            InspectionStatus.INVALID,
            "none of its sections can be read",
        ),
        (
            build_epub(
                [LONG], files={"META-INF/encryption.xml": encryption({"OEBPS/ch1.xhtml": "x"})}
            ),
            InspectionStatus.COPY_PROTECTED,
            "copy-protected",
        ),
    ],
)
def test_books_that_fail(
    tmp_path: Path, data: bytes, status: InspectionStatus, message: str
) -> None:
    result = _inspect(tmp_path, data)
    assert result.properties.status is status
    assert message in (result.properties.error or "")
    assert result.properties.sha256


def test_missing_file_is_unreadable(tmp_path: Path) -> None:
    result = inspect_epub(tmp_path / "none.epub")
    assert result.properties.status is InspectionStatus.UNREADABLE
