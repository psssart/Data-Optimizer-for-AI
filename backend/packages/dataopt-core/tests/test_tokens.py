"""Token analytics: tokenizers, per-file counts and their cache, folder totals."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.jobs import Job, JobFile, JobFileStatus, JobStatus, JobStore, summary_of
from dataopt.core.optimize import OptimizationMode
from dataopt.core.pipeline import FileResult, FileStatus, JobOptions, run_job
from dataopt.core.quality_report import export_report, render_markdown
from dataopt.core.results import ResultError
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.settings import Settings
from dataopt.core.testing import build_pdf
from dataopt.core.token_report import (
    file_tokens,
    folder_tokens,
    markdown_section,
    report_tokens,
)
from dataopt.core.token_report import render_markdown as render_tokens
from dataopt.core.tokens import (
    TOKENIZERS,
    TOKENS_JSON,
    ApproxTokenizer,
    TokenCounts,
    TokenizerError,
    TokenizerManager,
    TokenizerSpec,
    TokenizerState,
    TokenMethod,
    count_tokens,
)
from dataopt.core.tokens.tokenizers import parse_ranks
from dataopt.core.workspace import workspace_for
from dataopt.engine_sdk import ConvertOptions

TEXT = "Some lecture text that is long enough to count as a text layer."

# A byte-level vocabulary: every byte is one token (no merges).
BYTES_VOCAB = b"".join(base64.b64encode(bytes([b])) + b" %d\n" % b for b in range(256))
BYTES_SPEC = TokenizerSpec(
    id="bytes",
    name="Bytes",
    description="One token per byte.",
    method=TokenMethod.TOKENIZER,
    url="https://example.invalid/bytes.tiktoken",
    sha256=hashlib.sha256(BYTES_VOCAB).hexdigest(),
    pat_str=r"""\S+|\s+""",
    special_tokens={},
    license="test",
)
SPECS = {"approx": TOKENIZERS["approx"], "bytes": BYTES_SPEC}


class _Fetch:
    def __init__(self, data: bytes = BYTES_VOCAB) -> None:
        self.data = data
        self.urls: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.urls.append(url)
        return self.data


def _manager(tmp_path: Path, data: bytes = BYTES_VOCAB) -> tuple[TokenizerManager, _Fetch]:
    fetch = _Fetch(data)
    return TokenizerManager(tmp_path / "data", specs=SPECS, fetch=fetch), fetch


# --- tokenizers -------------------------------------------------------------------------


def test_approximation_counts_utf8_bytes() -> None:
    approx = ApproxTokenizer()
    assert approx.count("") == 0
    assert approx.count("abcd") == 1 and approx.count("abcde") == 2
    # Non-Latin scripts take more bytes, so they are not undercounted.
    assert approx.count("матем") == 3


def test_download_verifies_stores_and_counts(tmp_path: Path) -> None:
    manager, fetch = _manager(tmp_path)
    assert manager.status("bytes").state is TokenizerState.NOT_DOWNLOADED
    assert manager.status("approx").state is TokenizerState.AVAILABLE
    with pytest.raises(TokenizerError) as missing:
        manager.get("bytes")
    assert missing.value.code == "not_downloaded"
    assert "dataopt tokenizers download bytes" in str(missing.value)

    status = manager.download("bytes")
    assert status.state is TokenizerState.AVAILABLE and status.path is not None
    assert fetch.urls == [BYTES_SPEC.url]
    assert (manager.directory / "bytes.tiktoken").read_bytes() == BYTES_VOCAB
    assert manager.get("bytes").count("héllo") == 6  # é is two bytes

    assert manager.remove("bytes") and not manager.remove("bytes")
    assert manager.status("bytes").state is TokenizerState.NOT_DOWNLOADED
    assert not manager.remove("approx")


def test_download_rejects_wrong_hash_and_stores_nothing(tmp_path: Path) -> None:
    manager, _ = _manager(tmp_path, BYTES_VOCAB + b"\n")
    with pytest.raises(TokenizerError) as failed:
        manager.download("bytes")
    assert failed.value.code == "download_failed"
    assert not (manager.directory / "bytes.tiktoken").exists()


def test_download_errors_are_reported(tmp_path: Path) -> None:
    def broken(url: str) -> bytes:
        raise OSError("network is unreachable")

    manager = TokenizerManager(tmp_path, specs=SPECS, fetch=broken)
    with pytest.raises(TokenizerError) as failed:
        manager.download("bytes")
    assert failed.value.code == "download_failed" and "unreachable" in str(failed.value)


def test_tampered_vocabulary_is_broken(tmp_path: Path) -> None:
    manager, _ = _manager(tmp_path)
    manager.download("bytes")
    (manager.directory / "bytes.tiktoken").write_bytes(b"AA== 0\n")
    fresh = TokenizerManager(manager.data_dir, specs=SPECS)
    assert fresh.status("bytes").state is TokenizerState.BROKEN
    with pytest.raises(TokenizerError) as broken:
        fresh.get("bytes")
    assert broken.value.code == "broken"


def test_unknown_tokenizer(tmp_path: Path) -> None:
    manager, _ = _manager(tmp_path)
    with pytest.raises(TokenizerError) as unknown:
        manager.get("gpt-9")
    assert unknown.value.code == "unknown_tokenizer"


def test_parse_ranks_rejects_invalid_lines() -> None:
    assert parse_ranks(b"YQ== 0\n\nYg== 1\n") == {b"a": 0, b"b": 1}
    with pytest.raises(TokenizerError):
        parse_ranks(b"YQ== zero\n")


@pytest.mark.parametrize("name", ["o200k_base", "cl100k_base"])
def test_patterns_match_tiktoken(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Our specs build the same encodings as tiktoken's own (vocabulary aside)."""
    from tiktoken_ext import openai_public  # type: ignore[import-untyped]

    monkeypatch.setattr(openai_public, "load_tiktoken_bpe", lambda *a, **k: {})
    reference = getattr(openai_public, name)()
    assert TOKENIZERS[name].pat_str == reference["pat_str"]
    assert TOKENIZERS[name].special_tokens == reference["special_tokens"]


def test_every_vocabulary_has_its_size() -> None:
    """The size shown before a download; the pinned hash keeps it exact."""
    manager = TokenizerManager(Path("unused"))
    for status in manager.statuses():
        assert (status.size is not None) == status.downloadable, status.id


def test_settings_validate_tokenizer() -> None:
    assert Settings.model_validate({"tokens": {"tokenizer": "o200k_base"}}).tokens.tokenizer
    with pytest.raises(ValueError, match="unknown tokenizer"):
        Settings.model_validate({"tokens": {"tokenizer": "gpt-9"}})
    with pytest.raises(ValueError, match="unknown tokenizer"):
        JobOptions(engine="fake", tokenizer="gpt-9")


# --- counts of one file -----------------------------------------------------------------


def _raw_dir(tmp_path: Path, raw: str, pages: list[str] | None = None) -> Path:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(exist_ok=True)
    (raw_dir / "raw.md").write_text(raw, encoding="utf-8")
    if pages is not None:
        baseline = {"pages": [{"number": i, "text": t} for i, t in enumerate(pages, 1)]}
        (raw_dir / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    return raw_dir


class _Counting(ApproxTokenizer):
    def __init__(self) -> None:
        self.calls = 0

    def count(self, text: str) -> int:
        self.calls += 1
        return super().count(text)


def test_counts_are_cached_until_a_text_changes(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path, "x" * 40, ["y" * 20, "   ", "z" * 4])
    tokenizer = _Counting()
    counts = count_tokens(raw_dir, tokenizer)
    assert (counts.source, counts.raw, counts.optimized, counts.exported) == (8, 10, None, 10)
    assert (counts.source_pages, counts.source_pages_without_text) == (3, 1)
    assert (counts.saved, counts.reduction_percent) == (0, 0.0)
    assert counts.method is TokenMethod.APPROXIMATION
    assert tokenizer.calls == 2

    assert count_tokens(raw_dir, tokenizer) == counts
    assert tokenizer.calls == 2  # cached

    (raw_dir / "raw.md").write_text("x" * 80, encoding="utf-8")
    assert count_tokens(raw_dir, tokenizer).raw == 20
    assert tokenizer.calls == 4

    (raw_dir / TOKENS_JSON).write_text("{broken", encoding="utf-8")
    assert count_tokens(raw_dir, tokenizer).raw == 20  # a broken cache is ignored


def test_counts_without_baseline(tmp_path: Path) -> None:
    counts = count_tokens(_raw_dir(tmp_path, "text"), ApproxTokenizer())
    assert counts.source is None and counts.source_pages == 0 and counts.raw == 1


# --- pipeline, history and folder reports -----------------------------------------------


def _engines(data: Path) -> EngineManager:
    spec = EngineSpec("fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True)
    return EngineManager(data, specs={"fake": spec})


@pytest.fixture
def converted(tmp_path: Path) -> tuple[Path, Path]:
    """Output folder and app data directory of two untidy files, losslessly optimized."""
    source = tmp_path / "University"
    (source / "Math").mkdir(parents=True)
    (source / "Lecture1.pdf").write_bytes(build_pdf([[TEXT], [TEXT]]))
    (source / "Math" / "Calculus.pdf").write_bytes(build_pdf([[TEXT]]))
    output = tmp_path / "University_MD"
    data = tmp_path / "data"
    options = JobOptions(
        engine="fake",
        convert=ConvertOptions(engine_options={"untidy": True}),
        optimization=OptimizationMode.LOSSLESS,
    )
    report = run_job(scan_directory(source, output, ScanOptions()), options, _engines(data))
    assert report.summary.converted == 2
    return output, data


def test_pipeline_records_token_counts(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "a.pdf").write_bytes(build_pdf([[TEXT], [TEXT]]))
    output, data = tmp_path / "out", tmp_path / "data"
    options = JobOptions(
        engine="fake",
        convert=ConvertOptions(engine_options={"untidy": True}),
        optimization=OptimizationMode.LOSSLESS,
    )
    report = run_job(scan_directory(source, output, ScanOptions()), options, _engines(data))
    counts = report.files[0].tokens
    assert counts is not None and counts.tokenizer == "approx"
    assert counts.optimized is not None and counts.exported == counts.optimized
    assert counts.saved > 0 and counts.source is not None and counts.source_pages == 2
    assert counts.exported == ApproxTokenizer().count((output / "a.md").read_text(encoding="utf-8"))
    # Stored, so reports do not count again.
    raw_dir = workspace_for(data, output).raw_dir("a.pdf")
    assert count_tokens(raw_dir, _Counting()) == counts


def test_missing_tokenizer_warns_and_converts(tmp_path: Path) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "a.pdf").write_bytes(build_pdf([[TEXT]]))
    report = run_job(
        scan_directory(source, tmp_path / "out", ScanOptions()),
        JobOptions(engine="fake", tokenizer="o200k_base"),
        _engines(tmp_path / "data"),
    )
    result = report.files[0]
    assert result.status == "converted" and result.tokens is None
    assert [w.code for w in result.warnings] == ["tokens_not_counted"]
    assert "dataopt tokenizers download o200k_base" in result.warnings[0].message


def _result(path: str, tokens: TokenCounts | None) -> FileResult:
    return FileResult(
        relative_path=path,
        output_relative_path=path.replace(".pdf", ".md"),
        status=FileStatus.CONVERTED,
        page_count=1,
        duration_s=0.1,
        tokens=tokens,
    )


def _counts(tokenizer: str, raw: int, exported: int) -> TokenCounts:
    return TokenCounts(
        tokenizer=tokenizer,
        method=TokenMethod.APPROXIMATION if tokenizer == "approx" else TokenMethod.TOKENIZER,
        source=None,
        raw=raw,
        optimized=exported,
        exported=exported,
        saved=raw - exported,
        reduction_percent=0,
    )


def test_history_totals_tokens_per_tokenizer(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = Job(
        id="j1",
        status=JobStatus.COMPLETED,
        created_at=datetime.now(UTC),
        input_root=Path("/in"),
        output_root=Path("/out"),
        options=JobOptions(engine="fake"),
        summary=summary_of([]),
    )
    results = [
        _result("a.pdf", _counts("approx", 100, 80)),
        _result("b.pdf", _counts("approx", 50, 50)),
        _result("c.pdf", _counts("o200k_base", 40, 30)),
        _result("d.pdf", None),
    ]
    files = [
        JobFile(
            index=i,
            relative_path=r.relative_path,
            output_relative_path=r.output_relative_path,
            status=JobFileStatus.CONVERTED,
            result=r,
        )
        for i, r in enumerate(results)
    ]
    store.create(job, files)
    stats = store.stats()
    store.close()
    approx, o200k = stats.tokens
    assert (approx.tokenizer, approx.method, approx.files) == ("approx", "approximation", 2)
    assert (approx.raw, approx.exported, approx.saved, approx.reduction_percent) == (
        150, 130, 20, 13.3,
    )  # fmt: skip
    assert (o200k.tokenizer, o200k.method, o200k.files, o200k.saved) == (
        "o200k_base", "tokenizer", 1, 10,
    )  # fmt: skip


def test_history_tokens_count_each_output_once(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    now = datetime.now(UTC)
    for n, (job_id, exported) in enumerate([("old", 100), ("new", 60)]):
        result = _result("a.pdf", _counts("approx", 100, exported))
        job = Job(
            id=job_id,
            status=JobStatus.COMPLETED,
            created_at=now + timedelta(seconds=n),
            input_root=Path("/in"),
            output_root=Path("/out"),
            options=JobOptions(engine="fake"),
            summary=summary_of([]),
        )
        file = JobFile(
            index=0,
            relative_path=result.relative_path,
            output_relative_path=result.output_relative_path,
            status=JobFileStatus.CONVERTED,
            result=result,
        )
        store.create(job, [file])
    stats = store.stats()
    store.close()
    (approx,) = stats.tokens
    assert (approx.files, approx.raw, approx.exported, approx.saved) == (1, 100, 60, 40)
    assert stats.converted == 2  # conversions are still counted per job


def test_folder_tokens(converted: tuple[Path, Path], tmp_path: Path) -> None:
    output, data = converted
    tokenizers = TokenizerManager(data)
    report = folder_tokens(data, output, tokenizers, "approx")
    assert [f.relative_path for f in report.files] == ["Lecture1.pdf", "Math/Calculus.pdf"]
    assert report.not_counted == 0 and report.method is TokenMethod.APPROXIMATION
    t = report.totals
    counts = [f.counts for f in report.files if f.counts]
    assert (t.files, t.source_files, t.optimized_files) == (2, 2, 2)
    assert t.raw == sum(c.raw for c in counts) and t.saved == t.raw - t.exported > 0
    assert "not usage measured by a provider's API" in report.note

    single = file_tokens(data, output, "Math/Calculus.pdf", tokenizers, "approx")
    assert single == report.files[1].counts

    with pytest.raises(ResultError):
        file_tokens(data, output, "missing.pdf", tokenizers, "approx")
    with pytest.raises(ResultError):
        folder_tokens(data, tmp_path / "nowhere", tokenizers, "approx")
    with pytest.raises(TokenizerError) as missing:
        folder_tokens(data, output, tokenizers, "o200k_base")
    assert missing.value.code == "not_downloaded"

    # A report falls back to the approximation and names it.
    assert report_tokens(data, output, tokenizers, "o200k_base").tokenizer == "approx"

    text = render_tokens(report)
    assert text.startswith("# Token estimates\n")
    assert "| Math/Calculus.pdf |" in text and "Saved by optimization" in text
    assert markdown_section(report)[0] == "## Token estimates"


def test_unreadable_file_is_listed_not_counted(converted: tuple[Path, Path]) -> None:
    output, data = converted
    (workspace_for(data, output).raw_dir("Lecture1.pdf") / "raw.md").unlink()
    report = folder_tokens(data, output, TokenizerManager(data), "approx")
    assert report.not_counted == 1 and report.totals.files == 1
    assert report.files[0].counts is None and report.files[0].error
    assert "| Lecture1.pdf | — | — | — | not counted |" in render_tokens(report)


def test_quality_report_exports_tokens(converted: tuple[Path, Path], tmp_path: Path) -> None:
    output, data = converted
    tokens = folder_tokens(data, output, TokenizerManager(data), "approx")
    assert "## Token estimates" not in render_markdown(data, output)
    assert "## Token estimates" in render_markdown(data, output, tokens)

    path = export_report(data, output, tmp_path / "report.json", tokens)
    exported = json.loads(path.read_text(encoding="utf-8"))
    assert exported["tokens"]["totals"]["raw"] == tokens.totals.raw
