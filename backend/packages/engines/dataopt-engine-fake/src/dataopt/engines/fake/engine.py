"""The fake engine.

Each non-empty text line becomes a block (``# `` lines become headings), so tests get
real page references from real PDFs. Presentations (.pptx) work the same way: each
paragraph of a slide becomes a block (slide titles become headings), notes included, and
the slide number is the page. A Word document (.docx) is one page: its paragraphs,
headings, tables (as Markdown tables), text boxes and notes, see ``docx``. A workbook
(.xlsx, .xlsm) gives a page per sheet: its name as a heading and its cells as a Markdown
table, shown as Excel shows them, see ``xlsx``. An HTML page is one page of the text the
SDK's ``webpage`` reads, without menus and hidden text; an EPUB book has a page per section,
read with the SDK's ``book``. ``fake-alt``
reads PDF only, so tests can exercise engines that cannot read a file's format.
``engine_options`` switch on failure modes the application must handle: slow pages,
errors, crashes, stray stdout output, ignored cancellation.

``prepare`` writes a small "model" file into the models directory. Environment variables
control it, since prepare takes no options: ``DATAOPT_FAKE_PREPARE_DELAY`` (seconds per
step) and ``DATAOPT_FAKE_PREPARE_FAIL=1``.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, version

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from dataopt.engine_sdk import (
    IMAGE_PLACEHOLDER,
    Asset,
    Block,
    BlockType,
    Capabilities,
    ConversionContext,
    ConversionEngine,
    ConvertedDocument,
    ConvertRequest,
    EngineError,
    EngineInfo,
    EngineWarning,
    ErrorCode,
    ImageMode,
    LogLevel,
    TaskContext,
    models_dir,
    source_format_of,
    webpage,
)
from dataopt.engine_sdk.book import Book, BookError, SectionError
from dataopt.engines.fake.docx import TextBlock, read_document
from dataopt.engines.fake.ooxml import PackageError
from dataopt.engines.fake.pptx import SlideText, read_slides
from dataopt.engines.fake.xlsx import SheetText, read_sheets

ENGINE_ID = "fake"
ALT_ENGINE_ID = "fake-alt"
MODEL_FILE = "fake-model.txt"
PREPARE_STEPS = 3


class FakeOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delay_per_page: float = Field(default=0.0, ge=0)
    fail: bool = False
    """Raise an ``EngineError`` after reading the document."""
    fail_engines: list[str] = []
    """Like ``fail``, but only in the engines with these ids (for fallback tests)."""
    crash: bool = False
    """Exit the process abruptly, like a segfault in a native library."""
    stdout_noise: bool = False
    """Write to stdout from Python and from the C level, like chatty libraries do."""
    ignore_cancel: bool = False
    """Keep working after cancellation (the application must kill the worker)."""
    emit_asset: bool = False
    """A picture on page 1: ``assets/fake.png``, linked from the Markdown (per ``images``)."""
    untidy: bool = False
    """Trailing whitespace and runs of blank lines in the Markdown, as real engines leave."""


def _version() -> str:
    try:
        return version("dataopt-engine-fake")
    except PackageNotFoundError:
        return "0.0.0"


class FakeEngine(ConversionEngine):
    id = ENGINE_ID
    name = "Fake (testing only)"
    formats: tuple[str, ...] = ("pdf", "pptx", "docx", "xlsx", "html", "epub")

    def get_info(self) -> EngineInfo:
        return EngineInfo(
            id=self.id,
            name=self.name,
            version=_version(),
            license="MIT",
            capabilities=Capabilities(page_refs=True, formats=self.formats),
            devices=["cpu"],
            problems=["Testing engine: copies the text layer, no layout or OCR."],
        )

    def prepare(self, context: TaskContext) -> None:
        delay = float(os.environ.get("DATAOPT_FAKE_PREPARE_DELAY", "0"))
        for step in range(1, PREPARE_STEPS + 1):
            if delay:
                time.sleep(delay)
            context.raise_if_cancelled()
            context.report_progress(step, PREPARE_STEPS, f"model part {step}")
        if os.environ.get("DATAOPT_FAKE_PREPARE_FAIL") == "1":
            raise EngineError(ErrorCode.INTERNAL, "Model download failed (requested by the test).")
        target = models_dir()
        if target is not None:
            target.mkdir(parents=True, exist_ok=True)
            (target / MODEL_FILE).write_text(f"fake model {_version()}\n", encoding="utf-8")
        context.log(LogLevel.INFO, "models ready")

    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        try:
            options = FakeOptions.model_validate(request.options.engine_options)
        except ValidationError as exc:
            raise EngineError(ErrorCode.INVALID_OPTIONS, str(exc)) from exc

        if options.crash:
            os._exit(70)
        if options.stdout_noise:
            print("fake engine: noise from print()")
            sys.stdout.flush()
            os.write(1, b"fake engine: noise from the C level\n")

        source_format = source_format_of(request)
        if source_format not in self.formats:
            raise EngineError(
                ErrorCode.UNSUPPORTED_FORMAT, f"{self.name} cannot read {source_format} files."
            )
        page_count, read_page, close = _OPENERS[source_format](request)
        empty_page = _EMPTY_PAGE[source_format]
        try:
            page_numbers = (
                request.options.pages.pages(page_count)
                if request.options.pages
                else range(1, page_count + 1)
            )
            blocks: list[Block] = []
            warnings: list[EngineWarning] = []
            for done, number in enumerate(page_numbers, start=1):
                if options.delay_per_page:
                    time.sleep(options.delay_per_page)  # stands in for real work
                if not options.ignore_cancel:
                    context.raise_if_cancelled()
                page_blocks = read_page(number, len(blocks))
                if not page_blocks:
                    warnings.append(empty_page.model_copy(update={"page": number}))
                blocks.extend(page_blocks)
                context.report_progress(done, len(page_numbers), f"page {number}")
        finally:
            close()

        if options.fail or self.id in options.fail_engines:
            raise EngineError(ErrorCode.CONVERSION_FAILED, "Failure requested by the test.")

        assets: list[Asset] = []
        images = request.options.images
        if options.emit_asset and images is not ImageMode.OFF:
            text = IMAGE_PLACEHOLDER
            if images is ImageMode.FILES:
                (request.workdir / "assets").mkdir(parents=True, exist_ok=True)
                (request.workdir / "assets" / "fake.png").write_bytes(b"\x89PNG\r\n\x1a\n")
                assets.append(Asset(path="assets/fake.png", kind="image", page=1))
                text = "![](assets/fake.png)"
            blocks.append(Block(id=f"b{len(blocks)}", type=BlockType.IMAGE, page=1, text=text))

        context.log(LogLevel.INFO, f"converted {len(page_numbers)} pages")
        if options.untidy:
            markdown = "\n\n\n\n".join(f"{block.text} \t" for block in blocks) + "\n\n\n"
        else:
            markdown = "\n\n".join(block.text for block in blocks) + "\n"
        return ConvertedDocument(
            engine_id=self.id,
            engine_version=_version(),
            page_count=page_count,
            markdown=markdown,
            blocks=blocks,
            assets=assets,
            warnings=warnings,
            effective_options={**options.model_dump(), "images": images.value},
        )


class AltFakeEngine(FakeEngine):
    """The fake engine under a second id, so tests can exercise fallback chains."""

    id = ALT_ENGINE_ID
    name = "Fake, second id (testing only)"
    formats = ("pdf",)


PageReader = tuple[int, Callable[[int, int], list[Block]], Callable[[], None]]
"""Page count, blocks of a page (number, id of its first block), close."""


def _open_pdf(request: ConvertRequest) -> PageReader:
    try:
        pdf = pdfium.PdfDocument(str(request.input_path), password=request.options.password)
    except pdfium.PdfiumError as exc:
        code = (
            ErrorCode.PASSWORD_REQUIRED
            if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD
            else ErrorCode.UNSUPPORTED_DOCUMENT
        )
        raise EngineError(code, str(exc)) from exc
    return (
        len(pdf),
        lambda number, start: _blocks(_page_text(pdf, number), number, start),
        pdf.close,
    )


def _open_pptx(request: ConvertRequest) -> PageReader:
    try:
        slides = read_slides(request.input_path)
    except PackageError as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable presentation: {exc}"
        ) from exc
    return (
        len(slides),
        lambda number, start: _slide_blocks(slides[number - 1], number, start),
        _noop,
    )


def _open_docx(request: ConvertRequest) -> PageReader:
    try:
        blocks = read_document(request.input_path)
    except PackageError as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable Word document: {exc}"
        ) from exc
    return 1, lambda number, start: _document_blocks(blocks, number, start), _noop


def _open_xlsx(request: ConvertRequest) -> PageReader:
    try:
        sheets = read_sheets(request.input_path)
    except PackageError as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable Excel workbook: {exc}"
        ) from exc
    return (
        len(sheets),
        lambda number, start: _sheet_blocks(sheets[number - 1], number, start),
        _noop,
    )


def _open_html(request: ConvertRequest) -> PageReader:
    path = request.input_path
    text = webpage.decode(path.read_bytes()).text
    root = webpage.parse(text, xml=path.suffix.lower() == ".xhtml" or webpage.is_xml(text))
    webpage.write_out_ruby(root)
    webpage.mark_left_out(root)
    blocks = webpage.read_blocks(root)
    return 1, lambda number, start: _webpage_blocks(blocks, number, start), _noop


def _open_epub(request: ConvertRequest) -> PageReader:
    try:
        book = Book(request.input_path)
    except BookError as exc:
        raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable book: {exc}") from exc

    def read(number: int, start: int) -> list[Block]:
        try:
            page = book.read_section(book.sections[number - 1])
        except SectionError:
            return []
        return _webpage_blocks(webpage.read_blocks(page.root), number, start)

    return len(book.sections), read, book.close


_OPENERS: dict[str, Callable[[ConvertRequest], PageReader]] = {
    "pdf": _open_pdf,
    "pptx": _open_pptx,
    "docx": _open_docx,
    "xlsx": _open_xlsx,
    "html": _open_html,
    "epub": _open_epub,
}
_EMPTY_PAGE = {
    "pdf": EngineWarning(
        code="no_text_layer", message="Page has no text layer and this engine does no OCR."
    ),
    "pptx": EngineWarning(code="empty_slide", message="Slide has no text."),
    "docx": EngineWarning(code="empty_document", message="Document has no text."),
    "xlsx": EngineWarning(code="empty_sheet", message="Sheet has no values."),
    "html": EngineWarning(code="empty_document", message="Page has no text."),
    "epub": EngineWarning(code="empty_section", message="Section has no text."),
}


def _noop() -> None:
    pass


def _slide_blocks(slide: SlideText, page: int, start: int) -> list[Block]:
    blocks = [
        Block(id=f"b{start + i}", type=BlockType.HEADING, page=page, text=f"# {line}", level=1)
        for i, line in enumerate(slide.title)
    ]
    for line in slide.lines:
        block_id = f"b{start + len(blocks)}"
        blocks.append(Block(id=block_id, type=BlockType.PARAGRAPH, page=page, text=line))
    return blocks


def _sheet_blocks(sheet: SheetText, page: int, start: int) -> list[Block]:
    """The sheet's name as a heading, then its rows as a table (none when it is empty)."""
    if not sheet.rows:
        return []
    return [
        Block(id=f"b{start}", type=BlockType.HEADING, page=page, text=f"## {sheet.name}", level=2),
        Block(id=f"b{start + 1}", type=BlockType.TABLE, page=page, text=_table(sheet.rows)),
    ]


def _table(rows: list[list[str]]) -> str:
    escaped = [[cell.replace("|", "\\|") for cell in row] for row in rows]
    lines = ["| " + " | ".join(row) + " |" for row in escaped]
    lines.insert(1, "|" + " --- |" * len(rows[0]))
    return "\n".join(lines)


def _webpage_blocks(blocks: list[webpage.TextBlock], page: int, start: int) -> list[Block]:
    found = []
    for i, block in enumerate(blocks):
        kind, text = BlockType.PARAGRAPH, block.text
        if block.kind is webpage.TextKind.HEADING:
            kind, text = BlockType.HEADING, f"{'#' * (block.level or 1)} {' '.join(text.split())}"
        elif block.kind is webpage.TextKind.CODE:
            kind, text = BlockType.CODE, f"```\n{text}\n```"
        elif block.kind is webpage.TextKind.LIST_ITEM:
            kind, text = BlockType.LIST, "- " + text.replace("\n", "\n  ")
        elif block.kind is webpage.TextKind.TABLE:
            kind, text = BlockType.TABLE, _table(block.rows)
        level = block.level if kind is BlockType.HEADING else None
        found.append(Block(id=f"b{start + i}", type=kind, page=page, text=text, level=level))
    return found


def _document_blocks(blocks: list[TextBlock], page: int, start: int) -> list[Block]:
    return [
        Block(id=f"b{start + i}", type=b.type, page=page, text=b.text, level=b.level)
        for i, b in enumerate(blocks)
    ]


def _page_text(pdf: pdfium.PdfDocument, number: int) -> str:
    page = pdf[number - 1]
    try:
        textpage = page.get_textpage()
        try:
            text: str = textpage.get_text_range()
        finally:
            textpage.close()
    finally:
        page.close()
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _blocks(text: str, page: int, start: int) -> list[Block]:
    blocks: list[Block] = []
    for line in (raw.strip() for raw in text.split("\n")):
        if not line:
            continue
        block_id = f"b{start + len(blocks)}"
        if line.startswith("#"):
            hashes = len(line) - len(line.lstrip("#"))
            blocks.append(
                Block(id=block_id, type=BlockType.HEADING, page=page, text=line, level=hashes)
            )
        else:
            blocks.append(Block(id=block_id, type=BlockType.PARAGRAPH, page=page, text=line))
    return blocks
