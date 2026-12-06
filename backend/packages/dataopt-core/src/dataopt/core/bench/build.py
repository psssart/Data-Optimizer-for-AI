"""Build the benchmark dataset: LaTeX from the ground truth, PDFs, scans, manifest."""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import pypdfium2 as pdfium

from dataopt.core.bench.corpus import (
    MANIFEST_FILE,
    DatasetEntry,
    DatasetManifest,
    ScanInfo,
    ScanSpec,
    load_corpus,
    sha256_file,
)
from dataopt.core.bench.tex import Layout, SourceError, to_latex
from dataopt.core.fsutil import atomic_write_text

LATEX_TIMEOUT_S = 300
MAX_OVERFULL_PT = 3.0
"""A line sticking out further than this into the margin fails the build."""
_OVERFULL = re.compile(r"Overfull \\hbox \(([\d.]+)pt too wide\)[^\n]*")


class BuildError(RuntimeError):
    pass


class Latex:
    """Runs ``pdflatex`` on this machine, or in a Docker image (``--docker``)."""

    def __init__(self, command: str = "pdflatex", docker_image: str | None = None) -> None:
        self.command = command
        self.docker_image = docker_image

    def _argv(self, workdir: Path, args: Sequence[str]) -> list[str]:
        if self.docker_image is None:
            return [self.command, *args]
        argv = ["docker", "run", "--rm", "--network", "none"]
        if sys.platform != "win32":
            argv += ["--user", f"{os.getuid()}:{os.getgid()}"]
        argv += ["-v", f"{workdir}:/work", "-w", "/work", self.docker_image, self.command]
        return [*argv, *args]

    def run(self, workdir: Path, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        argv = self._argv(workdir, args)
        try:
            return subprocess.run(
                argv,
                cwd=workdir,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=LATEX_TIMEOUT_S,
                check=False,
            )
        except FileNotFoundError:
            raise BuildError(
                f"{argv[0]} not found: install TeX Live (pdflatex) or use --docker"
            ) from None
        except subprocess.TimeoutExpired:
            command = " ".join(argv[:3])
            raise BuildError(f"{command}… did not finish in {LATEX_TIMEOUT_S} s") from None

    def version(self) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run(Path(tmp), ["--version"])
        if result.returncode != 0 or not result.stdout.strip():
            raise BuildError(f"{self.command} --version failed: {result.stderr.strip()[-500:]}")
        return result.stdout.strip().splitlines()[0]

    def compile(self, tex: str, name: str) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            (workdir / f"{name}.tex").write_text(tex, encoding="utf-8")
            result = self.run(
                workdir, ["-interaction=nonstopmode", "-halt-on-error", f"{name}.tex"]
            )
            pdf = workdir / f"{name}.pdf"
            if result.returncode != 0 or not pdf.is_file():
                log = workdir / f"{name}.log"
                text = log.read_text(errors="replace") if log.is_file() else result.stdout
                raise BuildError(f"{name}: pdflatex failed:\n{_log_tail(text)}")
            log_text = (workdir / f"{name}.log").read_text(errors="replace")
            for match in _OVERFULL.finditer(log_text):
                if float(match.group(1)) > MAX_OVERFULL_PT:
                    raise BuildError(f"{name}: text runs into the margin: {match.group(0)}")
            return pdf.read_bytes()


def _log_tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def rasterize(pdf: bytes, dpi: int, skew: float) -> bytes:
    """An image-only copy of ``pdf``: every page rendered in grey at ``dpi`` and placed,
    turned by ``skew`` degrees, on a page of the same size. No text layer."""
    source = pdfium.PdfDocument(pdf)
    target = pdfium.PdfDocument.new()
    try:
        for index in range(len(source)):
            page = source[index]
            width, height = page.get_size()
            bitmap = page.render(scale=dpi / 72, grayscale=True)
            new_page = target.new_page(width, height)
            image = pdfium.PdfImage.new(target)
            image.set_bitmap(bitmap)
            matrix = pdfium.PdfMatrix().scale(width, height)
            if skew:
                # Turn about the page centre.
                matrix = (
                    matrix.translate(-width / 2, -height / 2)
                    .rotate(skew, ccw=False)
                    .translate(width / 2, height / 2)
                )
            image.set_matrix(matrix)
            new_page.insert_obj(image)
            new_page.gen_content()
        buffer = io.BytesIO()
        target.save(buffer)
        return _deterministic(buffer.getvalue())
    finally:
        target.close()
        source.close()


_CREATION_DATE = re.compile(rb"/CreationDate\s*\(D:[0-9]{14}[^)]{0,12}\)")
_TRAILER_ID = re.compile(rb"/ID\s*\[<([0-9A-Fa-f]+)><([0-9A-Fa-f]+)>\]")


def _deterministic(pdf: bytes) -> bytes:
    """pdfium writes the current time and a random file id: replace them, byte for byte
    (the cross-reference offsets stay valid), with a fixed date and a content hash."""

    def fixed_date(match: re.Match[bytes]) -> bytes:
        text = match.group(0)
        start = text.index(b"D:") + 2
        return text[:start] + b"20000101000000" + text[start + 14 :]

    pdf = _CREATION_DATE.sub(fixed_date, pdf)
    ids = _TRAILER_ID.search(pdf)
    if ids:
        length = len(ids.group(1))
        blank = pdf[: ids.start()] + pdf[ids.end() :]
        digest = hashlib.sha256(blank).hexdigest().upper()[:length].encode()
        middle = pdf[ids.end(1) : ids.start(2)]
        pdf = pdf[: ids.start(1)] + digest + middle + digest + pdf[ids.end(2) :]
    return pdf


def page_count(pdf: bytes) -> int:
    document = pdfium.PdfDocument(pdf)
    try:
        return len(document)
    finally:
        document.close()


def build_dataset(
    root: Path,
    latex: Latex,
    *,
    log: Callable[[str], None] = lambda _message: None,
) -> DatasetManifest:
    """Generate the LaTeX, build every PDF and scan, write ``dataset/manifest.json``.

    Raises ``CorpusError``, ``BuildError``. Nothing is written into ``dataset/`` until
    every document has been built.
    """
    corpus = load_corpus(root)
    tex_version = latex.version()
    log(f"Using {tex_version}")

    texts: dict[str, str] = {}
    for spec in corpus.documents:
        markdown = (root / spec.source).read_text(encoding="utf-8")
        layout = Layout(columns=spec.columns, font_size=spec.font_size, russian=spec.russian)
        try:
            texts[spec.id] = to_latex(markdown, layout)
        except SourceError as exc:
            raise BuildError(f"{spec.source}: {exc}") from exc

    pdfs: dict[str, bytes] = {}
    for spec in corpus.documents:
        log(f"Building {spec.id}…")
        pdfs[spec.id] = latex.compile(texts[spec.id], spec.id)
    scans: dict[str, tuple[ScanSpec, bytes]] = {}
    for scan in corpus.scans:
        log(f"Scanning {scan.id} from {scan.source_document} at {scan.dpi} dpi…")
        scans[scan.id] = (scan, rasterize(pdfs[scan.source_document], scan.dpi, scan.skew))

    dataset = root / "dataset"
    tex_dir, pdf_dir = dataset / "tex", dataset / "pdf"
    for directory in (tex_dir, pdf_dir):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
    entries: list[DatasetEntry] = []
    for spec in corpus.documents:
        (tex_dir / f"{spec.id}.tex").write_text(texts[spec.id], encoding="utf-8")
        entries.append(
            _entry(
                root, spec.id, spec.description, spec.categories, spec.source, pdfs[spec.id], None
            )
        )
    for scan_id, (scan, data) in scans.items():
        source = corpus.document(scan.source_document).source
        info = ScanInfo(source_document=scan.source_document, dpi=scan.dpi, skew=scan.skew)
        entries.append(_entry(root, scan_id, scan.description, scan.categories, source, data, info))
    manifest = DatasetManifest(tex=tex_version, documents=entries)
    atomic_write_text(root / MANIFEST_FILE, manifest.model_dump_json(indent=2) + "\n")
    return manifest


def _entry(
    root: Path,
    entry_id: str,
    description: str,
    categories: list[str],
    truth: str,
    pdf: bytes,
    scan: ScanInfo | None,
) -> DatasetEntry:
    rel = f"dataset/pdf/{entry_id}.pdf"
    (root / rel).write_bytes(pdf)
    return DatasetEntry(
        id=entry_id,
        description=description,
        categories=categories,
        pdf=rel,
        truth=truth,
        pages=page_count(pdf),
        pdf_sha256=sha256_file(root / rel),
        truth_sha256=sha256_file(root / truth),
        scan=scan,
    )
