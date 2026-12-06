"""The benchmark corpus (``corpus.toml``) and the built dataset (``dataset/manifest.json``).

Layout of a benchmark root (``benchmarks/`` in the repository)::

    corpus.toml            the documents: source, layout, categories; scans of them
    sources/<id>.md        ground truth, written by hand (what a perfect conversion gives)
    dataset/tex/<id>.tex   generated from the source
    dataset/pdf/<id>.pdf   built by pdflatex, or rasterized from another PDF (scans)
    dataset/manifest.json  what was built, with SHA-256 of every PDF and source
    results/               benchmark runs (JSON) and reports

The PDFs are committed: running the benchmark needs no TeX, only rebuilding does.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

GENERATOR_VERSION = 1
"""Bumped when the generated LaTeX or the scans change for the same sources."""

CORPUS_FILE = "corpus.toml"
MANIFEST_FILE = "dataset/manifest.json"

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


class CorpusError(ValueError):
    pass


class DocumentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    description: str = ""
    categories: list[str]
    columns: int = Field(default=1, ge=1, le=3)
    font_size: int = Field(default=11, ge=10, le=12)
    russian: bool = False

    @property
    def source(self) -> str:
        return f"sources/{self.id}.md"


class ScanSpec(BaseModel):
    """An image-only copy of another document, as a scanner would make it."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    id: str
    description: str = ""
    source_document: str = Field(alias="from")
    categories: list[str]
    dpi: int = Field(default=200, ge=72, le=600)
    skew: float = Field(default=0.0, ge=-5, le=5)
    """Rotation of the page image in degrees (clockwise)."""


class Corpus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    documents: list[DocumentSpec] = Field(alias="document")
    scans: list[ScanSpec] = Field(default=[], alias="scan")

    @model_validator(mode="after")
    def _check_ids(self) -> Corpus:
        ids = [d.id for d in self.documents] + [s.id for s in self.scans]
        for value in ids:
            if not _ID.match(value):
                raise ValueError(f"invalid id {value!r}: lowercase letters, digits and '-'")
        if len(set(ids)) != len(ids):
            raise ValueError("ids must be unique")
        known = {d.id for d in self.documents}
        for scan in self.scans:
            if scan.source_document not in known:
                raise ValueError(f"scan {scan.id!r}: unknown document {scan.source_document!r}")
        return self

    def document(self, document_id: str) -> DocumentSpec:
        return next(d for d in self.documents if d.id == document_id)


class ScanInfo(BaseModel):
    source_document: str
    dpi: int
    skew: float


class DatasetEntry(BaseModel):
    id: str
    description: str
    categories: list[str]
    pdf: str
    """Path of the PDF, relative to the benchmark root."""
    truth: str
    """Path of the ground-truth Markdown, relative to the benchmark root."""
    pages: int
    pdf_sha256: str
    truth_sha256: str
    scan: ScanInfo | None = None


class DatasetManifest(BaseModel):
    schema_version: int = 1
    generator_version: int = GENERATOR_VERSION
    tex: str
    """``pdflatex --version``, first line: what built the PDFs."""
    documents: list[DatasetEntry]

    def sha256(self) -> str:
        """Identifies the dataset in benchmark results."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_corpus(root: Path) -> Corpus:
    path = root / CORPUS_FILE
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        corpus = Corpus.model_validate(data)
    except FileNotFoundError:
        raise CorpusError(f"{path} not found: is {root} a benchmark root?") from None
    except (tomllib.TOMLDecodeError, ValidationError) as exc:
        raise CorpusError(f"{path}: {exc}") from exc
    for document in corpus.documents:
        if not (root / document.source).is_file():
            raise CorpusError(f"{document.id}: {document.source} not found")
    return corpus


def load_manifest(root: Path) -> DatasetManifest:
    path = root / MANIFEST_FILE
    try:
        return DatasetManifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise CorpusError(f"{path} not found: build the dataset first") from None
    except (json.JSONDecodeError, ValidationError) as exc:
        raise CorpusError(f"{path}: {exc}") from exc


def verify_dataset(root: Path, manifest: DatasetManifest) -> list[str]:
    """Problems that make results not comparable: changed or missing PDFs or sources."""
    problems: list[str] = []
    for entry in manifest.documents:
        for kind, rel, digest in (
            ("PDF", entry.pdf, entry.pdf_sha256),
            ("ground truth", entry.truth, entry.truth_sha256),
        ):
            path = root / rel
            if not path.is_file():
                problems.append(f"{entry.id}: {kind} {rel} is missing")
            elif sha256_file(path) != digest:
                problems.append(f"{entry.id}: {kind} {rel} changed since the dataset was built")
    return problems
