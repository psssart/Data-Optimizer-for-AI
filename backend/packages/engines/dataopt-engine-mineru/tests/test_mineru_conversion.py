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
