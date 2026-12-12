"""Real conversions. Need MinerU and prepared models, so they normally skip.

Run them in an engine environment with pytest installed, e.g. after
``dataopt engines install mineru``::

    <data>/engines/mineru/venv/bin/python -m pip install pytest   # or uv pip install
    DATAOPT_MINERU_TEST_MODELS=<data>/engines/mineru/models \\
        <data>/engines/mineru/venv/bin/python -m pytest -p no:cacheprovider \\
        packages/engines/dataopt-engine-mineru/tests
"""

from __future__ import annotations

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
    EngineError,
    ErrorCode,
    ImageMode,
    PageRange,
    image_links,
)

pytest.importorskip("mineru")
MODELS = os.environ.get("DATAOPT_MINERU_TEST_MODELS")
pytestmark = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_MINERU_TEST_MODELS to a prepared models directory"
)

from dataopt.engines.mineru.engine import MinerUEngine  # noqa: E402

SAMPLE = Path(__file__).parent / "data" / "sample.pdf"
FIGURE = Path(__file__).parent / "data" / "figure.pdf"


@pytest.fixture(scope="module")
def engine() -> MinerUEngine:
    os.environ["DATAOPT_ENGINE_MODELS_DIR"] = str(MODELS)
    return MinerUEngine()


def _request(tmp_path: Path, source: Path = SAMPLE, **options: object) -> ConvertRequest:
    pdf = tmp_path / source.name
    shutil.copyfile(source, pdf)
    return ConvertRequest(
        input_path=pdf,
        workdir=tmp_path,
        options=ConvertOptions.model_validate({"device": "cpu", **options}),
    )


def test_info_with_models(engine: MinerUEngine) -> None:
    info = engine.get_info()
    assert info.available, info.problems
    assert "cpu" in info.devices


def test_converts_with_page_references(engine: MinerUEngine, tmp_path: Path) -> None:
    progress: list[int] = []
    document = engine.convert(
        _request(tmp_path, profile=ConversionProfile.BALANCED),
        ConversionContext(workdir=tmp_path, report_progress=lambda c, _t, _m: progress.append(c)),
    )
    assert document.engine_id == "mineru" and document.page_count == 2
    assert "Revenue grew by 12 percent in 2025." in document.markdown

    def page_of(text: str) -> int | None:
        return next(block.page for block in document.blocks if text in block.text)

    assert page_of("Revenue grew by 12 percent in 2025.") == 1
    assert page_of("Totals are listed below: 1024 units.") == 2
    assert all(block.bbox is not None for block in document.blocks)
    assert all(block.type is not BlockType.FORMULA for block in document.blocks)
    assert progress
    assert document.effective_options["profile"] == "balanced"


def test_page_range(engine: MinerUEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _request(tmp_path, pages=PageRange(first=2, last=2)), ConversionContext(workdir=tmp_path)
    )
    assert "1024 units" in document.markdown and "Revenue" not in document.markdown
    assert {block.page for block in document.blocks} == {2}


def test_cancel(engine: MinerUEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _request(tmp_path), ConversionContext(workdir=tmp_path, is_cancelled=lambda: True)
        )
    # The cached converter still works afterwards.
    assert engine.convert(_request(tmp_path), ConversionContext(workdir=tmp_path)).page_count == 2


@pytest.mark.parametrize("images", list(ImageMode))
def test_image_modes(engine: MinerUEngine, tmp_path: Path, images: ImageMode) -> None:
    document = engine.convert(
        _request(tmp_path, FIGURE, profile=ConversionProfile.FAST, images=images),
        ConversionContext(workdir=tmp_path),
    )
    assert "Distribution of samples" in document.markdown
    assert document.effective_options["images"] == images.value
    pictures = [block for block in document.blocks if block.type is BlockType.IMAGE]
    assert len(pictures) == 1
    links = image_links(document.markdown)
    if images is ImageMode.FILES:
        assert len(links) == 1 and links == [asset.path for asset in document.assets]
        assert (tmp_path / links[0]).stat().st_size > 0
        assert links[0] in pictures[0].text
    else:
        assert links == [] and document.assets == []
        assert not (tmp_path / "images").exists() or not any((tmp_path / "images").iterdir())
        placeholder = images is ImageMode.PLACEHOLDER
        assert ("<!-- image -->" in document.markdown) is placeholder
        assert ("<!-- image -->" in pictures[0].text) is placeholder


def _deck(path: Path) -> Path:
    """Three slides: notes on the first, a picture on the second, the third hidden with a
    table and notes. (The same deck as in the Docling adapter's tests.)"""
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
        options=ConvertOptions.model_validate({"device": "cpu", **options}),
        source_format="pptx",
    )


def test_presentation_with_notes_and_hidden_slides(engine: MinerUEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _deck_request(tmp_path, images=ImageMode.FILES), ConversionContext(workdir=tmp_path)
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
    assert "<span" not in markdown and "<small>" not in markdown

    def block(text: str) -> Block:
        return next(b for b in document.blocks if text in b.text)

    notes = block("Mention the new office.")
    assert notes.page == 1 and notes.type is BlockType.PARAGRAPH
    assert notes.metadata["content_layer"] == "notes"
    assert block("Only if asked.").page == 3
    assert block("1024").type is BlockType.TABLE and block("1024").page == 3
    assert "content_layer" not in block("Quarterly review").metadata
    [asset] = document.assets
    assert asset.page == 2 and (tmp_path / asset.path).stat().st_size > 0
    assert image_links(markdown) == [asset.path]
    assert document.warnings == []
    assert document.effective_options["markdown_includes_notes"] is True
    assert "device_used" not in document.effective_options


def test_presentation_slide_range(engine: MinerUEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _deck_request(tmp_path, pages=PageRange(first=2, last=3)),
        ConversionContext(workdir=tmp_path),
    )
    assert "Quarterly review" not in document.markdown and "1024" in document.markdown
    assert {block.page for block in document.blocks} == {2, 3}
    with pytest.raises(EngineError) as raised:
        engine.convert(
            _deck_request(tmp_path, pages=PageRange(first=4)), ConversionContext(workdir=tmp_path)
        )
    assert raised.value.code == ErrorCode.INVALID_OPTIONS


def test_presentation_cancel(engine: MinerUEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _deck_request(tmp_path), ConversionContext(workdir=tmp_path, is_cancelled=lambda: True)
        )
