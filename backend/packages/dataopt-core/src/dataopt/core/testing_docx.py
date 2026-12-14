"""``build_docx``: small but complete Word documents from plain Python data.

The documents open in Word, python-docx and the conversion engines, so tests in every
package can define documents in code instead of shipping binary fixtures. Import it
from ``dataopt.core.testing``.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS = (
    f'xmlns:w="{_W}" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
    'xmlns:v="urn:schemas-microsoft-com:vml" '
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
)
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

A4 = (11906, 16838)
"""A4 portrait in twentieths of a point (twips), Word's default outside the US."""
TWIPS_PER_PT = 20


@dataclass(frozen=True)
class Para:
    """A paragraph."""

    text: str = ""
    """Its text; ``\\n`` inside is a line break, leading spaces are kept."""
    style: str | None = None
    """A paragraph style: ``Heading1``, ``Heading2``, ``Title`` or ``Code`` (Consolas)."""
    code: bool = False
    """Its runs name Consolas directly, not through a style."""
    bullet: bool = False
    """An item of a bulleted list."""
    footnote: str | None = None
    """The text of a footnote referenced at the end of the paragraph."""


@dataclass(frozen=True)
class Table:
    """A table; its first row is the header."""

    rows: Sequence[Sequence[str]]


@dataclass(frozen=True)
class TextBox:
    """A floating text box anchored in an empty paragraph, saved as Word does: a
    DrawingML shape with a VML fallback holding the same text."""

    text: str


@dataclass(frozen=True)
class Raw:
    """Body XML written as is (``w:``, ``m:``, ``mc:`` ... prefixes are declared)."""

    xml: str


Block = Para | Table | TextBox | Raw | str
"""A body block; a string is a plain paragraph."""


def build_docx(
    blocks: Sequence[Block],
    *,
    endnotes: Sequence[str] = (),
    size: tuple[int, int] = A4,
    title: str | None = None,
    author: str | None = None,
) -> bytes:
    """Return the bytes of a .docx with ``blocks`` as its body."""
    footnotes = [b.footnote for b in blocks if isinstance(b, Para) and b.footnote is not None]
    builder = _Body()
    body = "".join(builder.block(b) for b in blocks)
    width, height = size
    body += (
        f'<w:sectPr><w:pgSz w:w="{width}" w:h="{height}"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
        'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr>'
    )
    parts: dict[str, str] = {
        "_rels/.rels": _rels(
            [
                ("officeDocument", "word/document.xml"),
                (
                    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/"
                    "core-properties",
                    "docProps/core.xml",
                ),
            ]
        ),
        "docProps/core.xml": _core(title, author),
        "word/document.xml": f"{_XML}<w:document {_NS}><w:body>{body}</w:body></w:document>",
        "word/styles.xml": _STYLES,
        "word/numbering.xml": _NUMBERING,
    }
    overrides = {
        "/word/document.xml": f"{_CT}.document.main+xml",
        "/word/styles.xml": f"{_CT}.styles+xml",
        "/word/numbering.xml": f"{_CT}.numbering+xml",
        "/docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
    }
    document_rels = [("styles", "styles.xml"), ("numbering", "numbering.xml")]
    for kind, texts in (("footnote", footnotes), ("endnote", list(endnotes))):
        if not texts:
            continue
        parts[f"word/{kind}s.xml"] = _notes(kind, texts)
        overrides[f"/word/{kind}s.xml"] = f"{_CT}.{kind}s+xml"
        document_rels.append((f"{kind}s", f"{kind}s.xml"))
    parts["word/_rels/document.xml.rels"] = _rels(document_rels)
    parts["[Content_Types].xml"] = (
        f"{_XML}<Types "
        'xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(
            f'<Override PartName="{name}" ContentType="{kind}"/>'
            for name, kind in overrides.items()
        )
        + "</Types>"
    )

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", parts.pop("[Content_Types].xml"))
        for name, text in parts.items():
            archive.writestr(name, text)
    return out.getvalue()


def run(text: str, *, font: str | None = None) -> str:
    """``w:r`` elements of ``text``: ``\\n`` is a line break, spaces are kept."""
    props = f'<w:rPr><w:rFonts w:ascii="{font}" w:hAnsi="{font}"/></w:rPr>' if font else ""
    pieces = []
    for index, line in enumerate(text.split("\n")):
        brk = "<w:br/>" if index else ""
        t = f'<w:t xml:space="preserve">{escape(line)}</w:t>' if line else ""
        pieces.append(f"<w:r>{props}{brk}{t}</w:r>")
    return "".join(pieces)


class _Body:
    def __init__(self) -> None:
        self.footnotes = 0
        self.shapes = 0

    def block(self, block: Block) -> str:
        if isinstance(block, str):
            return f"<w:p>{run(block)}</w:p>"
        if isinstance(block, Para):
            return self.paragraph(block)
        if isinstance(block, Table):
            return _table(block)
        if isinstance(block, TextBox):
            return self.text_box(block)
        return block.xml

    def paragraph(self, para: Para) -> str:
        props = ""
        if para.style:
            props += f'<w:pStyle w:val="{para.style}"/>'
        if para.bullet:
            props += '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        content = run(para.text, font="Consolas" if para.code else None)
        if para.footnote is not None:
            self.footnotes += 1
            content += (
                '<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
                f'<w:footnoteReference w:id="{self.footnotes}"/></w:r>'
            )
        return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{content}</w:p>"

    def text_box(self, box: TextBox) -> str:
        self.shapes += 1
        number = self.shapes
        content = "".join(f"<w:p>{run(line)}</w:p>" for line in box.text.split("\n"))
        drawing = (
            '<w:drawing><wp:anchor distT="0" distB="0" distL="114300" distR="114300" '
            'simplePos="0" relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" '
            'allowOverlap="1"><wp:simplePos x="0" y="0"/>'
            '<wp:positionH relativeFrom="column"><wp:posOffset>0</wp:posOffset></wp:positionH>'
            '<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset>'
            '</wp:positionV><wp:extent cx="2743200" cy="914400"/>'
            '<wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapSquare wrapText="bothSides"/>'
            f'<wp:docPr id="{number}" name="Text Box {number}"/><wp:cNvGraphicFramePr/>'
            "<a:graphic><a:graphicData "
            'uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            '<wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr>'
            '<a:xfrm><a:off x="0" y="0"/><a:ext cx="2743200" cy="914400"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></wps:spPr>'
            f"<wps:txbx><w:txbxContent>{content}</w:txbxContent></wps:txbx>"
            "<wps:bodyPr/></wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing>"
        )
        fallback = (
            f'<w:pict><v:shape id="Text Box {number}" style="width:216pt;height:72pt" '
            'type="#_x0000_t202"><v:textbox>'
            f"<w:txbxContent>{content}</w:txbxContent></v:textbox></v:shape></w:pict>"
        )
        return (
            '<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps">'
            f"{drawing}</mc:Choice><mc:Fallback>{fallback}</mc:Fallback>"
            "</mc:AlternateContent></w:r></w:p>"
        )


def _table(table: Table) -> str:
    columns = max((len(row) for row in table.rows), default=0)
    grid = "".join('<w:gridCol w:w="2000"/>' for _ in range(columns))
    rows = "".join(
        "<w:tr>"
        + "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="2000" w:type="dxa"/></w:tcPr><w:p>{run(cell)}</w:p></w:tc>'
            for cell in row
        )
        + "</w:tr>"
        for row in table.rows
    )
    return (
        '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/>'
        f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{rows}</w:tbl>"
    )


def _notes(kind: str, texts: Sequence[str]) -> str:
    separators = (
        f'<w:{kind} w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:{kind}>'
        f'<w:{kind} w:type="continuationSeparator" w:id="0"><w:p><w:r>'
        f"<w:continuationSeparator/></w:r></w:p></w:{kind}>"
    )
    style = "FootnoteReference" if kind == "footnote" else "EndnoteReference"
    notes = "".join(
        f'<w:{kind} w:id="{number}"><w:p><w:r><w:rPr><w:rStyle w:val="{style}"/></w:rPr>'
        f'<w:{kind}Ref/></w:r><w:r><w:t xml:space="preserve"> </w:t></w:r>{run(text)}</w:p>'
        f"</w:{kind}>"
        for number, text in enumerate(texts, start=1)
    )
    return f"{_XML}<w:{kind}s {_NS}>{separators}{notes}</w:{kind}s>"


def _rels(targets: Sequence[tuple[str, str]]) -> str:
    items = "".join(
        f'<Relationship Id="rId{i}" Type="{kind if "/" in kind else f"{_REL}/{kind}"}" '
        f'Target="{target}"/>'
        for i, (kind, target) in enumerate(targets, start=1)
    )
    return (
        f"{_XML}<Relationships "
        f'xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{items}'
        "</Relationships>"
    )


def _core(title: str | None, author: str | None) -> str:
    fields = ""
    if title is not None:
        fields += f"<dc:title>{escape(title)}</dc:title>"
    if author is not None:
        fields += f"<dc:creator>{escape(author)}</dc:creator>"
    return (
        f"{_XML}<cp:coreProperties "
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"{fields}"
        '<dcterms:created xsi:type="dcterms:W3CDTF">2026-01-05T09:00:00Z</dcterms:created>'
        "</cp:coreProperties>"
    )


def _style(kind: str, style_id: str, name: str, body: str = "", based_on: str = "Normal") -> str:
    return (
        f'<w:style w:type="{kind}" w:styleId="{style_id}"><w:name w:val="{name}"/>'
        f'<w:basedOn w:val="{based_on}"/>{body}</w:style>'
    )


_STYLES = (
    f"{_XML}<w:styles {_NS}>"
    "<w:docDefaults><w:rPrDefault><w:rPr>"
    '<w:rFonts w:asciiTheme="minorHAnsi" w:hAnsiTheme="minorHAnsi"/><w:sz w:val="22"/>'
    "</w:rPr></w:rPrDefault><w:pPrDefault/></w:docDefaults>"
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    "</w:style>"
    + _style(
        "paragraph",
        "Heading1",
        "heading 1",
        '<w:next w:val="Normal"/><w:pPr><w:keepNext/><w:outlineLvl w:val="0"/></w:pPr>'
        '<w:rPr><w:b/><w:sz w:val="32"/></w:rPr>',
    )
    + _style(
        "paragraph",
        "Heading2",
        "heading 2",
        '<w:next w:val="Normal"/><w:pPr><w:keepNext/><w:outlineLvl w:val="1"/></w:pPr>'
        '<w:rPr><w:b/><w:sz w:val="26"/></w:rPr>',
    )
    + _style("paragraph", "Title", "Title", '<w:rPr><w:sz w:val="56"/></w:rPr>')
    + _style(
        "paragraph",
        "Code",
        "Code",
        '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/><w:sz w:val="20"/></w:rPr>',
    )
    + _style("paragraph", "ListParagraph", "List Paragraph", '<w:pPr><w:ind w:left="720"/></w:pPr>')
    + '<w:style w:type="character" w:styleId="FootnoteReference">'
    '<w:name w:val="footnote reference"/><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
    "</w:style>"
    '<w:style w:type="character" w:styleId="EndnoteReference">'
    '<w:name w:val="endnote reference"/><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
    "</w:style>"
    '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/>'
    "<w:tblPr><w:tblBorders>"
    + "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    + "</w:tblBorders></w:tblPr></w:style>"
    "</w:styles>"
)

_NUMBERING = (
    f"{_XML}<w:numbering {_NS}>"
    '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>'
    '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
    '<w:lvlText w:val="•"/><w:lvlJc w:val="left"/>'
    '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl></w:abstractNum>'
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
    "</w:numbering>"
)
