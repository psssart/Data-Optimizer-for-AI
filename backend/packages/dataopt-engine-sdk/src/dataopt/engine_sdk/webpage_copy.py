"""The cleaned copy of an HTML page that engines read instead of the page itself.

``cleaned_copy`` writes it to the work directory for the time of a conversion. The copy is
UTF-8 and has the content ``webpage`` reads: no menus, no hidden text, no scripts or styles.
Every engine so gets the same page, and none has to guess what the content is.

Images the page has in its own folder, or below it, are embedded. Nothing is fetched, and a
path that leads anywhere else is refused before the file is touched. The source file and its
folder are only read. Rules and limits are in docs/formats/html.md.
"""

from __future__ import annotations

import base64
import html
import re
import shutil
import tempfile
import textwrap
import unicodedata
from abc import ABC, abstractmethod
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.mathml import to_tex
from dataopt.engine_sdk.models import EngineWarning
from dataopt.engine_sdk.webpage import Element

MAX_IMAGE_BYTES = 15 * 1024 * 1024
"""Larger image files are not embedded: engines limit an image to 20 MiB of base64."""
MAX_TOTAL_BYTES = 64 * 1024 * 1024
"""Image files embedded in one page, together."""

_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
    (b"II*\0", "image/tiff"),
    (b"MM\0*", "image/tiff"),
)
_DATA_IMAGE = re.compile(r"data:image/(?:png|jpe?g|gif|bmp|tiff|webp)\s*[;,]", re.IGNORECASE)

_DROPPED = webpage.NOT_SHOWN | {"base", "embed", "frame", "frameset", "link", "meta", "source"}
_FORMULA_SOURCES = frozenset({"annotation", "annotation-xml"})
"""Not shown, but engines read a formula's TeX there."""
_SECTIONS = frozenset({"article", "aside", "footer", "header", "main", "nav", "section"})
"""What is left of these is content, so they become plain ``div``: engines have rules of their
own that drop some of them."""
_CONTROLS = {
    **dict.fromkeys(("dialog", "fieldset", "form", "legend"), "div"),
    **dict.fromkeys(("button", "label"), "span"),
}
"""Forms and what they show as text: MinerU leaves these elements out."""
_LAYOUT_TABLE = frozenset({"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption"})
_KEPT_ATTRIBUTES = frozenset(
    [
        *("align", "alt", "cite", "colspan", "datetime", "dir", "display", "encoding"),
        *("height", "href", "lang", "rowspan", "scope", "span", "start", "title", "type"),
        *("value", "width"),
    ]
)
"""Attributes that carry content. ``class`` and ``id`` are what engines guess by; styles and
event handlers have no use without a browser."""
_LANGUAGE_CLASS = re.compile(r"^(?:lang(?:uage)?|brush|highlight-source)[-:]", re.IGNORECASE)


class ImageProblem(StrEnum):
    """Why an image is not in the copy."""

    REMOTE = "remote"
    OUTSIDE = "outside"
    MISSING = "missing"
    UNSUPPORTED = "unsupported"
    TOO_LARGE = "too_large"
    PROTECTED = "protected"


_PROBLEM_TEXT = {
    ImageProblem.REMOTE: ("images_remote", "on the web; nothing is downloaded"),
    ImageProblem.OUTSIDE: ("images_outside_folder", "outside the page's folder"),
    ImageProblem.MISSING: ("images_not_found", "not found next to the page"),
    ImageProblem.UNSUPPORTED: ("images_unsupported", "in a format that can't be read"),
    ImageProblem.TOO_LARGE: ("images_too_large", "too large"),
    ImageProblem.PROTECTED: ("images_protected", "copy-protected"),
}


def image_warnings(problems: Counter[ImageProblem], source: str = "page") -> list[EngineWarning]:
    """A warning per reason for the images that are not in the copy of a ``page`` or ``book``."""
    found = []
    for problem in ImageProblem:
        if count := problems[problem]:
            code, reason = _PROBLEM_TEXT[problem]
            if source == "book" and problem is ImageProblem.MISSING:
                reason = "not found in the book"
            images = "1 image is" if count == 1 else f"{count} images are"
            found.append(EngineWarning(code=code, message=f"{images} left out: {reason}."))
    return found


Marked = Literal["in_items", "all"]
"""What to write marks for, besides formulas: listings in list items, or all listings and
images."""


@dataclass(frozen=True)
class CleanedCopy:
    path: Path
    has_text: bool
    has_images: bool
    """It has images, or places where one was left out."""
    problems: Counter[ImageProblem]
    """Images that are not in the copy."""
    marks: Marks

    @property
    def warnings(self) -> list[EngineWarning]:
        """Images that are not in the copy, a warning per reason."""
        return image_warnings(self.problems)

    @property
    def images_left_out(self) -> int:
        return self.problems.total()


@dataclass(frozen=True)
class Marks:
    """Words that stand in the copy for what an engine would spoil: TeX, which it would
    escape as text (``b_1`` becomes ``b\\_1``), and code, whose lines it would join.
    ``restore`` puts the content back into the engine's Markdown."""

    word: str
    """How every mark starts; nowhere in the page."""
    formulas: dict[str, str]
    """TeX between dollar signs."""
    listings: dict[str, tuple[str, str]]
    """The language (or ``""``) and the code."""
    images: dict[str, str] = field(default_factory=dict)
    """The image as a ``data:`` address."""

    def restore(self, markdown: str, images: Mapping[str, str] | None = None) -> str:
        """The Markdown with the content in place of its marks. ``images``: what to write for
        each image's mark."""
        if not self.formulas and not self.listings and not self.images:
            return markdown
        lines = []
        for line in markdown.split("\n"):
            if self.word in line:
                in_table = line.lstrip().startswith("|")
                line = re.sub(rf"{self.word}f\d+x", partial(self._formula, in_table=in_table), line)
                line = self._with_images(line, images or {})
                lines.extend(self._with_listings(line))
            else:
                lines.append(line)
        return "\n".join(lines)

    def _with_images(self, line: str, images: Mapping[str, str]) -> str:
        if (mark := line.strip(" #*")) in self.images:
            return images.get(mark, "")  # an engine may take it for a heading
        return re.sub(rf"{self.word}i\d+x", lambda m: images.get(m.group(), ""), line)

    def _formula(self, mark: re.Match[str], *, in_table: bool) -> str:
        tex = self.formulas.get(mark.group(), mark.group())
        # In a table's row, a "|" would end the cell.
        return tex.replace("\\|", "\\Vert ").replace("|", "\\vert ") if in_table else tex

    def missing_from(self, markdown: str) -> list[EngineWarning]:
        """A warning when the engine left marks out of its Markdown: their content is lost."""
        lost = [m for m in (*self.formulas, *self.listings, *self.images) if m not in markdown]
        if not lost:
            return []
        kinds: tuple[tuple[Mapping[str, object], str], ...] = (
            (self.listings, "code listing"),
            (self.formulas, "formula"),
            (self.images, "image"),
        )
        counts = [(sum(mark in kind for mark in lost), name) for kind, name in kinds]
        what = " and ".join(f"{n} {name}{'s' if n > 1 else ''}" for n, name in counts if n)
        return [
            EngineWarning(
                code="content_not_in_markdown",
                message=f"The engine left {what} out of its Markdown.",
            )
        ]

    def _with_listings(self, line: str) -> list[str]:
        """The line with its listings as fenced blocks that belong to the same list item."""
        first, *rest = re.split(rf"({self.word}c\d+x)", line)
        if not rest:
            return [line]
        start = _ITEM_START.match(first)
        marker = start.group() if start else ""
        indent = " " * len(marker)
        # An engine may take a mark for a heading or for bold text.
        first, *rest = [part if part.strip(" #*") else "" for part in (first, *rest)]
        lines = [first.rstrip()] if first.strip() != marker.strip() and first else []
        for part in rest:
            if part not in self.listings:
                if part.strip():
                    lines += ["", indent + part.strip()]
                continue
            language, code = self.listings[part]
            fence = "`" * max(3, 1 + max(map(len, re.findall("`+", code)), default=0))
            block = [f"{fence}{language}", *code.split("\n"), fence]
            block = [indent + text if text else "" for text in block]
            if lines:
                lines.append("")
            else:
                block[0] = marker + block[0].lstrip()
            lines += block
        return lines


@contextmanager
def cleaned_copy(
    source: Path,
    workdir: Path,
    *,
    images: bool = True,
    remote_links: bool = False,
    marks: Marked | None = None,
) -> Iterator[CleanedCopy]:
    """The copy, removed again when the block ends.

    ``images``: embed local images and report the others. ``remote_links``: keep the address
    of an image on the web, for an engine that links it and never fetches.
    ``marks``: for an engine that can't read MathML and spoils code (or images), write marks for
    formulas and for these (see ``Marks``); a formula without TeX is written as LaTeX (``mathml``).
    Raises ``OSError`` when the page can't be read."""
    text = webpage.decode(source.read_bytes()).text
    xml = source.suffix.lower() == ".xhtml" or webpage.is_xml(text)
    root = webpage.parse(text, xml=xml)
    webpage.write_out_ruby(root)
    webpage.mark_left_out(root)
    found = PageImages(source.parent, root, remote_links=remote_links) if images else None
    with written_copy(root, workdir, found, marks=marks, word=unused_word(text)) as copy:
        yield copy


@contextmanager
def written_copy(
    root: Element,
    workdir: Path,
    images: ImageSource | None,
    *,
    marks: Marked | None,
    word: str | None = None,
    local_links: bool = True,
) -> Iterator[CleanedCopy]:
    """The copy of a tree whose left out parts are marked, for ``cleaned_copy`` and a book's
    sections. ``word`` starts the marks (by default one that is not in the text).
    ``local_links``: keep the address of links to other files."""
    used = Marks(word or unused_word(root.text()), {}, {}) if marks else None
    content = content_markup(root, images, used, mark_all=marks == "all", local_links=local_links)
    folder = Path(tempfile.mkdtemp(prefix=".page-", dir=workdir))
    try:
        path = folder / "page.html"
        path.write_text(content.document, encoding="utf-8", newline="\n")
        yield CleanedCopy(
            path,
            content.has_text,
            content.has_images,
            images.problems if images else Counter(),
            used or Marks("", {}, {}),
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@dataclass(frozen=True)
class Content:
    """What a copy holds, as HTML."""

    body: str
    lang: str | None
    has_text: bool
    has_images: bool

    @property
    def document(self) -> str:
        opening = f'<html lang="{html.escape(self.lang)}">' if self.lang else "<html>"
        head = f'<!DOCTYPE html>\n{opening}<head><meta charset="utf-8"></head>'
        return f"{head}<body>{self.body}</body></html>\n"


def content_markup(
    root: Element,
    images: ImageSource | None,
    marks: Marks | None,
    *,
    mark_all: bool,
    local_links: bool,
) -> Content:
    """The content of a tree whose left out parts are marked. New marks are added to ``marks``,
    which several parts of a document can share."""
    writer = _Writer(images, marks, mark_all=mark_all, local_links=local_links)
    return Content(
        body=writer.body(root),
        lang=root.attrs.get("lang") or root.attrs.get("xml:lang"),
        has_text=any(block.text.strip() for block in webpage.read_blocks(root)),
        has_images=writer.has_images,
    )


class _Writer:
    def __init__(
        self,
        images: ImageSource | None,
        marks: Marks | None,
        *,
        mark_all: bool,
        local_links: bool,
    ) -> None:
        self._images = images
        self._mark_all = mark_all
        self._local_links = local_links
        self.marks = marks
        self.has_images = False
        self._parts: list[str] = []

    def body(self, root: Element) -> str:
        self._children(root, in_layout=False, in_item=False)
        return "".join(self._parts)

    def _children(self, element: Element, *, in_layout: bool, in_item: bool) -> None:
        """``in_layout``: the innermost table around only arranges the page.
        ``in_item``: inside a list item."""
        for child in element.children:
            if isinstance(child, str):
                self._parts.append(html.escape(child, quote=False))
            elif child.left_out is None:
                self._element(child, in_layout=in_layout, in_item=in_item)

    def _element(self, element: Element, *, in_layout: bool, in_item: bool) -> None:
        tag = element.tag
        if tag in _DROPPED and (tag not in _FORMULA_SOURCES or self.marks):
            return
        if tag == "input" and webpage.role_of(element) == "button":
            return  # a menu's switch; other check boxes can be a list of tasks
        if tag == "math" and self.marks:
            self._formula(element, self.marks)
            return
        if tag == "pre" and self._listing(element, in_item=in_item):
            return
        in_item = in_item or tag in ("li", "dd")
        if tag == "table":
            in_layout = webpage.arranges_page(element)
        if tag in _SECTIONS or (in_layout and tag in _LAYOUT_TABLE):
            tag = "div"
        elif tag in _CONTROLS:
            tag = _CONTROLS[tag]
        elif not _NAME.fullmatch(tag):
            tag = "span"  # a name the source's broken markup gave
        elif "-" in tag and tag not in _FORMULA_SOURCES:
            tag = "div"  # a custom element: a block, as the baseline reads it

        if tag == "img" and self.marks and self._mark_all and self._images is not None:
            self.has_images = True
            source = self._images.source(element)
            if source is not None and source.startswith("data:"):
                mark = f"{self.marks.word}i{len(self.marks.images)}x"
                self.marks.images[mark] = source
                self._parts.append(f" {mark} ")
            return

        attributes = self._attributes(element)
        written = "".join(f' {name}="{html.escape(value)}"' for name, value in attributes.items())
        self._parts.append(f"<{tag}{written}>")
        if element.tag in webpage.VOID:
            return
        self._children(element, in_layout=in_layout, in_item=in_item)
        self._parts.append(f"</{tag}>")

    def _formula(self, math: Element, marks: Marks) -> None:
        tex = _tex(math)
        if tex is None:
            self._parts.append(html.escape(webpage.math_text(math), quote=False))
            return
        mark = f"{marks.word}f{len(marks.formulas)}x"
        marks.formulas[mark] = tex
        self._parts.append(mark)

    def _listing(self, pre: Element, *, in_item: bool) -> bool:
        """Write preformatted text as plain text, without the indentation all its lines share
        (MinerU drops that of the first line). ``False`` if it holds more than text."""
        if any(e.tag in ("img", "table", "math") for e in pre.elements()):
            return False
        code = textwrap.dedent("\n".join(b.text for b in webpage.read_blocks(_alone(pre))))
        if not code:
            return True
        language = next(filter(None, map(_language, [pre, *pre.elements()])), "")
        if self.marks and (in_item or self._mark_all):
            mark = f"{self.marks.word}c{len(self.marks.listings)}x"
            name = _LANGUAGE_CLASS.sub("", language)
            self.marks.listings[mark] = (name if _NAME.fullmatch(name) else "", code)
            self._parts.append(f" {mark} " if in_item else f"<p>{mark}</p>")
            return True
        attribute = f' class="{html.escape(language)}"' if language else ""
        self._parts.append(f"<pre><code{attribute}>{html.escape(code, quote=False)}</code></pre>")
        return True

    def _attributes(self, element: Element) -> dict[str, str]:
        kept = {k: v for k, v in element.attrs.items() if k in _KEPT_ATTRIBUTES}
        if language := _language(element):
            kept["class"] = language
        address = kept.get("href", "").strip()
        if address.startswith("#") or not (self._local_links or _is_absolute(address)):
            kept.pop("href", None)  # its target is not in the Markdown
        elif "href" in kept:
            kept["href"] = readable_address(kept["href"])
        if element.tag == "input" and kept.get("type", "").lower() in ("hidden", "password"):
            kept.pop("value", None)
        if element.tag == "img" and self._images is not None:
            self.has_images = True
            source = self._images.source(element)
            if source is not None:
                kept["src"] = source
        return kept


_ITEM_START = re.compile(r"\s*(?:(?:[-*+]|\d+[.)])\s+)?")
_REMOTE_SCHEMES = frozenset({"http", "https", "ftp", "blob", "cid"})
_ENCODED = re.compile(r"(?:%[89A-Fa-f][0-9A-Fa-f])+")
"""Percent-encoded bytes of non-ASCII characters."""
_CODE_OR_LINK = re.compile(
    r"^[ \t]*(?P<fence>`{3,})[^\n]*\n.*?^[ \t]*(?P=fence)[ \t]*$|(?P<ticks>`+)[^\n]+?(?P=ticks)"
    r"|\]\((?P<address>[^\s()<>]+)",
    re.DOTALL | re.MULTILINE,
)
_NAME = re.compile(r"[a-z][a-z0-9_-]*")


def readable_address(address: str) -> str:
    """The same address with its non-ASCII letters written as such (``%D0%AF`` is ``Я``):
    browsers read both alike, and the letters take a fraction of the tokens."""
    return _ENCODED.sub(_letters, address)


def readable_links(markdown: str) -> str:
    """``readable_address`` for the links of an engine's Markdown, for one that encodes the
    copy's addresses again. Code is left alone."""
    return _CODE_OR_LINK.sub(
        lambda m: m.group() if m["address"] is None else f"]({readable_address(m['address'])}",
        markdown,
    )


def _letters(match: re.Match[str]) -> str:
    try:
        text = unquote(match.group(), errors="strict")
    except UnicodeDecodeError:
        return match.group()
    return "".join(
        ch if unicodedata.category(ch)[0] in "LMN" else quote(ch, safe="") for ch in text
    )


def _alone(element: Element) -> Element:
    return Element("#document", children=[element])


def _language(element: Element) -> str:
    """The class that names the language of code, such as ``language-python``."""
    names = element.attrs.get("class", "").split()
    return next((name for name in names if _LANGUAGE_CLASS.match(name)), "")


def unused_word(text: str) -> str:
    """The start of words that are nowhere in the page."""
    word = "dataoptmark"
    while word in text.lower():
        word += "q"
    return word


def _tex(math: Element) -> str | None:
    """The formula's TeX between dollar signs: the page's own, or made from the MathML."""
    tex = None
    for element in math.elements():
        if element.tag == "annotation" and "tex" in element.attrs.get("encoding", "").lower():
            tex = " ".join(element.text().split())
            break
    tex = tex or to_tex(math)
    mark = "$$" if math.attrs.get("display") == "block" else "$"
    return f"{mark}{tex}{mark}" if tex else None


class ImageSource(ABC):
    """Finds what an ``<img>`` may show: embedded data, or a file that comes with the page."""

    def __init__(self, root: Element, *, remote_links: bool = False) -> None:
        self._remote_links = remote_links
        self._remote_base = any(
            _is_remote(e.attrs.get("href", "")) for e in root.elements() if e.tag == "base"
        )
        self._embedded: dict[str, str | ImageProblem] = {}
        self.limit = MAX_TOTAL_BYTES
        self.total = 0
        """Bytes of files embedded so far."""
        self.problems: Counter[ImageProblem] = Counter()

    def source(self, image: Element) -> str | None:
        """The ``src`` to write, or ``None`` when the image can't be shown (counted)."""
        address = image.attrs.get("src", "").strip() or image.attrs.get("data-src", "").strip()
        if not address:
            address = image.attrs.get("srcset", "").strip().partition(" ")[0]
        if not address:
            return None
        if address[:5].lower() == "data:":
            if _DATA_IMAGE.match(address):
                return address
            self.problems[ImageProblem.UNSUPPORTED] += 1
            return None
        if _is_remote(address) or (self._remote_base and not _scheme(address)):
            self.problems[ImageProblem.REMOTE] += 1
            return address if self._remote_links and address[:4].lower() == "http" else None
        if address not in self._embedded:
            self._embedded[address] = self._embed(address)
        found = self._embedded[address]
        if isinstance(found, ImageProblem):
            self.problems[found] += 1
            return None
        return found

    @abstractmethod
    def _read(self, address: str) -> bytes | ImageProblem:
        """The file at a relative address, if it may be shown and ``_fits``."""

    def _fits(self, size: int) -> bool:
        return size <= MAX_IMAGE_BYTES and self.total + size <= self.limit

    def _embed(self, address: str) -> str | ImageProblem:
        data = self._read(address)
        if isinstance(data, ImageProblem):
            return data
        media_type = _media_type(data)
        if media_type is None:
            return ImageProblem.UNSUPPORTED
        self.total += len(data)
        return f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"


class PageImages(ImageSource):
    """The images of an HTML page: files in its folder or below."""

    def __init__(self, folder: Path, root: Element, *, remote_links: bool = False) -> None:
        super().__init__(root, remote_links=remote_links)
        self._folder = folder.resolve()

    def _read(self, address: str) -> bytes | ImageProblem:
        path = self._local_path(address)
        if isinstance(path, ImageProblem):
            return path
        try:
            if not path.is_file():
                return ImageProblem.MISSING
            if not self._fits(path.stat().st_size):
                return ImageProblem.TOO_LARGE
            return path.read_bytes()
        except OSError:
            return ImageProblem.MISSING

    def _local_path(self, address: str) -> Path | ImageProblem:
        """The file a relative address names, if it is in the page's folder. The address is
        judged first: only looking at a network path would already contact its server."""
        relative = unquote(re.split(r"[?#]", address, maxsplit=1)[0]).replace("\\", "/")
        parts = relative.split("/")
        if relative.startswith("/") or ":" in relative or "\0" in relative or ".." in parts:
            return ImageProblem.OUTSIDE
        try:
            path = self._folder.joinpath(*parts).resolve()
        except (OSError, RuntimeError, ValueError):
            return ImageProblem.MISSING
        # A symbolic link may still lead out.
        return path if path.is_relative_to(self._folder) else ImageProblem.OUTSIDE


def _scheme(address: str) -> str:
    try:
        return urlsplit(address).scheme
    except ValueError:
        return ""


def _is_absolute(address: str) -> bool:
    """It names its own scheme or host (the web, ``mailto:``), not a file near the page."""
    return address.startswith("//") or bool(_scheme(address))


def _is_remote(address: str) -> bool:
    address = address.strip().replace("\\", "/")
    return address.startswith("//") or _scheme(address).lower() in _REMOTE_SCHEMES


def _media_type(data: bytes) -> str | None:
    """The image's type by its content: a name may lie."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((kind for start, kind in _SIGNATURES if data.startswith(start)), None)
