"""The Marker adapter.

Marker is imported inside methods: the worker answers ``hello`` and ``get_info``
quickly, and this module imports cleanly where Marker is not installed.

Configuration: Marker and Surya read their settings once per process, from the
environment, when first imported. The adapter points the Hugging Face cache and
``XDG_CACHE_HOME`` (Marker's font) into the models directory, so the user's own
caches are neither used nor changed, and works offline once the models are
prepared. The device is fixed for the worker's lifetime; a later conversion asking
for another device gets a warning.

Models: Indra (ONNX, in process) for layout and OCR in every mode; the Surya VLM in
a ``llama-server`` child process for the ``balanced`` and ``vllm`` modes. Surya
would pick vLLM in Docker on NVIDIA machines; the adapter always selects llama.cpp.
Surya starts the server in a new session, where it would outlive a worker that the
application kills; the adapter keeps it in the worker's process group instead, and
keeps the server's lock and log files in the models directory.

VLM failures: when the server cannot start, Marker silently falls back to Indra.
The adapter starts the server before converting (and fails with a clear error if it
cannot), and reports any later fallback as a warning.

Presentations: the adapter draws the slides into a PDF itself (see ``presentation``),
with speaker notes and hidden slides, and maps Marker's pages back to slides.

Word documents: Marker's own route (mammoth, then WeasyPrint, then its PDF pipeline; see
``word``). Every block belongs to the document's one unit, without a box.

Workbooks: the adapter draws the sheets into a PDF itself (see ``workbook``), a page per
sheet with cells as Excel shows them, hidden sheets included, and maps pages back to sheets.
A workbook with more cells than ``max_cells`` fails before any model runs.

HTML pages: the adapter draws the SDK's cleaned copy of the page into a PDF itself (see
``page``). Every block belongs to the one unit, without a box. A page that takes more than
``max_pages`` drawn pages fails before any model runs.

EPUB books: the adapter draws the cleaned copies of all sections into one PDF, each starting a
page, and maps pages back to sections. The same limit holds for the whole book.

Progress and cancellation: the adapter runs Marker's build steps itself, reports
each as a stage and checks for cancellation between them. Inside a step the
application kills the worker (and the server with it) after its grace period.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import types
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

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
from dataopt.engine_sdk.book_copy import BookContent
from dataopt.engine_sdk.models import RESERVED_WORKDIR_NAMES
from dataopt.engines.marker import page as webpage
from dataopt.engines.marker import presentation, word, workbook
from dataopt.engines.marker.options import (
    GPU_DEVICES,
    Device,
    InvalidOptions,
    MarkerSettings,
    resolve_settings,
)

if TYPE_CHECKING:
    from marker.converters.pdf import PdfConverter
    from marker.schema.document import Document

ENGINE_ID = "marker"
PREPARED_MARKER = ".dataopt-prepared.json"
HF_DIR = "hf"
CACHE_DIR = "cache"
SURYA_SERVER_DIR = "surya-server"
FORMATS = ("pdf", "pptx", "docx", "xlsx", "html", "epub")

ENGINE_LICENSE = "Apache-2.0 (Marker, Surya and Indra code)"
# From the model cards and the MODEL_LICENSE files of the downloaded repositories.
MODEL_LICENSES = [
    "Surya OCR 2.5 (VLM, GGUF for llama.cpp): modified AI Pubs OpenRAIL-M; free for "
    "research, personal use and organizations under $5M in funding or revenue, "
    "otherwise a commercial license from Datalab is needed",
    "Indra OCR (layout, OCR and math, ONNX): Datalab OpenRAIL-M (same terms)",
]

_LOG_LEVELS = {
    logging.DEBUG: LogLevel.DEBUG,
    logging.INFO: LogLevel.INFO,
    logging.WARNING: LogLevel.WARNING,
    logging.ERROR: LogLevel.ERROR,
    logging.CRITICAL: LogLevel.ERROR,
}

_LOGGERS = ("marker", "surya", "indra_ocr")

# Marker block type (str of marker.schema.BlockTypes) -> normalized type
_BLOCK_TYPES: dict[str, BlockType] = {
    "SectionHeader": BlockType.HEADING,
    "Text": BlockType.PARAGRAPH,
    "TextInlineMath": BlockType.PARAGRAPH,
    "Handwriting": BlockType.PARAGRAPH,
    "ListGroup": BlockType.LIST,
    "ListItem": BlockType.LIST,
    "Table": BlockType.TABLE,
    "TableGroup": BlockType.TABLE,
    "TableOfContents": BlockType.TABLE,
    "Form": BlockType.TABLE,
    "Equation": BlockType.FORMULA,
    "Code": BlockType.CODE,
    "Picture": BlockType.IMAGE,
    "PictureGroup": BlockType.IMAGE,
    "Figure": BlockType.IMAGE,
    "FigureGroup": BlockType.IMAGE,
    "Diagram": BlockType.IMAGE,
    "Caption": BlockType.CAPTION,
    "PageHeader": BlockType.PAGE_HEADER,
    "PageFooter": BlockType.PAGE_FOOTER,
    "Footnote": BlockType.FOOTNOTE,
}

_PAGE_FURNITURE = frozenset({"PageHeader", "PageFooter"})
"""Left out of Marker's Markdown; kept in the blocks."""

_IMAGE_NAME = re.compile(r"_page_(\d+)_")


def _marker_version() -> str:
    try:
        return version("marker-pdf")
    except PackageNotFoundError:
        return "not installed"


class MarkerEngine(ConversionEngine):
    id = ENGINE_ID
    name = "Marker"

    def __init__(self) -> None:
        self._device: Device | None = None
        """The device Marker was configured for; fixed once Marker is imported."""
        self._models: dict[str, Any] | None = None
        self._vlm_failures: list[str] = []

    # --- info and models ---------------------------------------------------------------

    def get_info(self) -> EngineInfo:
        marker_version = _marker_version()
        problems: list[str] = []
        available = models_ready = True
        if marker_version == "not installed":
            available = False
            problems.append("The marker-pdf package is not installed in this environment.")
        else:
            problem = _models_problem(marker_version)
            if problem is not None:
                available = models_ready = False
                problems.append(problem)
        return EngineInfo(
            id=self.id,
            name=self.name,
            version=marker_version,
            license=ENGINE_LICENSE,
            model_licenses=MODEL_LICENSES,
            homepage="https://github.com/datalab-to/marker",
            capabilities=Capabilities(
                formulas=True,
                tables=True,
                ocr=True,
                layout=True,
                # Not images: the Indra layout model found no pictures in our test PDFs.
                gpu=True,
                bbox=True,
                page_refs=True,
                formats=FORMATS,
            ),
            # Indra runs on the CPU on purpose: on ONNX Runtime's CUDA provider it was
            # slower (95 math pages, RTX 3070 Ti: 30 s on CUDA, 11-14 s on the CPU), as
            # its small models run as thousands of tiny calls of changing shape (see
            # docs/engines/marker.md). llama.cpp offloads the VLM to a GPU when its build
            # supports one, so the choice is auto or cpu.
            devices=["cpu"],
            available=available,
            problems=problems,
            models_ready=models_ready,
        )

    def prepare(self, context: TaskContext) -> None:
        """Download Indra, Marker's font and the Surya VLM, which together cover every mode."""
        target = models_dir()
        if target is None:
            raise EngineError(
                ErrorCode.INTERNAL, "No models directory: DATAOPT_ENGINE_MODELS_DIR is not set."
            )
        target.mkdir(parents=True, exist_ok=True)
        # Hugging Face's Xet transfer stalled indefinitely in testing; plain HTTP works.
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        self._configure("auto", offline=False)

        def indra() -> None:
            from indra_ocr.models import model_dir

            model_dir(math=True)

        def font() -> None:
            from marker.util import download_font

            download_font()

        def gguf(attribute: str) -> Callable[[], None]:
            def download() -> None:
                from huggingface_hub import hf_hub_download
                from surya.settings import settings

                hf_hub_download(settings.SURYA_GGUF_REPO, getattr(settings, attribute))

            return download

        steps: list[tuple[str, Callable[[], None]]] = [
            ("Indra OCR models", indra),
            ("Marker's font", font),
            ("Surya VLM", gguf("SURYA_GGUF_MODEL_FILE")),
            ("Surya VLM vision projector", gguf("SURYA_GGUF_MMPROJ_FILE")),
        ]
        for number, (label, step) in enumerate(steps):
            context.raise_if_cancelled()
            context.report_progress(number, len(steps), f"downloading {label}")
            context.log(LogLevel.INFO, f"downloading {label}")
            download_with_retries(label, step, context)
        context.report_progress(len(steps), len(steps), "models ready")
        marker = {
            "marker": _marker_version(),
            "prepared_at": datetime.now(UTC).isoformat(),
            "models": [label for label, _ in steps],
        }
        (target / PREPARED_MARKER).write_text(json.dumps(marker, indent=2), encoding="utf-8")

    def _configure(self, device: Device, *, offline: bool) -> list[EngineWarning]:
        """Set the environment before the first Marker import; afterwards only compare."""
        if self._device is not None:
            if device == self._device:
                return []
            return [
                EngineWarning(
                    code="device_fixed",
                    message=f"Marker is already running on device {self._device!r} in this "
                    f"worker; {device!r} takes effect after the engine restarts.",
                )
            ]
        self._device = device
        # Local-first: never attach to an external inference server.
        os.environ.pop("SURYA_INFERENCE_URL", None)
        os.environ.update(_environment(models_dir(), device, offline=offline))
        return []

    def _load_models(self) -> dict[str, Any]:
        """Marker's models, created once per worker. The VLM server starts on first use."""
        if self._models is None:
            from marker.models import create_model_dict

            models = create_model_dict(inference_backend="llamacpp")
            target = models_dir()
            _isolate_surya_server(None if target is None else target / SURYA_SERVER_DIR)
            _watch_vlm(models["inference_manager"], self._vlm_failures)
            self._models = models
        return self._models

    # --- conversion --------------------------------------------------------------------

    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        source_format = source_format_of(request)
        if source_format not in FORMATS:
            raise EngineError(
                ErrorCode.UNSUPPORTED_FORMAT, f"Marker does not read {source_format} files here."
            )
        try:
            settings = resolve_settings(request.options)
        except (ValidationError, InvalidOptions) as exc:
            raise EngineError(ErrorCode.INVALID_OPTIONS, str(exc)) from exc
        marker_version = _marker_version()
        if marker_version == "not installed":
            raise EngineError(
                ErrorCode.ENGINE_UNAVAILABLE, "The marker-pdf package is not installed."
            )
        problem = _models_problem(marker_version)
        if problem is not None:
            raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, problem)
        server = _llama_server(settings) if settings.uses_vlm else None

        slides: list[int] | None = None
        page_range: list[int] | None = None
        workbook_file: Any = None
        if source_format == "pptx":
            page_count = presentation.slide_count(request.input_path)
            selected = _page_range(request, page_count, unit="slide")
            slides = None if selected is None else [index + 1 for index in selected]
            # only the selected slides are drawn
        elif source_format == "docx":
            word.check(request.input_path)
            page_count = 1  # the drawn PDF's pages are not the document's
        elif source_format == "xlsx":
            workbook_file = workbook.open_workbook(request.input_path)
            page_count = len(workbook_file.sheetnames)
            selected = _page_range(request, page_count, unit="sheet")
            slides = None if selected is None else [index + 1 for index in selected]
            # only the selected sheets are drawn
        elif source_format == "html":
            presentation.load_weasyprint()
            page_count = 1  # the drawn PDF's pages are not the source's
        elif source_format == "epub":
            presentation.load_weasyprint()
            page_count = 0  # the sections, once the book is open
        else:
            page_count = _check_pdf(request)
            page_range = _page_range(request, page_count)
        warnings = _option_warnings(request)
        warnings += self._configure(settings.device, offline=True)
        if source_format == "docx":
            equations = word.equations_warning(word.equation_count(request.input_path))
            warnings += [] if equations is None else [equations]

        context.raise_if_cancelled()
        with _log_to(context), tempfile.TemporaryDirectory(prefix="dataopt-marker-") as scratch:
            try:
                path = request.input_path
                origins: list[presentation.PageOrigin] | None = None
                web_page: webpage.DrawnPage | None = None
                if source_format == "pptx":
                    context.report_progress(0, None, "drawing slides")
                    drawn = presentation.draw_slides(path, Path(scratch) / "slides.pdf", slides)
                    path, origins = drawn.pdf, drawn.pages
                elif source_format == "xlsx":
                    context.report_progress(0, None, "drawing sheets")
                    path, origins = _draw_sheets(
                        workbook_file, Path(scratch) / "sheets.pdf", slides, settings
                    )
                    context.raise_if_cancelled()
                elif source_format == "html":
                    context.report_progress(0, None, "drawing the page")
                    path = Path(scratch) / "page.pdf"
                    web_page = _draw_page(request, path, settings)
                    warnings += web_page.warnings
                    context.raise_if_cancelled()
                elif source_format == "epub":
                    path = Path(scratch) / "book.pdf"
                    with BookContent(request) as book:
                        page_count = book.section_count
                        web_page = _draw_book(book, path, settings, context)
                    warnings += web_page.warnings
                    origins = web_page.pages
                    if not origins:
                        return _empty_book(request, settings, page_count, warnings)
                    context.raise_if_cancelled()
                models = self._load_models()
                if server is not None:
                    _start_server(models, server, context)
                document, converter = self._build(
                    path,
                    settings,
                    page_range,
                    models,
                    context,
                    docx=source_format == "docx",
                    web_page=web_page is not None,
                )
                context.raise_if_cancelled()
                context.report_progress(0, None, "rendering Markdown")
                pages = _Pages(
                    origins,
                    whole_document=source_format in ("docx", "html"),
                    unit={"xlsx": "sheet", "epub": "section"}.get(source_format, "slide"),
                    web_page=web_page is not None,
                )
                result = _to_document(
                    document, converter, request, settings, page_count, warnings, pages
                )
                return result if web_page is None else _restore(result, web_page, request)
            except (ConversionCancelled, EngineError):
                raise
            except FileNotFoundError as exc:
                raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {exc}") from exc
            except Exception as exc:
                raise EngineError(
                    ErrorCode.CONVERSION_FAILED, f"{type(exc).__name__}: {exc}"
                ) from exc
            finally:
                if self._vlm_failures:
                    warnings.append(_vlm_warning(self._vlm_failures))
                    self._vlm_failures.clear()

    def _build(
        self,
        source: Path,
        settings: MarkerSettings,
        page_range: list[int] | None,
        models: dict[str, Any],
        context: ConversionContext,
        *,
        docx: bool = False,
        web_page: bool = False,
    ) -> tuple[Document, PdfConverter]:
        """``PdfConverter.build_document`` step by step, with progress and cancellation.

        ``docx``: the source is a Word document, which Marker's ``DocumentProvider`` draws
        into a PDF when it opens it. ``web_page``: the PDF was drawn from an HTML page or
        a book.
        """
        from marker.builders.document import DocumentBuilder
        from marker.builders.line import LineBuilder
        from marker.builders.ocr import OcrBuilder
        from marker.builders.structure import StructureBuilder
        from marker.converters.pdf import PdfConverter
        from marker.providers.registry import provider_from_filepath

        config: dict[str, Any] = {
            "mode": settings.mode,
            "pdftext_workers": settings.pdftext_workers,
            "disable_tqdm": True,
            "use_llm": False,
        }
        if settings.force_ocr:
            config["force_ocr"] = True
        if page_range is not None:
            config["page_range"] = page_range
        # Marker adds the models it is given to this dict; keep the cached one clean.
        converter = PdfConverter(artifact_dict=dict(models), config=config)
        converter.processor_list = [
            processor
            for processor in converter.processor_list
            if not type(processor).__name__.startswith("LLM")
            and not (web_page and type(processor).__name__ in webpage.SKIPPED_PROCESSORS)
        ]

        def stage(text: str) -> None:
            context.raise_if_cancelled()
            context.report_progress(0, None, text)

        path = str(source)
        if docx:
            from marker.providers.document import DocumentProvider

            stage("drawing the document (mammoth and WeasyPrint)")
            provider_cls: type[Any] = DocumentProvider
        else:
            stage("reading the PDF")
            provider_cls = provider_from_filepath(path)
        layout_builder = converter.resolve_dependencies(converter.layout_builder_class)
        line_builder = converter.resolve_dependencies(LineBuilder)
        ocr_builder = converter.resolve_dependencies(OcrBuilder)
        with provider_cls(path, converter.config) as provider:
            stage("layout and OCR" if settings.mode != "no_ocr" else "layout")
            document = DocumentBuilder(converter.config)(
                provider, layout_builder, line_builder, ocr_builder
            )
        for page in document.pages:
            # A page without blocks (a blank slide or page) has none here, which some of
            # Marker's processors iterate over.
            if page.children is None:
                page.children = []
        if web_page:
            webpage.furniture_to_text(document)
        stage("document structure")
        converter.resolve_dependencies(StructureBuilder)(document)
        for processor in converter.processor_list:
            stage(_processor_label(processor))
            processor(document)
        return document, converter


# --- environment, models and the VLM server ----------------------------------------------


def _environment(target: Path | None, device: Device, *, offline: bool) -> dict[str, str]:
    """Settings read by Marker, Surya and Hugging Face when first imported."""
    env = {"SURYA_INFERENCE_BACKEND": "llamacpp"}
    if device == "cpu":
        env["LLAMA_CPP_NGL"] = "0"  # no layers on the GPU
    if target is not None:
        # Inside the application: own caches in the models directory.
        env["HF_HOME"] = str(target / HF_DIR)
        env["XDG_CACHE_HOME"] = str(target / CACHE_DIR)
        if offline:
            env["HF_HUB_OFFLINE"] = "1"
    return env


def _models_problem(marker_version: str) -> str | None:
    """Why conversion cannot run offline yet, or ``None`` if the models are in place."""
    target = models_dir()
    if target is None:
        return None  # outside the application: Marker downloads to its own caches
    try:
        marker = json.loads((target / PREPARED_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Models are not downloaded yet."
    if marker.get("marker") != marker_version:
        return (
            f"Models were downloaded for Marker {marker.get('marker')}, but "
            f"{marker_version} is installed; download them again."
        )
    return None


LLAMA_SERVER_HELP = (
    "Marker's {mode} mode runs the Surya VLM in llama.cpp's llama-server, which was not "
    "found. Install llama.cpp (https://github.com/ggml-org/llama.cpp/releases, or "
    "`brew install llama.cpp`) and put llama-server on PATH, set LLAMA_CPP_BINARY, or "
    "pass its path as the llama_server engine option. The fast and balanced profiles "
    "need no server."
)


def _llama_server(settings: MarkerSettings) -> str:
    """The ``llama-server`` binary: the engine option, ``LLAMA_CPP_BINARY``, then PATH."""
    if settings.llama_server is not None:
        found = _find_binary(settings.llama_server)
        if found is None:
            raise EngineError(
                ErrorCode.ENGINE_UNAVAILABLE,
                f"llama-server not found at {settings.llama_server!r} (llama_server option).",
            )
        return found
    for candidate in (os.environ.get("LLAMA_CPP_BINARY"), "llama-server"):
        if candidate:
            found = _find_binary(candidate)
            if found is not None:
                return found
    raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, LLAMA_SERVER_HELP.format(mode=settings.mode))


def _find_binary(name: str) -> str | None:
    if os.path.isfile(name) and os.access(name, os.X_OK):
        return os.path.abspath(name)
    return shutil.which(name)


class _NoNewSession(types.ModuleType):
    """``subprocess`` for Surya's llama.cpp backend, without ``start_new_session``.

    The server then stays in the worker's process group, which the application
    kills as a whole when it cancels or stops the worker.
    """

    def __init__(self) -> None:
        super().__init__("subprocess")

    def __getattr__(self, name: str) -> Any:
        return getattr(subprocess, name)

    @staticmethod
    def Popen(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        kwargs.pop("start_new_session", None)
        return subprocess.Popen(*args, **kwargs)


def _isolate_surya_server(server_dir: Path | None) -> None:
    """Keep the server in the worker's process group, and its files in ``server_dir``."""
    import surya.inference.backends.llamacpp as llamacpp
    import surya.inference.backends.spawn as spawn

    llamacpp.subprocess = _NoNewSession()
    if server_dir is not None:
        server_dir.mkdir(parents=True, exist_ok=True)

        def cache_dir() -> Path:
            return server_dir

        # Lock, sentinel and log; the default (~/.cache/datalab/surya) is shared with
        # other Surya users, whose servers the worker would otherwise attach to.
        spawn._cache_dir = cache_dir
        llamacpp._cache_dir = cache_dir


def _watch_vlm(manager: Any, failures: list[str]) -> None:
    """Record VLM calls that fail because the server is unavailable.

    Marker catches these and falls back to Indra with at most a log line; the
    adapter reports them instead.
    """
    original = manager.generate

    def generate(*args: Any, **kwargs: Any) -> Any:
        try:
            return original(*args, **kwargs)
        except Exception as exc:
            if type(exc).__name__ == "SpawnError":
                failures.append(str(exc))
            raise

    manager.generate = generate


def _start_server(models: dict[str, Any], binary: str, context: ConversionContext) -> None:
    """Start (or reuse) the VLM server now, so that failing to start is an error."""
    from surya.inference.backends.spawn import SpawnError
    from surya.settings import settings as surya_settings

    surya_settings.LLAMA_CPP_BINARY = binary
    context.raise_if_cancelled()
    context.report_progress(0, None, "starting the Surya VLM server")
    try:
        models["inference_manager"].start()
    except SpawnError as exc:
        target = models_dir()
        log = (
            f" Server log: {target / SURYA_SERVER_DIR / 'llamacpp_server.log'}"
            if target is not None
            else ""
        )
        raise EngineError(
            ErrorCode.ENGINE_UNAVAILABLE, f"The Surya VLM server did not start: {exc}.{log}"
        ) from exc


def _vlm_warning(failures: list[str]) -> EngineWarning:
    return EngineWarning(
        code="vlm_unavailable",
        message=f"The Surya VLM server was unavailable for {len(failures)} batch(es); Marker "
        f"used Indra instead, which can be less accurate for tables, formulas and scanned "
        f"pages. ({failures[-1]})",
    )


# --- input checks --------------------------------------------------------------------------


def _check_pdf(request: ConvertRequest) -> int:
    """Open the PDF as Marker will, without a password; return its page count."""
    import pypdfium2
    import pypdfium2.raw as pdfium_c

    if not request.input_path.is_file():
        raise EngineError(ErrorCode.INVALID_REQUEST, f"File not found: {request.input_path}")
    try:
        document = pypdfium2.PdfDocument(request.input_path)
    except pypdfium2.PdfiumError as exc:
        if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD:
            message = (
                "Marker cannot open password-protected PDFs."
                if request.options.password is not None
                else "The PDF is password-protected."
            )
            raise EngineError(ErrorCode.PASSWORD_REQUIRED, message) from exc
        raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, f"Cannot open the PDF: {exc}") from exc
    try:
        return len(document)
    finally:
        document.close()


def _draw_sheets(
    book: Any, target: Path, sheets: list[int] | None, settings: MarkerSettings
) -> tuple[Path, list[presentation.PageOrigin]]:
    """The workbook's sheets as a PDF, or an error when it has too many cells for Marker."""
    try:
        drawn = workbook.draw_sheets(book, target, sheets, max_cells=settings.max_cells)
    except workbook.TooManyCells as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT,
            f"The workbook has {exc.cells:,} cells with a value (Marker's limit is "
            f"{exc.limit:,}). Marker draws a workbook into a PDF and reads every page with its "
            "models, which takes very long for large sheets. Convert it with Docling or MinerU, "
            "which read workbooks directly, or raise the max_cells engine option.",
        ) from exc
    return drawn.pdf, drawn.pages


def _draw_page(
    request: ConvertRequest, target: Path, settings: MarkerSettings
) -> webpage.DrawnPage:
    """The page as a PDF, or an error when it is too long for Marker."""
    images = request.options.images is not ImageMode.OFF
    try:
        return webpage.draw_page(
            request.input_path, target, images=images, max_pages=settings.max_pages
        )
    except webpage.TooManyPages as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT,
            f"The page takes {exc.pages:,} pages when drawn (Marker's limit is {exc.limit:,}). "
            "Marker draws a web page into a PDF and reads every page with its models, which takes "
            "very long for a large one. Convert it with Docling or MinerU, which read HTML "
            "directly, or raise the max_pages engine option.",
        ) from exc
    except webpage.LettersNotDrawn as exc:
        raise _no_font(exc) from exc


def _no_font(exc: webpage.LettersNotDrawn) -> EngineError:
    return EngineError(
        ErrorCode.UNSUPPORTED_DOCUMENT,
        f"{exc.share:.0%} of the letters (such as {exc.examples}) could not be drawn, most likely "
        "because this computer has no font with them. Marker reads this format from a drawn PDF. "
        "Convert it with Docling or MinerU, which read its text directly, or install a font for "
        "the script, such as Noto Sans CJK.",
    )


def _draw_book(
    book: BookContent, target: Path, settings: MarkerSettings, context: ConversionContext
) -> webpage.DrawnPage:
    """The book's sections as a PDF, or an error when they are too long for Marker."""
    try:
        return webpage.draw_book(book, target, context, max_pages=settings.max_pages)
    except webpage.TooManyPages as exc:
        raise EngineError(
            ErrorCode.UNSUPPORTED_DOCUMENT,
            f"The book takes more than {exc.limit:,} pages when drawn, Marker's limit. Marker "
            "draws a book into a PDF and reads every page with its models, which takes very long "
            "for a large one. Convert it with Docling or MinerU, which read its text directly, "
            "convert a range of sections, or raise the max_pages engine option.",
        ) from exc
    except webpage.LettersNotDrawn as exc:
        raise _no_font(exc) from exc


def _empty_book(
    request: ConvertRequest,
    settings: MarkerSettings,
    section_count: int,
    warnings: list[EngineWarning],
) -> ConvertedDocument:
    """The result for sections without text or images: there is nothing to draw."""
    note = EngineWarning(code="empty_document", message="The sections have no text or images.")
    return ConvertedDocument(
        engine_id=ENGINE_ID,
        engine_version=_marker_version(),
        page_count=section_count,
        markdown="\n",
        warnings=[*warnings, note],
        effective_options={
            **settings.model_dump(mode="json"),
            "images": request.options.images.value,
        },
    )


def _restore(
    document: ConvertedDocument, page: webpage.DrawnPage, request: ConvertRequest
) -> ConvertedDocument:
    """The document with its formulas, code and images in place of their marks."""
    marks = page.marks
    paths: dict[str, str] = {}
    if request.options.images is ImageMode.FILES:
        paths = webpage.write_images(marks, request.workdir)
        images = {mark: f"![]({path})" for mark, path in paths.items()}
    else:
        images = dict.fromkeys(marks.images, IMAGE_PLACEHOLDER)  # none when images are off
    assets = {asset.path: asset for asset in document.assets}
    blocks = []
    for block in document.blocks:
        update: dict[str, Any] = {"text": page.restore(block.text, images)}
        alone = block.text.strip(" #*")
        if alone in marks.listings:
            update |= {"type": BlockType.CODE, "level": None}
        elif alone in marks.images:
            update |= {"type": BlockType.IMAGE, "level": None}
        blocks.append(block.model_copy(update=update))
        for mark, path in paths.items():
            if mark in block.text and path not in assets:
                assets[path] = Asset(path=path, kind="image", page=block.page)
    return document.model_copy(
        update={
            "markdown": page.restore(document.markdown, images),
            "blocks": blocks,
            "assets": list(assets.values()),
            "warnings": [*document.warnings, *marks.missing_from(document.markdown)],
        }
    )


def _page_range(request: ConvertRequest, page_count: int, unit: str = "page") -> list[int] | None:
    """Marker's ``page_range``: 0-based page (or slide) indexes."""
    pages = request.options.pages
    if pages is None:
        return None
    numbers = pages.pages(page_count)
    if not numbers:
        raise EngineError(
            ErrorCode.INVALID_OPTIONS,
            f"{unit.capitalize()} {pages.first} is past the end of the document "
            f"({page_count} {unit}s).",
        )
    return [number - 1 for number in numbers]


def _option_warnings(request: ConvertRequest) -> list[EngineWarning]:
    options = request.options
    warnings: list[EngineWarning] = []
    if options.languages:
        warnings.append(
            EngineWarning(
                code="ocr_languages_ignored",
                message="Marker's OCR models are multilingual; language hints are not used.",
            )
        )
    if options.device in GPU_DEVICES:
        warnings.append(
            EngineWarning(
                code="device_auto",
                message=f"llama.cpp picks its GPU backend itself; device {options.device!r} "
                "was treated as auto.",
            )
        )
    return warnings


# --- logging and progress -----------------------------------------------------------------


class _ContextHandler(logging.Handler):
    def __init__(self, context: ConversionContext) -> None:
        super().__init__(logging.INFO)
        self._context = context

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = _LOG_LEVELS.get(record.levelno, LogLevel.INFO)
            self._context.log(level, f"{record.name}: {record.getMessage()}")
        except Exception:
            self.handleError(record)


@contextmanager
def _log_to(context: ConversionContext) -> Iterator[None]:
    """Send Marker's and Surya's logging to the worker log, not to stderr."""
    handler = _ContextHandler(context)
    saved: list[tuple[logging.Logger, list[logging.Handler], bool, int]] = []
    for name in _LOGGERS:
        logger = logging.getLogger(name)
        saved.append((logger, list(logger.handlers), logger.propagate, logger.level))
        for existing in list(logger.handlers):
            logger.removeHandler(existing)
        logger.addHandler(handler)
        logger.propagate = False
        logger.setLevel(logging.INFO)
    try:
        yield
    finally:
        for logger, handlers, propagate, level in saved:
            logger.removeHandler(handler)
            for existing in handlers:
                logger.addHandler(existing)
            logger.propagate = propagate
            logger.setLevel(level)


def _processor_label(processor: object) -> str:
    """``TableProcessor`` -> ``tables``-style stage text."""
    name = type(processor).__name__.removesuffix("Processor")
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower()
    return f"processing: {words}"


# --- result --------------------------------------------------------------------------------


def _to_document(
    document: Document,
    converter: PdfConverter,
    request: ConvertRequest,
    settings: MarkerSettings,
    page_count: int,
    warnings: list[EngineWarning],
    pages: _Pages | None = None,
) -> ConvertedDocument:
    """``pages``: what Marker's pages are (PDF pages by default)."""
    from marker.renderers.markdown import MarkdownRenderer

    pages = pages or _Pages()
    # Recorded before rendering: Marker's renderers can change these flags.
    hidden = {
        id(block): bool(block.ignore_for_output)
        for page in document.pages
        for block in page.current_children
    }
    rendered = MarkdownRenderer(converter.config)(document)
    images = request.options.images
    markdown = rendered.markdown
    if images is ImageMode.FILES:
        assets = _write_assets(
            rendered.images, _image_pages(document, pages), request.workdir, pages
        )
    else:
        # Pictures are detected as usual; only their links change, and no files are written.
        replacement = IMAGE_PLACEHOLDER if images is ImageMode.PLACEHOLDER else ""
        markdown = replace_image_links(markdown, rendered.images.keys(), replacement)
        assets = []
    blocks = _blocks(document, converter, hidden, pages)
    found = {block.page for block in blocks}
    for unit in pages.units():
        if unit not in found:
            warnings.append(
                EngineWarning(
                    code=f"empty_{pages.unit}",
                    message=f"Marker found no content on this {pages.unit}.",
                    page=unit,
                )
            )
    if pages.whole_document and not blocks:
        warnings.append(
            EngineWarning(
                code="empty_document",
                message="Marker found no content in this document.",
                page=1,
            )
        )

    hidden_warning = _hidden_warning(_hidden_content(document, hidden, pages), pages.unit)
    if hidden_warning is not None:
        warnings.append(hidden_warning)
    methods = Counter(
        str(getattr(page, "text_extraction_method", None) or "unknown") for page in document.pages
    )
    return ConvertedDocument(
        engine_id=ENGINE_ID,
        engine_version=_marker_version(),
        page_count=page_count,
        markdown=markdown if markdown.endswith("\n") else markdown + "\n",
        blocks=blocks,
        assets=assets,
        warnings=warnings,
        effective_options={
            **settings.model_dump(mode="json"),
            "inference_backend": "llamacpp",
            "use_llm": False,
            "markdown_excludes_furniture": True,
            "images": images.value,
            "text_extraction": dict(methods),
            **_source_options(pages),
        },
    )


def _source_options(pages: _Pages) -> dict[str, Any]:
    """Effective options of the drawn PDF, for a presentation or a Word document."""
    if pages.web_page:
        return {"page_pdf": "cleaned copy + WeasyPrint, A4", "cleaned_copy": True}
    if pages.whole_document:
        return {
            "document_pdf": "Marker's DocumentProvider: mammoth + WeasyPrint, A4",
            "markdown_includes_notes": True,
            "markdown_includes_hidden_text": True,
        }
    if pages.unit == "sheet":
        return {
            "workbook_pdf": "openpyxl + WeasyPrint, a page per sheet",
            "cells_as_displayed": True,
            "markdown_includes_hidden_sheets": True,
        }
    if pages.is_presentation:
        return {
            "presentation_pdf": "python-pptx + WeasyPrint, a page per slide",
            "markdown_includes_notes": True,
            "markdown_includes_hidden_slides": True,
        }
    return {}


class _Pages:
    """Numbers and content layers of Marker's pages: PDF pages, slides of a presentation,
    sheets of a workbook, sections of a book, or the one unit of a Word document."""

    def __init__(
        self,
        origins: list[presentation.PageOrigin] | None = None,
        *,
        whole_document: bool = False,
        unit: str = "slide",
        web_page: bool = False,
    ) -> None:
        """``unit``: what ``origins`` number: ``slide``, ``sheet`` or ``section``.
        ``web_page``: drawn from an HTML page or a book."""
        self.web_page = web_page
        self._origins = origins
        self.whole_document = whole_document
        self.unit = "document" if whole_document else "page" if origins is None else unit

    @property
    def is_presentation(self) -> bool:
        """Drawn by the adapter: a presentation or a workbook."""
        return self._origins is not None

    @property
    def has_boxes(self) -> bool:
        """Boxes on Marker's pages are on the source's pages: true for a PDF only."""
        return not (self.is_presentation or self.whole_document)

    def number(self, page_id: int) -> int:
        """The 1-based page (slide, sheet) number of Marker's 0-based page; 1 for a document."""
        if self.whole_document:
            return 1
        if self._origins is None:
            return page_id + 1
        return self._origins[page_id].unit

    def units(self) -> list[int]:
        """The slides or sheets drawn, in order; none for a PDF or a Word document."""
        return sorted({origin.unit for origin in self._origins or []})

    def layer(self, page_id: int) -> str | None:
        """``notes`` for speaker notes, ``invisible`` for a hidden slide or sheet, else ``None``."""
        if self._origins is None:
            return None
        origin = self._origins[page_id]
        return "notes" if origin.notes else "invisible" if origin.hidden else None


def _write_assets(
    images: dict[str, Any], image_pages: dict[str, int], workdir: Path, pages: _Pages | None = None
) -> list[Asset]:
    assets: list[Asset] = []
    root = workdir.resolve()
    for name, image in sorted(images.items()):
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or name in RESERVED_WORKDIR_NAMES:
            raise EngineError(ErrorCode.INTERNAL, f"Marker produced an unsafe asset path: {name}")
        target = root.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        image.convert("RGB").save(target, format="JPEG")
        page = image_pages.get(name)
        if page is None:
            match = _IMAGE_NAME.search(name)
            page = (pages or _Pages()).number(int(match.group(1))) if match else None
        assets.append(Asset(path=name, kind="image", page=page))
    return assets


def _image_pages(document: Document, pages: _Pages) -> dict[str, int]:
    from marker.settings import settings

    extension = settings.OUTPUT_IMAGE_FORMAT.lower()
    return {
        f"{block.id.to_path()}.{extension}": pages.number(page.page_id)
        for page in document.pages
        for block in page.current_children
        if str(block.block_type) in ("Picture", "Figure", "Diagram")
    }


def _blocks(
    document: Document, converter: PdfConverter, hidden: dict[int, bool], pages: _Pages
) -> list[Block]:
    """Every top-level block in reading order, page furniture and hidden text included.

    For a presentation, pages are slides; for a Word document, all is page 1. Boxes
    are then left out: they would be on the drawn PDF page, not on the source.
    """
    from marker.renderers.markdown import MarkdownRenderer, cleanup_text

    renderer = MarkdownRenderer({**converter.config, "extract_images": False})
    markdownify = renderer.md_cls
    output = document.render(renderer.block_config)
    blocks: list[Block] = []
    for page, page_output in zip(document.pages, output.children, strict=True):
        page_number = pages.number(page.page_id)
        layer = pages.layer(page.page_id)
        for child in page_output.children or []:
            block = document.get_block(child.id)
            marker_type = str(block.block_type)
            text = cleanup_text(
                markdownify.convert(renderer.splice_content_refs(document, child, {}))
            )
            if not text:
                text = block.raw_text(document).strip()
            if not text and marker_type == "Reference":
                continue  # an empty anchor for links
            block_type = _BLOCK_TYPES.get(marker_type, BlockType.OTHER)
            level = (
                getattr(block, "heading_level", None) if block_type is BlockType.HEADING else None
            )
            metadata: dict[str, Any] = {"marker_type": marker_type}
            method = getattr(block, "text_extraction_method", None)
            if method:
                metadata["text_extraction"] = str(method)
            if hidden.get(id(block), False) or marker_type in _PAGE_FURNITURE:
                metadata["in_markdown"] = False
            if layer is not None:
                metadata["content_layer"] = layer
            blocks.append(
                Block(
                    id=f"b{len(blocks)}",
                    type=block_type,
                    page=page_number,
                    text=text,
                    level=level if isinstance(level, int) and level >= 1 else None,
                    bbox=_bbox(block.polygon.bbox) if pages.has_boxes else None,
                    metadata=metadata,
                )
            )
    return blocks


def _hidden_content(document: Document, hidden: dict[int, bool], pages: _Pages) -> dict[int, int]:
    """Blocks hidden from the Markdown, page furniture aside, counted by 1-based page."""
    counts: Counter[int] = Counter()
    for page in document.pages:
        for block in page.current_children:
            if hidden.get(id(block), False) and str(block.block_type) not in _PAGE_FURNITURE:
                counts[pages.number(page.page_id)] += 1
    return dict(counts)


def _hidden_warning(counts: dict[int, int], unit: str = "page") -> EngineWarning | None:
    """One warning per document: repeated slide titles hide text on most pages of a deck."""
    if not counts:
        return None
    pages = sorted(counts)
    where = "" if unit == "document" else f" on {len(pages)} {unit}(s) ({_page_list(pages)})"
    return EngineWarning(
        code="hidden_text_not_in_markdown",
        message=f"{sum(counts.values())} text block(s){where} "
        "are not in Marker's Markdown: Marker classified them as "
        "text repeated from the previous page (such as slide overlays), line numbers or "
        "margin notes. They are kept in the document blocks with in_markdown=false.",
        page=pages[0] if len(pages) == 1 else None,
    )


def _page_list(pages: list[int]) -> str:
    """``[1, 2, 3, 5]`` -> ``1-3, 5``."""
    runs: list[list[int]] = []
    for page in pages:
        if runs and page == runs[-1][-1] + 1:
            runs[-1].append(page)
        else:
            runs.append([page])
    return ", ".join(str(r[0]) if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in runs)


def _bbox(box: Any) -> BBox | None:
    """Marker's boxes are in PDF points, origin top-left."""
    try:
        x0, y0, x1, y1 = (float(value) for value in box)
    except (TypeError, ValueError):
        return None
    return BBox(x0=x0, y0=y0, x1=x1, y1=y1)
