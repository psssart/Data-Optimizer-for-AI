"""The benchmark: LaTeX generation, dataset build and checks, metrics, runner, report."""

from __future__ import annotations

import json
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from dataopt.core.bench.build import BuildError, Latex, build_dataset, rasterize
from dataopt.core.bench.corpus import (
    MANIFEST_FILE,
    CorpusError,
    DatasetEntry,
    DatasetManifest,
    load_corpus,
    load_manifest,
    sha256_file,
    verify_dataset,
)
from dataopt.core.bench.metrics import (
    code_scores,
    formula_scores,
    formula_tokens,
    heading_scores,
    number_scores,
    score,
    table_scores,
    text_scores,
)
from dataopt.core.bench.report import render_report
from dataopt.core.bench.runner import (
    BenchmarkRun,
    default_results_path,
    load_run,
    run_benchmark,
)
from dataopt.core.bench.tex import Layout, SourceError, escape, to_latex
from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.pipeline import FileStatus, JobOptions
from dataopt.core.testing import build_pdf
from dataopt.core.tokens import ApproxTokenizer

SPECS = {
    "fake": EngineSpec("fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True)
}

# --- LaTeX generation ------------------------------------------------------------------


def test_escape_prints_text_as_written() -> None:
    assert escape("50% of $5 & #1_a") == r"50\% of \$5 \& \#1\_a"
    assert escape("a--b") == "a-{}-b"
    assert escape(",,x") == ",{},x"
    assert escape("a-b, c") == "a-b, c"


def test_to_latex_typesets_blocks() -> None:
    markdown = "\n".join(
        [
            "# Title",
            "",
            "Text with $x^2$ and `code` and **bold**.",
            "",
            "$$\\int_0^1 x\\,dx$$",
            "",
            "| A | B |",
            "|:--|--:|",
            "| 1 | 2 |",
            "",
            "```python",
            "print('hi')",
            "```",
            "",
            "- one",
            "- two",
        ]
    )
    latex = to_latex(markdown, Layout())
    assert r"\section*{Title}" in latex
    assert "$x^2$" in latex
    assert r"\texttt{code}" in latex
    assert r"\textbf{bold}" in latex
    assert r"\int_0^1 x\,dx" in latex
    assert "print('hi')" in latex
    assert latex.startswith(r"\documentclass") and latex.endswith("\\end{document}\n")


def test_multi_column_title_spans_the_columns() -> None:
    latex = to_latex("# Title\n\nBody text.", Layout(columns=2))
    assert latex.index(r"\section*{Title}") < latex.index(r"\begin{multicols}{2}")
    assert latex.index("Body text.") > latex.index(r"\begin{multicols}{2}")


@pytest.mark.parametrize(
    ("markdown", "message"),
    [
        ("A [link](http://example.com).", "unsupported"),
        ("Unbalanced $x paragraph.", "unbalanced"),
        ("```\nopen block", "not closed"),
        ("| A | B |\n|---|---|\n| 1 |", "same number of cells"),
        ("Привет", "russian = true"),
    ],
)
def test_to_latex_refuses_what_it_cannot_typeset(markdown: str, message: str) -> None:
    with pytest.raises(SourceError, match=message):
        to_latex(markdown, Layout())


# --- corpus and dataset ----------------------------------------------------------------

CORPUS = """
[[document]]
id = "plain"
categories = ["text"]

[[scan]]
id = "plain-scan"
from = "plain"
categories = ["scanned"]
dpi = 72
skew = 0.5
"""


class FakeLatex(Latex):
    """Builds a PDF with the text of the source instead of running pdflatex."""

    def __init__(self, fail: bool = False) -> None:
        super().__init__()
        self.fail = fail

    def version(self) -> str:
        return "fake TeX 1.0"

    def compile(self, tex: str, name: str) -> bytes:
        if self.fail:
            raise BuildError(f"{name}: pdflatex failed")
        return build_pdf([["Harbour lights are kept by volunteers since 1921."]])


def _corpus_root(tmp_path: Path, corpus: str = CORPUS) -> Path:
    root = tmp_path / "bench"
    (root / "sources").mkdir(parents=True)
    (root / "corpus.toml").write_text(corpus, encoding="utf-8")
    (root / "sources" / "plain.md").write_text(
        "# Lights\n\nHarbour lights are kept by volunteers since 1921.\n", encoding="utf-8"
    )
    return root


def test_load_corpus_validates_ids_and_scans(tmp_path: Path) -> None:
    root = _corpus_root(tmp_path)
    corpus = load_corpus(root)
    assert [d.id for d in corpus.documents] == ["plain"]
    assert corpus.scans[0].source_document == "plain"

    (root / "corpus.toml").write_text(CORPUS.replace('from = "plain"', 'from = "nope"'))
    with pytest.raises(CorpusError, match="unknown document"):
        load_corpus(root)
    (root / "corpus.toml").write_text(CORPUS.replace('id = "plain-scan"', 'id = "plain"'))
    with pytest.raises(CorpusError, match="unique"):
        load_corpus(root)
    (root / "sources" / "plain.md").unlink()
    (root / "corpus.toml").write_text(CORPUS)
    with pytest.raises(CorpusError, match="not found"):
        load_corpus(root)


def test_build_dataset_writes_pdfs_scans_and_manifest(tmp_path: Path) -> None:
    root = _corpus_root(tmp_path)
    manifest = build_dataset(root, FakeLatex())
    assert manifest.tex == "fake TeX 1.0"
    assert [e.id for e in manifest.documents] == ["plain", "plain-scan"]
    scan = manifest.documents[1]
    assert scan.scan is not None and scan.scan.dpi == 72
    assert scan.truth == "sources/plain.md"
    assert (root / "dataset" / "tex" / "plain.tex").is_file()
    assert load_manifest(root) == manifest
    assert verify_dataset(root, manifest) == []

    again = build_dataset(root, FakeLatex())
    assert again.sha256() == manifest.sha256()


def test_failed_build_leaves_the_dataset_alone(tmp_path: Path) -> None:
    root = _corpus_root(tmp_path)
    build_dataset(root, FakeLatex())
    before = (root / MANIFEST_FILE).read_bytes()
    with pytest.raises(BuildError):
        build_dataset(root, FakeLatex(fail=True))
    assert (root / MANIFEST_FILE).read_bytes() == before
    assert (root / "dataset" / "pdf" / "plain.pdf").is_file()


def test_verify_dataset_reports_changed_and_missing_files(tmp_path: Path) -> None:
    root = _corpus_root(tmp_path)
    manifest = build_dataset(root, FakeLatex())
    (root / "sources" / "plain.md").write_text("changed", encoding="utf-8")
    (root / "dataset" / "pdf" / "plain-scan.pdf").unlink()
    problems = verify_dataset(root, manifest)
    assert any("plain: ground truth" in p and "changed" in p for p in problems)
    assert any("plain-scan: PDF" in p and "missing" in p for p in problems)


def test_rasterize_is_deterministic_and_has_no_text() -> None:
    pdf = build_pdf([["Some text on the first page."], ["And on the second."]])
    first = rasterize(pdf, 72, 0.4)
    assert first == rasterize(pdf, 72, 0.4)
    assert b"20000101000000" in first
    document = pdfium.PdfDocument(first)
    try:
        assert len(document) == 2
        assert document[0].get_textpage().get_text_range().strip() == ""
    finally:
        document.close()


# --- metrics ---------------------------------------------------------------------------


def test_identical_output_scores_perfectly() -> None:
    truth = "\n".join(
        [
            "# Title",
            "",
            "Value 1921 and $a \\le b$.",
            "",
            "$$\\frac{1}{2}$$",
            "",
            "| A | B |",
            "|---|---|",
            "| 10 | 20 |",
            "",
            "```",
            "x = 1",
            "```",
        ]
    )
    scores = score(truth, truth, ApproxTokenizer())
    assert scores.text.recall == scores.text.precision == scores.text.order == 1.0
    assert scores.formulas.inline_exact == scores.formulas.display_exact == 1.0
    assert scores.numbers.recall == 1.0 and scores.numbers.spurious == 0
    assert scores.tables.found == scores.tables.same_shape == 1
    assert scores.tables.cell_recall == scores.tables.row_exact == 1.0
    assert scores.code.in_blocks == scores.code.anywhere == 1.0
    assert scores.headings.recall == 1.0
    assert scores.tokens is not None and scores.tokens.ratio == 1.0


def test_text_scores_count_words_and_order() -> None:
    scores = text_scores("one two three four", "three four one two extra")
    assert scores.recall == 1.0
    assert scores.precision == 0.8
    assert scores.order == 0.5
    assert text_scores("", "anything").recall is None


def test_formula_normalization_ignores_spacing_sizing_and_synonyms() -> None:
    assert formula_tokens(r"\left( \dfrac{a}{b} \right) \le c\,.") == formula_tokens(
        r"(\frac a b) \leq c"
    )
    scores = formula_scores("$$x^2 + y^2$$ and $a$", "$$x^2+y^3$$")
    assert scores.display == 1 and scores.inline == 1
    assert scores.display_exact == 0.0
    assert scores.display_similarity is not None and 0.5 < scores.display_similarity < 1
    assert scores.inline_similarity == 0.0


def test_number_scores_find_missing_and_spurious() -> None:
    scores = number_scores("In 1921 and 1950.", "In 1921 and 1951, 77.")
    assert scores.total == 2 and scores.found == 1 and scores.recall == 0.5
    assert scores.spurious == 2


def test_table_scores_match_cells_and_rows() -> None:
    truth = "| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
    output = "| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 5 |"
    scores = table_scores(truth, output)
    assert scores.found == 1 and scores.same_shape == 1
    assert scores.cell_recall == 0.8333
    assert scores.row_exact == 0.6667
    assert table_scores(truth, "no table").found == 0
    assert table_scores("no table", output).cell_recall is None


def test_code_and_heading_scores() -> None:
    truth = "## Setup\n\n```\nx = 1\ny  =  2\n```"
    output = "<h3>Setup</h3>\n\n```\nx = 1\n```\n\ny = 2"
    code = code_scores(truth, output)
    assert code.in_blocks == 0.5 and code.anywhere == 1.0
    assert heading_scores(truth, output).recall == 1.0


# --- runner and report -----------------------------------------------------------------

TRUTH = "# Lights\n\nHarbour lights are kept by volunteers since 1921.\n"


def _dataset_root(tmp_path: Path) -> Path:
    """A benchmark root with a built dataset, no TeX needed: one text PDF, one scan."""
    root = tmp_path / "bench"
    (root / "sources").mkdir(parents=True)
    (root / "dataset" / "pdf").mkdir(parents=True)
    (root / "sources" / "lights.md").write_text(TRUTH, encoding="utf-8")
    pdfs = {
        "lights": build_pdf([["# Lights", "Harbour lights are kept by volunteers since 1921."]]),
        "lights-scan": build_pdf([None]),
    }
    entries = []
    for doc_id, data in pdfs.items():
        pdf = root / "dataset" / "pdf" / f"{doc_id}.pdf"
        pdf.write_bytes(data)
        entries.append(
            DatasetEntry(
                id=doc_id,
                description="",
                categories=["scanned"] if "scan" in doc_id else ["text"],
                pdf=f"dataset/pdf/{doc_id}.pdf",
                truth="sources/lights.md",
                pages=1,
                pdf_sha256=sha256_file(pdf),
                truth_sha256=sha256_file(root / "sources" / "lights.md"),
            )
        )
    manifest = DatasetManifest(tex="fake TeX", documents=entries)
    (root / MANIFEST_FILE).write_text(manifest.model_dump_json(), encoding="utf-8")
    return root


@pytest.fixture
def manager(tmp_path: Path) -> EngineManager:
    return EngineManager(tmp_path / "data", specs=SPECS, cancel_grace=2.0)


def test_run_benchmark_scores_every_document(tmp_path: Path, manager: EngineManager) -> None:
    root = _dataset_root(tmp_path)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    run = run_benchmark(root, JobOptions(engine="fake", tokenizer="approx"), manager)

    assert [d.id for d in run.documents] == ["lights", "lights-scan"]
    text, scan = run.documents
    assert text.status is FileStatus.CONVERTED and text.scores is not None
    assert text.scores.text.recall == 1.0
    assert text.scores.tokens is not None and text.scores.tokens.tokenizer == "approx"
    assert text.convert_s is not None and text.seconds_per_page is not None
    assert text.engine_version and run.engine_version
    assert text.effective_engine_options is not None
    assert scan.categories == ["scanned"]
    assert run.dataset_sha256 == load_manifest(root).sha256()
    assert run.tex == "fake TeX"
    assert run.label == "fake balanced"
    # Nothing written into the benchmark root, no workspace left in the data directory.
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    assert not any((manager.data_dir / "outputs").glob("*"))


def test_run_benchmark_keeps_output_on_request(tmp_path: Path, manager: EngineManager) -> None:
    root = _dataset_root(tmp_path)
    keep = tmp_path / "kept"
    run = run_benchmark(
        root, JobOptions(engine="fake"), manager, documents=["lights"], keep_output=keep
    )
    assert [d.id for d in run.documents] == ["lights"]
    assert (keep / "lights.md").is_file()


def test_run_benchmark_refuses_changed_dataset_and_unknown_ids(
    tmp_path: Path, manager: EngineManager
) -> None:
    root = _dataset_root(tmp_path)
    with pytest.raises(CorpusError, match="unknown document"):
        run_benchmark(root, JobOptions(engine="fake"), manager, documents=["nope"])
    (root / "sources" / "lights.md").write_text("changed", encoding="utf-8")
    with pytest.raises(CorpusError, match="does not match"):
        run_benchmark(root, JobOptions(engine="fake"), manager)


def test_results_round_trip_and_report(tmp_path: Path, manager: EngineManager) -> None:
    root = _dataset_root(tmp_path)
    run = run_benchmark(root, JobOptions(engine="fake", tokenizer="approx"), manager)
    path = default_results_path(root, run)
    assert path.parent == root / "results" and path.name.endswith("-fake-balanced.json")
    path.parent.mkdir()
    path.write_text(run.model_dump_json(), encoding="utf-8")
    assert default_results_path(root, run).name.endswith("-fake-balanced-2.json")
    loaded = load_run(path)
    assert loaded == run

    other = loaded.model_copy(
        update={
            "run_id": "other",
            "options": {**loaded.options, "convert": {"profile": "fast"}},
        }
    )
    report = render_report([loaded, other])
    assert "| Run |" in report
    assert "fake balanced" in report and "fake fast" in report
    assert "## Category: scanned" in report and "## Category: text" in report
    assert "### Text recall" in report
    assert "estimates, not measured API usage" in report
    assert "different datasets" not in report


def test_report_warns_about_different_datasets_and_failures(
    tmp_path: Path, manager: EngineManager
) -> None:
    root = _dataset_root(tmp_path)
    run = run_benchmark(root, JobOptions(engine="fake"), manager)
    failed = run.documents[0].model_copy(
        update={"status": FileStatus.FAILED, "scores": None, "error": "convert: boom"}
    )
    other = run.model_copy(
        update={"dataset_sha256": "0" * 64, "documents": [failed, run.documents[1]]}
    )
    report = render_report([run, other])
    assert "different datasets" in report
    assert "`lights` failed (convert: boom)" in report
    # Means only over documents every run converted.
    assert "(1 of 2)" in report


def test_load_run_rejects_other_json(tmp_path: Path) -> None:
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"hello": 1}), encoding="utf-8")
    with pytest.raises(CorpusError, match="not a benchmark result"):
        load_run(path)
    assert BenchmarkRun.model_fields["schema_version"].default == 1
