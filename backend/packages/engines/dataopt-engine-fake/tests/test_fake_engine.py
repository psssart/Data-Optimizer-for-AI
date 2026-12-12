from __future__ import annotations

from pathlib import Path

import pytest

from dataopt.core.testing import Slide, build_pdf, build_pptx
from dataopt.engine_sdk import (
    BlockType,
    ConversionCancelled,
    ConversionContext,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
    PageRange,
    TaskContext,
)
from dataopt.engines.fake import AltFakeEngine, FakeEngine


def _request(tmp_path: Path, content: list[list[str] | None], **options: object) -> ConvertRequest:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(build_pdf(content))
    workdir = tmp_path / "work"
    workdir.mkdir()
    return ConvertRequest(
        input_path=pdf, workdir=workdir, options=ConvertOptions.model_validate(options)
    )


def test_converts_lines_to_blocks_with_pages(tmp_path: Path) -> None:
    request = _request(tmp_path, [["# Title", "First line"], None, ["Last"]])
    progress: list[tuple[int, int | None]] = []
    context = ConversionContext(
        workdir=request.workdir, report_progress=lambda c, t, _m: progress.append((c, t))
    )
    document = FakeEngine().convert(request, context)

    assert document.engine_id == "fake" and document.page_count == 3
    assert [(b.type, b.page, b.text) for b in document.blocks] == [
        (BlockType.HEADING, 1, "# Title"),
        (BlockType.PARAGRAPH, 1, "First line"),
        (BlockType.PARAGRAPH, 3, "Last"),
    ]
    assert document.blocks[0].level == 1
    assert document.markdown == "# Title\n\nFirst line\n\nLast\n"
    assert [(w.code, w.page) for w in document.warnings] == [("no_text_layer", 2)]
    assert progress == [(1, 3), (2, 3), (3, 3)]


def test_page_range(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"], ["b"], ["c"]], pages=PageRange(first=2, last=2))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert document.markdown == "b\n"


def test_failure_switches(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"]], engine_options={"fail_engines": ["fake"]})
    context = ConversionContext(workdir=request.workdir)
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, context)
    assert failed.value.code == ErrorCode.CONVERSION_FAILED
    assert AltFakeEngine().convert(request, context).engine_id == "fake-alt"

    bad = request.model_copy(
        update={"options": ConvertOptions(engine_options={"no_such_option": 1})}
    )
    with pytest.raises(EngineError) as invalid:
        FakeEngine().convert(bad, context)
    assert invalid.value.code == ErrorCode.INVALID_OPTIONS


def test_cancellation(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"], ["b"]])
    context = ConversionContext(workdir=request.workdir, is_cancelled=lambda: True)
    with pytest.raises(ConversionCancelled):
        FakeEngine().convert(request, context)


def test_asset(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"]], engine_options={"emit_asset": True})
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert [a.path for a in document.assets] == ["assets/fake.png"]
    assert (request.workdir / "assets" / "fake.png").is_file()


def test_not_a_pdf(tmp_path: Path) -> None:
    request = _request(tmp_path, [["a"]])
    request.input_path.write_bytes(b"not a pdf")
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert failed.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def _deck_request(tmp_path: Path, slides: list[Slide], **options: object) -> ConvertRequest:
    deck = tmp_path / "deck.pptx"
    deck.write_bytes(build_pptx(slides))
    workdir = tmp_path / "work"
    workdir.mkdir()
    return ConvertRequest(
        input_path=deck,
        workdir=workdir,
        options=ConvertOptions.model_validate(options),
        source_format="pptx",
    )


DECK = [
    Slide(title="Intro", body=["Line one\nLine two", "Point"], notes="Note A\nNote B"),
    Slide(),
    Slide(title="Data", table=[["Year", "Value"], ["2025", "7"]], hidden=True),
]


def test_converts_slides_with_notes(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK)
    progress: list[tuple[int, int | None]] = []
    context = ConversionContext(
        workdir=request.workdir, report_progress=lambda c, t, _m: progress.append((c, t))
    )
    document = FakeEngine().convert(request, context)

    assert document.page_count == 3
    assert [(b.type, b.page, b.text) for b in document.blocks] == [
        (BlockType.HEADING, 1, "# Intro"),
        (BlockType.PARAGRAPH, 1, "Line one"),
        (BlockType.PARAGRAPH, 1, "Line two"),
        (BlockType.PARAGRAPH, 1, "Point"),
        (BlockType.PARAGRAPH, 1, "Note A"),
        (BlockType.PARAGRAPH, 1, "Note B"),
        (BlockType.HEADING, 3, "# Data"),
        (BlockType.PARAGRAPH, 3, "Year"),
        (BlockType.PARAGRAPH, 3, "Value"),
        (BlockType.PARAGRAPH, 3, "2025"),
        (BlockType.PARAGRAPH, 3, "7"),
    ]
    assert [b.id for b in document.blocks] == [f"b{i}" for i in range(11)]
    assert [(w.code, w.page) for w in document.warnings] == [("empty_slide", 2)]
    assert progress == [(1, 3), (2, 3), (3, 3)]


def test_slide_range(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK, pages=PageRange(first=3, last=3))
    document = FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert document.markdown.startswith("# Data\n\nYear")


def test_format_it_cannot_read(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK)
    context = ConversionContext(workdir=request.workdir)
    with pytest.raises(EngineError) as failed:
        AltFakeEngine().convert(request, context)
    assert failed.value.code == ErrorCode.UNSUPPORTED_FORMAT
    other = request.model_copy(update={"source_format": "docx"})
    with pytest.raises(EngineError) as unknown:
        FakeEngine().convert(other, context)
    assert unknown.value.code == ErrorCode.UNSUPPORTED_FORMAT


def test_not_a_presentation(tmp_path: Path) -> None:
    request = _deck_request(tmp_path, DECK)
    request.input_path.write_bytes(b"PK not really")
    with pytest.raises(EngineError) as failed:
        FakeEngine().convert(request, ConversionContext(workdir=request.workdir))
    assert failed.value.code == ErrorCode.UNSUPPORTED_DOCUMENT


def test_info() -> None:
    info = FakeEngine().get_info()
    assert info.id == "fake" and info.available
    assert info.capabilities.formats == ("pdf", "pptx")
    alt = AltFakeEngine().get_info()
    assert alt.id == "fake-alt" and alt.capabilities.formats == ("pdf",)


def test_prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATAOPT_ENGINE_MODELS_DIR", str(tmp_path / "models"))
    progress: list[int] = []
    FakeEngine().prepare(TaskContext(report_progress=lambda c, _t, _m: progress.append(c)))
    assert progress == [1, 2, 3]
    assert (tmp_path / "models" / "fake-model.txt").is_file()

    with pytest.raises(ConversionCancelled):
        FakeEngine().prepare(TaskContext(is_cancelled=lambda: True))

    monkeypatch.setenv("DATAOPT_FAKE_PREPARE_FAIL", "1")
    with pytest.raises(EngineError, match="download failed"):
        FakeEngine().prepare(TaskContext())
