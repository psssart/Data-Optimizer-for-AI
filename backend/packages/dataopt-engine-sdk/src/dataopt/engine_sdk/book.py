"""EPUB books: the package, its reading order, and what of each section is content.

Shared by the core's EPUB inspector and the engine side, like ``webpage``, which reads the
sections. Standard library only; nothing is extracted to disk and nothing is fetched.

A book is a zip of XHTML files with a package document (OPF) that lists them in reading order
(the spine). Each entry of the spine is a section, numbered from 1. ``Book.read_section`` gives
its tree with what is not content marked: the table of contents, printed page numbers, and hidden
text other than notes. The rules and their limits are in docs/formats/epub.md.

A copy-protected book (DRM) raises ``ProtectedBook``; protection is never removed. A section that
can't be read raises ``SectionError`` and leaves the others readable.
"""

from __future__ import annotations

import html
import posixpath
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from urllib.parse import unquote, urlsplit

from dataopt.engine_sdk import webpage
from dataopt.engine_sdk.webpage import Element, LeftOut, Place

MAX_PART_BYTES = 64 * 1024 * 1024
"""Larger files in the book are not read."""
MAX_TEXT_BYTES = 256 * 1024 * 1024
"""A book whose sections are larger together is refused (or a zip bomb)."""
MAX_ENTRIES = 50_000
"""A book with more files is refused."""
CONTENTS_LINK_SHARE = 2 / 3
"""A file the book calls its contents page is one when at least this share of its text is
links. Some books give the file of their first chapter."""
MAX_PAGE_NUMBER_CHARS = 12
"""A page break mark with more text is content: the mark was put around the wrong thing."""

_CONTAINER = "META-INF/container.xml"
_ENCRYPTION = "META-INF/encryption.xml"
_XHTML = "application/xhtml+xml"
_SVG = "image/svg+xml"
_MARKUP_TYPES = frozenset({_XHTML, "text/html", "application/xml", "text/xml"})
_MARKUP_EXTENSIONS = (".xhtml", ".html", ".htm", ".xht")
_FONT_OBFUSCATION = frozenset(
    {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
)
"""Ways to mangle embedded fonts, which protect no text."""
_BARE_AMPERSAND = re.compile(r"&(?!(?:#\d+|#x[0-9A-Fa-f]+|amp|lt|gt|quot|apos);)")
_READ_ERRORS = (
    OSError,
    EOFError,
    RuntimeError,  # an encrypted entry; NotImplementedError: an unknown compression
    zipfile.BadZipFile,
    zlib.error,
)

_METADATA = {
    "title": "Title",
    "creator": "Author",
    "subject": "Subject",
    "description": "Description",
    "language": "Language",
    "publisher": "Publisher",
}
"""Dublin Core elements, and the metadata keys the other formats use for them."""


class BookError(Exception):
    """The file is not a readable EPUB book."""


class ProtectedBook(BookError):
    """The book's text is encrypted (DRM)."""


class SectionError(BookError):
    """One section can't be read."""


@dataclass(frozen=True)
class Section:
    number: int
    """1-based place in the reading order."""
    name: str
    """The file as the package names it, for messages."""
    path: str | None
    """Its name in the archive; ``None`` when it can't be read (``problem`` says why)."""
    linear: bool = True
    """``False`` for auxiliary content outside the main reading order (``linear="no"``)."""
    problem: str | None = None


@dataclass(frozen=True)
class SectionPage:
    """A section's tree, with what is not content marked (``Element.left_out``)."""

    root: Element
    encoding: str
    encoding_certain: bool
    left_out: dict[LeftOut, int]
    """Non-whitespace characters that are not content, by reason."""
    text: str
    """The file as written, decoded."""


@dataclass
class _Item:
    name: str
    path: str | None
    media_type: str
    properties: frozenset[str] = field(default_factory=frozenset)
    fallback: str | None = None

    @property
    def is_markup(self) -> bool:
        if self.media_type in _MARKUP_TYPES or self.media_type == _SVG:
            return True
        # Some books give the wrong type; what is an image or a font by type stays one.
        return not self.media_type.startswith(("image/", "font/")) and self.name.lower().endswith(
            _MARKUP_EXTENSIONS
        )


class Book:
    """An open book. Use it as a context manager, or ``close`` it."""

    def __init__(self, path: Path) -> None:
        """Raises ``BookError`` (or ``OSError`` when the file can't be opened)."""
        try:
            self._zip = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, ValueError, NotImplementedError) as exc:
            raise BookError(f"it is not a zip archive ({exc})") from exc
        try:
            self._open()
        except BaseException:
            self._zip.close()
            raise

    def _open(self) -> None:
        names = self._zip.NameToInfo
        if len(names) > MAX_ENTRIES:
            raise BookError(f"it holds {len(names):,} files (limit {MAX_ENTRIES:,})")
        self._folded = {_fold(name): name for name in reversed(names)}
        self._protected: frozenset[str] = frozenset()
        self._protected = self._encrypted_parts()

        self._package_path = self._find_package()
        package = self._xml(self._package_path)
        self.metadata: dict[str, str] = _metadata(package)
        self.fixed_layout = any(
            _local(e.tag) == "meta"
            and e.get("property") == "rendition:layout"
            and (e.text or "").strip() == "pre-paginated"
            for e in package.iter()
        )
        """Its pages are laid out like a printed page's, often as pictures."""
        self._items = self._manifest(package)
        self.sections: list[Section] = self._spine(package)
        """In reading order."""
        self._check_size()
        self._navigation = next(
            (i.path for i in self._items.values() if "nav" in i.properties and i.path), None
        )
        self._contents_paths = self._marked_contents(package)

    def close(self) -> None:
        self._zip.close()

    def __enter__(self) -> Book:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # Files in the archive

    def read(self, name: str) -> bytes:
        """A file of the book by its name in the archive (see ``resolve``)."""
        info = self._zip.NameToInfo.get(name)
        if info is None:
            raise BookError(f"{name} is missing")
        if name in self._protected or info.flag_bits & 0x1:
            raise ProtectedBook(f"{name} is encrypted")
        if info.file_size > MAX_PART_BYTES:
            raise BookError(f"{name} is too large ({info.file_size:,} bytes)")
        try:
            return self._zip.read(info)
        except _READ_ERRORS as exc:
            raise BookError(f"{name} is damaged ({exc})") from exc

    def size(self, name: str) -> int:
        """Bytes of a file of the book (``resolve`` gives its name)."""
        return self._zip.NameToInfo[name].file_size

    def resolve(self, address: str, base: str = "") -> str | None:
        """The name in the archive of a file that ``base`` (a file of the book) refers to, or
        ``None`` when the book has no such file. Never a place outside the book."""
        try:
            parts = urlsplit(address.strip())
        except ValueError:
            return None
        if parts.scheme or parts.netloc or not parts.path:
            return None
        # Addresses are percent-encoded, but some books store the encoded name itself.
        for path in (parts.path, unquote(parts.path)):
            joined = (
                path.lstrip("/")
                if path.startswith("/")
                else posixpath.join(posixpath.dirname(base), path)
            )
            if found := self._lookup(posixpath.normpath(joined)):
                return found
        return None

    def _lookup(self, name: str) -> str | None:
        """The entry with this name; or one that differs only in case, as books made on Windows
        have them, or in how accents are written."""
        return name if name in self._zip.NameToInfo else self._folded.get(_fold(name))

    def _xml(self, name: str) -> ET.Element:
        text = webpage.decode(self.read(name)).text.lstrip("\ufeff \t\n")
        if "<!ENTITY" in text:
            raise BookError(f"{name} declares entities")
        try:
            return ET.fromstring(text)
        except ET.ParseError:
            pass
        # A bare "&" or an HTML entity ("&nbsp;") in a title is a common mistake.
        repaired = _BARE_AMPERSAND.sub("&amp;", text)
        try:
            return ET.fromstring(repaired)
        except ET.ParseError as exc:
            raise BookError(f"{name} is damaged ({exc})") from exc

    # Package

    def _encrypted_parts(self) -> frozenset[str]:
        """Files the book lists as encrypted, other than obfuscated fonts."""
        if _ENCRYPTION not in self._zip.NameToInfo:
            return frozenset()
        found = set()
        for data in self._xml(_ENCRYPTION).iter():
            if _local(data.tag) != "EncryptedData":
                continue
            method = next((e for e in data if _local(e.tag) == "EncryptionMethod"), None)
            if method is not None and method.get("Algorithm") in _FONT_OBFUSCATION:
                continue
            for reference in data.iter():
                if _local(reference.tag) == "CipherReference":
                    name = self.resolve(reference.get("URI", ""))
                    if name is not None:
                        found.add(name)
        return frozenset(found)

    def _find_package(self) -> str:
        if _CONTAINER not in self._zip.NameToInfo:
            raise BookError(f"{_CONTAINER} is missing")
        for element in self._xml(_CONTAINER).iter():
            if _local(element.tag) == "rootfile":
                path = self.resolve(element.get("full-path", ""))
                if path is not None:
                    return path
        raise BookError("it names no package document")

    def _manifest(self, package: ET.Element) -> dict[str, _Item]:
        items: dict[str, _Item] = {}
        for element in _children(_child(package, "manifest"), "item"):
            item_id, href = element.get("id"), element.get("href")
            if item_id and href:
                items.setdefault(
                    item_id,
                    _Item(
                        name=unquote(href),
                        path=self.resolve(href, self._package_path),
                        media_type=element.get("media-type", "").strip().lower(),
                        properties=frozenset(element.get("properties", "").split()),
                        fallback=element.get("fallback"),
                    ),
                )
        return items

    def _spine(self, package: ET.Element) -> list[Section]:
        sections: list[Section] = []
        seen: set[str] = set()
        for entry in _children(_child(package, "spine"), "itemref"):
            idref = entry.get("idref", "")
            item = self._readable_item(idref)
            if item is not None and item.path is not None:
                if item.path in seen:
                    continue  # the same file again: its text is already there
                seen.add(item.path)
            linear = entry.get("linear", "").strip().lower() != "no"
            number = len(sections) + 1
            if item is None:
                problem = "the package does not list it"
                sections.append(Section(number, idref or "?", None, linear, problem))
            elif item.path is None:
                sections.append(Section(number, item.name, None, linear, "the file is missing"))
            elif not item.is_markup:
                problem = f"its type can't be read ({item.media_type or 'unknown'})"
                sections.append(Section(number, item.name, None, linear, problem))
            else:
                sections.append(Section(number, item.name, item.path, linear))
        if not sections:
            raise BookError("it has no reading order")
        return sections

    def _readable_item(self, item_id: str) -> _Item | None:
        """The item, or the first of its fallbacks that is a page when it isn't one."""
        first = item = self._items.get(item_id)
        tried = set()
        while item is not None and not (item.is_markup and item.path):
            if item.fallback is None or item.fallback in tried:
                return first
            tried.add(item.fallback)
            item = self._items.get(item.fallback)
        return item or first

    def _check_size(self) -> None:
        paths = [s.path for s in self.sections if s.path is not None]
        for path in paths:
            if path in self._protected or self._zip.NameToInfo[path].flag_bits & 0x1:
                raise ProtectedBook("its text is encrypted")
        total = sum(self._zip.NameToInfo[path].file_size for path in paths)
        if total > MAX_TEXT_BYTES:
            raise BookError(f"its text is too large ({total:,} bytes)")

    def _marked_contents(self, package: ET.Element) -> frozenset[str]:
        """Files the book calls its table of contents: the EPUB 3 navigation file, and what
        its landmarks or the EPUB 2 guide point to."""
        found = {self._navigation}
        for reference in _children(_child(package, "guide"), "reference"):
            if reference.get("type", "").strip().lower() == "toc":
                found.add(self.resolve(reference.get("href", ""), self._package_path))
        if self._navigation is not None:
            try:
                root, _ = self._parse(self._navigation)
            except BookError:
                pass  # it is no section, or reading the section reports it
            else:
                for element in root.elements():
                    if element.tag == "a" and "toc" in _types(element):
                        found.add(self.resolve(element.attrs.get("href", ""), self._navigation))
        return frozenset(path for path in found if path is not None)

    # Sections

    def read_section(self, section: Section, *, as_drawn: bool = False) -> SectionPage:
        """The section's tree with what is not content marked. Raises ``SectionError``.

        ``as_drawn``: to look at, with initials that are pictures and readings above the
        characters as they are, not written into the text."""
        if section.path is None:
            raise SectionError(section.problem or "it can't be read")
        try:
            return self._page(section.path, as_drawn=as_drawn)
        except BookError as exc:
            raise SectionError(str(exc)) from exc

    def navigation_outside(self) -> dict[LeftOut, int]:
        """What is left out with the navigation file, when it is not in the reading order (then
        it is no section): non-whitespace characters by reason."""
        path = self._navigation
        if path is None or any(s.path == path for s in self.sections):
            return {}
        try:
            root, _ = self._parse(path)
        except BookError:
            return {}
        count = _text_chars(root)[0]
        return {LeftOut.CONTENTS: count} if count else {}

    def has_images(self) -> bool:
        """The package lists pictures (its cover included)."""
        return any(i.media_type.startswith("image/") for i in self._items.values())

    def _parse(self, path: str) -> tuple[Element, webpage.Decoded]:
        decoded = webpage.decode(self.read(path))
        if "\0" in decoded.text:
            raise BookError(f"{path} holds binary data")
        return webpage.parse(decoded.text, xml=True), decoded

    def _page(self, path: str, *, as_drawn: bool) -> SectionPage:
        root, decoded = self._parse(path)
        if not as_drawn:
            _write_out_initials(root)
            webpage.write_out_ruby(root)
        _unwrap_drawn_images(root)
        if (path in self._contents_paths or "toc" in _types(root)) and _is_contents(root):
            root.children = [Element("div", {"epub:type": "toc"}, root.children)]
        notes = _note_targets(root)

        def judge(element: Element, place: Place) -> LeftOut | None:
            del place
            return _judge(element, notes)

        left_out = webpage.mark_left_out(root, judge)
        return SectionPage(root, decoded.encoding, decoded.certain, left_out, decoded.text)


# --- what is not content -----------------------------------------------------------

_LISTS = frozenset({"toc", "landmarks", "page-list"})
_LIST_ROLES = frozenset({"navigation", "doc-toc", "doc-pagelist"})
_NOTES = frozenset({"footnote", "footnotes", "endnote", "endnotes", "rearnote", "rearnotes"})
_NOTE_ROLES = frozenset({"doc-footnote", "doc-endnote", "doc-endnotes"})


def _judge(element: Element, notes: frozenset[str]) -> LeftOut | None:
    types, role = _types(element), webpage.role_of(element)
    if element.tag == "nav" or role in _LIST_ROLES or (types & _LISTS and element.tag != "a"):
        return LeftOut.CONTENTS
    if "pagebreak" in types or role == "doc-pagebreak":
        chars = webpage.visible_chars(element.text())
        return LeftOut.PAGE_NUMBER if chars <= MAX_PAGE_NUMBER_CHARS else None
    if webpage.is_hidden(element):
        # Notes are often hidden, for the reading system to show as a pop-up.
        inside = (element, *element.elements())
        return None if any(_is_note(e, notes) for e in inside) else LeftOut.HIDDEN
    return None


def _is_note(element: Element, notes: frozenset[str]) -> bool:
    return (
        bool(_types(element) & _NOTES)
        or webpage.role_of(element) in _NOTE_ROLES
        or element.attrs.get("id", "") in notes
    )


def _note_targets(root: Element) -> frozenset[str]:
    """Ids in this file that note references point to."""
    return frozenset(
        unquote(fragment)
        for element in root.elements()
        if element.tag == "a"
        and ("noteref" in _types(element) or webpage.role_of(element) == "doc-noteref")
        and (fragment := element.attrs.get("href", "").partition("#")[2])
    )


def _unwrap_drawn_images(root: Element) -> None:
    """Make an SVG that only shows pictures plain images. Books draw their covers so, to fill
    the page, and engines don't look into it."""
    for parent in (root, *root.elements()):
        for index, child in enumerate(parent.children):
            if not isinstance(child, Element) or child.tag != "svg" or _text_chars(child)[0]:
                continue
            addresses = [
                e.attrs.get("xlink:href") or e.attrs.get("href")
                for e in child.elements()
                if e.tag == "image"
            ]
            pictures: list[Element | str] = [Element("img", {"src": a}) for a in addresses if a]
            if pictures:
                parent.children[index] = Element("div", children=pictures)


def _write_out_initials(root: Element) -> None:
    """Put a chapter's first letter into its text where the book has it as a picture. Its
    alternative text is the letter, and the text goes on in the middle of the word: ``T``,
    ``HEY were indeed``."""
    initial: tuple[Element, str] | None = None
    stack: list[tuple[Element, int]] = [(root, 0)]
    while stack:
        parent, index = stack.pop()
        if index >= len(parent.children):
            continue
        stack.append((parent, index + 1))
        child = parent.children[index]
        if isinstance(child, str):
            text = child.lstrip()
            if not text:
                continue
            if initial is not None and text[0].isupper():
                image, letter = initial
                parent.children[index] = letter + child
                image.tag, image.attrs = "span", {}
            initial = None
        elif child.tag == "img":
            match = _INITIAL.fullmatch(child.attrs.get("alt", "").strip())
            initial = (child, match.group()) if match else None
        elif child.tag not in webpage.NOT_SHOWN:
            stack.append((child, 0))


_INITIAL = re.compile(r"[\"'\u201c\u2018\u00ab\u201e]?[^\W\d_]")


def _types(element: Element) -> frozenset[str]:
    return frozenset(element.attrs.get("epub:type", "").lower().split())


def _is_contents(root: Element) -> bool:
    text, links = _text_chars(root)
    return text > 0 and links >= text * CONTENTS_LINK_SHARE


def _text_chars(root: Element) -> tuple[int, int]:
    """Non-whitespace characters of the text, and how many of them are links."""
    text = links = 0
    stack = [(root, False)]
    while stack:
        element, linked = stack.pop()
        for child in element.children:
            if isinstance(child, str):
                chars = webpage.visible_chars(child)
                text += chars
                links += chars if linked else 0
            elif child.tag not in webpage.NOT_SHOWN:
                stack.append((child, linked or (child.tag == "a" and "href" in child.attrs)))
    return text, links


# --- package document --------------------------------------------------------------


def _metadata(package: ET.Element) -> dict[str, str]:
    values: dict[str, list[str]] = {}
    for element in _child_tree(package, "metadata"):
        key = _METADATA.get(_local(element.tag))
        value = " ".join(html.unescape("".join(element.itertext())).split())
        if key and value and value not in values.setdefault(key, []):
            values[key].append(value)
    # A book has one title (others are subtitles, series), but can have several authors.
    return {
        key: found[0] if key in ("Title", "Description") else ", ".join(found)
        for key, found in values.items()
        if found
    }


def _child_tree(element: ET.Element, name: str) -> Iterator[ET.Element]:
    child = _child(element, name)
    return iter(()) if child is None else child.iter()


def _child(element: ET.Element, name: str) -> ET.Element | None:
    return next(_children(element, name), None)


def _children(element: ET.Element | None, name: str) -> Iterator[ET.Element]:
    return (e for e in (() if element is None else element) if _local(e.tag) == name)


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name.replace("\\", "/")).casefold()
