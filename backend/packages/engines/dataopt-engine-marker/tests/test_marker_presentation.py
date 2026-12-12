"""Presentations: drawing slides into a PDF needs Marker and WeasyPrint (Marker's
environment); converting them also needs models (see test_marker_conversion)."""

from __future__ import annotations

import os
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
    EngineError,
    ErrorCode,
    ImageMode,
    PageRange,
)
from dataopt.engines.marker.engine import MarkerEngine
from dataopt.engines.marker.presentation import PageOrigin, draw_slides, open_presentation

MODELS = os.environ.get("DATAOPT_MARKER_TEST_MODELS")
needs_models = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_MARKER_TEST_MODELS to a prepared models directory"
)


def _deck(path: Path) -> Path:
    """Notes on the first slide, a picture on the second, the third hidden with a table and
    notes. (The same deck as in the Docling and MinerU tests.)"""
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


def test_missing_and_encrypted_files(tmp_path: Path) -> None:
    with pytest.raises(EngineError) as caught:
        open_presentation(tmp_path / "missing.pptx")
    assert caught.value.code == ErrorCode.INVALID_REQUEST
    encrypted = tmp_path / "locked.pptx"
    encrypted.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(504))
    with pytest.raises(EngineError) as caught:
        open_presentation(encrypted)
    assert caught.value.code == ErrorCode.PASSWORD_REQUIRED


def test_broken_file(tmp_path: Path) -> None:
    pytest.importorskip("pptx")
    broken = tmp_path / "broken.pptx"
    broken.write_bytes(b"not a presentation")
    with pytest.raises(EngineError) as caught:
        open_presentation(broken)
    assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def _drawable() -> None:
    pytest.importorskip("marker")
    pytest.importorskip("weasyprint")


def _page_texts(pdf: Path) -> list[str]:
    import pypdfium2

    document = pypdfium2.PdfDocument(pdf)
    try:
        return [document[i].get_textpage().get_text_range() for i in range(len(document))]
    finally:
        document.close()


def test_a_page_per_slide_and_notes_page(tmp_path: Path) -> None:
    _drawable()
    slides = draw_slides(_deck(tmp_path / "deck.pptx"), tmp_path / "slides.pdf")
    assert slides.slide_count == 3
    assert slides.pages == [
        PageOrigin(slide=1),
        PageOrigin(slide=1, notes=True),
        PageOrigin(slide=2),
        PageOrigin(slide=3, hidden=True),
        PageOrigin(slide=3, notes=True, hidden=True),
    ]
    texts = _page_texts(slides.pdf)
    assert "Quarterly review" in texts[0] and "Costs were flat" in texts[0]
    assert "Mention the new office." in texts[1] and "Quarterly" not in texts[1]
    assert "1024" in texts[3] and "Only if asked." in texts[4]


def test_selected_slides(tmp_path: Path) -> None:
    _drawable()
    slides = draw_slides(_deck(tmp_path / "deck.pptx"), tmp_path / "slides.pdf", [2])
    assert slides.slide_count == 3 and slides.pages == [PageOrigin(slide=2)]


def test_long_slide_continues_on_pages_of_the_same_slide(tmp_path: Path) -> None:
    _drawable()
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Long"
    slide.placeholders[1].text = "\n".join(f"Point {n}" for n in range(60))
    prs.slides.add_slide(prs.slide_layouts[6])  # blank: still a page
    prs.save(tmp_path / "long.pptx")
    slides = draw_slides(tmp_path / "long.pptx", tmp_path / "slides.pdf")
    assert len(slides.pages) > 2
    assert {origin.slide for origin in slides.pages[:-1]} == {1}
    assert slides.pages[-1] == PageOrigin(slide=2)


def test_line_breaks_and_lists_keep_words_apart(tmp_path: Path) -> None:
    _drawable()
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Breaks"
    body = slide.placeholders[1].text_frame
    body.text = "Line one\vline two"  # a line break inside the paragraph
    nested = body.add_paragraph()
    nested.text = "Nested point"
    nested.level = 1
    prs.save(tmp_path / "breaks.pptx")
    slides = draw_slides(tmp_path / "breaks.pptx", tmp_path / "slides.pdf")
    [text] = _page_texts(slides.pdf)
    assert "oneline" not in text.replace(" ", "")
    assert "Line one" in text and "line two" in text and "Nested point" in text


@pytest.fixture(scope="module")
def engine() -> MarkerEngine:
    pytest.importorskip("marker")
    os.environ["DATAOPT_ENGINE_MODELS_DIR"] = str(MODELS)
    return MarkerEngine()


def _deck_request(path: Path, tmp_path: Path, **options: object) -> ConvertRequest:
    return ConvertRequest(
        input_path=path,
        workdir=tmp_path,
        options=ConvertOptions.model_validate(
            {"device": "cpu", "profile": ConversionProfile.FAST, **options}
        ),
        source_format="pptx",
    )


@needs_models
def test_presentation_with_notes_and_hidden_slides(engine: MarkerEngine, tmp_path: Path) -> None:
    stages: list[str] = []
    document = engine.convert(
        _deck_request(_deck(tmp_path / "deck.pptx"), tmp_path, images=ImageMode.FILES),
        ConversionContext(
            workdir=tmp_path, report_progress=lambda _c, _t, m: stages.append(m or "")
        ),
    )
    assert document.page_count == 3
    markdown = document.markdown
    order = [
        "Quarterly review",
        "Revenue grew by 12 percent",
        "Mention the new office.",
        "Chart",
        "Backup numbers",
        "1024",
        "Only if asked.",
    ]
    positions = [markdown.index(text) for text in order]
    assert positions == sorted(positions), markdown

    def block(text: str) -> Block:
        return next(b for b in document.blocks if text in b.text)

    notes = block("Mention the new office.")
    assert notes.page == 1 and notes.metadata["content_layer"] == "notes"
    assert "content_layer" not in block("Quarterly review").metadata
    assert block("Chart").page == 2
    assert block("1024").type is BlockType.TABLE and block("1024").page == 3
    assert block("Backup numbers").metadata["content_layer"] == "invisible"
    assert block("Only if asked.").metadata["content_layer"] == "notes"
    assert all(b.bbox is None for b in document.blocks)
    assert {b.page for b in document.blocks} <= {1, 2, 3}
    assert all(asset.page in (1, 2, 3) for asset in document.assets)
    assert "drawing slides" in stages
    assert document.effective_options["markdown_includes_notes"] is True


@needs_models
def test_presentation_slide_range(engine: MarkerEngine, tmp_path: Path) -> None:
    path = _deck(tmp_path / "deck.pptx")
    document = engine.convert(
        _deck_request(path, tmp_path, pages=PageRange(first=2, last=3)),
        ConversionContext(workdir=tmp_path),
    )
    assert "Quarterly review" not in document.markdown and "1024" in document.markdown
    assert {block.page for block in document.blocks} == {2, 3}
    assert document.page_count == 3
    with pytest.raises(EngineError) as raised:
        engine.convert(
            _deck_request(path, tmp_path, pages=PageRange(first=4)),
            ConversionContext(workdir=tmp_path),
        )
    assert raised.value.code == ErrorCode.INVALID_OPTIONS


@needs_models
def test_blank_slide(engine: MarkerEngine, tmp_path: Path) -> None:
    # An empty page used to stop Marker's section header processor.
    from pptx import Presentation

    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = "Before"
    prs.slides.add_slide(prs.slide_layouts[6])
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = "After"
    prs.save(tmp_path / "blank.pptx")
    for profile in (ConversionProfile.FAST, ConversionProfile.BALANCED):
        document = engine.convert(
            _deck_request(tmp_path / "blank.pptx", tmp_path, profile=profile),
            ConversionContext(workdir=tmp_path),
        )
        assert "Before" in document.markdown and "After" in document.markdown
        assert [(w.code, w.page) for w in document.warnings] == [("empty_slide", 2)]


@needs_models
def test_presentation_cancel(engine: MarkerEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _deck_request(_deck(tmp_path / "deck.pptx"), tmp_path),
            ConversionContext(workdir=tmp_path, is_cancelled=lambda: True),
        )
