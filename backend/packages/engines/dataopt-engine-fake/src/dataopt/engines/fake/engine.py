"""The fake engine.

Each non-empty text line becomes a block (``# `` lines become headings), so tests get
real page references from real PDFs. ``engine_options`` switch on failure modes the
application must handle: slow pages, errors, crashes, stray stdout output, ignored
cancellation.

``prepare`` writes a small "model" file into the models directory. Environment variables
control it, since prepare takes no options: ``DATAOPT_FAKE_PREPARE_DELAY`` (seconds per
step) and ``DATAOPT_FAKE_PREPARE_FAIL=1``.
"""

from __future__ import annotations

import os
import sys
import time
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
)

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

    def get_info(self) -> EngineInfo:
        return EngineInfo(
            id=self.id,
            name=self.name,
            version=_version(),
            license="MIT",
            capabilities=Capabilities(page_refs=True),
            devices=["cpu"],
            problems=["Testing engine: copies the PDF text layer, no layout or OCR."],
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

        try:
            pdf = pdfium.PdfDocument(str(request.input_path), password=request.options.password)
        except pdfium.PdfiumError as exc:
            code = (
                ErrorCode.PASSWORD_REQUIRED
                if exc.err_code == pdfium_c.FPDF_ERR_PASSWORD
                else ErrorCode.UNSUPPORTED_DOCUMENT
            )
            raise EngineError(code, str(exc)) from exc

        try:
            page_count = len(pdf)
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
                text = _page_text(pdf, number)
                page_blocks = _blocks(text, number, start=len(blocks))
                if not page_blocks:
                    warnings.append(
                        EngineWarning(
                            code="no_text_layer",
                            message="Page has no text layer and this engine does no OCR.",
                            page=number,
                        )
                    )
                blocks.extend(page_blocks)
                context.report_progress(done, len(page_numbers), f"page {number}")
        finally:
            pdf.close()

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
