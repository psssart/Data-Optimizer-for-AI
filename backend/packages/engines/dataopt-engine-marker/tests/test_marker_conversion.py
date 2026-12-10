"""Real conversions. Need Marker and prepared models, so they normally skip.

Run them in an engine environment with pytest installed, e.g. after
``dataopt engines install marker``::

    <data>/engines/marker/venv/bin/python -m pip install pytest   # or uv pip install
    DATAOPT_MARKER_TEST_MODELS=<data>/engines/marker/models \\
        <data>/engines/marker/venv/bin/python -m pytest -p no:cacheprovider \\
        packages/engines/dataopt-engine-marker/tests

Only the fast mode runs here; the VLM modes also need llama-server.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
    ConversionCancelled,
    ConversionContext,
    ConversionProfile,
    ConvertOptions,
    ConvertRequest,
    ImageMode,
    PageRange,
    image_links,
)

pytest.importorskip("marker")
MODELS = os.environ.get("DATAOPT_MARKER_TEST_MODELS")
pytestmark = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_MARKER_TEST_MODELS to a prepared models directory"
)

from dataopt.engines.marker.engine import MarkerEngine  # noqa: E402

SAMPLE = Path(__file__).parent / "data" / "sample.pdf"
FIGURE = Path(__file__).parent / "data" / "figure.pdf"


@pytest.fixture(scope="module")
def engine() -> MarkerEngine:
    os.environ["DATAOPT_ENGINE_MODELS_DIR"] = str(MODELS)
    return MarkerEngine()


def _request(tmp_path: Path, source: Path = SAMPLE, **options: object) -> ConvertRequest:
    pdf = tmp_path / source.name
    shutil.copyfile(source, pdf)
    return ConvertRequest(
        input_path=pdf,
        workdir=tmp_path,
        options=ConvertOptions.model_validate({"device": "cpu", **options}),
    )


def test_info_with_models(engine: MarkerEngine) -> None:
    info = engine.get_info()
    assert info.available, info.problems


def test_converts_with_page_references(engine: MarkerEngine, tmp_path: Path) -> None:
    stages: list[str] = []
    document = engine.convert(
        _request(tmp_path, profile=ConversionProfile.FAST),
        ConversionContext(
            workdir=tmp_path, report_progress=lambda _c, _t, m: stages.append(m or "")
        ),
    )
    assert document.engine_id == "marker" and document.page_count == 2
    assert "Revenue grew by 12 percent in 2025." in document.markdown

    def page_of(text: str) -> int | None:
        return next(block.page for block in document.blocks if text in block.text)

    assert page_of("Revenue grew by 12 percent in 2025.") == 1
    assert page_of("Totals are listed below: 1024 units.") == 2
    assert all(block.bbox is not None for block in document.blocks)
    assert "layout and OCR" in stages and "rendering Markdown" in stages
    assert document.effective_options["mode"] == "fast"


def test_page_range(engine: MarkerEngine, tmp_path: Path) -> None:
    document = engine.convert(
        _request(tmp_path, pages=PageRange(first=2, last=2)), ConversionContext(workdir=tmp_path)
    )
    assert "1024 units" in document.markdown and "Revenue" not in document.markdown
    assert {block.page for block in document.blocks} == {2}


def test_cancel(engine: MarkerEngine, tmp_path: Path) -> None:
    with pytest.raises(ConversionCancelled):
        engine.convert(
            _request(tmp_path), ConversionContext(workdir=tmp_path, is_cancelled=lambda: True)
        )
    # The cached models still work afterwards.
    assert engine.convert(_request(tmp_path), ConversionContext(workdir=tmp_path)).page_count == 2


@pytest.mark.parametrize("images", list(ImageMode))
def test_image_modes(engine: MarkerEngine, tmp_path: Path, images: ImageMode) -> None:
    # Marker's layout model may not detect this figure; the modes must agree either way.
    document = engine.convert(
        _request(tmp_path, FIGURE, profile=ConversionProfile.FAST, images=images),
        ConversionContext(workdir=tmp_path),
    )
    assert "Figure 1: Distribution of samples." in document.markdown
    assert document.effective_options["images"] == images.value
    written = sorted(p.name for p in tmp_path.iterdir() if p.suffix == ".jpeg")
    if images is ImageMode.FILES:
        links = image_links(document.markdown)
        assert links == [asset.path for asset in document.assets]
        assert written == sorted(links)
    else:
        assert document.assets == [] and written == []
        assert image_links(document.markdown) == []
        if images is ImageMode.OFF:
            assert "<!-- image -->" not in document.markdown
