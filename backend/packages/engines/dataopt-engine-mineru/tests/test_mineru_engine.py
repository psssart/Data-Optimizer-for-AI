"""Adapter behaviour that does not need MinerU installed."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from dataopt.engine_sdk import (
    BlockType,
    ConversionContext,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    hardware,
)
from dataopt.engine_sdk.hardware import NvidiaGpu
from dataopt.engines.mineru import engine as engine_module
from dataopt.engines.mineru.engine import (
    MODEL_LICENSES,
    PREPARED_MARKER,
    MinerUEngine,
    _bbox,
    _blocks,
    _device_warnings,
    _displayed_text,
    _environment,
    _models_problem,
    _note_count,
    _option_warnings,
    _plain_text,
)
from dataopt.engines.mineru.options import resolve_settings

HAS_MINERU = importlib.util.find_spec("mineru") is not None


@pytest.mark.skipif(HAS_MINERU, reason="checks the report without MinerU")
def test_info_without_mineru() -> None:
    info = MinerUEngine().get_info()
    assert info.id == "mineru" and not info.available
    assert info.problems == ["The mineru package is not installed in this environment."]
    assert info.model_licenses == MODEL_LICENSES
    assert info.capabilities.formulas and info.capabilities.page_refs
    assert info.capabilities.formats == ("pdf", "pptx", "docx", "xlsx")


def test_format_it_cannot_read_fails_first(tmp_path: Path) -> None:
    request = ConvertRequest(input_path=tmp_path / "a.html", workdir=tmp_path, source_format="html")
    with pytest.raises(EngineError) as raised:
        MinerUEngine().convert(request, ConversionContext(workdir=tmp_path))
    assert raised.value.code == ErrorCode.UNSUPPORTED_FORMAT


def test_models_problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module, "_torch_installed", lambda: False)  # see the next test
    monkeypatch.delenv("DATAOPT_ENGINE_MODELS_DIR", raising=False)
    assert _models_problem("4.3.0") is None  # outside the application

    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path))
    problem = _models_problem("4.3.0")
    assert problem == "Models are not downloaded yet."

    (tmp_path / PREPARED_MARKER).write_text(json.dumps({"mineru": "4.2.0"}))
    problem = _models_problem("4.3.0")
    assert problem and "MinerU 4.2.0" in problem
    assert _models_problem("4.2.0") is None


def test_models_problem_after_gpu_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path))
    (tmp_path / PREPARED_MARKER).write_text(json.dumps({"mineru": "4.3.0"}))
    monkeypatch.setattr(engine_module, "_torch_installed", lambda: False)
    assert _models_problem("4.3.0") is None
    monkeypatch.setattr(engine_module, "_torch_installed", lambda: True)
    problem = _models_problem("4.3.0")
    assert problem and "GPU support" in problem
    marker = {"mineru": "4.3.0", "small_backend": "onnx"}
    (tmp_path / PREPARED_MARKER).write_text(json.dumps(marker))
    assert _models_problem("4.3.0") is None


def test_invalid_options_fail_before_mineru_is_needed(tmp_path: Path) -> None:
    request = ConvertRequest(
        input_path=tmp_path / "in.pdf",
        workdir=tmp_path,
        options=ConvertOptions(engine_options={"tier": "turbo"}),
    )
    with pytest.raises(EngineError) as caught:
        MinerUEngine().convert(request, ConversionContext(workdir=tmp_path))
    assert caught.value.code == ErrorCode.INVALID_OPTIONS


def test_environment(tmp_path: Path) -> None:
    outside = _environment(None, "auto")
    assert "MINERU_HOME" not in outside and "MINERU_MODEL_SOURCE" not in outside
    assert outside["MINERU_MODEL_SMALL_BACKEND"] == "auto"

    inside = _environment(tmp_path, "cpu")
    assert inside["MINERU_MODEL_SOURCE"] == "local"
    assert inside["MINERU_MODEL_BASE_DIR"] == str(tmp_path)
    assert Path(inside["MINERU_HOME"]).parent == tmp_path
    assert inside["MINERU_MODEL_ONNX_DEVICE"] == inside["MINERU_LLAMA_CPP_BACKEND"] == "cpu"
    assert inside["MINERU_MODEL_SMALL_BACKEND"] == "onnx"


def test_device_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    gpu = NvidiaGpu("NVIDIA GeForce RTX 3070 Ti", 8192)
    monkeypatch.setattr(hardware, "detect_nvidia_gpus", lambda: [gpu])
    on_cpu = {"small_backend": "onnx", "device_used": "cpu", "device_reason": "cpu"}
    assert _device_warnings({"device_used": "gpu"}, "auto") == []
    assert _device_warnings(on_cpu, "cpu") == []  # asked for

    monkeypatch.setattr(engine_module, "_torch_installed", lambda: False)
    [warning] = _device_warnings(on_cpu, "auto")
    assert warning.code == "gpu_unused"
    assert "RTX 3070 Ti, 8 GB" in warning.message
    assert "dataopt engines install mineru" in warning.message

    monkeypatch.setattr(engine_module, "_torch_installed", lambda: True)
    [warning] = _device_warnings(on_cpu, "auto")
    assert "could not use it (cpu)" in warning.message

    monkeypatch.setattr(hardware, "detect_nvidia_gpus", lambda: [])
    assert _device_warnings(on_cpu, "auto") == []


def test_device_is_fixed_per_worker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path))
    for key in _environment(tmp_path, "cpu"):
        monkeypatch.delenv(key, raising=False)
    engine = MinerUEngine()
    assert engine._configure("cpu") == []
    assert engine._configure("cpu") == []
    [warning] = engine._configure("auto")
    assert warning.code == "device_fixed"


def test_option_warnings(tmp_path: Path) -> None:
    options = ConvertOptions(languages=["de"], device="cuda")
    request = ConvertRequest(input_path=tmp_path / "a.pdf", workdir=tmp_path, options=options)
    codes = [w.code for w in _option_warnings(request, resolve_settings(options))]
    assert codes == ["ocr_languages_ignored", "device_auto"]


def test_no_generated_descriptions_warning_for_presentations(tmp_path: Path) -> None:
    options = ConvertOptions(engine_options={"tier": "advanced", "image_analysis": True})
    request = ConvertRequest(input_path=tmp_path / "a.pptx", workdir=tmp_path, options=options)
    settings = resolve_settings(options)
    assert [w.code for w in _option_warnings(request, settings)] == ["generated_image_descriptions"]
    assert _option_warnings(request, settings, "pptx") == []


def test_bbox_is_scaled_to_points() -> None:
    box = _bbox((0.1, 0.2, 0.5, 1.0), (600.0, 800.0))
    assert box is not None
    assert (box.x0, box.y0, box.x1, box.y1) == pytest.approx((60, 160, 300, 800))
    assert _bbox(None, (600.0, 800.0)) is None
    assert _bbox((0, 0, 1, 1), None) is None


def _span(text: str) -> SimpleNamespace:
    return SimpleNamespace(content=text)


def _block(kind: str, text: str, bbox: tuple[float, ...], **extra: object) -> SimpleNamespace:
    return SimpleNamespace(type=kind, bbox=bbox, index=0, content=[_span(text)], **extra)


def test_plain_text_joins_spans() -> None:
    assert _plain_text(_block("footer", " Page 3 ", (0, 0.9, 1, 1))) == "Page 3"


def test_blocks_map_types(monkeypatch: pytest.MonkeyPatch) -> None:
    # Stand-ins for docvortex's renderer: page furniture renders empty, as in docvortex.
    fakes = {
        "docvortex": ModuleType("docvortex"),
        "docvortex.options": ModuleType("docvortex.options"),
        "docvortex.render": ModuleType("docvortex.render"),
        "docvortex.render.markdown": ModuleType("docvortex.render.markdown"),
    }
    fakes["docvortex.options"].LatexDelimitersConfig = object  # type: ignore[attr-defined]
    fakes["docvortex.render.markdown"].render_single_block = lambda block, **_: ""  # type: ignore[attr-defined]
    for name, module in fakes.items():
        monkeypatch.setitem(sys.modules, name, module)
    page = SimpleNamespace(
        page_idx=4,
        blocks=[
            _block("paragraph_title", "Intro", (0, 0.1, 1, 0.2), level=2),
            _block("page_number", "5", (0.4, 0.95, 0.6, 1)),
            _block("aside_text", "arXiv:1234", (0, 0.3, 0.05, 0.7)),
        ],
    )
    blocks = _blocks(SimpleNamespace(pages=[page]), {4: (100.0, 200.0)}, frozenset({(4, 0)}))
    assert [(b.type, b.page, b.text) for b in blocks] == [
        (BlockType.HEADING, 5, "Intro"),
        (BlockType.PAGE_FOOTER, 5, "5"),
        (BlockType.OTHER, 5, "arXiv:1234"),
    ]
    assert blocks[0].level == 2 and blocks[0].metadata["mineru_type"] == "paragraph_title"
    assert blocks[1].metadata["in_markdown"] is False
    assert blocks[0].metadata["content_layer"] == "notes"
    assert "content_layer" not in blocks[1].metadata
    assert blocks[2].bbox is not None and blocks[2].bbox.y1 == pytest.approx(140)


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _notes(kind: str, *texts: str) -> str:
    separators = (
        f'<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{kind}>'
        f'<w:{kind} w:type="continuationSeparator" w:id="0"><w:p/></w:{kind}>'
    )
    notes = "".join(
        f'<w:{kind} w:id="{i}"><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:{kind}>'
        for i, text in enumerate(texts, start=1)
    )
    return f"<w:{kind}s {_W}>{separators}{notes}</w:{kind}s>"


def test_note_count(tmp_path: Path) -> None:
    import zipfile

    path = tmp_path / "a.docx"
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("word/document.xml", f"<w:document {_W}/>")
        package.writestr("word/footnotes.xml", _notes("footnote", "One.", "Two.", " "))
        package.writestr("word/endnotes.xml", _notes("endnote", "Three."))
    assert _note_count(path) == 3  # separators and empty notes left out

    with zipfile.ZipFile(path, "w") as package:
        package.writestr("word/document.xml", f"<w:document {_W}/>")
    assert _note_count(path) == 0
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("word/footnotes.xml", "<not xml")
    assert _note_count(path) == 0
    path.write_bytes(b"not a zip")
    assert _note_count(path) == 0


def _cell(
    value: object, fmt_id: int = 0, number_format: str = "General", kind: str = "n"
) -> object:
    """A stand-in for an openpyxl cell: value, data type, style id and format code."""
    return SimpleNamespace(
        value=value,
        data_type=kind,
        _style=SimpleNamespace(numFmtId=fmt_id),
        number_format=number_format,
    )


def test_displayed_text_of_cells() -> None:
    from datetime import datetime, timedelta

    assert _displayed_text(_cell(0.125, 10, "0.00%"), False) == "12.50%"
    assert _displayed_text(_cell(1234.5, 165, '"$"#,##0.00'), False) == "$1,234.50"
    # The built-in short date (openpyxl: mm-dd-yy) is written as ISO, as in the baseline.
    assert _displayed_text(_cell(datetime(2024, 12, 14), 14, "mm-dd-yy"), False) == "2024-12-14"
    assert _displayed_text(_cell(datetime(2024, 12, 14), 14, "mm-dd-yy"), True) == "2024-12-14"
    assert _displayed_text(_cell(timedelta(hours=36), 164, "[h]:mm"), False) == "36:00"
    assert _displayed_text(_cell(True, kind="b"), False) == "TRUE"
    assert _displayed_text(_cell(1 / 3), False) == "0.333333333333333"
    assert _displayed_text(_cell(5, 164, ";;;"), False) == ""  # hidden by its format
    assert _displayed_text(_cell("ok", 164, '"Status: "@'), False) == "Status: ok"


def test_displayed_text_keeps_minerus_own() -> None:
    assert _displayed_text(_cell(None), False) is None
    assert _displayed_text(_cell("#DIV/0!", 10, "0.00%", kind="e"), False) is None
    assert _displayed_text(_cell("plain"), False) is None
    assert _displayed_text(_cell(["rich", "text"]), False) is None
