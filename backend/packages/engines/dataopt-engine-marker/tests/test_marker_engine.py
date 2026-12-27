"""Adapter behaviour that does not need Marker installed."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from dataopt.engine_sdk import (
    ConversionContext,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    PageRange,
)
from dataopt.engines.marker.engine import (
    MODEL_LICENSES,
    PREPARED_MARKER,
    MarkerEngine,
    _bbox,
    _check_pdf,
    _draw_sheets,
    _environment,
    _hidden_warning,
    _llama_server,
    _models_problem,
    _NoNewSession,
    _option_warnings,
    _page_range,
    _Pages,
    _processor_label,
    _watch_vlm,
    _write_assets,
)
from dataopt.engines.marker.options import resolve_settings
from dataopt.engines.marker.presentation import PageOrigin

HAS_MARKER = importlib.util.find_spec("marker") is not None
SAMPLE = Path(__file__).parent / "data" / "sample.pdf"


def _request(tmp_path: Path, path: Path = SAMPLE, **options: object) -> ConvertRequest:
    return ConvertRequest(
        input_path=path, workdir=tmp_path, options=ConvertOptions.model_validate(options)
    )


@pytest.mark.skipif(HAS_MARKER, reason="checks the report without Marker")
def test_info_without_marker() -> None:
    info = MarkerEngine().get_info()
    assert info.id == "marker" and not info.available
    assert info.problems == ["The marker-pdf package is not installed in this environment."]
    assert info.model_licenses == MODEL_LICENSES
    assert info.capabilities.formulas and info.capabilities.page_refs
    assert info.capabilities.formats == ("pdf", "pptx", "docx", "xlsx", "html", "epub")


def test_format_it_cannot_read_fails_first(tmp_path: Path) -> None:
    request = ConvertRequest(input_path=tmp_path / "a.odt", workdir=tmp_path, source_format="odt")
    with pytest.raises(EngineError) as caught:
        MarkerEngine().convert(request, ConversionContext(workdir=tmp_path))
    assert caught.value.code == ErrorCode.UNSUPPORTED_FORMAT


def test_models_problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATAOPT_ENGINE_MODELS_DIR", raising=False)
    assert _models_problem("2.2.1") is None  # outside the application

    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path))
    problem = _models_problem("2.2.1")
    assert problem == "Models are not downloaded yet."

    (tmp_path / PREPARED_MARKER).write_text(json.dumps({"marker": "2.1.0"}))
    problem = _models_problem("2.2.1")
    assert problem and "Marker 2.1.0" in problem
    assert _models_problem("2.1.0") is None


def test_invalid_options_fail_before_marker_is_needed(tmp_path: Path) -> None:
    request = _request(tmp_path, engine_options={"mode": "turbo"})
    with pytest.raises(EngineError) as caught:
        MarkerEngine().convert(request, ConversionContext(workdir=tmp_path))
    assert caught.value.code == ErrorCode.INVALID_OPTIONS


def test_environment(tmp_path: Path) -> None:
    outside = _environment(None, "auto", offline=True)
    assert outside == {"SURYA_INFERENCE_BACKEND": "llamacpp"}

    inside = _environment(tmp_path, "cpu", offline=True)
    assert inside["HF_HOME"] == str(tmp_path / "hf")
    assert inside["XDG_CACHE_HOME"] == str(tmp_path / "cache")
    assert inside["HF_HUB_OFFLINE"] == "1" and inside["LLAMA_CPP_NGL"] == "0"
    assert "HF_HUB_OFFLINE" not in _environment(tmp_path, "auto", offline=False)


def test_device_is_fixed_per_worker(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path))
    monkeypatch.setenv("SURYA_INFERENCE_URL", "http://example.invalid")
    for key in _environment(tmp_path, "cpu", offline=True):
        monkeypatch.delenv(key, raising=False)
    engine = MarkerEngine()
    assert engine._configure("cpu", offline=True) == []
    assert "SURYA_INFERENCE_URL" not in os.environ
    assert os.environ["HF_HOME"] == str(tmp_path / "hf")
    assert engine._configure("cpu", offline=True) == []
    [warning] = engine._configure("auto", offline=True)
    assert warning.code == "device_fixed"


def test_option_warnings(tmp_path: Path) -> None:
    request = _request(tmp_path, languages=["de"], device="cuda")
    assert [w.code for w in _option_warnings(request)] == ["ocr_languages_ignored", "device_auto"]
    assert _option_warnings(_request(tmp_path)) == []


def test_llama_server_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # PATH lookup on Windows only finds names with a PATHEXT extension.
    binary = tmp_path / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
    binary.write_text("#!/bin/sh\n")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.delenv("LLAMA_CPP_BINARY", raising=False)

    def settings(**engine_options: object) -> object:
        return resolve_settings(
            ConvertOptions(profile="high_accuracy", engine_options=engine_options)
        )

    with pytest.raises(EngineError) as caught:
        _llama_server(settings())  # type: ignore[arg-type]
    assert caught.value.code == ErrorCode.ENGINE_UNAVAILABLE
    assert "llama_server engine option" in caught.value.message

    assert _llama_server(settings(llama_server=str(binary))) == str(binary)  # type: ignore[arg-type]
    with pytest.raises(EngineError, match="llama_server option"):
        _llama_server(settings(llama_server=str(tmp_path / "missing")))  # type: ignore[arg-type]

    monkeypatch.setenv("LLAMA_CPP_BINARY", str(binary))
    assert _llama_server(settings()) == str(binary)  # type: ignore[arg-type]
    monkeypatch.delenv("LLAMA_CPP_BINARY")
    monkeypatch.setenv("PATH", str(tmp_path))
    # On Windows the extension comes back as PATHEXT spells it (".EXE").
    found = _llama_server(settings())  # type: ignore[arg-type]
    assert os.path.normcase(found) == os.path.normcase(str(binary))


def test_check_pdf(tmp_path: Path) -> None:
    assert _check_pdf(_request(tmp_path)) == 2
    with pytest.raises(EngineError) as caught:
        _check_pdf(_request(tmp_path, path=tmp_path / "missing.pdf"))
    assert caught.value.code == ErrorCode.INVALID_REQUEST
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")
    with pytest.raises(EngineError) as caught:
        _check_pdf(_request(tmp_path, path=broken))
    assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def test_password_protected_pdf(tmp_path: Path) -> None:
    pikepdf = pytest.importorskip("pikepdf")  # pdfium cannot write encrypted PDFs
    locked = tmp_path / "locked.pdf"
    with pikepdf.open(SAMPLE) as pdf:
        pdf.save(locked, encryption=pikepdf.Encryption(user="secret", owner="secret"))
    for options, message in (({}, "password-protected"), ({"password": "x"}, "cannot open")):
        with pytest.raises(EngineError, match=message) as caught:
            _check_pdf(_request(tmp_path, path=locked, **options))
        assert caught.value.code == ErrorCode.PASSWORD_REQUIRED


def test_page_range(tmp_path: Path) -> None:
    assert _page_range(_request(tmp_path), 5) is None
    assert _page_range(_request(tmp_path, pages=PageRange(first=2, last=3)), 5) == [1, 2]
    assert _page_range(_request(tmp_path, pages=PageRange(first=4)), 5) == [3, 4]
    with pytest.raises(EngineError) as caught:
        _page_range(_request(tmp_path, pages=PageRange(first=6)), 5)
    assert caught.value.code == ErrorCode.INVALID_OPTIONS
    with pytest.raises(EngineError, match=r"Slide 4 is past .* \(3 slides\)"):
        _page_range(_request(tmp_path, pages=PageRange(first=4)), 3, unit="slide")


def test_pages_of_a_presentation() -> None:
    pdf = _Pages()
    assert pdf.unit == "page" and not pdf.is_presentation and pdf.has_boxes
    assert pdf.number(4) == 5 and pdf.layer(4) is None and pdf.units() == []
    slides = _Pages(
        [
            PageOrigin(unit=2),
            PageOrigin(unit=2),  # the slide went on over a second page
            PageOrigin(unit=2, notes=True),
            PageOrigin(unit=5, hidden=True),
            PageOrigin(unit=5, notes=True, hidden=True),
        ]
    )
    assert slides.unit == "slide" and slides.is_presentation and not slides.has_boxes
    assert [slides.number(page) for page in range(5)] == [2, 2, 2, 5, 5]
    assert slides.units() == [2, 5]
    assert [slides.layer(page) for page in range(5)] == [
        None,
        None,
        "notes",
        "invisible",
        "notes",
    ]


def test_pages_of_a_workbook() -> None:
    sheets = _Pages(
        [
            PageOrigin(unit=1),
            PageOrigin(unit=1),  # the sheet went on over a second page
            PageOrigin(unit=2, hidden=True),
            PageOrigin(unit=4),  # an empty or chart sheet still has its page
        ],
        unit="sheet",
    )
    assert sheets.unit == "sheet" and sheets.is_presentation and not sheets.has_boxes
    assert [sheets.number(page) for page in range(4)] == [1, 1, 2, 4]
    assert sheets.units() == [1, 2, 4]
    assert [sheets.layer(page) for page in range(4)] == [None, None, "invisible", None]


def test_too_many_cells_for_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dataopt.engines.marker import workbook

    def too_many(*args: object, **kwargs: object) -> None:
        raise workbook.TooManyCells(25_000, 20_000)

    monkeypatch.setattr(workbook, "draw_sheets", too_many)
    with pytest.raises(EngineError) as caught:
        _draw_sheets(object(), tmp_path / "s.pdf", None, resolve_settings(ConvertOptions()))
    # Unsupported, so the pipeline's fallback engine takes the workbook.
    assert caught.value.code == ErrorCode.UNSUPPORTED_DOCUMENT
    assert "25,000 cells" in caught.value.message and "20,000" in caught.value.message
    assert "max_cells" in caught.value.message


def test_processor_label() -> None:
    class SectionHeaderProcessor:
        pass

    assert _processor_label(SectionHeaderProcessor()) == "processing: section header"


def test_bbox() -> None:
    box = _bbox([10, 20.5, 30, 40])
    assert box is not None and (box.x0, box.y0, box.x1, box.y1) == (10, 20.5, 30, 40)
    assert _bbox(None) is None
    assert _bbox([1, 2]) is None


def test_write_assets(tmp_path: Path) -> None:
    image = Image.new("RGBA", (4, 4))
    assets = _write_assets(
        {"_page_2_Picture_1.jpeg": image, "_page_0_Figure_3.jpeg": image},
        {"_page_2_Picture_1.jpeg": 7},
        tmp_path,
    )
    assert [(a.path, a.page) for a in assets] == [
        ("_page_0_Figure_3.jpeg", 1),
        ("_page_2_Picture_1.jpeg", 7),
    ]
    assert (tmp_path / "_page_2_Picture_1.jpeg").is_file()
    slides = _Pages([PageOrigin(unit=4)])
    [asset] = _write_assets({"_page_0_Picture_0.jpeg": image}, {}, tmp_path, slides)
    assert asset.page == 4
    for unsafe in ("../x.jpeg", "/abs.jpeg"):
        with pytest.raises(EngineError) as caught:
            _write_assets({unsafe: image}, {}, tmp_path)
        assert caught.value.code == ErrorCode.INTERNAL


def test_no_new_session_shim(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("no POSIX sessions on Windows")
    shim = _NoNewSession()
    assert shim.PIPE is subprocess.PIPE
    process = shim.Popen(
        [sys.executable, "-c", "import os; print(os.getsid(0))"],
        stdout=subprocess.PIPE,
        start_new_session=True,
    )
    out, _ = process.communicate()
    assert int(out) == os.getsid(0)


def test_watch_vlm_records_spawn_errors() -> None:
    class SpawnError(RuntimeError):
        pass

    calls: list[str] = []

    def generate(batch: str) -> str:
        if batch == "down":
            raise SpawnError("server gone")
        calls.append(batch)
        return batch

    manager = SimpleNamespace(generate=generate)
    failures: list[str] = []
    _watch_vlm(manager, failures)
    assert manager.generate("ok") == "ok"
    with pytest.raises(SpawnError):
        manager.generate("down")

    def broken(batch: str) -> str:
        raise KeyError(batch)

    other = SimpleNamespace(generate=broken)
    _watch_vlm(other, failures)
    with pytest.raises(KeyError):
        other.generate("x")  # unrelated errors are not recorded
    assert failures == ["server gone"] and calls == ["ok"]


def test_hidden_warning() -> None:
    assert _hidden_warning({}) is None
    warning = _hidden_warning({5: 1, 1: 2, 2: 1, 3: 1})
    assert warning is not None and warning.page is None
    assert "5 text block(s) on 4 page(s) (1-3, 5)" in warning.message
    single = _hidden_warning({7: 1})
    assert single is not None and single.page == 7
    slides = _hidden_warning({2: 1}, unit="slide")
    assert slides is not None and "1 text block(s) on 1 slide(s) (2)" in slides.message
