"""``build_pptx``: small but complete PowerPoint decks from plain Python data.

The decks open in PowerPoint, python-pptx and the conversion engines, so tests in every
package can define presentations in code instead of shipping binary fixtures. Import it
from ``dataopt.core.testing``.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape

_NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CT = "application/vnd.openxmlformats-officedocument"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

WIDE = (12192000, 6858000)
"""16:9 slide size in EMU (13.333 x 7.5 in), PowerPoint's default."""
EMU_PER_PT = 12700


@dataclass(frozen=True)
class Slide:
    title: str | None = None
    """Text of the slide's title placeholder."""
    body: Sequence[str] = ()
    """Paragraphs of a text box below the title; ``\\n`` inside one is a line break."""
    code: Sequence[str] = ()
    """Lines of a text box set in Consolas, below the body; leading spaces are kept."""
    table: Sequence[Sequence[str]] | None = None
    """Rows of a table, the first one its header."""
    notes: str | None = None
    """Speaker notes; ``\\n`` separates paragraphs."""
    hidden: bool = False
    """Marked "Hide Slide": kept in the file, skipped in a slide show."""


def build_pptx(
    slides: Sequence[Slide],
    *,
    size: tuple[int, int] = WIDE,
    title: str | None = None,
    author: str | None = None,
) -> bytes:
    """Return the bytes of a .pptx with one slide per entry of ``slides``."""
    parts: dict[str, str] = {
        "_rels/.rels": _rels(
            [
                ("officeDocument", "ppt/presentation.xml"),
                (
                    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/"
                    "core-properties",
                    "docProps/core.xml",
                ),
            ]
        ),
        "docProps/core.xml": _core(title, author),
        "ppt/slideMasters/slideMaster1.xml": _MASTER,
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": _rels(
            [("slideLayout", "../slideLayouts/slideLayout1.xml"), ("theme", "../theme/theme1.xml")]
        ),
        "ppt/slideLayouts/slideLayout1.xml": _LAYOUT,
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": _rels(
            [("slideMaster", "../slideMasters/slideMaster1.xml")]
        ),
        "ppt/theme/theme1.xml": _THEME,
        "ppt/theme/theme2.xml": _THEME,
        "ppt/notesMasters/notesMaster1.xml": _NOTES_MASTER,
        "ppt/notesMasters/_rels/notesMaster1.xml.rels": _rels([("theme", "../theme/theme2.xml")]),
    }
    overrides = {
        "/ppt/presentation.xml": f"{_CT}.presentationml.presentation.main+xml",
        "/ppt/slideMasters/slideMaster1.xml": f"{_CT}.presentationml.slideMaster+xml",
        "/ppt/slideLayouts/slideLayout1.xml": f"{_CT}.presentationml.slideLayout+xml",
        "/ppt/theme/theme1.xml": f"{_CT}.theme+xml",
        "/ppt/theme/theme2.xml": f"{_CT}.theme+xml",
        "/ppt/notesMasters/notesMaster1.xml": f"{_CT}.presentationml.notesMaster+xml",
        "/docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
    }
    presentation_rels = [
        ("slideMaster", "slideMasters/slideMaster1.xml"),
        ("notesMaster", "notesMasters/notesMaster1.xml"),
        ("theme", "theme/theme1.xml"),
    ]
    width, height = size
    for number, slide in enumerate(slides, start=1):
        parts[f"ppt/slides/slide{number}.xml"] = _slide(slide, width, height)
        overrides[f"/ppt/slides/slide{number}.xml"] = f"{_CT}.presentationml.slide+xml"
        slide_rels = [("slideLayout", "../slideLayouts/slideLayout1.xml")]
        if slide.notes is not None:
            slide_rels.append(("notesSlide", f"../notesSlides/notesSlide{number}.xml"))
            parts[f"ppt/notesSlides/notesSlide{number}.xml"] = _notes(slide.notes, number)
            parts[f"ppt/notesSlides/_rels/notesSlide{number}.xml.rels"] = _rels(
                [
                    ("notesMaster", "../notesMasters/notesMaster1.xml"),
                    ("slide", f"../slides/slide{number}.xml"),
                ]
            )
            overrides[f"/ppt/notesSlides/notesSlide{number}.xml"] = (
                f"{_CT}.presentationml.notesSlide+xml"
            )
        parts[f"ppt/slides/_rels/slide{number}.xml.rels"] = _rels(slide_rels)
        presentation_rels.append(("slide", f"slides/slide{number}.xml"))

    first_slide_rid = 4
    slide_ids = "".join(
        f'<p:sldId id="{256 + i}" r:id="rId{first_slide_rid + i}"/>' for i in range(len(slides))
    )
    parts["ppt/presentation.xml"] = (
        f"{_XML}<p:presentation {_NS}>"
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:notesMasterIdLst><p:notesMasterId r:id="rId2"/></p:notesMasterIdLst>'
        f"{f'<p:sldIdLst>{slide_ids}</p:sldIdLst>' if slides else ''}"
        f'<p:sldSz cx="{width}" cy="{height}"/><p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
    )
    parts["ppt/_rels/presentation.xml.rels"] = _rels(presentation_rels)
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


def _paragraph(text: str, typeface: str | None = None) -> str:
    font = f'<a:latin typeface="{typeface}"/>' if typeface else ""
    properties = f'<a:rPr lang="en-US">{font}</a:rPr>' if font else '<a:rPr lang="en-US"/>'
    runs = '<a:br><a:rPr lang="en-US"/></a:br>'.join(
        f"<a:r>{properties}<a:t>{escape(line)}</a:t></a:r>" for line in text.split("\n")
    )
    return f"<a:p>{runs}</a:p>"


def _text_body(
    paragraphs: Sequence[str], tag: str = "p:txBody", typeface: str | None = None
) -> str:
    body = "".join(_paragraph(p, typeface) for p in paragraphs) or "<a:p/>"
    return f"<{tag}><a:bodyPr/><a:lstStyle/>{body}</{tag}>"


def _xfrm(x: int, y: int, cx: int, cy: int, tag: str = "a:xfrm") -> str:
    return f'<{tag}><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></{tag}>'


_TREE_START = (
    '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>'
    "</p:nvGrpSpPr><p:grpSpPr/>"
)
_TREE_END = "</p:spTree></p:cSld>"


def _slide(slide: Slide, width: int, height: int) -> str:
    margin = width // 16
    inner = width - 2 * margin
    shapes = []
    if slide.title is not None:
        shapes.append(
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="title"/></p:nvPr>'
            f"</p:nvSpPr><p:spPr>{_xfrm(margin, height // 20, inner, height // 6)}</p:spPr>"
            f"{_text_body([slide.title])}</p:sp>"
        )
    top = height // 4
    if slide.body:
        box_height = height // 3 if slide.table else height * 2 // 3
        shapes.append(
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="TextBox 2"/><p:cNvSpPr txBox="1"/><p:nvPr/>'
            f"</p:nvSpPr><p:spPr>{_xfrm(margin, top, inner, box_height)}"
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            f"{_text_body(slide.body)}</p:sp>"
        )
        top += box_height
    if slide.code:
        box_height = height // 4
        shapes.append(
            '<p:sp><p:nvSpPr><p:cNvPr id="5" name="TextBox 4"/><p:cNvSpPr txBox="1"/><p:nvPr/>'
            f"</p:nvSpPr><p:spPr>{_xfrm(margin, top, inner, box_height)}"
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            f"{_text_body(slide.code, typeface='Consolas')}</p:sp>"
        )
        top += box_height
    if slide.table:
        columns = max(len(row) for row in slide.table)
        row_height = 370840
        grid = "".join(f'<a:gridCol w="{inner // columns}"/>' for _ in range(columns))
        rows = "".join(
            f'<a:tr h="{row_height}">'
            + "".join(
                f"{_text_body([cell], 'a:txBody')}<a:tcPr/>".join(["<a:tc>", "</a:tc>"])
                for cell in [*row, *[""] * (columns - len(row))]
            )
            + "</a:tr>"
            for row in slide.table
        )
        shapes.append(
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="Table 3"/>'
            '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/>'
            "</p:nvGraphicFramePr>"
            f"{_xfrm(margin, top, inner, row_height * len(slide.table), 'p:xfrm')}"
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            f'<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>{grid}</a:tblGrid>{rows}</a:tbl>'
            "</a:graphicData></a:graphic></p:graphicFrame>"
        )
    show = ' show="0"' if slide.hidden else ""
    return (
        f"{_XML}<p:sld {_NS}{show}>{_TREE_START}{''.join(shapes)}{_TREE_END}"
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"
    )


def _notes(text: str, number: int) -> str:
    return (
        f"{_XML}<p:notes {_NS}>{_TREE_START}"
        '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
        '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
        f"{_text_body(text.split(chr(10)))}</p:sp>"
        '<p:sp><p:nvSpPr><p:cNvPr id="4" name="Slide Number Placeholder 3"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        '<p:nvPr><p:ph type="sldNum" idx="5"/></p:nvPr></p:nvSpPr><p:spPr/>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" '
        f'type="slidenum"><a:rPr lang="en-US"/><a:t>{number}</a:t></a:fld></a:p></p:txBody></p:sp>'
        f"{_TREE_END}<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>"
    )


_CLR_MAP = (
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" '
    'folHlink="folHlink"/>'
)

_MASTER = (
    f"{_XML}<p:sldMaster {_NS}>{_TREE_START}{_TREE_END}{_CLR_MAP}"
    '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
    "</p:sldMaster>"
)

_LAYOUT = (
    f'{_XML}<p:sldLayout {_NS} type="blank" preserve="1"><p:cSld name="Blank">'
    f"{_TREE_START.removeprefix('<p:cSld>')}{_TREE_END}"
    "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
)

_NOTES_MASTER = f"{_XML}<p:notesMaster {_NS}>{_TREE_START}{_TREE_END}{_CLR_MAP}</p:notesMaster>"


def _colors() -> str:
    named = [
        ("dk1", '<a:sysClr val="windowText" lastClr="000000"/>'),
        ("lt1", '<a:sysClr val="window" lastClr="FFFFFF"/>'),
        ("dk2", '<a:srgbClr val="44546A"/>'),
        ("lt2", '<a:srgbClr val="E7E6E6"/>'),
        ("accent1", '<a:srgbClr val="4472C4"/>'),
        ("accent2", '<a:srgbClr val="ED7D31"/>'),
        ("accent3", '<a:srgbClr val="A5A5A5"/>'),
        ("accent4", '<a:srgbClr val="FFC000"/>'),
        ("accent5", '<a:srgbClr val="5B9BD5"/>'),
        ("accent6", '<a:srgbClr val="70AD47"/>'),
        ("hlink", '<a:srgbClr val="0563C1"/>'),
        ("folHlink", '<a:srgbClr val="954F72"/>'),
    ]
    return "".join(f"<a:{name}>{value}</a:{name}>" for name, value in named)


_FILL = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
_LINE = f'<a:ln w="6350">{_FILL}</a:ln>'
_FONTS = '<a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/>'
_THEME = (
    f"{_XML}<a:theme "
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Test">'
    f'<a:themeElements><a:clrScheme name="Test">{_colors()}</a:clrScheme>'
    f'<a:fontScheme name="Test"><a:majorFont>{_FONTS}</a:majorFont>'
    f"<a:minorFont>{_FONTS}</a:minorFont></a:fontScheme>"
    f'<a:fmtScheme name="Test"><a:fillStyleLst>{_FILL * 3}</a:fillStyleLst>'
    f"<a:lnStyleLst>{_LINE * 3}</a:lnStyleLst>"
    f"<a:effectStyleLst>{'<a:effectStyle><a:effectLst/></a:effectStyle>' * 3}</a:effectStyleLst>"
    f"<a:bgFillStyleLst>{_FILL * 3}</a:bgFillStyleLst></a:fmtScheme></a:themeElements>"
    "</a:theme>"
)
