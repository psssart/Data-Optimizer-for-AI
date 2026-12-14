"""Word documents: the checks run anywhere; converting needs Marker's environment and
models (see test_marker_conversion)."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from dataopt.engine_sdk import (
    BlockType,
    ConversionContext,
    ConversionProfile,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    ErrorCode,
)
from dataopt.engines.marker.engine import _hidden_warning, _Pages
from dataopt.engines.marker.word import check, equation_count, equations_warning

MODELS = os.environ.get("DATAOPT_MARKER_TEST_MODELS")
needs_models = pytest.mark.skipif(
    not MODELS, reason="set DATAOPT_MARKER_TEST_MODELS to a prepared models directory"
)

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
_R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml"


def _p(text: str, *, style: str | None = None, extra: str = "") -> str:
    props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{props}<w:r><w:t xml:space="preserve">{text}</w:t></w:r>{extra}</w:p>'


def _word(path: Path) -> Path:
    """A heading, a paragraph with a footnote, an equation (one nested in another),
    hidden text, and a header. (python-docx is not in Marker's environment.)"""
    math = (
        "<m:oMath><m:r><m:t>x</m:t></m:r><m:sSup><m:e><m:oMath><m:r><m:t>y</m:t></m:r>"
        "</m:oMath></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup></m:oMath>"
    )
    body = (
        _p("Annual report", style="Heading1")
        + _p(
            "Revenue grew by twelve percent",
            extra='<w:r><w:footnoteReference w:id="1"/></w:r>',
        )
        + f'<w:p><w:r><w:t xml:space="preserve">Let </w:t></w:r>{math}</w:p>'
        + "<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>Hidden remark here</w:t></w:r></w:p>"
        + _p("Closing words of the report")
        + '<w:sectPr><w:headerReference w:type="default" r:id="rIdHeader"/></w:sectPr>'
    )
    parts = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" '
            'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{_CT}.document.main+xml"/>'
            f'<Override PartName="/word/footnotes.xml" ContentType="{_CT}.footnotes+xml"/>'
            f'<Override PartName="/word/header1.xml" ContentType="{_CT}.header+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/_rels/document.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rIdNotes" Type="{_REL}/footnotes" Target="footnotes.xml"/>'
            f'<Relationship Id="rIdHeader" Type="{_REL}/header" Target="header1.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": f"<w:document {_W} {_M} {_R}><w:body>{body}</w:body></w:document>",
        "word/footnotes.xml": (
            f'<w:footnotes {_W}><w:footnote w:id="1">{_p("Audited in March")}</w:footnote>'
            "</w:footnotes>"
        ),
        "word/header1.xml": f"<w:hdr {_W}>{_p('Company confidential')}</w:hdr>",
    }
    with zipfile.ZipFile(path, "w") as archive:
        for name, xml in parts.items():
            archive.writestr(name, xml)
    return path


def test_check_explains_unreadable_files(tmp_path: Path) -> None:
    for name, content, code in [
        ("locked.docx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", ErrorCode.PASSWORD_REQUIRED),
        ("text.docx", b"plain text", ErrorCode.UNSUPPORTED_DOCUMENT),
    ]:
        path = tmp_path / name
        path.write_bytes(content)
        with pytest.raises(EngineError) as caught:
            check(path)
        assert caught.value.code == code
    with pytest.raises(EngineError) as caught:
        check(tmp_path / "missing.docx")
    assert caught.value.code == ErrorCode.INVALID_REQUEST


def test_equations_are_counted_once(tmp_path: Path) -> None:
    path = _word(tmp_path / "report.docx")
    assert equation_count(path) == 1
    warning = equations_warning(1)
    assert warning is not None and warning.code == "equations_not_read"
    assert equations_warning(0) is None
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"not a zip")
    assert equation_count(broken) == 0


def test_pages_of_a_word_document() -> None:
    pages = _Pages(whole_document=True)
    assert pages.unit == "document" and not pages.has_boxes and not pages.is_presentation
    assert [pages.number(page) for page in range(3)] == [1, 1, 1]
    assert pages.slides() == [] and pages.layer(2) is None
    assert _Pages().has_boxes
    warning = _hidden_warning({1: 2}, unit="document")
    assert warning is not None and warning.message.startswith("2 text block(s) are not in")


@needs_models
def test_word_document_is_one_page(tmp_path: Path) -> None:
    from dataopt.engines.marker.engine import MarkerEngine

    workdir = tmp_path / "work"
    workdir.mkdir()
    request = ConvertRequest(
        input_path=_word(tmp_path / "report.docx"),
        workdir=workdir,
        source_format="docx",
        options=ConvertOptions(profile=ConversionProfile.FAST),
    )
    result = MarkerEngine().convert(request, ConversionContext(workdir=workdir))
    assert result.page_count == 1
    assert result.blocks and {block.page for block in result.blocks} == {1}
    assert all(block.bbox is None for block in result.blocks)
    assert any(block.type is BlockType.HEADING for block in result.blocks)
    markdown = result.markdown
    for text in ("Annual report", "twelve percent", "Hidden remark", "Closing words"):
        assert text in markdown
    # mammoth puts the notes after the body and leaves the header out.
    assert markdown.index("Audited in March") > markdown.index("Closing words")
    assert "Company confidential" not in markdown
    assert [w.code for w in result.warnings] == ["equations_not_read"]
    assert result.effective_options["markdown_includes_notes"] is True
