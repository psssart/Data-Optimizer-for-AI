"""Real conversions. Need Docling and prepared models, so they normally skip.

Run them in an engine environment with pytest installed, e.g. after
``dataopt engines install docling``::

    <data>/engines/docling/venv/bin/python -m pip install pytest   # or uv pip install
    DATAOPT_DOCLING_TEST_MODELS=<data>/engines/docling/models HF_HUB_OFFLINE=1 \\
        <data>/engines/docling/venv/bin/python -m pytest -p no:cacheprovider \\
        packages/engines/dataopt-engine-docling/tests
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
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
