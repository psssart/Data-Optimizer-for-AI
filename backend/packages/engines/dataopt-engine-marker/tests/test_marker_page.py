"""HTML pages: what surrounds Marker, then drawing (needs Marker) and a conversion (needs
prepared models, see ``test_marker_conversion``)."""

from __future__ import annotations

import io
import os
from collections import Counter
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
    BlockType,
    ConversionContext,
    ConversionProfile,
    ConvertedDocument,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    ImageMode,
)
from dataopt.engine_sdk.book_copy import BookContent
from dataopt.engine_sdk.models import Block
from dataopt.engine_sdk.testing_book import Chapter, build_epub
from dataopt.engine_sdk.webpage_copy import cleaned_copy
from dataopt.engines.marker.engine import _Pages, _restore, _source_options
from dataopt.engines.marker.page import (
    DrawnPage,
    draw_book,
    draw_page,
    furniture_to_text,
    text_tag_names,
)
from dataopt.engines.marker.presentation import PageOrigin

MODELS = os.environ.get("DATAOPT_MARKER_TEST_MODELS")
needs_models = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_MARKER_TEST_MODELS to a prepared models directory"
)


def _page(folder: Path) -> Path:
    """A page in windows-1251, with a menu, hidden text, code, a formula, a tag in its text, a
    definition list and enough paragraphs for several drawn pages."""
    path = folder / "page.html"
    listings = "".join(
        f"<p>Paragraph {i} has a few plain words in it.</p><pre>step({i})\n    nested({i})</pre>"
        for i in range(40)
    )
    path.write_bytes(
        f"""<meta charset="windows-1251"><nav>Site menu</nav><h1>Руководство</h1>
        <p>Use &lt;Vec&gt; and <code>a_b</code> with <math><semantics><mi>b</mi>
        <annotation encoding="application/x-tex">b_1</annotation></semantics></math> here.</p>
        <p hidden>Secret</p><dl><dt>First term</dt><dd>Meaning of the first one.</dd>
        <dt>Second term</dt><dd>Meaning of the second one.</dd></dl>{listings}<p>The end.</p>
        """.encode("cp1251")
    )
    return path


def test_content_is_put_back(tmp_path: Path) -> None:
    source = tmp_path / "page.html"
    source.write_text("<p>&lt;Vec&gt; or &lt;br&gt;</p><pre>&lt;Vec&gt;</pre>", encoding="utf-8")
    with cleaned_copy(source, tmp_path, marks="all") as copy:
        markup = copy.path.read_text(encoding="utf-8")
    names = text_tag_names(markup)
    assert names == {"Vec"}  # Marker writes <br> itself
    [mark] = copy.marks.listings
    document = ConvertedDocument(
        engine_id="marker",
        engine_version="1",
        page_count=1,
        markdown=f"<Vec> or <Vector><br>\n\n## {mark}\n",
        blocks=[Block(id="b0", type=BlockType.HEADING, page=1, text=f"## {mark}", level=2)],
    )
    request = ConvertRequest(input_path=source, workdir=tmp_path)
    restored = _restore(document, DrawnPage(copy.marks, [], names), request)
    assert restored.markdown == "&lt;Vec> or <Vector><br>\n\n```\n<Vec>\n```\n"
    [block] = restored.blocks
    assert (block.type, block.level, block.text) == (BlockType.CODE, None, "```\n<Vec>\n```")
    assert restored.warnings == []
    empty = document.model_copy(update={"markdown": "x"})
    lost = _restore(empty, DrawnPage(copy.marks, [], names), request)
    assert [w.code for w in lost.warnings] == ["content_not_in_markdown"]


def test_images_are_written_as_they_are(tmp_path: Path) -> None:
    source = tmp_path / "page.html"
    first, second = b"\x89PNG\r\n\x1a\nfirst", b"GIF89a second"
    (tmp_path / "a.png").write_bytes(first)
    (tmp_path / "b.gif").write_bytes(second)
    source.write_text('<img src="a.png"><p>x <img src="b.gif"></p><img src="a.png">')
    with cleaned_copy(source, tmp_path, marks="all") as copy:
        assert "<img" not in copy.path.read_text(encoding="utf-8")
    one, two, again = copy.marks.images
    texts = [f"## {one}", f"x {two}", again]
    document = ConvertedDocument(
        engine_id="marker",
        engine_version="1",
        page_count=1,
        markdown="\n\n".join(texts) + "\n",
        blocks=[
            Block(id=f"b{i}", type=BlockType.PARAGRAPH, page=i + 1, text=text)
            for i, text in enumerate(texts)
        ],
    )
    page = DrawnPage(copy.marks, [], frozenset())
    request = ConvertRequest(input_path=source, workdir=tmp_path)
    restored = _restore(document, page, request)
    assert restored.markdown == (
        "![](images/picture-1.png)\n\nx ![](images/picture-2.gif)\n\n![](images/picture-1.png)\n"
    )
    assert [b.type for b in restored.blocks] == [
        BlockType.IMAGE,
        BlockType.PARAGRAPH,
        BlockType.IMAGE,
    ]
    assert [(a.path, a.page) for a in restored.assets] == [
        ("images/picture-1.png", 1),
        ("images/picture-2.gif", 2),
    ]
    assert [(tmp_path / a.path).read_bytes() for a in restored.assets] == [first, second]
    options = ConvertOptions(images=ImageMode.PLACEHOLDER)
    marked = _restore(document, page, request.model_copy(update={"options": options}))
    assert marked.markdown.count("<!-- image -->") == 3 and marked.assets == []
    lost = _restore(document.model_copy(update={"markdown": "x"}), page, request)
    assert "3 images out" in lost.warnings[0].message


def test_page_footers_become_text() -> None:
    pytest.importorskip("marker")
    from types import SimpleNamespace

    from marker.schema import BlockTypes
    from marker.schema.groups.page import PageGroup
    from marker.schema.polygon import PolygonBox
    from marker.schema.registry import get_block_class

    polygon = PolygonBox.from_bbox([0, 0, 10, 10])
    page = PageGroup(polygon=polygon, page_id=0, children=[], structure=[])
    footer = get_block_class(BlockTypes.PageFooter)(polygon=polygon, html="<p>Its text</p>")
    page.add_full_block(footer)
    page.structure = [footer.id]
    document = SimpleNamespace(pages=[page], get_block=page.get_block)
    furniture_to_text(document)
    [block] = page.structure_blocks(page)
    assert block.block_type == BlockTypes.Text and block.raw_text(document) == "Its text"


def test_letters_missing_from_the_drawn_page(tmp_path: Path) -> None:
    pytest.importorskip("marker")
    from dataopt.engines.marker.page import LettersNotDrawn, check_letters, letters

    source, pdf = tmp_path / "page.html", tmp_path / "page.pdf"
    source.write_text("<p>Office ﬁnds Москва</p>", encoding="utf-8")
    assert draw_page(source, pdf, images=True, max_pages=2).warnings == []
    few = letters("Office ﬁnds Москва") + Counter("字")
    [warning] = check_letters(few, pdf)
    assert warning.code == "letters_not_drawn" and "1 of 18 letters (such as 字)" in warning.message
    with pytest.raises(LettersNotDrawn, match="字"):
        check_letters(few + Counter({"字": 9}), pdf)


def test_effective_options_name_the_cleaned_copy() -> None:
    assert _source_options(_Pages(whole_document=True, web_page=True))["cleaned_copy"] is True
    section = [PageOrigin(unit=3)]
    book = _Pages(section, unit="section", web_page=True)
    assert _source_options(book)["cleaned_copy"] is True
    assert (book.number(0), book.units(), book.has_boxes) == (3, [3], False)
    assert "document_pdf" in _source_options(_Pages(whole_document=True))


def test_drawing(tmp_path: Path) -> None:
    pytest.importorskip("marker")
    import pypdfium2

    from dataopt.engines.marker.page import TooManyPages

    target = tmp_path / "page.pdf"
    draw_page(_page(tmp_path), target, images=True, max_pages=10)
    pdf = pypdfium2.PdfDocument(target)
    text = "".join(page.get_textpage().get_text_range() for page in pdf)
    pages = len(pdf)
    pdf.close()
    assert "Руководство" in text and "Site menu" not in text and "Secret" not in text
    assert pages > 1
    with pytest.raises(TooManyPages) as caught:
        draw_page(_page(tmp_path), target, images=True, max_pages=1)
    assert caught.value.pages == pages
    with pytest.raises(EngineError) as missing:
        draw_page(tmp_path / "none.html", target, images=True, max_pages=1)
    assert missing.value.code == ErrorCode.INVALID_REQUEST


@needs_models
def test_web_page_keeps_all_its_content(tmp_path: Path) -> None:
    from dataopt.engines.marker.engine import MarkerEngine

    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(
        input_path=_page(tmp_path),
        workdir=workdir,
        source_format="html",
        options=ConvertOptions(profile=ConversionProfile.FAST),
    )
    engine = MarkerEngine()
    result = engine.convert(request, ConversionContext(workdir=workdir))
    markdown = result.markdown
    assert result.page_count == 1 and {b.page for b in result.blocks} == {1}
    assert all(b.bbox is None for b in result.blocks)
    order = ["Руководство", "&lt;Vec", "$b_1$", "First term", "Meaning of the first"]
    order += ["Second term", "Meaning of the second", "step(0)", "step(39)", "The end."]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown
    # Nothing at the top or bottom of a drawn page is taken for a page header or footer.
    for i in range(40):
        assert f"Paragraph {i} has" in markdown
        assert f"```\nstep({i})\n    nested({i})\n```" in markdown
    for text in ("Site menu", "Secret", "dataoptmark"):
        assert text not in markdown
    assert result.warnings == []

    small = request.options.model_copy(update={"engine_options": {"max_pages": 1}})
    with pytest.raises(EngineError) as caught:
        engine.convert(
            request.model_copy(update={"options": small}), ConversionContext(workdir=workdir)
        )
    assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT
    assert "max_pages" in str(caught.value)


def _book(folder: Path) -> Path:
    """A contents page, a long chapter, a short one with code, a formula, a table and a hidden
    note, and one with only a picture."""
    from PIL import Image

    picture = io.BytesIO()
    Image.effect_noise((300, 200), 90).convert("RGB").save(picture, format="PNG")
    long = "".join(f"<p>Paragraph {i} tells a little of the story.</p>" for i in range(80))
    chapters: list[Chapter | str] = [
        Chapter('<nav epub:type="toc">List of chapters</nav>', name="nav.xhtml", properties="nav"),
        f"<h1>First Chapter</h1>{long}",
        """<h1>Second Chapter</h1><p>A &lt;Vec&gt; and <math><mfrac><mn>2</mn><mn>15</mn></mfrac>
        </math> here<a epub:type="noteref" href="#n">1</a>.</p><pre>if x:\n    y()</pre>
        <table><tr><th>Year</th><th>Units</th></tr><tr><td>2025</td><td>1024</td></tr></table>
        <aside id="n" hidden="">The hidden note.</aside>""",
        '<img src="p.png" alt=""/>',
    ]
    path = folder / "book.epub"
    path.write_bytes(build_epub(chapters, files={"OEBPS/p.png": picture.getvalue()}))
    return path


def test_drawing_a_book(tmp_path: Path) -> None:
    pytest.importorskip("marker")
    import pypdfium2

    from dataopt.engines.marker.page import TooManyPages

    target = tmp_path / "book.pdf"
    request = ConvertRequest(input_path=_book(tmp_path), workdir=tmp_path)
    context = ConversionContext(workdir=tmp_path)
    with BookContent(request) as book:
        drawn = draw_book(book, target, context, max_pages=20)
    assert drawn.pages is not None
    units = [page.unit for page in drawn.pages]
    assert units == sorted(units) and units.count(2) > 1 and set(units) == {2, 3, 4}
    pdf = pypdfium2.PdfDocument(target)
    texts = [page.get_textpage().get_text_range() for page in pdf]
    pdf.close()
    assert len(texts) == len(units)
    assert "First Chapter" in texts[0] and "Second Chapter" in texts[units.index(3)]
    assert "List of chapters" not in "".join(texts)
    with BookContent(request) as book, pytest.raises(TooManyPages):
        draw_book(book, target, context, max_pages=1)


@needs_models
def test_book_is_converted_section_by_section(tmp_path: Path) -> None:
    from dataopt.engines.marker.engine import MarkerEngine

    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(
        input_path=_book(tmp_path),
        workdir=workdir,
        source_format="epub",
        options=ConvertOptions(profile=ConversionProfile.FAST),
    )
    engine, context = MarkerEngine(), ConversionContext(workdir=workdir)
    result = engine.convert(request, context)
    markdown = result.markdown
    order = ["First Chapter", "Paragraph 0 tells", "Paragraph 79 tells", "Second Chapter"]
    order += ["&lt;Vec", "```\nif x:\n    y()\n```", "1024", "The hidden note."]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown
    assert "$\\frac{2}{15}$" in markdown
    assert "List of chapters" not in markdown and "dataoptmark" not in markdown
    assert result.page_count == 4 and result.warnings == []
    assert {b.page for b in result.blocks} == {2, 3, 4}
    assert all(b.bbox is None for b in result.blocks)
    assert next(b.page for b in result.blocks if "Second Chapter" in b.text) == 3
    assert [a.page for a in result.assets] == [4] and result.assets[0].path in markdown

    def convert(**options: object) -> ConvertedDocument:
        changed = ConvertOptions.model_validate({"profile": "fast", **options})
        return engine.convert(request.model_copy(update={"options": changed}), context)

    only = convert(pages={"first": 3, "last": 3})
    assert {b.page for b in only.blocks} == {3} and only.page_count == 4
    empty = convert(pages={"first": 1, "last": 1})
    assert [w.code for w in empty.warnings] == ["empty_document"] and empty.page_count == 4
    with pytest.raises(EngineError) as caught:
        convert(engine_options={"max_pages": 1})
    assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT
    assert "range of sections" in str(caught.value)
