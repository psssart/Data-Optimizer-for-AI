from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from dataopt.core.inspection import InspectionResult, InspectionStatus, failed_inspection
from dataopt.core.ooxml import (
    PackageKind,
    inspect_package,
    main_part,
    related_part,
    relationships,
)

WORD = PackageKind(noun="document", application="Word", extension=".docx", legacy_extension=".doc")
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _rels(*rels: str) -> str:
    return f'<Relationships xmlns="{_RELS}">{"".join(rels)}</Relationships>'


def _package(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return out.getvalue()


PACKAGE = _package(
    {
        "_rels/.rels": _rels(
            f'<Relationship Id="rId1" Type="{_OFFICE}/officeDocument" Target="word/document.xml"/>'
        ),
        "word/document.xml": "<document/>",
        "word/_rels/document.xml.rels": _rels(
            f'<Relationship Id="rId1" Type="{_OFFICE}/footnotes" Target="footnotes.xml"/>',
            f'<Relationship Id="rId2" Type="{_OFFICE}/image" Target="../media/a.png"/>',
            f'<Relationship Id="rId3" Type="{_OFFICE}/hyperlink" Target="https://x.test" '
            'TargetMode="External"/>',
            f'<Relationship Id="rId4" Type="{_OFFICE}/endnotes" Target="endnotes.xml"/>',
        ),
        "word/footnotes.xml": "<footnotes/>",
    }
)


def _write(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "report.docx"
    path.write_bytes(data)
    return path


def test_relationships_resolve_relative_targets_and_skip_external() -> None:
    with zipfile.ZipFile(io.BytesIO(PACKAGE)) as package:
        assert main_part(package, WORD) == "word/document.xml"
        rels = relationships(package, "word/document.xml")
        assert rels["rId2"][1] == "media/a.png"
        assert "rId3" not in rels
        assert related_part(package, "word/document.xml", "/footnotes") == "word/footnotes.xml"
        # Related, but the part is missing from the package.
        assert related_part(package, "word/document.xml", "/endnotes") is None
        assert relationships(package, "word/footnotes.xml") == {}


def test_read_gets_the_open_package_and_its_digest(tmp_path: Path) -> None:
    seen: list[tuple[str, int]] = []

    def read(package: zipfile.ZipFile, size: int, sha256: str) -> InspectionResult:
        seen.append((main_part(package, WORD), size))
        return failed_inspection(InspectionStatus.INVALID, "stop", size_bytes=size, sha256=sha256)

    result = inspect_package(_write(tmp_path, PACKAGE), WORD, read)
    assert seen == [("word/document.xml", len(PACKAGE))]
    assert result.properties.sha256


def test_failures_are_named_after_the_format(tmp_path: Path) -> None:
    def read(package: zipfile.ZipFile, size: int, sha256: str) -> InspectionResult:
        main_part(package, WORD)
        raise AssertionError("unreachable")

    result = inspect_package(_write(tmp_path, _package({"a.txt": "hi"})), WORD, read)
    assert result.properties.status is InspectionStatus.INVALID
    assert result.properties.error == "Not a valid Word document: no document part"


@pytest.mark.parametrize(
    "payload, status, message",
    [
        (
            "EncryptionInfo".encode("utf-16-le"),
            InspectionStatus.PASSWORD_PROTECTED,
            "The document is encrypted with a password; remove the password in Word",
        ),
        (
            "WordDocument".encode("utf-16-le"),
            InspectionStatus.INVALID,
            "Not a .docx file (a legacy binary .doc?); save it as .docx in Word",
        ),
    ],
)
def test_ole_containers_are_named_after_the_format(
    tmp_path: Path, payload: bytes, status: InspectionStatus, message: str
) -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 504 + payload

    def read(package: zipfile.ZipFile, size: int, sha256: str) -> InspectionResult:
        raise AssertionError("an OLE file is never opened as a zip")

    result = inspect_package(_write(tmp_path, ole), WORD, read)
    assert result.properties.status is status
    assert (result.properties.error or "").startswith(message)
