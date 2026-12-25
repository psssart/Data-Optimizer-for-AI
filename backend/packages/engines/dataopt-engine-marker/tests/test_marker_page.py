"""HTML pages: what surrounds Marker, then drawing (needs Marker) and a conversion (needs
prepared models, see ``test_marker_conversion``)."""

from __future__ import annotations

import os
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
)
from dataopt.engine_sdk.models import Block
from dataopt.engine_sdk.webpage_copy import cleaned_copy
from dataopt.engines.marker.engine import _Pages, _restore, _source_options
from dataopt.engines.marker.page import DrawnPage, draw_page, text_tag_names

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
    restored = _restore(document, DrawnPage(copy, names))
    assert restored.markdown == "&lt;Vec> or <Vector><br>\n\n```\n<Vec>\n```\n"
    [block] = restored.blocks
    assert (block.type, block.level, block.text) == (BlockType.CODE, None, "```\n<Vec>\n```")
    assert restored.warnings == []
    lost = _restore(document.model_copy(update={"markdown": "x"}), DrawnPage(copy, names))
    assert [w.code for w in lost.warnings] == ["content_not_in_markdown"]


def test_effective_options_name_the_cleaned_copy() -> None:
    assert _source_options(_Pages(whole_document=True, web_page=True))["cleaned_copy"] is True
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
