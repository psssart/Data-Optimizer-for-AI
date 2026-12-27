from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from dataopt.engine_sdk import book as book_module
from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.book import Book, BookError, ProtectedBook, SectionError
from dataopt.engine_sdk.testing_book import Chapter, build_epub, encryption, xhtml
from dataopt.engine_sdk.webpage import LeftOut

AES = "http://www.w3.org/2001/04/xmlenc#aes256-cbc"
LINKS = (
    '<ol><li><a href="ch1.xhtml">First chapter</a></li><li><a href="c2.xhtml">Second</a></li></ol>'
)


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "book.epub"
    path.write_bytes(data)
    return path


def _texts(tmp_path: Path, data: bytes) -> list[str]:
    with Book(_write(tmp_path, data)) as book:
        return [
            "\n".join(b.text for b in webpage.read_blocks(book.read_section(s).root))
            for s in book.sections
        ]


def _section(tmp_path: Path, body: str) -> tuple[str, dict[LeftOut, int]]:
    with Book(_write(tmp_path, build_epub([body]))) as book:
        page = book.read_section(book.sections[0])
        return "\n".join(b.text for b in webpage.read_blocks(page.root)), page.left_out


def _repack(data: bytes, tmp_path: Path, name: str, old: str, new: str) -> bytes:
    """The book with ``old`` replaced in one of its files."""
    source, target = tmp_path / "old.zip", tmp_path / "new.zip"
    source.write_bytes(data)
    with zipfile.ZipFile(source) as before, zipfile.ZipFile(target, "w") as after:
        for info in before.infolist():
            content = before.read(info)
            if info.filename == name:
                assert old.encode() in content
                content = content.replace(old.encode(), new.encode())
            after.writestr(info.filename, content)
    return target.read_bytes()


def test_sections_follow_the_reading_order(tmp_path: Path) -> None:
    data = build_epub(
        [Chapter("<p>b</p>", name="z.xhtml"), Chapter("<p>a</p>", name="a.xhtml", linear=False)],
        title="Tom &amp; Ann",
        authors=["Ann", "Bob"],
        metadata="<dc:title>Subtitle</dc:title><dc:subject>Cats</dc:subject>",
    )
    with Book(_write(tmp_path, data)) as book:
        assert [(s.number, s.name, s.linear) for s in book.sections] == [
            (1, "z.xhtml", True),
            (2, "a.xhtml", False),
        ]
        assert book.metadata == {
            "Title": "Tom & Ann",
            "Author": "Ann, Bob",
            "Subject": "Cats",
            "Language": "en",
        }
    assert _texts(tmp_path, data) == ["b", "a"]


def test_a_file_listed_twice_is_read_once(tmp_path: Path) -> None:
    data = build_epub(["<p>a</p>", "<p>b</p>"])
    data = _repack(data, tmp_path, "OEBPS/content.opf", "</spine>", '<itemref idref="s1"/></spine>')
    assert _texts(tmp_path, data) == ["a", "b"]


def test_finds_files_by_encoded_and_differently_written_names(tmp_path: Path) -> None:
    data = build_epub(
        [
            Chapter("<p>a</p>", name="my%20chapter.xhtml", in_archive=False),
            Chapter("<p>b</p>", name="Two.XHTML", in_archive=False),
        ],
        files={
            "OEBPS/my chapter.xhtml": xhtml("<p>spaced</p>").encode(),
            "OEBPS/two.xhtml": xhtml("<p>lower</p>").encode(),
        },
    )
    assert _texts(tmp_path, data) == ["spaced", "lower"]


def test_references_never_leave_the_book(tmp_path: Path) -> None:
    with Book(_write(tmp_path, build_epub(["<p>a</p>"]))) as book:
        base = "OEBPS/ch1.xhtml"
        assert book.resolve("ch1.xhtml#x", base) == base
        assert book.resolve("../OEBPS/ch1.xhtml", base) == base
        assert book.resolve("/OEBPS/ch1.xhtml", base) == base
        for address in ("../../etc/passwd", "file:///etc/passwd", "//host/a", "http://[", "", "#a"):
            assert book.resolve(address, base) is None


def test_missing_and_damaged_sections_leave_the_others(tmp_path: Path) -> None:
    data = build_epub(
        [
            "<p>good</p>",
            Chapter("", in_archive=False),
            Chapter(b"\x00\x01\x02", name="bad.xhtml"),
            Chapter(b"%PDF", name="scan.pdf", media_type="application/pdf"),
        ]
    )
    data = _repack(data, tmp_path, "OEBPS/content.opf", "</spine>", '<itemref idref="no"/></spine>')
    with Book(_write(tmp_path, data)) as book:
        problems = []
        for section in book.sections[1:]:
            with pytest.raises(SectionError) as raised:
                book.read_section(section)
            problems.append(str(raised.value))
        assert book.read_section(book.sections[0]).left_out == {}
    assert problems == [
        "the file is missing",
        "OEBPS/bad.xhtml holds binary data",
        "its type can't be read (application/pdf)",
        "the package does not list it",
    ]


def test_a_damaged_entry_is_a_section_error(tmp_path: Path) -> None:
    text = "<p>" + "unmistakable words " * 40 + "</p>"
    raw = tmp_path / "raw.zip"
    raw.write_bytes(build_epub([text, "<p>b</p>"]))
    with zipfile.ZipFile(raw) as archive:
        info = archive.getinfo("OEBPS/ch1.xhtml")
    data = bytearray(raw.read_bytes())
    start = info.header_offset + 30 + len(info.filename)
    data[start + 10 : start + 40] = bytes(30)
    with Book(_write(tmp_path, bytes(data))) as book:
        with pytest.raises(SectionError, match="damaged"):
            book.read_section(book.sections[0])
        book.read_section(book.sections[1])


def test_a_picture_in_the_reading_order_gives_way_to_its_fallback(tmp_path: Path) -> None:
    data = build_epub(
        [Chapter(b"png", name="p.png", media_type="image/png"), Chapter("<p>a</p>", in_spine=False)]
    )
    data = _repack(data, tmp_path, "OEBPS/content.opf", 'id="s1"', 'id="s1" fallback="s2"')
    assert _texts(tmp_path, data) == ["a"]


@pytest.mark.parametrize("algorithm", [AES, "http://ns.adobe.com/adept/xmlenc#x"])
def test_protected_text_is_refused(tmp_path: Path, algorithm: str) -> None:
    files = {"META-INF/encryption.xml": encryption({"OEBPS/ch1.xhtml": algorithm})}
    with pytest.raises(ProtectedBook):
        Book(_write(tmp_path, build_epub(["<p>a</p>"], files=files)))


def test_obfuscated_fonts_are_no_protection(tmp_path: Path) -> None:
    files = {
        "OEBPS/font.otf": b"x",
        "META-INF/encryption.xml": encryption(
            {"OEBPS/font.otf": "http://www.idpf.org/2008/embedding"}
        ),
    }
    data = build_epub(["<p>a</p>"], files=files)
    assert _texts(tmp_path, data) == ["a"]


def test_files_that_are_no_books(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = build_epub(["<p>a</p>"])
    entity = '<!DOCTYPE p [<!ENTITY a "b">]><package '
    broken = {
        "zip archive": b"no zip",
        "container.xml is missing": _repack(good, tmp_path, "mimetype", "app", "app").replace(
            b"META-INF/container.xml", b"META-INF/containes.xml"
        ),
        "no package document": _repack(good, tmp_path, "META-INF/container.xml", "OEBPS/", "X/"),
        "declares entities": _repack(good, tmp_path, "OEBPS/content.opf", "<package ", entity),
        "is damaged": _repack(good, tmp_path, "OEBPS/content.opf", "</manifest>", ""),
        "no reading order": build_epub([Chapter("<p>a</p>", in_spine=False)]),
    }
    for message, data in broken.items():
        with pytest.raises(BookError, match=message):
            Book(_write(tmp_path, data))
    monkeypatch.setattr(book_module, "MAX_TEXT_BYTES", 10)
    with pytest.raises(BookError, match="too large"):
        Book(_write(tmp_path, good))


def test_a_careless_package_is_read(tmp_path: Path) -> None:
    data = build_epub(["<p>a</p>"], title="Tom & Ann&nbsp;B")
    with Book(_write(tmp_path, data)) as book:
        assert book.metadata["Title"] == "Tom & Ann B"


# --- what is not content ---------------------------------------------------------------


def test_navigation_file_is_left_out_in_and_outside_the_reading_order(tmp_path: Path) -> None:
    nav = f'<h1>Contents</h1><nav epub:type="toc">{LINKS}</nav>'
    chars = len("ContentsFirstchapterSecond")
    inside = build_epub([Chapter(nav, name="nav.xhtml", properties="nav"), "<p>a</p>"])
    assert _texts(tmp_path, inside) == ["", "a"]
    with Book(tmp_path / "book.epub") as book:
        assert book.read_section(book.sections[0]).left_out == {LeftOut.CONTENTS: chars}
        assert book.navigation_outside() == {}
    outside = build_epub(
        [Chapter(nav, name="nav.xhtml", properties="nav", in_spine=False), "<p>a</p>"]
    )
    assert _texts(tmp_path, outside) == ["a"]
    with Book(tmp_path / "book.epub") as book:
        assert book.navigation_outside() == {LeftOut.CONTENTS: chars}


def test_contents_pages_named_by_guide_landmarks_or_body(tmp_path: Path) -> None:
    guide = '<reference type="toc" href="toc.xhtml#top"/>'
    toc = Chapter(f"<h2>Contents</h2>{LINKS}", name="toc.xhtml")
    assert _texts(tmp_path, build_epub([toc, "<p>a</p>"], guide=guide)) == ["", "a"]

    landmarks = '<nav epub:type="landmarks"><a epub:type="toc" href="toc.xhtml">Contents</a></nav>'
    nav = Chapter(landmarks, name="nav.xhtml", properties="nav", in_spine=False)
    assert _texts(tmp_path, build_epub([nav, toc, "<p>a</p>"])) == ["", "a"]

    typed = xhtml(LINKS).replace("<body>", '<body epub:type="toc">')
    assert _texts(tmp_path, build_epub([typed, "<p>a</p>"])) == ["", "a"]

    # Not said to be one: it is text.
    assert _texts(tmp_path, build_epub([toc]))[0].startswith("Contents\nFirst chapter")


def test_a_chapter_called_the_contents_page_is_kept(tmp_path: Path) -> None:
    guide = '<reference type="toc" href="ch1.xhtml"/>'
    body = f"{LINKS}<h1>One</h1><p>{'The story begins here. ' * 5}</p>"
    text = _texts(tmp_path, build_epub([body], guide=guide))[0]
    assert "First chapter" in text and "The story begins" in text


def test_printed_page_numbers_are_left_out(tmp_path: Path) -> None:
    text, left_out = _section(
        tmp_path,
        '<p>the qu<span epub:type="pagebreak" id="p12">12</span>ick '
        '<span role="doc-pagebreak" title="13"/>fox</p>'
        '<div epub:type="pagebreak">All of the chapter by mistake</div>',
    )
    assert text == "the quick fox\nAll of the chapter by mistake"
    assert left_out == {LeftOut.PAGE_NUMBER: 2}


def test_asides_headers_and_footers_are_content(tmp_path: Path) -> None:
    text, left_out = _section(
        tmp_path, "<header>Epigraph</header><aside>Box</aside><p>Text</p><footer>Source</footer>"
    )
    assert (text, left_out) == ("Epigraph\nBox\nText\nSource", {})


@pytest.mark.parametrize(
    "note",
    [
        '<aside epub:type="footnote" hidden="">Note</aside>',
        '<div role="doc-endnote" style="display:none">Note</div>',
        '<div hidden="hidden"><p epub:type="rearnote">Note</p></div>',
        '<div id="n1" hidden="hidden">Note</div>',
    ],
)
def test_hidden_notes_are_kept(tmp_path: Path, note: str) -> None:
    text, left_out = _section(
        tmp_path, f'<p>Text<a epub:type="noteref" href="#n1">1</a></p>{note}<p hidden="">Gone</p>'
    )
    assert text == "Text1\nNote"
    assert left_out == {LeftOut.HIDDEN: 4}


@pytest.mark.parametrize(
    "body, text",
    [
        ('<div><img alt="T" src="t.png"/></div><div>HEY were</div>', "THEY were"),
        ('<p><img alt="“U"/><b>RIOUSER</b> and</p>', "“URIOUSER and"),
        ('<p><img alt="A"/> CAT sat</p>', "A CAT sat"),
        ('<img alt="Cat"/><p>Cats</p>', "Cats"),
        ('<img alt="x"/><p>close</p>', "close"),
        ('<p>One <img alt="T"/></p>', "One"),
        ("<p><ruby>山<rp>(</rp><rt>やま</rt><rp>)</rp></ruby>を</p>", "山(やま)を"),
    ],
)
def test_initials_and_readings_are_written_out(tmp_path: Path, body: str, text: str) -> None:
    assert _section(tmp_path, body) == (text, {})


def test_a_section_as_drawn_keeps_them(tmp_path: Path) -> None:
    body = '<img alt="T"/><p>HEY</p><ruby>山<rt>やま</rt></ruby>'
    with Book(_write(tmp_path, build_epub([body]))) as book:
        tags = [e.tag for e in book.read_section(book.sections[0], as_drawn=True).root.elements()]
    assert "img" in tags and "rt" in tags
