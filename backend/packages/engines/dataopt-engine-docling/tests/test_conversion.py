"""Real conversions. Need Docling and prepared models, so they normally skip.

Run them in an engine environment with pytest installed, e.g. after
``dataopt engines install docling``::

    <data>/engines/docling/venv/bin/python -m pip install pytest   # or uv pip install
    DATAOPT_DOCLING_TEST_MODELS=<data>/engines/docling/models HF_HUB_OFFLINE=1 \\
        <data>/engines/docling/venv/bin/python -m pytest -p no:cacheprovider \\
        packages/engines/dataopt-engine-docling/tests
"""

from __future__ import annotations

import io
import os
import shutil
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
    Block,
    BlockType,
    ConversionCancelled,
    ConversionContext,
    ConversionProfile,
    ConvertOptions,
    ConvertRequest,
    ImageMode,
    PageRange,
    image_links,
)
from dataopt.engine_sdk.testing_book import Chapter, build_epub

pytest.importorskip("docling")
MODELS = os.environ.get("DATAOPT_DOCLING_TEST_MODELS")
pytestmark = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_DOCLING_TEST_MODELS to a prepared models directory"
)

from dataopt.engines.docling.engine import DoclingEngine  # noqa: E402

SAMPLE = Path(__file__).parent / "data" / "sample.pdf"
FIGURE = Path(__file__).parent / "data" / "figure.pdf"


@pytest.fixture(scope="module")
def engine() -> DoclingEngine:
    os.environ["DATAOPT_ENGINE_MODELS_DIR"] = str(MODELS)
    return DoclingEngine()


def _request(tmp_path: Path, source: Path = SAMPLE, **options: object) -> ConvertRequest:
    pdf = tmp_path / source.name
    shutil.copyfile(source, pdf)
    return ConvertRequest(
        input_path=pdf,
        workdir=tmp_path,
        options=ConvertOptions.model_validate({"device": "cpu", **options}),
    )


def _deck(path: Path) -> Path:
    """Three slides: notes on the first, a picture on the second, the third hidden with a
    table and notes."""
    import io

    from PIL import Image
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    first = prs.slides.add_slide(prs.slide_layouts[1])
    first.shapes.title.text = "Quarterly review"
    first.placeholders[1].text = "Revenue grew by 12 percent\nCosts were flat"
    first.notes_slide.notes_text_frame.text = "Mention the new office."
    second = prs.slides.add_slide(prs.slide_layouts[5])
    second.shapes.title.text = "Chart"
    picture = io.BytesIO()
    Image.new("RGB", (200, 100), "red").save(picture, "PNG")
    picture.seek(0)
    second.shapes.add_picture(picture, Inches(1), Inches(2))
    third = prs.slides.add_slide(prs.slide_layouts[5])
    third.shapes.title.text = "Backup numbers"
    table = third.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    for row, values in enumerate([["Year", "Units"], ["2025", "1024"]]):
        for column, value in enumerate(values):
            table.cell(row, column).text = value
    third.notes_slide.notes_text_frame.text = "Only if asked."
    third._element.set("show", "0")
    prs.save(path)
    return path


def _deck_request(tmp_path: Path, **options: object) -> ConvertRequest:
    return ConvertRequest(
        input_path=_deck(tmp_path / "deck.pptx"),
        workdir=tmp_path,
        options=ConvertOptions.model_validate(options),
        source_format="pptx",
    )


def _word(path: Path) -> Path:
    """A Word document with a heading, a table, a hidden paragraph, a header, a footer and a
    footnote. python-docx cannot add footnotes, so the part is written into the package."""
    import zipfile

    from docx import Document

    document = Document()
    document.add_heading("Annual report", level=1)
    document.add_paragraph("Sales rose FOOTNOTE in spring.")
    table = document.add_table(rows=2, cols=2)
    for row, values in enumerate([["Year", "Units"], ["2025", "1024"]]):
        for column, value in enumerate(values):
            table.cell(row, column).text = value
    document.add_paragraph().add_run("Hidden remark").font.hidden = True
    document.add_paragraph("Closing words")
    document.sections[0].header.paragraphs[0].text = "ACME header"
    document.sections[0].footer.paragraphs[0].text = "Confidential footer"
    plain = path.with_suffix(".plain.docx")
    document.save(plain)

    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    note = '<w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve"> Source: survey.</w:t></w:r>'
    footnotes = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:footnotes {w}>'
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p>'
        '</w:footnote><w:footnote w:type="continuationSeparator" w:id="0"><w:p><w:r>'
        "<w:continuationSeparator/></w:r></w:p></w:footnote>"
        f'<w:footnote w:id="1"><w:p>{note}</w:p></w:footnote></w:footnotes>'
    )
    ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
    with zipfile.ZipFile(plain) as source, zipfile.ZipFile(path, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "word/document.xml":
                reference = '</w:t></w:r><w:r><w:footnoteReference w:id="1"/></w:r><w:r><w:t>'
                data = data.replace(b"FOOTNOTE", reference.encode())
            elif info.filename == "word/_rels/document.xml.rels":
                extra = f'<Relationship Id="rIdNotes" Type="{rel}" Target="footnotes.xml"/>'
                data = data.replace(b"</Relationships>", f"{extra}</Relationships>".encode())
            elif info.filename == "[Content_Types].xml":
                extra = f'<Override PartName="/word/footnotes.xml" ContentType="{ct}"/>'
                data = data.replace(b"</Types>", f"{extra}</Types>".encode())
            target.writestr(info, data)
        target.writestr("word/footnotes.xml", footnotes)
    plain.unlink()
    return path


def test_word_document_is_one_page_with_notes_last(engine: DoclingEngine, tmp_path: Path) -> None:
    request = ConvertRequest(
        input_path=_word(tmp_path / "report.docx"),
        workdir=tmp_path,
        options=ConvertOptions.model_validate({}),
        source_format="docx",
    )
    document = engine.convert(request, ConversionContext(workdir=tmp_path))
    assert document.page_count == 1
    assert {b.page for b in document.blocks} == {1}
    markdown = document.markdown
    order = ["Annual report", "Sales rose", "1024", "Hidden remark", "Closing words", "survey."]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown
    assert markdown.rstrip().endswith("Source: survey."), markdown
    assert "ACME header" not in markdown and "Confidential footer" not in markdown

    def block(text: str) -> Block:
        return next(b for b in document.blocks if text in b.text)

    assert block("ACME header").type is BlockType.PAGE_HEADER
    assert block("Confidential footer").type is BlockType.PAGE_FOOTER
    assert block("survey.").type is BlockType.FOOTNOTE
    assert block("1024").type is BlockType.TABLE
    assert block("Hidden remark").metadata["content_layer"] == "invisible"
    assert document.effective_options["markdown_includes_notes"] is True


def test_presentation_with_notes_and_hidden_slides(engine: DoclingEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _deck_request(tmp_path, images=ImageMode.FILES), ConversionContext(workdir=tmp_path)
    )
    assert document.page_count == 3
    markdown = document.markdown
    order = [
        "# Quarterly review",
        "Revenue grew by 12 percent",
        "Mention the new office.",
        "# Chart",
        "![Image](images/picture-1.png)",
        "# Backup numbers",
        "1024",
        "Only if asked.",
    ]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown

    def block(text: str) -> Block:
        return next(b for b in document.blocks if text in b.text)

    assert block("Mention the new office.").page == 1
    assert block("Mention the new office.").metadata["content_layer"] == "notes"
    assert block("1024").type is BlockType.TABLE and block("1024").page == 3
    assert block("Backup numbers").metadata["content_layer"] == "invisible"
    assert "content_layer" not in block("Quarterly review").metadata
    assert [(a.path, a.page) for a in document.assets] == [("images/picture-1.png", 2)]
    assert (tmp_path / "images" / "picture-1.png").stat().st_size > 0
    assert document.warnings == []
    assert document.effective_options["markdown_includes_notes"] is True
    assert "device_used" not in document.effective_options


def test_presentation_slide_range(engine: DoclingEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _deck_request(tmp_path, pages=PageRange(first=2, last=3)),
        ConversionContext(workdir=tmp_path),
    )
    assert "Quarterly review" not in document.markdown and "Only if asked." in document.markdown
    assert {block.page for block in document.blocks} == {2, 3}


def test_presentation_cancel(engine: DoclingEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _deck_request(tmp_path), ConversionContext(workdir=tmp_path, is_cancelled=lambda: True)
        )


def _workbook(path: Path) -> Path:
    """Four sheets: values with a comment, an empty sheet, a hidden sheet, a lone cell."""
    from openpyxl import Workbook
    from openpyxl.comments import Comment

    book = Workbook()
    plan = book.active
    plan.title = "Plan"
    plan.append(["Item", "Share", "Price"])
    plan.append(["Tea", 0.125, 1234.5])
    plan["B2"].number_format = "0.00%"
    plan["C2"].number_format = '"$"#,##0.00'
    plan["A2"].comment = Comment("Checked by Ann", "Ann")
    book.create_sheet("Empty")
    archive = book.create_sheet("Archive")
    archive.append(["Year", "Revenue"])
    archive.append([2023, 980])
    archive.sheet_state = "hidden"
    book.create_sheet("Single")["C3"] = "Lonely"
    book.save(path)
    return path


def _workbook_request(tmp_path: Path, **options: object) -> ConvertRequest:
    return ConvertRequest(
        input_path=_workbook(tmp_path / "book.xlsx"),
        workdir=tmp_path,
        options=ConvertOptions.model_validate(options),
        source_format="xlsx",
    )


def test_workbook_sheets_are_named_pages(engine: DoclingEngine, tmp_path: Path) -> None:
    document = engine.convert(_workbook_request(tmp_path), ConversionContext(workdir=tmp_path))
    assert document.page_count == 4
    markdown = document.markdown
    order = ["## Plan", "12.50%", "$1,234.50", "Checked by Ann", "## Archive", "980", "## Single"]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown
    assert "Empty" not in markdown

    def block(text: str) -> Block:
        return next(b for b in document.blocks if text in b.text)

    assert block("## Plan").type is BlockType.HEADING and block("## Plan").level == 2
    assert block("Checked by Ann").page == 1
    assert block("Checked by Ann").metadata["content_layer"] == "notes"
    assert block("## Archive").page == 3 and block("980").page == 3
    assert block("980").metadata["content_layer"] == "invisible"
    assert block("Lonely").page == 4
    assert [(w.code, w.page) for w in document.warnings] == [("empty_sheet", 2)]
    assert document.effective_options["markdown_includes_hidden_sheets"] is True
    assert "device_used" not in document.effective_options


def test_workbook_sheet_range(engine: DoclingEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _workbook_request(tmp_path, pages=PageRange(first=3, last=4)),
        ConversionContext(workdir=tmp_path),
    )
    assert "## Plan" not in document.markdown and "## Archive" in document.markdown
    assert {block.page for block in document.blocks} == {3, 4}


def test_workbook_cancel(engine: DoclingEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _workbook_request(tmp_path),
            ConversionContext(workdir=tmp_path, is_cancelled=lambda: True),
        )


def test_info_with_models(engine: DoclingEngine) -> None:
    info = engine.get_info()
    assert info.available, info.problems
    assert "cpu" in info.devices


def test_converts_with_page_references(engine: DoclingEngine, tmp_path: Path) -> None:
    progress: list[int] = []
    document = engine.convert(
        _request(tmp_path, profile=ConversionProfile.BALANCED),
        ConversionContext(workdir=tmp_path, report_progress=lambda c, _t, _m: progress.append(c)),
    )
    assert document.engine_id == "docling" and document.page_count == 2
    assert "Revenue grew by 12 percent in 2025." in document.markdown

    def page_of(text: str) -> int | None:
        return next(block.page for block in document.blocks if text in block.text)

    assert page_of("Revenue grew by 12 percent in 2025.") == 1
    assert page_of("Totals are listed below: 1024 units.") == 2
    assert all(block.bbox is not None for block in document.blocks)
    assert all(block.type is not BlockType.FORMULA for block in document.blocks)
    assert progress
    assert document.effective_options["profile"] == "balanced"


def test_page_range(engine: DoclingEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _request(tmp_path, pages=PageRange(first=2, last=2)), ConversionContext(workdir=tmp_path)
    )
    assert "1024 units" in document.markdown and "Revenue" not in document.markdown
    assert {block.page for block in document.blocks} == {2}


def test_cancel(engine: DoclingEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _request(tmp_path), ConversionContext(workdir=tmp_path, is_cancelled=lambda: True)
        )
    # The cached converter still works afterwards.
    assert engine.convert(_request(tmp_path), ConversionContext(workdir=tmp_path)).page_count == 2


@pytest.mark.parametrize("images", list(ImageMode))
def test_image_modes(engine: DoclingEngine, tmp_path: Path, images: ImageMode) -> None:
    document = engine.convert(
        _request(tmp_path, FIGURE, images=images), ConversionContext(workdir=tmp_path)
    )
    assert "Figure 1: Distribution of samples." in document.markdown
    assert document.effective_options["images"] == images.value
    pictures = [block for block in document.blocks if block.type is BlockType.IMAGE]
    assert len(pictures) == 1
    if images is ImageMode.FILES:
        assert [asset.path for asset in document.assets] == ["images/picture-1.png"]
        assert (tmp_path / "images" / "picture-1.png").stat().st_size > 0
        assert image_links(document.markdown) == ["images/picture-1.png"]
        assert pictures[0].text == "![Image](images/picture-1.png)"
    else:
        assert document.assets == [] and not (tmp_path / "images").exists()
        assert image_links(document.markdown) == []
        assert ("<!-- image -->" in document.markdown) is (images is ImageMode.PLACEHOLDER)


def _page(folder: Path) -> Path:
    """A page with what engines treat in their own ways: text before the first heading, a
    menu, hidden text, code in a list, a formula, a relative link and pictures. (The same
    page as in the MinerU adapter's tests.)"""
    from PIL import Image

    folder.mkdir()
    (folder / "pics").mkdir()
    Image.new("RGB", (80, 40), "red").save(folder / "pics" / "a.png")
    Image.new("RGB", (80, 40), "red").save(folder.parent / "outside.png")
    path = folder / "page.html"
    path.write_text(
        """<!DOCTYPE html><title>Tab</title><nav>Site menu</nav><p>Words first</p>
        <main><h1>Guide</h1><p>See <a href="other.html">more</a> and <math><semantics><mi>b</mi>
        <annotation encoding="application/x-tex">b_1</annotation></semantics></math>.</p>
        <p hidden>Secret</p><img src="pics/a.png" alt="Red box"><img src="../outside.png"></main>
        <ul><li>Run<pre><code class="language-sh">make a
  make b</code></pre></li></ul><div class="sidebar menu">Short</div>
        <table><tr><th>Year<th>Units<tr><td>2025<td>1024</table>""",
        encoding="utf-8",
    )
    return path


def test_web_page_keeps_its_content_only(engine: DoclingEngine, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(
        input_path=_page(tmp_path / "site"),
        workdir=workdir,
        options=ConvertOptions.model_validate({"device": "cpu"}),
        source_format="html",
    )
    document = engine.convert(request, ConversionContext(workdir=workdir))
    markdown = document.markdown
    order = ["Words first", "# Guide", "$b_1$", "Red box", "make a\n", "Short", "1024"]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown
    assert "make a\n" in markdown and "```sh" in markdown
    for text in ("Site menu", "Secret", "Tab", "<a id", "dataoptmark", str(tmp_path)):
        assert text not in markdown
    assert document.page_count == 1 and {b.page for b in document.blocks} == {1}
    assert len(document.assets) == 1 and document.assets[0].path in markdown
    assert [w.code for w in document.warnings] == ["images_outside_folder"]
    # The cleaned copy is gone: only the picture stays.
    assert [p.name for p in workdir.iterdir()] == ["images"]


def _png(width: int) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, 40), "red").save(buffer, format="PNG")
    return buffer.getvalue()


def _book(path: Path) -> Path:
    """A cover, a contents page, two chapters with a picture each, code, a formula, a note."""
    chapters: list[Chapter | str] = [
        '<svg viewBox="0 0 9 9"><image href="one.png"/></svg>',
        Chapter(
            '<nav epub:type="toc"><a href="a.xhtml">List of chapters</a></nav>',
            name="nav.xhtml",
            properties="nav",
        ),
        """<h1>Chapter One</h1><p>It began<a epub:type="noteref" href="#n">1</a>, as
        <a href="b.xhtml">later</a> told.</p><img src="one.png" alt=""/>
        <ol><li><p>Run</p><pre><code class="language-sh">make a
  make b</code></pre></li></ol>
        <aside epub:type="footnote" id="n" hidden="">The hidden note.</aside>""",
        """<h2>Chapter Two</h2><table><tr><th>Year</th><th>Units</th></tr><tr><td>2025</td>
        <td>1024</td></tr></table><p>So <math><semantics><mi>b</mi><annotation
        encoding="application/x-tex">b_1</annotation></semantics></math> holds.</p>
        <img src="two.png" alt=""/>""",
    ]
    path.write_bytes(
        build_epub(chapters, files={"OEBPS/one.png": _png(40), "OEBPS/two.png": _png(80)})
    )
    return path


def test_book_is_converted_section_by_section(engine: DoclingEngine, tmp_path: Path) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(
        input_path=_book(tmp_path / "book.epub"),
        workdir=workdir,
        options=ConvertOptions.model_validate({"device": "cpu"}),
        source_format="epub",
    )
    document = engine.convert(request, ConversionContext(workdir=workdir))
    markdown = document.markdown
    order = ["# Chapter One", "It began", "make a\n", "The hidden note.", "## Chapter Two", "1024"]
    positions = [markdown.index(text) for text in [*order, "$b_1$"]]
    assert positions == sorted(positions), markdown
    for text in ("List of chapters", "b.xhtml", "<a id", "dataoptmark", str(tmp_path)):
        assert text not in markdown
    assert document.page_count == 4 and document.warnings == []
    assert {b.page for b in document.blocks} == {1, 3, 4}
    assert next(b.page for b in document.blocks if "Chapter Two" in b.text) == 4
    # Each section keeps its own pictures.
    assert [a.page for a in document.assets] == [1, 3, 4]
    written = [(workdir / a.path).read_bytes() for a in document.assets]
    assert written[0] == written[1] != written[2]
    assert all(a.path in markdown for a in document.assets)
