"""The MinerU adapter.

MinerU is imported inside methods: the worker answers ``hello`` and ``get_info``
quickly, and this module imports cleanly where MinerU is not installed.

Configuration: MinerU reads its settings once per process, from ``MINERU_*``
environment variables and a config file under ``MINERU_HOME`` (where it also stores
device calibration). The adapter points ``MINERU_HOME`` into the models directory,
so the user's own MinerU setup is neither used nor changed, and sets the variables
before the first MinerU import. The device is therefore fixed for the worker's
lifetime; a later conversion asking for another device gets a warning.

Devices: the small models (layout, OCR, formulas, tables) run on ONNX Runtime, which
MinerU puts on a GPU through DirectML (Windows) or WebGPU (Linux), or on PyTorch when the
engine was installed with the ``cuda`` extra (the installer adds it on machines with an
NVIDIA GPU); MinerU then picks CUDA itself. The ``cpu`` device forces ONNX Runtime on the
CPU. The device actually used is reported in the effective options, and a warning says
when an NVIDIA GPU was left unused. The VLM runs on llama.cpp (Vulkan, Metal or CPU).
LLM-aided features (which call a remote API) stay off.

Progress and cancellation: MinerU processes a PDF in windows of pages and has no
cancel hook. The adapter wraps the function that announces each window, reports
progress from it and raises ``ConversionCancelled`` there; MinerU cleans up the
window and lets the exception through. Inside a window (or on the flash path) the
application kills the worker after its grace period.

Presentations: MinerU reads PPTX with its own reader, without models or OCR, one page
per slide, hidden slides included. It parses a presentation whole (it rejects page
ranges for anything but PDF), so the adapter drops the slides outside the requested
range afterwards. Speaker notes come as page footnotes, which MinerU renders as HTML;
the adapter turns them into plain paragraphs, marked with the ``notes`` content layer.

Word documents: MinerU reads DOCX with its own reader too, without models or OCR. It
returns a page per section; the adapter merges them into one page, the document. Hidden
text and text boxes are in the Markdown, headers and footers only in the blocks.
MinerU does not read footnotes or endnotes: the adapter counts them in the package and
says how many are missing.

Workbooks: MinerU reads XLSX with its own reader (openpyxl), without models, a page per
worksheet. It skips hidden sheets, leaves chart sheets out and writes stored values (0.125,
not 12.50%). The adapter hooks the reader while it runs: hidden sheets are read too (their
blocks are marked with the ``invisible`` content layer), each cell's value is written as
Excel shows it (``dataopt.engine_sdk.numfmt``, as the XLSX baseline does), and MinerU's
pages are numbered by the sheet's position in the workbook, chart sheets counted as empty.
The hook is required: a MinerU whose reader lacks the hooked methods fails the conversion.

HTML pages: MinerU reads HTML with its own reader, without models, from the SDK's cleaned
copy (``dataopt.engine_sdk.webpage_copy``). What is content is decided there, so the adapter
hooks MinerU's own choice of the main part, which would drop more. The page is one page, and
MinerU never fetches. This hook is required too.

EPUB books go the same way, one section after the other (``dataopt.engine_sdk.book_copy``): a
section's number is the page. MinerU's own EPUB reader is not used.
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree

from pydantic import ValidationError

from dataopt.engine_sdk import (
    IMAGE_PLACEHOLDER,
    Asset,
    BBox,
    Block,
    BlockType,
    Capabilities,
    ConversionCancelled,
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
    download_with_retries,
    models_dir,
    replace_image_links,
    source_format_of,
)
from dataopt.engine_sdk.book_copy import convert_book
from dataopt.engine_sdk.hardware import gpu_unused_message
from dataopt.engine_sdk.models import RESERVED_WORKDIR_NAMES
from dataopt.engine_sdk.numfmt import display_cell
from dataopt.engine_sdk.webpage_copy import CleanedCopy, cleaned_copy
from dataopt.engines.mineru.options import (
    GPU_DEVICES,
    Device,
    InvalidOptions,
    MinerUSettings,
    resolve_settings,
)

if TYPE_CHECKING:
    from docvortex.schema import MiddleJson

    from mineru.parser import MinerUParser

ENGINE_ID = "mineru"
PREPARED_MARKER = ".dataopt-prepared.json"
MINERU_HOME_DIR = "mineru-home"
ONNX_MODELS = "MinerU-4_models_onnx"
TORCH_MODELS = "MinerU-4_models_torch"
FORMATS = ("pdf", "pptx", "docx", "xlsx", "html", "epub")

# MinerU's license is Apache-2.0 with additional terms (see LICENSE.md in the MinerU
# repository); model licenses are from the model cards of the downloaded repositories.
ENGINE_LICENSE = "Apache-2.0 with additional terms (MinerU Open Source License)"
MODEL_LICENSES = [
    "MinerU-4_models_onnx (layout, OCR, formulas, tables; PaddleOCR-derived): Apache-2.0",
    "MinerU-4_models_torch (the same models for PyTorch, on NVIDIA GPUs): Apache-2.0",
    "MinerU2.5-Pro-2605-1.2B (VLM, GGUF for llama.cpp): see the model card",
]

_LOG_LEVELS = {
    "TRACE": LogLevel.DEBUG,
    "DEBUG": LogLevel.DEBUG,
    "INFO": LogLevel.INFO,
    "SUCCESS": LogLevel.INFO,
    "WARNING": LogLevel.WARNING,
    "ERROR": LogLevel.ERROR,
    "CRITICAL": LogLevel.ERROR,
}

# MinerU input errors (mineru.errors.InvalidRequestError codes).
_ERROR_CODES = {
    "file_encrypted": ErrorCode.PASSWORD_REQUIRED,
    "file_corrupted": ErrorCode.UNSUPPORTED_DOCUMENT,
    "file_type_unsupported": ErrorCode.UNSUPPORTED_DOCUMENT,
    "file_too_large": ErrorCode.UNSUPPORTED_DOCUMENT,
    "resource_limit": ErrorCode.UNSUPPORTED_DOCUMENT,
    "page_range_invalid": ErrorCode.INVALID_OPTIONS,
}

# docvortex block type -> (normalized type, heading level)
_BLOCK_TYPES: dict[str, BlockType] = {
    "text": BlockType.PARAGRAPH,
    "ref_text": BlockType.PARAGRAPH,
    "doc_title": BlockType.HEADING,
    "paragraph_title": BlockType.HEADING,
    "list": BlockType.LIST,
    "index": BlockType.LIST,
    "equation": BlockType.FORMULA,
    "image": BlockType.IMAGE,
    "chart": BlockType.IMAGE,
    "table": BlockType.TABLE,
    "code": BlockType.CODE,
    "header": BlockType.PAGE_HEADER,
    "footer": BlockType.PAGE_FOOTER,
    "page_footnote": BlockType.FOOTNOTE,
    "aside_text": BlockType.OTHER,
}

_EMPTY_MESSAGES = {
    "page": "MinerU found no content on this page (blank, or it could not be rendered).",
    "slide": "MinerU found no content on this slide.",
    "document": "MinerU found no content in this document.",
    "sheet": "Sheet has no values.",
}

_PAGE_FURNITURE = frozenset({"header", "footer", "page_number"})
"""Left out of MinerU's Markdown; kept in the blocks."""


def _mineru_version() -> str:
    try:
        return version("mineru")
    except PackageNotFoundError:
        return "not installed"


class MinerUEngine(ConversionEngine):
    id = ENGINE_ID
    name = "MinerU"

    def __init__(self) -> None:
        self._device: Device | None = None
        """The device MinerU was configured for; fixed once MinerU is imported."""

    # --- info and models ---------------------------------------------------------------

    def get_info(self) -> EngineInfo:
        mineru_version = _mineru_version()
        problems: list[str] = []
        available = models_ready = True
        if mineru_version == "not installed":
            available = False
            problems.append("The mineru package is not installed in this environment.")
        else:
            problem = _models_problem(mineru_version)
            if problem is not None:
                available = models_ready = False
                problems.append(problem)
        return EngineInfo(
            id=self.id,
            name=self.name,
            version=mineru_version,
            license=ENGINE_LICENSE,
            model_licenses=MODEL_LICENSES,
            homepage="https://github.com/opendatalab/MinerU",
            capabilities=Capabilities(
                formulas=True,
                tables=True,
                ocr=True,
                layout=True,
                images=True,
                gpu=True,
                bbox=True,
                page_refs=True,
                formats=FORMATS,
            ),
            # MinerU picks its GPU backend itself (WebGPU or DirectML for the small
            # models, Vulkan or Metal for the VLM), so the choice is auto or cpu.
            devices=["cpu"],
            available=available,
            problems=problems,
            models_ready=models_ready,
        )

    def prepare(self, context: TaskContext) -> None:
        """Download the small models and the VLM, which together cover every tier."""
        target = models_dir()
        if target is None:
            raise EngineError(
                ErrorCode.INTERNAL, "No models directory: DATAOPT_ENGINE_MODELS_DIR is not set."
            )
        target.mkdir(parents=True, exist_ok=True)
        self._configure("auto")
        # Hugging Face's Xet transfer stalled indefinitely in testing; plain HTTP works.
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        from mineru.model.download import download_model_repo
        from mineru.model.registry import model_repos_for_tier, small_model_repo
        from mineru.model.runtime.device import resolve_small_model_backend

        # The ONNX models are always there (the cpu device needs them); the PyTorch ones
        # too when MinerU will pick PyTorch, that is with the cuda extra and a usable GPU.
        small_backend = resolve_small_model_backend()
        repos = model_repos_for_tier("standard", small_backend="onnx", vlm_engine="llama-cpp")
        if small_backend == "torch":
            repos = (small_model_repo("torch"), *repos)
        for number, repo in enumerate(repos, start=1):
            context.raise_if_cancelled()
            label = repo.name
            context.report_progress(number - 1, len(repos), f"downloading {label}")
            context.log(LogLevel.INFO, f"downloading {label}")
            # The configured source is "local" (offline conversions); local_as_auto
            # lets the download pick Hugging Face or ModelScope.
            download = partial(download_model_repo, repo, local_as_auto=True, reuse_ready=True)
            download_with_retries(label, download, context)
        context.report_progress(len(repos), len(repos), "models ready")
        marker = {
            "mineru": _mineru_version(),
            "prepared_at": datetime.now(UTC).isoformat(),
            "repos": [repo.name for repo in repos],
            "small_backend": small_backend,
        }
        (target / PREPARED_MARKER).write_text(json.dumps(marker, indent=2), encoding="utf-8")

    def _configure(self, device: Device) -> list[EngineWarning]:
        """Set MinerU's environment before its first import; afterwards only compare."""
        if self._device is not None:
            if device == self._device:
                return []
            return [
                EngineWarning(
                    code="device_fixed",
                    message=f"MinerU is already running on device {self._device!r} in this "
                    f"worker; {device!r} takes effect after the engine restarts.",
                )
            ]
        self._device = device
        os.environ.update(_environment(models_dir(), device))
        return []

    # --- conversion --------------------------------------------------------------------

    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        try:
            settings = resolve_settings(request.options)
        except (ValidationError, InvalidOptions) as exc:
            raise EngineError(ErrorCode.INVALID_OPTIONS, str(exc)) from exc
        source_format = source_format_of(request)
        if source_format not in FORMATS:
            raise EngineError(
                ErrorCode.UNSUPPORTED_FORMAT, f"MinerU does not read {source_format} files here."
            )
        mineru_version = _mineru_version()
        if mineru_version == "not installed":
            raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, "The mineru package is not installed.")
        problem = _models_problem(mineru_version)
        if problem is not None:
            raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, problem)

        warnings = _option_warnings(request, settings, source_format)
        warnings += self._configure(settings.device)
        if source_format == "pptx":
            return _convert_presentation(request, settings, warnings, context)
        if source_format == "docx":
            return _convert_word(request, settings, warnings, context)
        if source_format == "xlsx":
            return _convert_workbook(request, settings, warnings, context)
        if source_format == "html":
            return _convert_page(request, settings, warnings, context)
        if source_format == "epub":
            document = convert_book(
                request,
                context,
                lambda section, number: _convert_copy(section, request, settings, context, number),
                engine_id=ENGINE_ID,
                engine_version=mineru_version,
                remote_links=request.options.images is ImageMode.FILES,
            )
            return document.model_copy(update={"warnings": [*warnings, *document.warnings]})
        problem = _backend_models_problem()
        if problem is not None:
            raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, problem)
        os.environ["MINERU_PROCESSING_WINDOW_SIZE"] = str(settings.window_size)
        pages = request.options.pages
        page_range = f"{pages.first}-{pages.last or 'r1'}" if pages else ""

        from mineru.parser import MinerUParser

        context.raise_if_cancelled()
        parser = MinerUParser(
            tier=settings.tier,
            parse_mode=settings.parse_mode,
            image_analysis=settings.image_analysis,
        )
        with _log_to(context), _window_hook(context):
            middle = _parse(parser, request, page_range)
        context.raise_if_cancelled()
        device = _device_used()
        warnings += _device_warnings(device, settings.device)
        effective = {
            **settings.model_dump(mode="json"),
            "small_backend": "onnx",
            **device,
            "vlm_engine": "llama-cpp",
        }
        sizes = _page_sizes(request.input_path, request.options.password)
        return _to_document(middle, request, warnings, context, effective, sizes, frozenset())


def _parse(parser: MinerUParser, request: ConvertRequest, page_range: str) -> MiddleJson:
    """Run MinerU, turning its errors into engine errors; the parser is closed afterwards."""
    from mineru.errors import MineruError

    try:
        return parser.parse(request.input_path, page_range=page_range).middle_json
    except ConversionCancelled:
        raise
    except MineruError as exc:
        if exc.code == "file_encrypted" and request.options.password is not None:
            message = f"MinerU cannot open password-protected files. ({exc.message})"
        else:
            message = exc.message
        code = _ERROR_CODES.get(exc.code, ErrorCode.CONVERSION_FAILED)
        raise EngineError(code, message) from exc
    except FileNotFoundError as exc:
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {exc}") from exc
    except Exception as exc:
        raise EngineError(ErrorCode.CONVERSION_FAILED, f"{type(exc).__name__}: {exc}") from exc
    finally:
        parser.close()


def _convert_presentation(
    request: ConvertRequest,
    settings: MinerUSettings,
    warnings: list[EngineWarning],
    context: ConversionContext,
) -> ConvertedDocument:
    """A PPTX through MinerU's own reader: no models, no OCR, the whole deck at once."""
    from mineru.parser import MinerUParser

    context.raise_if_cancelled()
    context.report_progress(0, None, "reading slides")
    parser = MinerUParser(tier=settings.tier, parse_mode=settings.parse_mode, image_analysis=False)
    with _log_to(context):
        middle = _parse(parser, request, "")
    context.raise_if_cancelled()
    middle = _slide_range(middle, request)
    middle, notes = _notes_as_text(middle)
    effective = {
        "profile": settings.profile.value,
        "backend": "MinerU PowerPoint reader (no models, no OCR)",
        "markdown_includes_notes": True,
        "markdown_includes_hidden_slides": True,
    }
    return _to_document(middle, request, warnings, context, effective, {}, notes, unit="slide")


def _convert_word(
    request: ConvertRequest,
    settings: MinerUSettings,
    warnings: list[EngineWarning],
    context: ConversionContext,
) -> ConvertedDocument:
    """A DOCX through MinerU's own reader: no models, no OCR, one page for the document."""
    from mineru.parser import MinerUParser

    context.raise_if_cancelled()
    context.report_progress(0, None, "reading the document")
    parser = MinerUParser(tier=settings.tier, parse_mode=settings.parse_mode, image_analysis=False)
    with _log_to(context):
        middle = _parse(parser, request, "")
    context.raise_if_cancelled()
    notes = _note_count(request.input_path)
    if notes:
        warnings.append(
            EngineWarning(
                code="notes_not_read",
                message=f"MinerU does not read footnotes or endnotes; {notes} note(s) are "
                "missing from its output.",
            )
        )
    effective = {
        "profile": settings.profile.value,
        "backend": "MinerU Word reader (no models, no OCR)",
        "markdown_includes_hidden_text": True,
        "markdown_includes_notes": False,
    }
    return _to_document(
        _one_page(middle), request, warnings, context, effective, {}, frozenset(), unit="document"
    )


def _convert_workbook(
    request: ConvertRequest,
    settings: MinerUSettings,
    warnings: list[EngineWarning],
    context: ConversionContext,
) -> ConvertedDocument:
    """An XLSX through MinerU's own reader, hooked: hidden sheets, displayed text, sheet pages."""
    from mineru.parser import MinerUParser

    context.raise_if_cancelled()
    context.report_progress(0, None, "reading sheets")
    parser = MinerUParser(tier=settings.tier, parse_mode=settings.parse_mode, image_analysis=False)
    with _log_to(context), _workbook_hook() as sheets:
        middle = _parse(parser, request, "")
    context.raise_if_cancelled()
    middle = _slide_range(_sheet_pages(middle, sheets), request, len(sheets.names), "sheet")
    effective = {
        "profile": settings.profile.value,
        "backend": "MinerU Excel reader (no models, no OCR)",
        "markdown_includes_hidden_sheets": True,
        "cells_as_displayed": True,
    }
    document = _to_document(middle, request, warnings, context, effective, {}, frozenset(), "sheet")
    hidden = {sheets.names.index(name) + 1 for name in sheets.hidden}
    blocks = [
        block.model_copy(update={"metadata": {**block.metadata, "content_layer": "invisible"}})
        if block.page in hidden
        else block
        for block in document.blocks
    ]
    return document.model_copy(update={"page_count": len(sheets.names), "blocks": blocks})


def _convert_page(
    request: ConvertRequest,
    settings: MinerUSettings,
    warnings: list[EngineWarning],
    context: ConversionContext,
) -> ConvertedDocument:
    """The cleaned copy of an HTML page through MinerU's own reader, all of it as content."""
    context.raise_if_cancelled()
    context.report_progress(0, None, "reading the page")
    try:
        with cleaned_copy(
            request.input_path,
            request.workdir,
            images=request.options.images is not ImageMode.OFF,
            remote_links=request.options.images is ImageMode.FILES,
        ) as page:
            document = _convert_copy(page, request, settings, context)
    except OSError as exc:
        raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable page: {exc}") from exc
    return document.model_copy(update={"warnings": [*warnings, *page.warnings, *document.warnings]})


def _convert_copy(
    page: CleanedCopy,
    request: ConvertRequest,
    settings: MinerUSettings,
    context: ConversionContext,
    number: int = 1,
) -> ConvertedDocument:
    """A cleaned copy as one page with this number, which MinerU names its pictures after."""
    from mineru.parser import MinerUParser

    parser = MinerUParser(tier=settings.tier, parse_mode=settings.parse_mode, image_analysis=False)
    with _log_to(context), _whole_page_hook():
        middle = _parse(parser, request.model_copy(update={"input_path": page.path}), "")
    context.raise_if_cancelled()
    middle = _without_anchors(_one_page(middle))
    pages = [p.model_copy(update={"page_idx": number - 1}) for p in middle.pages]
    middle = middle.model_copy(update={"pages": pages})
    effective = {
        "profile": settings.profile.value,
        "backend": "MinerU HTML reader (no models, no OCR)",
        "cleaned_copy": True,
    }
    return _to_document(middle, request, [], context, effective, {}, frozenset(), unit="document")


def _without_anchors(middle: MiddleJson) -> MiddleJson:
    """No ``<a id>`` line before each heading: nothing in the Markdown links to them."""
    pages = [
        page.model_copy(
            update={
                "blocks": [
                    block.model_copy(update={"anchor": None})
                    if getattr(block, "anchor", None)
                    else block
                    for block in page.blocks
                ]
            }
        )
        for page in middle.pages
    ]
    return middle.model_copy(update={"pages": pages})


@contextmanager
def _whole_page_hook() -> Iterator[None]:
    """MinerU takes the whole page as content, not the part it scores highest."""
    try:
        from docvortex.analyzers.native.html import converter
        from docvortex.analyzers.native.html.selector import ContentSelection

        original = converter.select_auto_content
    except (ImportError, AttributeError) as exc:
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE,
            f"This MinerU version reads HTML pages differently than expected ({exc}).",
        ) from exc

    def whole(body: Any, stylesheet: Any) -> Any:
        return ContentSelection(body, "document", 1.0, 1.0, "cleaned_copy")

    converter.select_auto_content = whole
    try:
        yield
    finally:
        converter.select_auto_content = original


class _Sheets:
    """What the hooked workbook reader saw."""

    def __init__(self) -> None:
        self.names: list[str] = []
        """Every sheet in workbook order, chart sheets included."""
        self.read: list[str] = []
        """The worksheets read, in the order of MinerU's pages."""
        self.hidden: list[str] = []


@contextmanager
def _workbook_hook() -> Iterator[_Sheets]:
    """Make MinerU's XLSX reader read every worksheet and write cells as Excel shows them.

    Patches two methods of DocVortex's ``XlsxConverter`` for the duration of one parse.
    """
    from docvortex.analyzers.native.office.xlsx.xlsx_converter import XlsxConverter

    names = ("_iter_sheets_to_convert", "_cell_value_to_html")
    originals = {name: getattr(XlsxConverter, name, None) for name in names}
    if None in originals.values():
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE,
            f"This MinerU version ({_mineru_version()}) has a workbook reader the adapter "
            "does not support.",
        )
    original_cell = originals["_cell_value_to_html"]
    assert original_cell is not None
    cell_value_to_html: Callable[[Any, Any], tuple[str, bool]] = original_cell
    sheets = _Sheets()

    def every_sheet(converter: Any) -> Iterator[Any]:
        workbook = converter.workbook
        if workbook is None:
            return
        sheets.names = list(workbook.sheetnames)
        sheets.read = []
        sheets.hidden = []
        for sheet in workbook.worksheets:
            sheets.read.append(sheet.title)
            if sheet.sheet_state != "visible":
                sheets.hidden.append(sheet.title)
            yield sheet

    def displayed(converter: Any, cell: Any) -> tuple[str, bool]:
        workbook = converter.workbook
        date1904 = workbook is not None and workbook.epoch.year == 1904
        text = _displayed_text(cell, date1904)
        if text is None:
            return cell_value_to_html(converter, cell)
        return cell_value_to_html(converter, _ShownCell(cell, text))

    XlsxConverter._iter_sheets_to_convert = every_sheet
    XlsxConverter._cell_value_to_html = displayed
    try:
        yield sheets
    finally:
        for name, original in originals.items():
            setattr(XlsxConverter, name, original)


class _ShownCell:
    """An openpyxl cell with its value replaced by the displayed text."""

    def __init__(self, cell: Any, text: str) -> None:
        self._cell = cell
        self.value = text

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cell, name)


# openpyxl numbers the workbook's own formats from 164 on; below that is a built-in's id.
def _displayed_text(cell: Any, date1904: bool) -> str | None:
    """The cell's value as Excel shows it, or ``None`` to keep MinerU's own text.

    Kept as MinerU writes them: empty cells, rich text (already text, with its formatting),
    error values (shown as is, as in the baseline) and text the format leaves unchanged.
    """
    shown = display_cell(cell, date1904=date1904)
    if shown is None or (isinstance(cell.value, str) and shown.text == cell.value):
        return None
    return shown.text


def _sheet_pages(middle: MiddleJson, sheets: _Sheets) -> MiddleJson:
    """MinerU's pages numbered by the sheet's position in the workbook, one for each sheet.

    MinerU numbers the worksheets it read; chart sheets have no page. A page that cannot be
    matched to a sheet is an error, not a guess.
    """
    from docvortex.schema import PageInfo

    if len(middle.pages) != len(sheets.read):
        raise EngineError(
            ErrorCode.CONVERSION_FAILED,
            f"MinerU returned {len(middle.pages)} page(s) for {len(sheets.read)} worksheet(s); "
            "the pages cannot be matched to the sheets.",
        )
    by_position = {
        sheets.names.index(name): page for name, page in zip(sheets.read, middle.pages, strict=True)
    }
    pages = [
        by_position[position].model_copy(update={"page_idx": position})
        if position in by_position
        else PageInfo(page_idx=position, blocks=[])
        for position in range(len(sheets.names))
    ]
    return middle.model_copy(update={"pages": pages})


def _one_page(middle: MiddleJson) -> MiddleJson:
    """MinerU's pages of a Word document (one per section) merged into the first."""
    if len(middle.pages) < 2:
        return middle
    blocks = [block for page in middle.pages for block in page.blocks]
    first = middle.pages[0].model_copy(update={"blocks": blocks})
    return middle.model_copy(update={"pages": [first]})


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NOTE_PART_LIMIT = 64 * 1024 * 1024


def _note_count(path: Path) -> int:
    """Footnotes and endnotes in a DOCX, separators left out; 0 if they cannot be read.

    Reads the parts at their usual names; a package that names them otherwise is not
    counted (the text coverage check still sees what is missing).
    """
    count = 0
    try:
        with zipfile.ZipFile(path) as package:
            names = set(package.namelist())
            for kind in ("footnote", "endnote"):
                name = f"word/{kind}s.xml"
                if name not in names or package.getinfo(name).file_size > _NOTE_PART_LIMIT:
                    continue
                root = ElementTree.fromstring(package.read(name))
                count += sum(
                    1
                    for note in root.iter(f"{_W}{kind}")
                    if note.get(f"{_W}type", "normal") == "normal"
                    and "".join(note.itertext()).strip()
                )
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError):
        return 0
    return count


def _slide_range(
    middle: MiddleJson, request: ConvertRequest, count: int | None = None, unit: str = "slide"
) -> MiddleJson:
    """Keep the slides (or sheets) of the requested range; MinerU parses these files whole."""
    pages = request.options.pages
    if pages is None:
        return middle
    count = len(middle.pages) if count is None else count
    if pages.first > count:
        whole = "presentation" if unit == "slide" else "workbook"
        raise EngineError(
            ErrorCode.INVALID_OPTIONS,
            f"The {unit} range starts at {unit} {pages.first}, but the {whole} has "
            f"{count} {unit}(s).",
        )
    last = count if pages.last is None else min(pages.last, count)
    kept = [page for page in middle.pages if pages.first <= page.page_idx + 1 <= last]
    return middle.model_copy(update={"pages": kept})


def _notes_as_text(middle: MiddleJson) -> tuple[MiddleJson, frozenset[tuple[int, int]]]:
    """Speaker notes (page footnotes in a presentation) as plain text blocks.

    MinerU renders page footnotes as HTML spans; notes are ordinary text here. Returns the
    (0-based page, block position) of each converted block.
    """
    from docvortex.schema import BlockType as MinerUBlockType
    from docvortex.schema import TextBlock

    notes: set[tuple[int, int]] = set()
    pages = []
    for page in middle.pages:
        blocks = list(page.blocks)
        for position, block in enumerate(blocks):
            if str(block.type) != "page_footnote":
                continue
            blocks[position] = TextBlock(
                type=MinerUBlockType.TEXT,
                index=block.index,
                bbox=block.bbox,
                content=block.content,
            )
            notes.add((page.page_idx, position))
        pages.append(page.model_copy(update={"blocks": blocks}))
    return middle.model_copy(update={"pages": pages}), frozenset(notes)


# --- environment and models -----------------------------------------------------------------


def _environment(target: Path | None, device: Device) -> dict[str, str]:
    """``MINERU_*`` settings for this worker."""
    env = {
        # auto: PyTorch when it is installed (cuda extra) and finds a GPU, else ONNX.
        "MINERU_MODEL_SMALL_BACKEND": "onnx" if device == "cpu" else "auto",
        "MINERU_MODEL_VLM_ENGINE": "llama-cpp",
        "MINERU_MODEL_ONNX_DEVICE": "cpu" if device == "cpu" else "auto",
        "MINERU_LLAMA_CPP_BACKEND": "cpu" if device == "cpu" else "auto",
        "MINERU_LLM_AIDED_FEATURES_TITLE_LEVELING": "false",
        "MINERU_LLM_AIDED_FEATURES_CROSS_PAGE_TABLE_CELL_MERGE": "false",
    }
    if target is not None:
        # Inside the application: own config, models from the models directory, offline.
        env.update(
            {
                "MINERU_HOME": str(target / MINERU_HOME_DIR),
                "MINERU_MODEL_BASE_DIR": str(target),
                "MINERU_MODEL_SOURCE": "local",
            }
        )
    return env


def _models_problem(mineru_version: str) -> str | None:
    """Why conversion cannot run offline yet, or ``None`` if the models are in place."""
    target = models_dir()
    if target is None:
        return None  # outside the application: MinerU downloads to its own cache
    try:
        marker = json.loads((target / PREPARED_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Models are not downloaded yet."
    if marker.get("mineru") != mineru_version:
        return (
            f"Models were downloaded for MinerU {marker.get('mineru')}, but "
            f"{mineru_version} is installed; download them again."
        )
    if "small_backend" not in marker and _torch_installed():
        return "GPU support was installed after the models were downloaded; download them again."
    return None


def _torch_installed() -> bool:
    return importlib.util.find_spec("torch") is not None


def _backend_models_problem() -> str | None:
    """Whether the models for the backend MinerU will pick are downloaded.

    Called after ``_configure``; asking for the backend imports PyTorch, if installed.
    """
    target = models_dir()
    if target is None:
        return None
    from mineru.model.runtime.device import resolve_small_model_backend

    if resolve_small_model_backend() != "torch":
        return None
    try:
        marker = json.loads((target / PREPARED_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # reported by _models_problem
    if TORCH_MODELS in marker.get("repos", []):
        return None
    return (
        "MinerU can use the GPU, but its GPU models are not downloaded yet; "
        "download the models again."
    )


def _device_used() -> dict[str, str]:
    """The backend and device MinerU chose in this worker, as MinerU decided them."""
    try:
        from mineru.model.runtime.device_state import cached_runtime_device
        from mineru.model.runtime.device_types import TorchDeviceSelection
    except ImportError:
        return {}
    decision = cached_runtime_device()
    if decision is None:
        return {}
    selection = decision.selection
    used = {"small_backend": decision.backend, "device_used": decision.device}
    if isinstance(selection, TorchDeviceSelection):
        used["accelerator"] = selection.device
    elif selection.backend is not None and decision.device == "gpu":
        used["accelerator"] = selection.backend  # dml or webgpu
    used["device_reason"] = selection.reason
    return used


def _device_warnings(device: dict[str, str], requested: Device) -> list[EngineWarning]:
    """Say so when the models ran on the CPU although this machine has an NVIDIA GPU."""
    if requested == "cpu" or device.get("device_used") != "cpu":
        return []
    message = gpu_unused_message("mineru", _torch_installed(), device.get("device_reason"))
    return [] if message is None else [EngineWarning(code="gpu_unused", message=message)]


def _option_warnings(
    request: ConvertRequest, settings: MinerUSettings, source_format: str = "pdf"
) -> list[EngineWarning]:
    options = request.options
    warnings: list[EngineWarning] = []
    if options.languages:
        warnings.append(
            EngineWarning(
                code="ocr_languages_ignored",
                message="MinerU picks its OCR models itself; language hints are not used.",
            )
        )
    if options.device in GPU_DEVICES:
        warnings.append(
            EngineWarning(
                code="device_auto",
                message=f"MinerU picks its GPU backend itself; device {options.device!r} "
                "was treated as auto.",
            )
        )
    if settings.image_analysis and source_format == "pdf":
        warnings.append(
            EngineWarning(
                code="generated_image_descriptions",
                message="Image descriptions were generated by MinerU's VLM; they are not "
                "text from the document.",
            )
        )
    return warnings


# --- logging and progress -----------------------------------------------------------------


@contextmanager
def _log_to(context: ConversionContext) -> Iterator[None]:
    """Send MinerU's loguru output to the worker log, not to stderr."""
    from loguru import logger

    def sink(message: Any) -> None:
        record = message.record
        level = _LOG_LEVELS.get(record["level"].name, LogLevel.INFO)
        context.log(level, str(record["message"]))

    logger.remove()  # MinerU then keeps its hands off: it does not re-add a stderr sink
    sink_id = logger.add(sink, level="INFO", format="{message}")
    try:
        yield
    finally:
        logger.remove(sink_id)


@contextmanager
def _window_hook(context: ConversionContext) -> Iterator[None]:
    """Report progress and honour cancellation at each MinerU processing window."""
    try:
        from mineru.backend.analysis.pdf import window as window_module
    except ImportError:
        yield
        return
    original: Callable[..., None] | None = getattr(window_module, "_log_processing_window", None)
    if original is None:  # a MinerU release without this function: no progress, kill to cancel
        yield
        return
    lock = threading.Lock()

    def hooked(window: Any, page_count: int, image_count: int) -> None:
        with lock:
            context.raise_if_cancelled()
            context.report_progress(
                window.start, page_count, f"pages {window.start + 1}-{window.end + 1}"
            )
        original(window, page_count, image_count)

    window_module._log_processing_window = hooked
    try:
        yield
    finally:
        window_module._log_processing_window = original


# --- result --------------------------------------------------------------------------------


def _to_document(
    middle: MiddleJson,
    request: ConvertRequest,
    warnings: list[EngineWarning],
    context: ConversionContext,
    effective_options: dict[str, Any],
    sizes: dict[int, tuple[float, float]],
    notes: frozenset[tuple[int, int]],
    unit: str = "page",
) -> ConvertedDocument:
    from docvortex.export import materialize_middle, validate_materialized_assets

    from mineru.parser import ParseResult

    materialized, payloads = materialize_middle(middle)
    validate_materialized_assets(materialized, payloads)
    images = request.options.images
    pictures = _picture_paths(materialized) if images is not ImageMode.FILES else set()
    kept = {name: payload for name, payload in payloads.items() if name not in pictures}
    assets = _write_assets(materialized, kept, request.workdir)

    blocks = _blocks(materialized, sizes, notes)
    markdown = ParseResult(middle_json=materialized).markdown()
    if pictures:
        # Pictures are detected as usual; only their links change. Formula and table
        # images are kept: they stand for content MinerU could not turn into text.
        replacement = IMAGE_PLACEHOLDER if images is ImageMode.PLACEHOLDER else ""
        markdown = replace_image_links(markdown, pictures, replacement)
        blocks = [
            block.model_copy(
                update={"text": replace_image_links(block.text, pictures, replacement)}
            )
            for block in blocks
        ]

    empty_pages: list[int]
    if unit == "document":
        empty_pages = [] if blocks else [1]
    else:
        empty_pages = [page.page_idx + 1 for page in materialized.pages if not page.blocks]
    for page_number in empty_pages:
        warnings.append(
            EngineWarning(
                code=f"empty_{unit}",
                message=_EMPTY_MESSAGES[unit],
                page=page_number,
            )
        )
    asides = Counter(b.page for b in blocks if b.metadata.get("mineru_type") == "aside_text")
    for aside_page, count in sorted(asides.items(), key=lambda item: item[0] or 0):
        warnings.append(
            EngineWarning(
                code="aside_text_not_in_markdown",
                message=f"{count} margin text block(s) are not in MinerU's Markdown; they "
                "are kept in the document blocks.",
                page=aside_page,
            )
        )
    context.log(LogLevel.INFO, f"{len(blocks)} blocks, {len(assets)} assets")
    return ConvertedDocument(
        engine_id=ENGINE_ID,
        engine_version=_mineru_version(),
        page_count=1 if unit == "document" else _page_count(middle, sizes),
        markdown=markdown if markdown.endswith("\n") else markdown + "\n",
        blocks=blocks,
        assets=assets,
        warnings=warnings,
        effective_options={
            **effective_options,
            "markdown_excludes_furniture": True,
            "images": images.value,
        },
    )


def _page_count(middle: MiddleJson, sizes: dict[int, tuple[float, float]]) -> int:
    document = middle.metadata.document
    if document is not None and document.page_count is not None:
        return int(document.page_count)
    return len(sizes) or len(middle.pages)


def _page_sizes(path: Path, password: str | None) -> dict[int, tuple[float, float]]:
    """Page sizes in points by 0-based index, to turn MinerU's normalized boxes into points."""
    import pypdfium2

    try:
        document = pypdfium2.PdfDocument(path, password=password)
    except Exception:
        return {}
    try:
        return {index: document[index].get_size() for index in range(len(document))}
    finally:
        document.close()


def _write_assets(middle: MiddleJson, payloads: Mapping[str, bytes], workdir: Path) -> list[Asset]:
    pages = _asset_pages(middle)
    assets: list[Asset] = []
    root = workdir.resolve()
    for name, payload in sorted(payloads.items()):
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or name in RESERVED_WORKDIR_NAMES:
            raise EngineError(ErrorCode.INTERNAL, f"MinerU produced an unsafe asset path: {name}")
        target = root.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
        page = pages.get(name)
        assets.append(Asset(path=name, kind="image", page=page))
    return assets


def _walk(block: Any) -> Iterator[Any]:
    yield block
    content = getattr(block, "content", None)
    if isinstance(content, list):
        for child in content:
            if hasattr(child, "type") and hasattr(child, "bbox"):
                yield from _walk(child)


_PICTURE_TYPES = frozenset({"image", "chart"})


def _picture_paths(middle: MiddleJson) -> set[str]:
    """Image files of pictures and charts; not those standing in for formulas or tables."""
    paths: set[str] = set()
    for page in middle.pages:
        for top in page.blocks:
            for block in _walk(top):
                if str(block.type) not in _PICTURE_TYPES:
                    continue
                for part in _walk(block):
                    image_path = getattr(part, "image_path", None)
                    if image_path:
                        paths.add(image_path)
    return paths


def _asset_pages(middle: MiddleJson) -> dict[str, int]:
    pages: dict[str, int] = {}
    for page in middle.pages:
        for top in page.blocks:
            for block in _walk(top):
                image_path = getattr(block, "image_path", None)
                if image_path:
                    pages.setdefault(image_path, page.page_idx + 1)
    return pages


def _blocks(
    middle: MiddleJson,
    sizes: dict[int, tuple[float, float]],
    notes: frozenset[tuple[int, int]] = frozenset(),
) -> list[Block]:
    """Every top-level block in reading order, page furniture included.

    ``notes`` holds the (0-based page, position) of blocks that are speaker notes.
    """
    from docvortex.options import LatexDelimitersConfig
    from docvortex.render.markdown import render_single_block

    delimiters = LatexDelimitersConfig()
    blocks: list[Block] = []
    for page in middle.pages:
        size = sizes.get(page.page_idx)
        for position, item in enumerate(page.blocks):
            mineru_type = str(item.type)
            text = render_single_block(item, delimiters=delimiters, asset_base_url="").strip()
            if not text:
                text = _plain_text(item)
            block_type = _BLOCK_TYPES.get(mineru_type, BlockType.OTHER)
            if mineru_type == "page_number":
                top_half = item.bbox is not None and item.bbox[1] < 0.5
                block_type = BlockType.PAGE_HEADER if top_half else BlockType.PAGE_FOOTER
            level = getattr(item, "level", None) if block_type is BlockType.HEADING else None
            metadata: dict[str, Any] = {"mineru_type": mineru_type}
            if item.index is not None:
                metadata["index"] = item.index
            sub_type = getattr(item, "sub_type", None)
            if sub_type:
                metadata["sub_type"] = str(sub_type)
            if getattr(item, "continues_prev", None):
                metadata["continues_prev"] = True
            if mineru_type in _PAGE_FURNITURE or mineru_type == "aside_text":
                metadata["in_markdown"] = False
            if (page.page_idx, position) in notes:
                metadata["content_layer"] = "notes"
            blocks.append(
                Block(
                    id=f"b{len(blocks)}",
                    type=block_type,
                    page=page.page_idx + 1,
                    text=text,
                    level=level,
                    bbox=_bbox(item.bbox, size),
                    metadata=metadata,
                )
            )
    return blocks


def _bbox(
    box: tuple[float, float, float, float] | None, size: tuple[float, float] | None
) -> BBox | None:
    """MinerU's boxes are normalized to the page, origin top-left."""
    if box is None or size is None:
        return None
    width, height = size
    return BBox(x0=box[0] * width, y0=box[1] * height, x1=box[2] * width, y1=box[3] * height)


def _plain_text(block: Any) -> str:
    """Text of a block the Markdown renderer leaves empty (e.g. page furniture)."""
    parts: list[str] = []
    for item in _walk(block):
        content = getattr(item, "content", None)
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(
                str(span.content)
                for span in content
                if isinstance(getattr(span, "content", None), str) and not hasattr(span, "bbox")
            )
    return " ".join(part.strip() for part in parts if part.strip())
