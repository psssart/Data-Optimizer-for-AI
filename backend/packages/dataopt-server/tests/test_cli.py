from __future__ import annotations

import io
import json
import shutil
import sys
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path

import pytest

from dataopt.core.testing import (
    Cell,
    Chapter,
    PageSpec,
    Raw,
    Sheet,
    Slide,
    build_docx,
    build_epub,
    build_pdf,
    build_pptx,
    build_xlsx,
    openai_stub,
)
from dataopt.server.cli import EXIT_OK, EXIT_PROBLEMS, EXIT_USAGE, _page_ranges, main

TEXT = ["Some lecture text that is long enough to count as a text layer."]


@pytest.fixture
def university(tmp_path: Path) -> Path:
    root = tmp_path / "University"
    documents: dict[str, list[PageSpec]] = {
        "Lecture1.pdf": [TEXT],
        "Math/Calculus.pdf": [TEXT, TEXT],
        "Math/Algebra/Linear.pdf": [None, TEXT],
    }
    for rel, pages in documents.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_pdf(pages))
    return root


@pytest.fixture
def llm() -> Iterator[str]:
    """A local OpenAI-compatible server that drops a few words."""
    with openai_stub(lambda text: text.replace("long enough to ", "")) as url:
        yield url


def run(*argv: str, settings: Path) -> tuple[int, str]:
    out = io.StringIO()
    code = main(["--settings", str(settings), *argv], out=out)
    return code, out.getvalue()


def test_scan_prints_tree(university: Path, tmp_path: Path) -> None:
    code, output = run("scan", str(university), str(tmp_path / "out"), settings=tmp_path / "s.json")
    assert code == EXIT_OK
    assert "University/" in output
    assert "├── Lecture1.pdf" in output
    assert "└── Math/" in output
    assert "Linear.pdf" in output
    assert "3 files" in output
    assert not (tmp_path / "out").exists()


def test_scan_inspect_reports_text_layers(university: Path, tmp_path: Path) -> None:
    code, output = run(
        "scan", str(university), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_OK
    assert "2 pages, partial text, no text on pages 1" in output
    assert "Pages: 5; text layer: 2 full, 1 partial, 0 none; 0 could not be opened" in output


def test_scan_inspect_counts_slides_of_presentations(tmp_path: Path) -> None:
    root = tmp_path / "Talks"
    root.mkdir()
    deck = [Slide(title="Intro"), Slide(title="Spare", hidden=True), Slide()]
    (root / "talk.pptx").write_bytes(build_pptx(deck))
    code, output = run(
        "scan", str(root), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_OK
    assert "talk.pptx" in output
    assert "3 slides, partial text, no text on slides 3, hidden slides 2" in output


def test_scan_inspect_counts_sheets_of_workbooks(tmp_path: Path) -> None:
    root = tmp_path / "Budgets"
    root.mkdir()
    sheets = [
        Sheet("Plan", [["Total", Cell(formula="SUM(B1:B3)")]]),
        Sheet("Old", [["x"]], state="hidden"),
        Sheet("Empty", []),
    ]
    (root / "budget.xlsx").write_bytes(build_xlsx(sheets))
    code, output = run(
        "scan", str(root), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_OK
    assert "budget.xlsx" in output
    assert (
        "3 sheets, partial text, no text on sheets 3, hidden sheets 2, "
        "1 formula without a value" in output
    )


def test_scan_inspect_describes_books(tmp_path: Path) -> None:
    root = tmp_path / "Books"
    root.mkdir()
    chapters = [
        Chapter("<p>" + "Many words of a story. " * 12 + '</p><p hidden="">Gone</p>'),
        Chapter("", in_archive=False),
        Chapter('<p>Key</p><nav><a href="ch1.xhtml">Back</a></nav>', linear=False),
    ]
    (root / "novel.epub").write_bytes(build_epub(chapters))
    code, output = run(
        "scan", str(root), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_OK
    assert (
        "3 sections, partial text, no text on sections 2, unreadable sections 2, "
        "auxiliary sections 3, 4 characters of contents and page numbers left out, "
        "4 hidden characters left out" in output
    )


def test_scan_inspect_describes_documents_without_pages(tmp_path: Path) -> None:
    root = tmp_path / "Papers"
    root.mkdir()
    inserted = '<w:p><w:ins w:id="1" w:author="A"><w:r><w:t>new</w:t></w:r></w:ins></w:p>'
    (root / "draft.docx").write_bytes(build_docx(["Text", Raw(inserted)]))
    code, output = run(
        "scan", str(root), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_OK
    assert "draft.docx" in output
    assert "text, tracked changes)" in output


def test_scan_inspect_describes_web_pages(tmp_path: Path) -> None:
    root = tmp_path / "Pages"
    root.mkdir()
    html = "<nav>Menu</nav><p>caf\xe9</p><p hidden>no</p><script>run()</script>"
    (root / "page.html").write_bytes(html.encode("cp1252"))
    code, output = run(
        "scan", str(root), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_OK
    assert (
        "text, 4 characters of menus, sidebars, header and footer left out, "
        "2 hidden characters left out, encoding uncertain (read as cp1252), "
        "content may need a browser)" in output
    )


def test_scan_json_output(university: Path, tmp_path: Path) -> None:
    code, output = run(
        "scan",
        str(university),
        str(tmp_path / "out"),
        "--inspect",
        "--json",
        settings=tmp_path / "s.json",
    )
    assert code == EXIT_OK
    data = json.loads(output)
    outputs = [e["output_relative_path"] for e in data["manifest"]["entries"]]
    assert outputs == ["Lecture1.md", "Math/Algebra/Linear.md", "Math/Calculus.md"]
    assert data["inspections"]["Math/Algebra/Linear.pdf"]["text_layer"] == "partial"


def test_scan_reports_broken_pdf_with_exit_code(tmp_path: Path) -> None:
    root = tmp_path / "in"
    root.mkdir()
    (root / "broken.pdf").write_bytes(b"not a pdf")
    code, output = run(
        "scan", str(root), str(tmp_path / "out"), "--inspect", settings=tmp_path / "s.json"
    )
    assert code == EXIT_PROBLEMS
    assert "⚠ invalid" in output


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="needs case-sensitive FS")
def test_scan_reports_collisions_with_exit_code(tmp_path: Path) -> None:
    root = tmp_path / "in"
    root.mkdir()
    for name in ("a.pdf", "A.PDF"):
        (root / name).write_bytes(build_pdf([TEXT]))
    code, output = run("scan", str(root), str(tmp_path / "out"), settings=tmp_path / "s.json")
    assert code == EXIT_PROBLEMS
    assert "collides" in output


def test_unsafe_roots_are_a_usage_error(
    university: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = run("scan", str(university), str(university), settings=tmp_path / "s.json")
    assert code == EXIT_USAGE
    assert "must differ" in capsys.readouterr().err


def test_broken_settings_are_a_usage_error(
    university: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = tmp_path / "s.json"
    settings.write_text("{oops")
    code, _ = run("scan", str(university), str(tmp_path / "out"), settings=settings)
    assert code == EXIT_USAGE
    assert "not valid JSON" in capsys.readouterr().err


def test_settings_command(tmp_path: Path) -> None:
    code, output = run("settings", settings=tmp_path / "s.json")
    assert code == EXIT_OK
    assert '"schema_version": 3' in output


@pytest.mark.parametrize(
    "pages, expected",
    [([], ""), ([4], "4"), ([1, 2, 3, 7, 9, 10], "1-3, 7, 9-10")],
)
def test_page_ranges(pages: list[int], expected: str) -> None:
    assert _page_ranges(pages) == expected


# --- engines and convert ---------------------------------------------------------------


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data"
    monkeypatch.setenv("DATAOPT_DATA_DIR", str(path))
    return path


def test_engines_lists_fake(tmp_path: Path, data_dir: Path) -> None:
    code, output = run("engines", settings=tmp_path / "s.json")
    assert code == EXIT_OK
    assert f"fake {version('dataopt-engine-fake')}: available  [testing]" in output

    code, output = run("engines", "--json", settings=tmp_path / "s.json")
    statuses = json.loads(output)
    assert statuses[0]["id"] == "fake" and statuses[0]["state"] == "available"


def test_convert(university: Path, tmp_path: Path, data_dir: Path) -> None:
    out_dir = tmp_path / "University_MD"
    settings = tmp_path / "s.json"
    code, output = run(
        "convert", str(university), str(out_dir), "--engine", "fake", settings=settings
    )
    assert code == EXIT_OK, output
    assert "[1/3]" in output and "3 converted" in output and "Report: " in output
    assert (out_dir / "Math/Algebra/Linear.md").is_file()

    code, output = run(
        "convert", str(university), str(out_dir), "--engine", "fake", "--json", settings=settings
    )
    assert code == EXIT_OK
    assert json.loads(output)["summary"]["skipped"] == 3


def test_convert_options_and_failures(university: Path, tmp_path: Path, data_dir: Path) -> None:
    out_dir = str(tmp_path / "out")
    settings = tmp_path / "s.json"
    code, output = run(
        "convert",
        str(university),
        out_dir,
        "--engine",
        "fake",
        "--json",
        "--file",
        "Math/Calculus.pdf",
        "--pages",
        "2",
        "--option",
        "fail=true",
        settings=settings,
    )
    assert code == EXIT_PROBLEMS
    report = json.loads(output)
    assert [f["relative_path"] for f in report["files"]] == ["Math/Calculus.pdf"]
    assert report["files"][0]["error"]["code"] == "conversion_failed"
    assert report["options"]["convert"]["pages"] == {"first": 2, "last": 2}
    assert report["options"]["convert"]["engine_options"] == {"fail": True}


def test_convert_optimize(university: Path, tmp_path: Path, data_dir: Path) -> None:
    out_dir = tmp_path / "University_MD"
    code, output = run(
        "convert",
        str(university),
        str(out_dir),
        "--engine",
        "fake",
        "--file",
        "Lecture1.pdf",
        "--option",
        "untidy=true",
        "--optimize",
        "lossless",
        settings=tmp_path / "s.json",
    )
    assert code == EXIT_OK, output
    assert "optimized (lossless): 3 changes, verified" in output
    assert (out_dir / "Lecture1.md").read_text(encoding="utf-8") == TEXT[0] + "\n"


def test_convert_optimize_rules(tmp_path: Path, data_dir: Path) -> None:
    source = tmp_path / "Handouts"
    source.mkdir()
    body = ["Matrix text on the first page.", "Vector text on the second page.", "Rank text."]
    pages = [["Linear Algebra Handout", text, f"Page {p}"] for p, text in enumerate(body, 1)]
    (source / "Matrices.pdf").write_bytes(build_pdf(pages))
    out_dir = tmp_path / "Handouts_MD"
    code, output = run(
        "convert",
        str(source),
        str(out_dir),
        "--engine",
        "fake",
        "--optimize",
        "rules",
        settings=tmp_path / "s.json",
    )
    assert code == EXIT_OK, output
    assert "optimized (rules): 12 changes, verified" in output
    assert (out_dir / "Matrices.md").read_text(encoding="utf-8") == "\n\n".join(body) + "\n"


@pytest.mark.parametrize(
    "extra",
    [
        ["--engine", "no-such-engine"],
        ["--engine", "fake", "--file", "Nope.pdf"],
        ["--engine", "fake", "--option", "novalue"],
        ["--engine", "fake", "--pages", "x-y"],
        ["--engine", "fake", "--fallback", "fake", "--fallback", "fake"],
    ],
)
def test_convert_usage_errors(
    university: Path, tmp_path: Path, data_dir: Path, extra: list[str]
) -> None:
    code, _ = run(
        "convert", str(university), str(tmp_path / "out"), *extra, settings=tmp_path / "s.json"
    )
    assert code == EXIT_USAGE
    assert not (tmp_path / "out").exists()


def test_quality(university: Path, tmp_path: Path, data_dir: Path) -> None:
    from dataopt.core.workspace import workspace_for

    out_dir = tmp_path / "University_MD"
    settings = tmp_path / "s.json"
    code, _ = run("convert", str(university), str(out_dir), "--engine", "fake", settings=settings)
    assert code == EXIT_OK

    code, output = run("quality", str(out_dir), settings=settings)
    assert code == EXIT_OK, output
    assert output.startswith("# Quality report\n")
    assert "| Math/Algebra/Linear.pdf | unverifiable |" in output

    quality = workspace_for(data_dir, out_dir).raw_dir("Lecture1.pdf") / "quality.json"
    quality.unlink()
    code, output = run("quality", str(out_dir), "--json", settings=settings)
    report = json.loads(output)
    assert report["not_checked"] == 1 and report["files"][0]["status"] is None

    report_path = tmp_path / "report.json"
    code, output = run(
        "quality", str(out_dir), "--recheck", "outdated", "-o", str(report_path), settings=settings
    )
    assert code == EXIT_OK
    assert output == f"Report: {report_path}\n"
    assert quality.is_file()
    assert json.loads(report_path.read_text(encoding="utf-8"))["not_checked"] == 0

    # A failing file makes the exit code say so.
    stored = json.loads(quality.read_text(encoding="utf-8"))
    stored["status"] = stored["checks"][0]["status"] = "fail"
    quality.write_text(json.dumps(stored), encoding="utf-8")
    code, _ = run("quality", str(out_dir), settings=settings)
    assert code == EXIT_PROBLEMS

    code, _ = run("quality", str(tmp_path / "nope"), settings=settings)
    assert code == EXIT_USAGE
    code, _ = run("quality", str(out_dir), "-o", str(out_dir / "Lecture1.md"), settings=settings)
    assert code == EXIT_USAGE


# --- token estimates ---------------------------------------------------------------------


def test_tokenizers_list_and_errors(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from functools import partial

    from dataopt.core.tokens import TokenizerManager
    from dataopt.server import cli

    settings = tmp_path / "s.json"
    code, output = run("tokenizers", settings=settings)
    assert code == EXIT_OK
    assert "approx " in output and "available" in output
    assert "not downloaded (dataopt tokenizers download o200k_base)" in output
    assert "not usage measured by a provider's API" in output

    code, output = run("tokenizers", "--json", settings=settings)
    states = {s["id"]: s["state"] for s in json.loads(output)}
    assert states["approx"] == "available" and states["o200k_base"] == "not_downloaded"

    code, output = run("tokenizers", "remove", "o200k_base", settings=settings)
    assert code == EXIT_OK and "o200k_base was not downloaded." in output

    # A download whose bytes do not match the pinned hash stores nothing.
    monkeypatch.setattr(cli, "TokenizerManager", partial(TokenizerManager, fetch=lambda _: b"x"))
    code, _ = run("tokenizers", "download", "o200k_base", settings=settings)
    assert code == EXIT_PROBLEMS
    assert not (data_dir / "tokenizers" / "o200k_base.tiktoken").exists()


def test_convert_prints_tokens_and_tokens_command(
    university: Path, tmp_path: Path, data_dir: Path
) -> None:
    out_dir = tmp_path / "University_MD"
    settings = tmp_path / "s.json"
    code, output = run(
        "convert",
        str(university),
        str(out_dir),
        "--engine",
        "fake",
        "--option",
        "untidy=true",
        "--optimize",
        "lossless",
        "--tokenizer",
        "approx",
        settings=settings,
    )
    assert code == EXIT_OK, output
    assert "  tokens (approx, approximate): converted " in output
    assert " -> exported " in output and "; source text " in output

    code, output = run("tokens", str(out_dir), settings=settings)
    assert code == EXIT_OK, output
    assert output.startswith("# Token estimates\n")
    assert "| Math/Algebra/Linear.pdf |" in output
    assert "not usage measured by a provider's API" in output

    code, output = run("tokens", str(out_dir), "--json", settings=settings)
    report = json.loads(output)
    assert report["tokenizer"] == "approx" and report["not_counted"] == 0
    assert report["totals"]["files"] == 3 and report["totals"]["optimized_files"] == 3
    assert report["totals"]["saved"] == report["totals"]["raw"] - report["totals"]["exported"]

    target = tmp_path / "tokens.json"
    code, output = run("tokens", str(out_dir), "-o", str(target), settings=settings)
    assert code == EXIT_OK and output == f"Report: {target}\n"
    assert json.loads(target.read_text(encoding="utf-8"))["totals"]["files"] == 3

    code, _ = run("tokens", str(out_dir), "-o", str(tmp_path / "t.txt"), settings=settings)
    assert code == EXIT_USAGE
    code, _ = run("tokens", str(out_dir), "--tokenizer", "o200k_base", settings=settings)
    assert code == EXIT_USAGE
    code, _ = run("tokens", str(tmp_path / "nope"), settings=settings)
    assert code == EXIT_USAGE

    # The quality report carries the token section.
    code, output = run("quality", str(out_dir), settings=settings)
    assert "## Token estimates" in output


def test_convert_unknown_tokenizer_is_a_usage_error(
    university: Path, tmp_path: Path, data_dir: Path
) -> None:
    with pytest.raises(SystemExit) as exited:
        run(
            "convert",
            str(university),
            str(tmp_path / "out"),
            "--engine",
            "fake",
            "--tokenizer",
            "nope",
            settings=tmp_path / "s.json",
        )
    assert exited.value.code == EXIT_USAGE
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not installed")
def test_engine_install_prepare_uninstall(
    tmp_path: Path,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    settings = tmp_path / "s.json"
    code, output = run("engines", "install", "fake", "--skip-models", settings=settings)
    assert code == EXIT_OK, capsys.readouterr().err
    assert "Installed fake (" in output and "dataopt engines prepare fake" in output

    code, output = run("engines", settings=settings)
    assert "(managed)" in output and "models: not downloaded" in output

    code, output = run("engines", "prepare", "fake", settings=settings)
    assert code == EXIT_OK and "[3/3] model part 3" in output and "Models are ready." in output

    code, output = run("engines", "--json", settings=settings)
    install = json.loads(output)[0]["install"]
    assert install["models_prepared"] and "packages" not in install

    monkeypatch.setenv("DATAOPT_FAKE_PREPARE_FAIL", "1")
    code, _ = run("engines", "prepare", "fake", settings=settings)
    assert code == EXIT_PROBLEMS and "download failed" in capsys.readouterr().err
    monkeypatch.delenv("DATAOPT_FAKE_PREPARE_FAIL")

    # As if an older application had installed it from wheels that have changed since.
    monkeypatch.setattr(
        "dataopt.core.engines.manager.engine_fingerprint", lambda spec, environ: "new"
    )
    record_file = data_dir / "engines" / "fake" / "install.json"
    record = json.loads(record_file.read_text(encoding="utf-8"))
    record_file.write_text(
        json.dumps(
            {**record, "dataopt_version": "0.0.1", "source": "wheels", "fingerprint": "old"}
        ),
        encoding="utf-8",
    )
    code, output = run("engines", settings=settings)
    assert "fake: outdated" in output and "run: dataopt engines update fake" in output
    code, output = run("engines", "update", "fake", settings=settings)
    assert code == EXIT_OK, capsys.readouterr().err
    assert "installed by Data Optimizer 0.0.1" in output and "Updated fake (" in output
    assert "Models are ready." in output
    code, output = run("engines", settings=settings)
    assert "outdated" not in output

    code, output = run("engines", "uninstall", "fake", "--keep-models", settings=settings)
    assert code == EXIT_OK and output.startswith("Removed fake")
    assert (data_dir / "engines" / "fake" / "models" / "fake-model.txt").is_file()
    code, output = run("engines", "uninstall", "fake", settings=settings)
    assert code == EXIT_OK
    code, output = run("engines", "uninstall", "fake", settings=settings)
    assert "fake has no managed install." in output

    assert run("engines", "install", "nope", settings=settings)[0] == EXIT_USAGE


# --- AI-assisted optimization ----------------------------------------------------------


def test_ai_commands(university: Path, tmp_path: Path, data_dir: Path, llm: str) -> None:
    settings = tmp_path / "s.json"
    code, output = run("ai", "tasks", settings=settings)
    assert code == EXIT_OK and output.startswith("compress")
    code, output = run("ai", "providers", settings=settings)
    assert "No providers configured" in output

    out_dir = tmp_path / "out"
    assert (
        run("convert", str(university), str(out_dir), "--engine", "fake", settings=settings)[0] == 0
    )
    exported = (out_dir / "Lecture1.md").read_text(encoding="utf-8")
    target = (str(out_dir), "Lecture1.pdf")

    code, _ = run("ai", "run", *target, settings=settings)
    assert code == EXIT_USAGE  # no provider configured
    code, _ = run(
        "ai",
        "run",
        *target,
        "--base-url",
        "https://api.example.com/v1",
        "--model",
        "m",
        settings=settings,
    )
    assert code == EXIT_USAGE  # remote not allowed
    code, _ = run("ai", "show", *target, settings=settings)
    assert code == EXIT_USAGE  # nothing yet

    code, output = run(
        "ai",
        "run",
        *target,
        "--base-url",
        llm,
        "--model",
        "m",
        "--min-chars",
        "10",
        settings=settings,
    )
    assert code == EXIT_OK, output
    assert "1 rewritten" in output and "40 prompt, 10 completion" in output
    assert "not API usage" in output and "never exported automatically" in output
    assert (out_dir / "Lecture1.md").read_text(encoding="utf-8") == exported

    code, output = run("ai", "--json", "show", *target, settings=settings)
    shown = json.loads(output)
    assert code == EXIT_OK and "long enough to" not in shown["text"] and not shown["stale"]

    settings.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "ai": {
                    "providers": [{"id": "here", "base_url": llm, "model": "m"}],
                    "default_provider": "here",
                },
            }
        ),
        encoding="utf-8",
    )
    code, output = run("ai", "providers", settings=settings)
    assert "here (default)" in output and "[local]" in output and "usable" in output
    code, output = run("ai", "run", *target, "--min-chars", "10", settings=settings)
    assert code == EXIT_OK, output


# --- bench -------------------------------------------------------------------------------


def _bench_root(tmp_path: Path) -> Path:
    """A benchmark root with a built dataset of one text PDF (no TeX needed)."""
    from dataopt.core.bench.corpus import MANIFEST_FILE, DatasetEntry, DatasetManifest, sha256_file

    root = tmp_path / "bench"
    (root / "sources").mkdir(parents=True)
    (root / "dataset" / "pdf").mkdir(parents=True)
    truth = root / "sources" / "lights.md"
    truth.write_text("# Lights\n\nHarbour lights are kept since 1921.\n", encoding="utf-8")
    pdf = root / "dataset" / "pdf" / "lights.pdf"
    pdf.write_bytes(build_pdf([["# Lights", "Harbour lights are kept since 1921."]]))
    entry = DatasetEntry(
        id="lights",
        description="",
        categories=["text"],
        pdf="dataset/pdf/lights.pdf",
        truth="sources/lights.md",
        pages=1,
        pdf_sha256=sha256_file(pdf),
        truth_sha256=sha256_file(truth),
    )
    manifest = DatasetManifest(tex="fake TeX", documents=[entry])
    (root / MANIFEST_FILE).write_text(manifest.model_dump_json(), encoding="utf-8")
    return root


def test_bench_verify_run_and_report(
    tmp_path: Path, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _bench_root(tmp_path)
    settings = tmp_path / "s.json"
    code, output = run("bench", "verify", str(root), settings=settings)
    assert code == EXIT_OK and "1 documents match the manifest" in output

    results = tmp_path / "r.json"
    code, output = run(
        "bench", "run", str(root), "--engine", "fake", "--tokenizer", "approx",
        "-o", str(results), settings=settings,
    )  # fmt: skip
    assert code == EXIT_OK, output
    assert "Scored 1/1 documents" in output
    assert (
        json.loads(results.read_text(encoding="utf-8"))["documents"][0]["scores"]["text"]["recall"]
        == 1.0
    )
    assert not (root / "results").exists()

    code, output = run("bench", "report", str(results), str(results), settings=settings)
    assert code == EXIT_OK and output.startswith("# Benchmark report")
    report = tmp_path / "report.md"
    code, output = run("bench", "report", str(results), "-o", str(report), settings=settings)
    assert code == EXIT_OK and "## Per document" in report.read_text(encoding="utf-8")

    code, output = run(
        "bench", "run", str(root), "--engine", "fake", "--document", "nope", settings=settings
    )
    assert code == EXIT_USAGE and "unknown document" in capsys.readouterr().err

    (root / "sources" / "lights.md").write_text("changed", encoding="utf-8")
    code, output = run("bench", "verify", str(root), settings=settings)
    assert code == EXIT_PROBLEMS and "lights.md" in output
    code, output = run("bench", "verify", str(tmp_path / "missing"), settings=settings)
    assert code == EXIT_USAGE
