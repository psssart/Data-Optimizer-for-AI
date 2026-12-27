"""The Docling adapter.

Docling is imported inside methods: the worker answers ``hello`` and ``get_info``
quickly, and this module imports cleanly where Docling is not installed.

Cancellation: Docling ignores exceptions raised in progress callbacks, so the adapter
cannot stop it from there. Instead a watcher sets the running pipeline's
``document_timeout`` to zero; Docling then stops feeding pages, finishes the pages
already queued in its stages (seconds, measured ~8 s on a GPU for a 200-page PDF) and
returns a partial result, which the adapter discards. If it takes longer than the
grace period, the application kills the worker.

Presentations (.pptx) go through Docling's PowerPoint backend, which reads the file's
XML directly: no models, no OCR, so profiles, OCR and device settings do not apply. A
slide's number is the page. Speaker notes (Docling's ``notes`` layer) and hidden slides
(its ``invisible`` layer) are content here, so the Markdown includes them where their
slide is; Docling's own Markdown export leaves them out. Cancellation is checked before
and after: reading a presentation takes seconds and cannot be stopped midway.

Word documents (.docx) go through Docling's Word backend, which reads the XML the same
way. The whole document is one page. Docling puts hidden text in its ``invisible`` layer
and footnotes, endnotes, page headers and footers in ``furniture``; the Markdown has the
body, the hidden text and, at its end, the footnotes and endnotes, as the core's baseline
does. Headers and footers are blocks only.

Workbooks (.xlsx, .xlsm) go through Docling's Excel backend, which reads cell values with
openpyxl. A sheet's position in the workbook is the page, chart sheets included. Docling
writes no sheet names, so the adapter puts a ``## Name`` heading before each sheet's
content. Hidden sheets (Docling's ``invisible`` layer) and cell comments (its ``notes``
layer, placed after their sheet) are content. An empty sheet gives an ``empty_sheet``
warning. Cancellation is checked before and after reading.

HTML pages go through Docling's HTML backend, from the SDK's cleaned copy
(``dataopt.engine_sdk.webpage_copy``): what is content is decided there, so Docling's own
rule, which drops everything before the first heading, is off. The page is one page, and
nothing is fetched. Docling can't read MathML and joins the lines of code in list
items, so the copy has marks for those, which the adapter replaces with the content.

EPUB books go the same way, one section after the other (``dataopt.engine_sdk.book_copy``): a
section's number is the page. Docling's own EPUB backend is not used.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections import Counter
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from dataopt.engine_sdk import (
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
    source_format_of,
)
from dataopt.engine_sdk.book_copy import convert_book
from dataopt.engine_sdk.hardware import gpu_unused_message
from dataopt.engine_sdk.webpage_copy import CleanedCopy, cleaned_copy, readable_links
from dataopt.engines.docling.options import DoclingSettings, InvalidOptions, resolve_settings

if TYPE_CHECKING:
    from docling_core.types.doc import ContentLayer, DoclingDocument, NodeItem, TableItem

    from docling.datamodel.document import ConversionResult
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter

# Transformers 5 otherwise fetches compiled "hub kernels" from Hugging Face when the
# formula model loads on a GPU: a network access at conversion time, outside the
# prepared models, that fails offline. Must be set before transformers is imported.
os.environ.setdefault("USE_HUB_KERNELS", "NO")

ENGINE_ID = "docling"
PREPARED_MARKER = ".dataopt-prepared.json"
FORMULA_PLACEHOLDER = "<!-- formula-not-decoded -->"
IMAGE_PLACEHOLDER = "<!-- image -->"
PICTURE_SCALE = 2.0
"""Pictures are rendered at 144 dpi (72 dpi times this)."""
PICTURE_DIR = "images"
FORMATS = ("pdf", "pptx", "docx", "xlsx", "html", "epub")

# Checked against the model cards (README front matter) of the downloaded models and
# rapidocr's MODEL_LICENSES.md, for Docling 2.156.0.
MODEL_LICENSES = [
    "docling-layout-heron (layout): Apache-2.0",
    "docling-models / TableFormer (tables): CDLA-Permissive-2.0",
    "CodeFormulaV2 (formulas, code): CDLA-Permissive-2.0",
    "PP-OCRv6 via RapidOCR (OCR): Apache-2.0",
]

_POLL_SECONDS = 0.1


def _docling_version() -> str:
    try:
        return version("docling")
    except PackageNotFoundError:
        return "not installed"


def _cuda_available() -> bool:
    try:
        import torch
    except ImportError:
        return False
    return bool(torch.cuda.is_available())


def _device_used(requested: str) -> dict[str, str]:
    """The torch device Docling's models run on, chosen as Docling chooses for ``auto``:
    CUDA, then Apple's MPS, then the CPU. The installer gives Docling a CUDA build of
    PyTorch on machines with an NVIDIA GPU (``--torch-backend auto``)."""
    if requested != "auto":
        return {"device_used": requested}
    try:
        import torch
    except ImportError:
        return {"device_used": "cpu", "device_reason": "torch is not installed"}
    if torch.cuda.is_available():
        return {"device_used": "cuda"}
    if torch.backends.mps.is_available():
        return {"device_used": "mps"}
    reason = (
        "this PyTorch build has no CUDA support"
        if torch.version.cuda is None
        else f"PyTorch (CUDA {torch.version.cuda}) found no usable GPU"
    )
    return {"device_used": "cpu", "device_reason": reason}


def _torch_cuda_build() -> bool:
    try:
        import torch
    except ImportError:
        return False
    return torch.version.cuda is not None


def _device_warnings(device: dict[str, str], requested: str) -> list[EngineWarning]:
    """Say so when Docling ran on the CPU although this machine has an NVIDIA GPU."""
    if requested == "cpu" or device.get("device_used") != "cpu":
        return []
    message = gpu_unused_message("docling", _torch_cuda_build(), device.get("device_reason"))
    return [] if message is None else [EngineWarning(code="gpu_unused", message=message)]


class DoclingEngine(ConversionEngine):
    id = ENGINE_ID
    name = "Docling"

    def __init__(self) -> None:
        self._converters: dict[DoclingSettings, tuple[DocumentConverter, PdfPipelineOptions]] = {}
        self._office_converters: dict[str, DocumentConverter] = {}

    # --- info and models ---------------------------------------------------------------

    def get_info(self) -> EngineInfo:
        docling_version = _docling_version()
        problems: list[str] = []
        available = models_ready = True
        devices = ["cpu"]
        if docling_version == "not installed":
            available = False
            problems.append("The docling package is not installed in this environment.")
        else:
            if _cuda_available():
                devices.append("cuda")
            problem = _models_problem(docling_version)
            if problem is not None:
                available = models_ready = False
                problems.append(problem)
        return EngineInfo(
            id=self.id,
            name=self.name,
            version=docling_version,
            license="MIT",
            model_licenses=MODEL_LICENSES,
            homepage="https://github.com/docling-project/docling",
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
            devices=devices,
            available=available,
            problems=problems,
            models_ready=models_ready,
        )

    def prepare(self, context: TaskContext) -> None:
        """Download the models every profile needs into the models directory."""
        target = models_dir()
        if target is None:
            raise EngineError(
                ErrorCode.INTERNAL, "No models directory: DATAOPT_ENGINE_MODELS_DIR is not set."
            )
        # Hugging Face's Xet transfer stalled indefinitely in testing; plain HTTP works.
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        target.mkdir(parents=True, exist_ok=True)
        steps = _prepare_steps()
        for number, (label, download) in enumerate(steps, start=1):
            context.raise_if_cancelled()
            context.report_progress(number - 1, len(steps), f"downloading {label}")
            context.log(LogLevel.INFO, f"downloading {label}")
            download_with_retries(f"the {label}", partial(download, target), context)
        context.report_progress(len(steps), len(steps), "models ready")
        marker = {
            "docling": _docling_version(),
            "prepared_at": datetime.now(UTC).isoformat(),
            "steps": [label for label, _ in steps],
        }
        (target / PREPARED_MARKER).write_text(json.dumps(marker, indent=2), encoding="utf-8")

    # --- conversion --------------------------------------------------------------------

    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        try:
            settings = resolve_settings(request.options)
        except (ValidationError, InvalidOptions) as exc:
            raise EngineError(ErrorCode.INVALID_OPTIONS, str(exc)) from exc
        problem = _models_problem(_docling_version())
        if problem is not None:
            raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, problem)
        source_format = source_format_of(request)
        if source_format == "pptx":
            return self._convert_pptx(request, settings, context)
        if source_format == "docx":
            return self._convert_docx(request, settings, context)
        if source_format == "xlsx":
            return self._convert_xlsx(request, settings, context)
        if source_format == "html":
            return self._convert_html(request, settings, context)
        if source_format == "epub":
            return convert_book(
                request,
                context,
                lambda section, number: self._convert_copy(
                    section, request, settings, context, f"section-{number}-"
                ),
                engine_id=ENGINE_ID,
                engine_version=_docling_version(),
                marks="in_items",
            )
        if source_format != "pdf":
            raise EngineError(
                ErrorCode.UNSUPPORTED_FORMAT, f"Docling cannot read {source_format} files here."
            )

        warnings: list[EngineWarning] = []
        if request.options.languages:
            warnings.append(
                EngineWarning(
                    code="ocr_languages_ignored",
                    message="Docling picks its OCR models itself; language hints are not used.",
                )
            )
        converter, pipeline_options = self._converter(settings, request.options.password)
        device = _device_used(settings.device)
        warnings += _device_warnings(device, settings.device)
        pages = request.options.pages
        page_range = (pages.first, pages.last or sys.maxsize) if pages else (1, sys.maxsize)

        cancelled = threading.Event()
        finished = threading.Event()
        configured_timeout = pipeline_options.document_timeout

        def watch_cancel() -> None:
            while not finished.wait(_POLL_SECONDS):
                if context.is_cancelled():
                    cancelled.set()
                    pipeline_options.document_timeout = 0.0
                    return

        watcher = threading.Thread(target=watch_cancel, name="docling-cancel", daemon=True)
        watcher.start()
        try:
            result = converter.convert(
                request.input_path,
                raises_on_error=False,
                page_range=page_range,
                progress_callback=_progress_reporter(context),
            )
        except Exception as exc:
            if cancelled.is_set():
                raise ConversionCancelled() from exc
            raise _engine_error(exc, request.options.password is not None) from exc
        finally:
            finished.set()
            watcher.join()
            pipeline_options.document_timeout = configured_timeout
        if cancelled.is_set() or context.is_cancelled():
            raise ConversionCancelled()
        hint = "" if settings.formulas else " Use the mathematics profile to decode formulas."
        effective = {
            **settings.model_dump(mode="json"),
            **device,
            "markdown_excludes_furniture": True,
        }
        return _to_document(
            result, request.options.images, request.workdir, warnings, context, effective, hint
        )

    def _convert_pptx(
        self, request: ConvertRequest, settings: DoclingSettings, context: ConversionContext
    ) -> ConvertedDocument:
        from docling_core.types.doc import ContentLayer

        context.raise_if_cancelled()
        pages = request.options.pages
        page_range = (pages.first, pages.last or sys.maxsize) if pages else (1, sys.maxsize)
        context.report_progress(0, None, "reading slides")
        try:
            result = self._office_converter("pptx").convert(
                request.input_path, raises_on_error=False, page_range=page_range
            )
        except Exception as exc:
            raise _engine_error(exc, has_password=False, kind="presentation") from exc
        context.raise_if_cancelled()
        effective = {
            "profile": settings.profile,
            "backend": "docling PowerPoint backend (no models, no OCR)",
            "markdown_includes_notes": True,
            "markdown_includes_hidden_slides": True,
            "markdown_excludes_furniture": True,
        }
        return _to_document(
            result,
            request.options.images,
            request.workdir,
            [],
            context,
            effective,
            "",
            markdown_layers=frozenset(
                {ContentLayer.BODY, ContentLayer.NOTES, ContentLayer.INVISIBLE}
            ),
        )

    def _convert_docx(
        self, request: ConvertRequest, settings: DoclingSettings, context: ConversionContext
    ) -> ConvertedDocument:
        from docling_core.types.doc import ContentLayer

        context.raise_if_cancelled()
        context.report_progress(0, None, "reading the document")
        try:
            result = self._office_converter("docx").convert(
                request.input_path, raises_on_error=False
            )
        except Exception as exc:
            raise _engine_error(exc, has_password=False, kind="document") from exc
        context.raise_if_cancelled()
        effective = {
            "profile": settings.profile,
            "backend": "docling Word backend (no models, no OCR)",
            "markdown_includes_hidden_text": True,
            "markdown_includes_notes": True,
            "markdown_excludes_furniture": True,
        }
        return _to_document(
            result,
            request.options.images,
            request.workdir,
            [],
            context,
            effective,
            "",
            markdown_layers=frozenset({ContentLayer.BODY, ContentLayer.INVISIBLE}),
            whole_document=True,
        )

    def _convert_xlsx(
        self, request: ConvertRequest, settings: DoclingSettings, context: ConversionContext
    ) -> ConvertedDocument:
        from docling_core.types.doc import ContentLayer

        context.raise_if_cancelled()
        pages = request.options.pages
        page_range = (pages.first, pages.last or sys.maxsize) if pages else (1, sys.maxsize)
        context.report_progress(0, None, "reading sheets")
        try:
            result = self._office_converter("xlsx").convert(
                request.input_path, raises_on_error=False, page_range=page_range
            )
        except Exception as exc:
            raise _engine_error(exc, has_password=False, kind="workbook") from exc
        context.raise_if_cancelled()
        warnings: list[EngineWarning] = []
        pages_of: dict[str, int] = {}
        if result.document is not None:
            pages_of, empty = _name_sheets(result.document)
            warnings += [
                EngineWarning(code="empty_sheet", message="Sheet has no values.", page=page)
                for page in empty
            ]
        effective = {
            "profile": settings.profile,
            "backend": "docling Excel backend (no models, no OCR)",
            "markdown_includes_hidden_sheets": True,
            "markdown_includes_comments": True,
            "sheet_names_added": True,
        }
        document = _to_document(
            result,
            request.options.images,
            request.workdir,
            warnings,
            context,
            effective,
            "",
            markdown_layers=frozenset(
                {ContentLayer.BODY, ContentLayer.NOTES, ContentLayer.INVISIBLE}
            ),
        )
        blocks = [
            b.model_copy(update={"page": pages_of.get(b.metadata.get("ref", ""))})
            if b.page is None
            else b
            for b in document.blocks
        ]
        return document.model_copy(update={"blocks": blocks})

    def _convert_html(
        self, request: ConvertRequest, settings: DoclingSettings, context: ConversionContext
    ) -> ConvertedDocument:
        context.raise_if_cancelled()
        context.report_progress(0, None, "reading the page")
        try:
            with cleaned_copy(
                request.input_path,
                request.workdir,
                images=request.options.images is not ImageMode.OFF,
                marks="in_items",
            ) as page:
                document = self._convert_copy(page, request, settings, context)
        except OSError as exc:
            raise EngineError(
                ErrorCode.UNSUPPORTED_DOCUMENT, f"Not a readable page: {exc}"
            ) from exc
        warnings = list(page.warnings)
        if not page.has_text:
            warnings.append(EngineWarning(code="empty_document", message="Page has no text."))
        return document.model_copy(update={"warnings": [*warnings, *document.warnings]})

    def _convert_copy(
        self,
        page: CleanedCopy,
        request: ConvertRequest,
        settings: DoclingSettings,
        context: ConversionContext,
        picture_prefix: str = "",
    ) -> ConvertedDocument:
        """A cleaned copy as one page. ``picture_prefix`` starts the names of its pictures."""
        from docling.datamodel.base_models import DocumentStream

        try:
            # As a stream: given a path, Docling makes relative links absolute paths of
            # this computer.
            stream = DocumentStream(name="page.html", stream=BytesIO(page.path.read_bytes()))
            result = self._office_converter("html").convert(stream, raises_on_error=False)
        except Exception as exc:
            raise _engine_error(exc, has_password=False, kind="page") from exc
        context.raise_if_cancelled()
        warnings: list[EngineWarning] = []
        effective = {
            "profile": settings.profile,
            "backend": "docling HTML backend (no models, no OCR)",
            "cleaned_copy": True,
        }
        document = _to_document(
            result,
            request.options.images,
            request.workdir,
            warnings,
            context,
            effective,
            "",
            whole_document=True,
            known_missing=page.images_left_out,
            picture_prefix=picture_prefix,
        )
        warnings += page.marks.missing_from(document.markdown)
        blocks = [
            b.model_copy(update={"text": page.marks.restore(readable_links(b.text))})
            for b in document.blocks
        ]
        markdown = page.marks.restore(readable_links(document.markdown))
        return document.model_copy(
            update={"markdown": markdown, "blocks": blocks, "warnings": warnings}
        )

    def _office_converter(self, source_format: str) -> DocumentConverter:
        """The converter of an Office format or HTML; it loads no models, so one is kept each."""
        if source_format not in self._office_converters:
            self._office_converters[source_format] = _build_office_converter(source_format)
        return self._office_converters[source_format]

    def _converter(
        self, settings: DoclingSettings, password: str | None
    ) -> tuple[DocumentConverter, PdfPipelineOptions]:
        """Converters load models when first used, so they are kept per settings.

        Converters for password-protected files are not kept.
        """
        if password is None and settings in self._converters:
            return self._converters[settings]
        built = _build_converter(settings, password)
        if password is None:
            self._converters[settings] = built
        return built


# --- models ------------------------------------------------------------------------------


def _models_problem(docling_version: str) -> str | None:
    """Why conversion cannot run offline yet, or ``None`` if the models are in place."""
    target = models_dir()
    if target is None:
        return None  # outside the application: Docling downloads to its own cache
    try:
        marker = json.loads((target / PREPARED_MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Models are not downloaded yet."
    if marker.get("docling") != docling_version:
        return (
            f"Models were downloaded for Docling {marker.get('docling')}, but "
            f"{docling_version} is installed; download them again."
        )
    return None


def _download_only(flag: str) -> Any:
    """A ``download_models`` call that fetches one model group (all flags default to on)."""

    def download(target: Path) -> None:
        from docling.utils.model_downloader import download_models

        download_models(
            target,
            progress=False,
            with_layout=False,
            with_tableformer=flag == "tableformer",
            with_code_formula=flag == "code_formula",
            with_picture_classifier=False,
            with_rapidocr=flag == "rapidocr",
        )

    return download


def _download_layout(target: Path) -> None:
    """The layout model, without the ONNX variant that ``download_models`` adds."""
    from docling.datamodel.pipeline_options import LayoutObjectDetectionOptions
    from docling.models.utils.hf_model_download import download_hf_model

    spec = LayoutObjectDetectionOptions().model_spec
    download_hf_model(
        repo_id=spec.repo_id,
        revision=spec.revision,
        local_dir=target / spec.repo_id.replace("/", "--"),
        force=False,
        progress=False,
    )


def _prepare_steps() -> list[tuple[str, Any]]:
    return [
        ("layout model", _download_layout),
        ("table structure model", _download_only("tableformer")),
        ("formula and code model", _download_only("code_formula")),
        ("OCR models", _download_only("rapidocr")),
    ]


# --- converter -----------------------------------------------------------------------------


def _build_converter(
    settings: DoclingSettings, password: str | None
) -> tuple[DocumentConverter, PdfPipelineOptions]:
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.backend_options import PdfBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        OcrAutoOptions,
        OcrMode,
        PdfPipelineOptions,
        TableFormerMode,
        TableStructureOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption

    accelerator: dict[str, Any] = {"device": AcceleratorDevice(settings.device)}
    if settings.num_threads is not None:
        accelerator["num_threads"] = settings.num_threads
    pipeline_options = PdfPipelineOptions(
        artifacts_path=models_dir(),
        enable_remote_services=False,
        accelerator_options=AcceleratorOptions(**accelerator),
        do_ocr=settings.ocr,
        ocr_options=OcrAutoOptions(
            mode=OcrMode.FULL_PAGE if settings.ocr_full_page else OcrMode.DEFAULT
        ),
        do_table_structure=settings.tables,
        table_structure_options=TableStructureOptions(
            mode=TableFormerMode.FAST if settings.table_mode == "fast" else TableFormerMode.ACCURATE
        ),
        do_formula_enrichment=settings.formulas,
        do_code_enrichment=settings.code,
        generate_picture_images=settings.picture_images,
        images_scale=PICTURE_SCALE,
        document_timeout=settings.document_timeout,
    )
    format_option: dict[str, Any] = {"pipeline_options": pipeline_options}
    if settings.backend == "pypdfium2":
        from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend

        format_option["backend"] = PyPdfiumDocumentBackend
    if password is not None:
        format_option["backend_options"] = PdfBackendOptions(password=password)
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(**format_option)},
    )
    return converter, pipeline_options


def _build_office_converter(source_format: str) -> DocumentConverter:
    from docling.datamodel.backend_options import HTMLBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import (
        DocumentConverter,
        ExcelFormatOption,
        FormatOption,
        HTMLFormatOption,
        PowerpointFormatOption,
        WordFormatOption,
    )

    option: FormatOption
    if source_format == "pptx":
        input_format, option = InputFormat.PPTX, PowerpointFormatOption()
    elif source_format == "xlsx":
        input_format, option = InputFormat.XLSX, ExcelFormatOption()
    elif source_format == "html":
        input_format = InputFormat.HTML
        option = HTMLFormatOption(
            backend_options=HTMLBackendOptions(
                fetch_images=True,  # only those embedded in the page: both fetches are off
                enable_local_fetch=False,
                enable_remote_fetch=False,
                add_title=False,
                infer_furniture=False,
            )
        )
    else:
        input_format, option = InputFormat.DOCX, WordFormatOption()
    return DocumentConverter(allowed_formats=[input_format], format_options={input_format: option})


def _name_sheets(document: DoclingDocument) -> tuple[dict[str, int], list[int]]:
    """Put a heading with its name first in each sheet that has content.

    Docling adds one page and one sheet group per sheet, in workbook order, so the
    groups in the body and the pages correspond in order. Returns the page of each item
    Docling left without one (the headings, cell comments: these follow their sheet in
    the body) and the pages of the empty sheets.
    """
    from docling_core.types.doc import ContentLayer, GroupItem, GroupLabel

    sheet_pages = iter(sorted(document.pages))
    pages_of: dict[str, int] = {}
    empty: list[int] = []
    page: int | None = None
    for ref in list(document.body.children):
        node = ref.resolve(document)
        if isinstance(node, GroupItem) and node.label is GroupLabel.SHEET:
            page = next(sheet_pages)
            if not node.children:
                empty.append(page)
                continue
            heading = document.add_heading(
                node.name, level=1, parent=node, content_layer=node.content_layer
            )
            node.children.insert(0, node.children.pop())
            pages_of[heading.self_ref] = page
        elif page is not None:
            for item, _depth in document.iterate_items(
                root=node, with_groups=True, included_content_layers=set(ContentLayer)
            ):
                if not getattr(item, "prov", None):
                    pages_of[item.self_ref] = page
    return pages_of, empty


def _progress_reporter(context: ConversionContext) -> Any:
    from docling.datamodel.progress import (
        EnrichmentProgress,
        PageCompletedProgress,
        PhaseStartedProgress,
    )

    def report(event: object) -> None:
        if isinstance(event, PageCompletedProgress):
            context.report_progress(
                event.completed_pages, event.total_pages, f"page {event.page_no}"
            )
        elif isinstance(event, EnrichmentProgress):
            context.report_progress(event.completed_items, event.total_items, event.label)
        elif isinstance(event, PhaseStartedProgress):
            context.log(LogLevel.DEBUG, f"phase: {event.phase.value}")

    return report


def _engine_error(exc: Exception, has_password: bool, kind: str = "PDF") -> EngineError:
    text = f"{type(exc).__name__}: {exc}"
    if "password" in text.lower() or "encrypt" in text.lower():
        message = "Wrong password." if has_password else f"The {kind} is password-protected."
        return EngineError(ErrorCode.PASSWORD_REQUIRED, f"{message} ({text})")
    return EngineError(ErrorCode.CONVERSION_FAILED, text)


# --- result --------------------------------------------------------------------------------


def _to_document(
    result: ConversionResult,
    images: ImageMode,
    workdir: Path,
    warnings: list[EngineWarning],
    context: ConversionContext,
    effective_options: dict[str, Any],
    formula_hint: str,
    markdown_layers: frozenset[ContentLayer] | None = None,
    whole_document: bool = False,
    known_missing: int = 0,
    picture_prefix: str = "",
) -> ConvertedDocument:
    """``markdown_layers``: Docling's content layers in the Markdown, by default only the
    body. The blocks have page headers and footers (furniture) too.

    ``whole_document``: the source has no pages (a Word document). Everything is on page
    1, and footnotes and endnotes, which Docling counts as furniture, end the Markdown.

    ``known_missing``: pictures already reported as missing. ``picture_prefix``: starts
    the names of the picture files, when the file is converted in parts.
    """
    from docling_core.types.doc import ContentLayer

    from docling.datamodel.base_models import ConversionStatus

    layers = markdown_layers or frozenset({ContentLayer.BODY})

    errors = [_error_text(e.module_name, e.error_message) for e in result.errors]
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        detail = "; ".join(errors) or result.status.value
        if "password" in detail.lower():
            raise EngineError(ErrorCode.PASSWORD_REQUIRED, detail)
        raise EngineError(ErrorCode.CONVERSION_FAILED, f"Docling failed: {detail}")
    for error in result.errors:
        page = error.page_no if error.page_no and error.page_no > 0 else None
        warnings.append(
            EngineWarning(
                code="docling_error",
                message=_error_text(error.module_name, error.error_message),
                page=page,
            )
        )
    if result.status is ConversionStatus.PARTIAL_SUCCESS:
        warnings.append(
            EngineWarning(
                code="partial_conversion",
                message="Docling converted only part of the document; see the other "
                "warnings for the pages that failed.",
            )
        )

    document = result.document
    default_page = 1 if whole_document else None
    assets = (
        _save_pictures(
            document, workdir, warnings, layers, default_page, known_missing, picture_prefix
        )
        if images is ImageMode.FILES
        else {}
    )
    blocks = _blocks(document, images, assets, layers | {ContentLayer.FURNITURE})
    if whole_document:
        blocks = [b if b.page else b.model_copy(update={"page": 1}) for b in blocks]
    undecoded = Counter(
        b.page for b in blocks if b.type is BlockType.FORMULA and b.text == FORMULA_PLACEHOLDER
    )
    for page, count in sorted(undecoded.items(), key=lambda item: item[0] or 0):
        warnings.append(
            EngineWarning(
                code="formula_not_decoded",
                message=f"{count} formula(s) were detected but not converted to LaTeX."
                f"{formula_hint}",
                page=page,
            )
        )
    markdown = _markdown(document, images, layers)
    if whole_document:
        notes = [b.text for b in blocks if b.type is BlockType.FOOTNOTE and b.text]
        markdown = "\n\n".join([markdown.rstrip(), *notes]).lstrip()
    context.log(LogLevel.INFO, f"{len(blocks)} blocks, status {result.status.value}")
    return ConvertedDocument(
        engine_id=ENGINE_ID,
        engine_version=_docling_version(),
        page_count=1 if whole_document else result.input.page_count,
        markdown=markdown if markdown.endswith("\n") else markdown + "\n",
        blocks=blocks,
        assets=list(assets.values()),
        warnings=warnings,
        effective_options={**effective_options, "images": images.value},
    )


def _save_pictures(
    document: DoclingDocument,
    workdir: Path,
    warnings: list[EngineWarning],
    layers: frozenset[ContentLayer],
    default_page: int | None = None,
    known_missing: int = 0,
    picture_prefix: str = "",
) -> dict[str, Asset]:
    """Save each body picture as a PNG and point the document at it, by picture ref.

    A picture Docling could not render stays a placeholder and is reported.
    """
    from docling_core.types.doc import PictureItem

    assets: dict[str, Asset] = {}
    missing: Counter[int | None] = Counter()
    for item, _depth in document.iterate_items(
        with_groups=False, included_content_layers=set(layers)
    ):
        if not isinstance(item, PictureItem):
            continue
        page = item.prov[0].page_no if item.prov else default_page
        image = item.get_image(document)
        if image is None or item.image is None:
            missing[page] += 1
            continue
        relative = f"{PICTURE_DIR}/{picture_prefix}picture-{len(assets) + 1}.png"
        target = workdir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target, format="PNG")
        item.image.uri = Path(relative)
        assets[item.self_ref] = Asset(path=relative, page=page)
    missing[default_page] -= known_missing
    for page, count in sorted((+missing).items(), key=lambda entry: entry[0] or 0):
        warnings.append(
            EngineWarning(
                code="image_not_saved",
                message=f"{count} picture(s) could not be rendered; "
                "they are marked as placeholders.",
                page=page,
            )
        )
    return assets


def _markdown(document: DoclingDocument, images: ImageMode, layers: frozenset[ContentLayer]) -> str:
    from docling_core.types.doc import ImageRefMode

    included = set(layers)
    if images is ImageMode.FILES:
        markdown: str = document.export_to_markdown(
            image_mode=ImageRefMode.REFERENCED, included_content_layers=included
        )
    else:
        placeholder = IMAGE_PLACEHOLDER if images is ImageMode.PLACEHOLDER else ""
        markdown = document.export_to_markdown(
            image_mode=ImageRefMode.PLACEHOLDER,
            image_placeholder=placeholder,
            included_content_layers=included,
        )
    return markdown


def _error_text(module: str, message: str) -> str:
    return f"{module}: {message}" if module else message


def _blocks(
    document: DoclingDocument,
    images: ImageMode,
    assets: dict[str, Asset],
    layers: frozenset[ContentLayer],
) -> list[Block]:
    """The items of these content layers in reading order.

    The Markdown leaves out furniture (page headers and footers), as Docling exports it;
    the blocks keep it so later stages can verify what was dropped.
    """
    blocks: list[Block] = []
    seen: set[str] = set()
    for item, _depth in document.iterate_items(included_content_layers=set(layers)):
        for block_item in _with_captions(item, document):
            if block_item.self_ref in seen:
                continue
            seen.add(block_item.self_ref)
            block = _block(block_item, document, f"b{len(blocks)}", images, assets)
            if block is not None:
                blocks.append(block)
    return blocks


def _with_captions(item: NodeItem, document: DoclingDocument) -> list[NodeItem]:
    """A picture's captions are not visited (its children are skipped), so add them."""
    from docling_core.types.doc import PictureItem

    if not isinstance(item, PictureItem):
        return [item]
    return [item, *(ref.resolve(document) for ref in item.captions)]


def _table_markdown(item: TableItem, document: DoclingDocument) -> str:
    """The table as Markdown, whatever its content layer.

    ``TableItem.export_to_markdown`` renders only body tables, so a table on a hidden
    slide would come out empty.
    """
    from docling_core.transforms.serializer.markdown import (
        MarkdownDocSerializer,
        MarkdownParams,
    )

    serializer = MarkdownDocSerializer(
        doc=document, params=MarkdownParams(layers={item.content_layer})
    )
    text: str = serializer.serialize(item=item).text
    return text


def _block(
    item: NodeItem,
    document: DoclingDocument,
    block_id: str,
    images: ImageMode,
    assets: dict[str, Asset],
) -> Block | None:
    from docling_core.types.doc import (
        CodeItem,
        DocItem,
        DocItemLabel,
        FormulaItem,
        ListItem,
        PictureItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )

    if not isinstance(item, DocItem):
        return None
    level: int | None = None
    if isinstance(item, TitleItem):
        block_type, level = BlockType.HEADING, 1
        text = f"# {item.text}"
    elif isinstance(item, SectionHeaderItem):
        block_type, level = BlockType.HEADING, item.level + 1
        text = f"{'#' * level} {item.text}"
    elif isinstance(item, ListItem):
        block_type = BlockType.LIST
        marker = item.marker if item.enumerated and item.marker else "-"
        text = f"{marker} {item.text}"
    elif isinstance(item, TableItem):
        block_type = BlockType.TABLE
        text = _table_markdown(item, document)
    elif isinstance(item, FormulaItem):
        block_type = BlockType.FORMULA
        text = f"$${item.text}$$" if item.text else FORMULA_PLACEHOLDER
    elif isinstance(item, CodeItem):
        block_type = BlockType.CODE
        text = f"```\n{item.text}\n```"
    elif isinstance(item, PictureItem):
        block_type, text = BlockType.IMAGE, _picture_text(item.self_ref, images, assets)
    elif isinstance(item, TextItem):
        block_type = {
            DocItemLabel.CAPTION: BlockType.CAPTION,
            DocItemLabel.FOOTNOTE: BlockType.FOOTNOTE,
            DocItemLabel.PAGE_HEADER: BlockType.PAGE_HEADER,
            DocItemLabel.PAGE_FOOTER: BlockType.PAGE_FOOTER,
            DocItemLabel.TEXT: BlockType.PARAGRAPH,
            DocItemLabel.PARAGRAPH: BlockType.PARAGRAPH,
        }.get(item.label, BlockType.OTHER)
        if block_type is BlockType.PARAGRAPH and item.content_layer.value == "furniture":
            block_type = _furniture_type(item, document)
        text = item.text
    else:
        block_type, text = BlockType.OTHER, ""

    page: int | None = None
    bbox: BBox | None = None
    metadata: dict[str, Any] = {"label": item.label.value, "ref": item.self_ref}
    if item.content_layer.value not in ("body", "furniture"):
        metadata["content_layer"] = item.content_layer.value  # notes, invisible (hidden slide)
    if item.prov:
        first = item.prov[0]
        page = first.page_no
        page_info = document.pages.get(first.page_no)
        if page_info is not None:
            box = first.bbox.to_top_left_origin(page_info.size.height)
            bbox = BBox(x0=box.l, y0=box.t, x1=box.r, y1=box.b)
        extra_pages = sorted({p.page_no for p in item.prov[1:]} - {page})
        if extra_pages:
            metadata["continues_on_pages"] = extra_pages
    return Block(
        id=block_id,
        type=block_type,
        page=page,
        text=text,
        level=level,
        bbox=bbox,
        metadata=metadata,
    )


def _furniture_type(item: NodeItem, document: DoclingDocument) -> BlockType:
    """A Word document's page header or footer: Docling labels it text, in a group named
    after it."""
    parent = item.parent.resolve(document) if item.parent else None
    name = getattr(parent, "name", "")
    if name == "page header":
        return BlockType.PAGE_HEADER
    if name == "page footer":
        return BlockType.PAGE_FOOTER
    return BlockType.PARAGRAPH


def _picture_text(ref: str, images: ImageMode, assets: dict[str, Asset]) -> str:
    """A picture block as the Markdown shows it."""
    if images is ImageMode.OFF:
        return ""
    asset = assets.get(ref)
    if asset is None:
        return IMAGE_PLACEHOLDER
    return f"![Image]({asset.path})"
