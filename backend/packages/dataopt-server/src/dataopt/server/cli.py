"""``dataopt`` command-line interface.

Exit codes: 0 = success, 1 = completed but problems were found, 2 = invalid usage
or configuration.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from typing import Any, TextIO

from pydantic import ValidationError

from dataopt.core.ai import TASKS, AIResult
from dataopt.core.engines import (
    TORCH_BACKENDS,
    EngineInstaller,
    EngineManager,
    EngineState,
    EngineStatus,
    InstallCancelled,
    InstallError,
    InstallLocked,
    InstallRecord,
    UnknownEngineError,
    UvNotFound,
    read_record,
)
from dataopt.core.formats import FORMATS, UnitTotals, format_of, inspect_document
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import (
    BookInfo,
    DocumentProperties,
    HtmlInfo,
    InspectionStatus,
    TextLayer,
)
from dataopt.core.manifest import EntryIssue, Manifest, ManifestEntry, UnknownEntriesError
from dataopt.core.optimize import OptimizationMode, VerificationStatus
from dataopt.core.pipeline import (
    EngineSelectionError,
    ExistingOutput,
    FileFinished,
    FileProgress,
    FileStarted,
    FileStatus,
    JobEvent,
    JobFinished,
    JobOptions,
    run_job,
)
from dataopt.core.qa import CheckStatus
from dataopt.core.scanner import ScanConfigError, scan_directory
from dataopt.core.settings import (
    Settings,
    SettingsError,
    default_data_dir,
    default_settings_path,
    load_settings,
)
from dataopt.core.tokens import (
    TOKENIZERS,
    TokenCounts,
    TokenizerError,
    TokenizerManager,
    TokenizerState,
    TokenMethod,
)
from dataopt.engine_sdk import (
    ConversionProfile,
    ConvertOptions,
    ImageMode,
    LogLevel,
    OcrMode,
    PageRange,
)

EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

_ISSUE_TEXT = {
    EntryIssue.OUTPUT_COLLISION: "output name collides with another file (case-insensitive)",
}
_TEXT_LAYER_TEXT = {
    TextLayer.FULL: "text",
    TextLayer.PARTIAL: "partial text",
    TextLayer.NONE: "no text layer (needs OCR)",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dataopt", description="Convert and optimize documents for LLMs."
    )
    parser.add_argument(
        "--settings", type=Path, help="settings file (default: the user config directory)"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser(
        "scan", help="list the PDFs in a directory and where their Markdown will be written"
    )
    scan.add_argument("input", type=Path, help="input directory")
    scan.add_argument("output", type=Path, help="output directory (not created by scan)")
    scan.add_argument(
        "--inspect", action="store_true", help="also read page counts and text layers"
    )
    scan.add_argument("--json", action="store_true", help="machine-readable output")
    scan.add_argument(
        "--follow-symlinks", action="store_true", help="descend into symlinked files and folders"
    )
    scan.add_argument(
        "--include-hidden", action="store_true", help="also scan hidden files and folders"
    )

    quality = commands.add_parser(
        "quality",
        help="report the quality checks of a converted output folder (Markdown by default)",
    )
    quality.add_argument("output", type=Path, help="output directory of a conversion")
    quality.add_argument(
        "--recheck",
        choices=["outdated", "all"],
        help="check again first: files never checked or checked by an older version, or all",
    )
    quality.add_argument("--json", action="store_true", help="machine-readable output")
    quality.add_argument(
        "-o", "--report", type=Path, help="write the report to a .md or .json file instead"
    )

    tokens = commands.add_parser(
        "tokens",
        help="estimate the tokens of a converted output folder (estimates, not API usage)",
    )
    tokens.add_argument("output", type=Path, help="output directory of a conversion")
    tokens.add_argument(
        "--tokenizer",
        choices=list(TOKENIZERS),
        help="tokenizer (default: the one in the settings)",
    )
    tokens.add_argument("--json", action="store_true", help="machine-readable output")
    tokens.add_argument(
        "-o", "--report", type=Path, help="write the estimates to a .md or .json file instead"
    )

    tokenizers = commands.add_parser(
        "tokenizers", help="list tokenizers for token estimates, or download and remove them"
    )
    tokenizers.add_argument("--json", action="store_true", help="machine-readable output")
    tokenizer_commands = tokenizers.add_subparsers(dest="tokenizers_command", metavar="ACTION")
    download = tokenizer_commands.add_parser(
        "download", help="download a tokenizer's vocabulary and verify its SHA-256"
    )
    download.add_argument("tokenizer", choices=list(TOKENIZERS))
    remove = tokenizer_commands.add_parser("remove", help="delete a downloaded vocabulary")
    remove.add_argument("tokenizer", choices=list(TOKENIZERS))

    ai = commands.add_parser(
        "ai",
        help="AI-assisted optimization through a language model (optional; results are "
        "stored apart and never exported)",
    )
    ai.add_argument("--json", action="store_true", help="machine-readable output")
    ai_commands = ai.add_subparsers(dest="ai_command", metavar="ACTION", required=True)
    ai_commands.add_parser("tasks", help="list AI tasks")
    ai_commands.add_parser("providers", help="list configured language-model providers")
    ai_run = ai_commands.add_parser(
        "run", help="run a task on one converted file (sends its prose to the provider)"
    )
    ai_show = ai_commands.add_parser("show", help="show the stored result of a task")
    for sub in (ai_run, ai_show):
        sub.add_argument("output", type=Path, help="output directory of a conversion")
        sub.add_argument("file", help="the PDF's path relative to the input folder")
        sub.add_argument("--task", choices=list(TASKS), default="compress")
    ai_run.add_argument("--provider", help="configured provider id (default: the default one)")
    ai_run.add_argument("--base-url", help="use this OpenAI-compatible server instead")
    ai_run.add_argument("--model", help="model name, with --base-url")
    ai_run.add_argument("--api-key-env", help="environment variable holding the API key")
    ai_run.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow a --base-url that is not on this machine (the text is sent there)",
    )
    ai_run.add_argument(
        "--min-chars", type=int, default=200, help="send only paragraphs at least this long"
    )
    ai_run.add_argument(
        "--check-meaning",
        action="store_true",
        help="also ask the model whether each rewrite kept the meaning (a second request per "
        "paragraph); rewrites it finds changed, or cannot judge, are rejected",
    )

    commands.add_parser("settings", help="show the settings file location and values")

    engines = commands.add_parser(
        "engines", help="list conversion engines and their status, or install and remove them"
    )
    engines.add_argument("--json", action="store_true", help="machine-readable output")
    engine_commands = engines.add_subparsers(dest="engines_command", metavar="ACTION")
    install = engine_commands.add_parser(
        "install", help="create the engine's own Python environment and download its models"
    )
    install.add_argument("engine", help="engine id")
    install.add_argument(
        "--torch-backend",
        choices=TORCH_BACKENDS,
        default="auto",
        help="PyTorch build: auto detects the GPU driver; cpu skips CUDA (default: auto)",
    )
    install.add_argument("--skip-models", action="store_true", help="do not download models now")
    prepare = engine_commands.add_parser("prepare", help="download or verify the engine's models")
    prepare.add_argument("engine", help="engine id")
    update = engine_commands.add_parser(
        "update",
        help="install the engine again for this version of Data Optimizer, as it was set up",
    )
    update.add_argument("engine", help="engine id")
    uninstall = engine_commands.add_parser(
        "uninstall", help="remove the engine's environment (and its models)"
    )
    uninstall.add_argument("engine", help="engine id")
    uninstall.add_argument(
        "--keep-models", action="store_true", help="keep downloaded models for a reinstall"
    )

    convert = commands.add_parser(
        "convert", help="convert the PDFs in a directory to Markdown, mirroring the tree"
    )
    convert.add_argument("input", type=Path, help="input directory (never modified)")
    convert.add_argument("output", type=Path, help="output directory (created if missing)")
    convert.add_argument("--engine", required=True, help="engine id (see `dataopt engines`)")
    convert.add_argument(
        "--fallback",
        action="append",
        default=[],
        metavar="ENGINE",
        help="engine to try when the main one fails on a file; repeatable, every use is reported",
    )
    convert.add_argument(
        "--profile",
        choices=[p.value for p in ConversionProfile],
        default=ConversionProfile.BALANCED.value,
    )
    convert.add_argument("--ocr", choices=[m.value for m in OcrMode], default=OcrMode.AUTO.value)
    convert.add_argument(
        "--images",
        choices=[m.value for m in ImageMode],
        default=ImageMode.FILES.value,
        help="pictures as linked files, as <!-- image --> placeholders, or left out",
    )
    convert.add_argument("--device", default="auto", help="auto, cpu, cuda or mps")
    convert.add_argument("--pages", help="page range, e.g. 1-5, 3- or 7")
    convert.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="engine-specific option; VALUE is parsed as JSON, else taken as text; repeatable",
    )
    convert.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="PATH",
        help="convert only this file (path relative to the input directory); repeatable",
    )
    convert.add_argument(
        "--overwrite",
        action="store_true",
        help="replace existing Markdown files (default: skip them)",
    )
    convert.add_argument(
        "--optimize",
        choices=[m.value for m in OptimizationMode],
        default=OptimizationMode.NONE.value,
        help="optimization mode for the exported Markdown; the raw output is always kept "
        "(lossless: whitespace and heading formatting only, verified)",
    )
    convert.add_argument(
        "--tokenizer",
        choices=list(TOKENIZERS),
        help="tokenizer for the token estimates (default: the one in the settings)",
    )
    convert.add_argument("--json", action="store_true", help="print the job report as JSON")
    convert.add_argument("--follow-symlinks", action="store_true")
    convert.add_argument("--include-hidden", action="store_true")

    bench = commands.add_parser(
        "bench", help="reproducible benchmark: build the dataset, run engines, compare results"
    )
    bench_commands = bench.add_subparsers(dest="bench_command", metavar="ACTION", required=True)
    bench_build = bench_commands.add_parser(
        "build", help="generate the LaTeX and build the PDFs, scans and manifest (needs TeX)"
    )
    bench_build.add_argument("root", type=Path, help="benchmark root (contains corpus.toml)")
    latex = bench_build.add_mutually_exclusive_group()
    latex.add_argument("--latex", default="pdflatex", help="pdflatex command (default: pdflatex)")
    latex.add_argument(
        "--docker", metavar="IMAGE", help="run pdflatex in this Docker image (see Dockerfile)"
    )
    bench_verify = bench_commands.add_parser(
        "verify", help="check that the PDFs and ground truth match the dataset manifest"
    )
    bench_verify.add_argument("root", type=Path, help="benchmark root")
    bench_run = bench_commands.add_parser(
        "run", help="convert the dataset with one engine and score it against the ground truth"
    )
    bench_run.add_argument("root", type=Path, help="benchmark root")
    bench_run.add_argument("--engine", required=True, help="engine id (see `dataopt engines`)")
    bench_run.add_argument(
        "--profile",
        choices=[p.value for p in ConversionProfile],
        default=ConversionProfile.BALANCED.value,
    )
    bench_run.add_argument("--ocr", choices=[m.value for m in OcrMode], default=OcrMode.AUTO.value)
    bench_run.add_argument(
        "--images",
        choices=[m.value for m in ImageMode],
        default=ImageMode.FILES.value,
        help="pictures as linked files, as <!-- image --> placeholders, or left out",
    )
    bench_run.add_argument("--device", default="auto", help="auto, cpu, cuda or mps")
    bench_run.add_argument(
        "--option",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="engine-specific option; VALUE is parsed as JSON, else taken as text; repeatable",
    )
    bench_run.add_argument(
        "--optimize",
        choices=[m.value for m in OptimizationMode],
        default=OptimizationMode.NONE.value,
        help="score the Markdown after this optimization mode",
    )
    bench_run.add_argument(
        "--tokenizer",
        choices=list(TOKENIZERS),
        help="tokenizer for the token ratios (default: the one in the settings)",
    )
    bench_run.add_argument(
        "--document",
        action="append",
        default=[],
        metavar="ID",
        help="run only this document of the dataset; repeatable",
    )
    bench_run.add_argument(
        "-o",
        "--results",
        type=Path,
        help="results file (default: <root>/results/<date>-<engine>-<profile>.json)",
    )
    bench_run.add_argument(
        "--keep-output", type=Path, metavar="DIR", help="keep the converted Markdown in DIR"
    )
    bench_run.set_defaults(fallback=[], pages=None, overwrite=True)
    bench_report = bench_commands.add_parser(
        "report", help="compare benchmark results as Markdown tables (no overall score)"
    )
    bench_report.add_argument("results", type=Path, nargs="+", help="results files (JSON)")
    bench_report.add_argument("-o", "--output", type=Path, help="write to a file instead")

    serve = commands.add_parser(
        "serve",
        help="run the local API server (token is read from the DATAOPT_TOKEN env variable)",
    )
    serve.add_argument("--host", default="127.0.0.1", help="loopback address to bind")
    serve.add_argument("--port", type=int, default=0, help="port (0 = pick a free port)")
    serve.add_argument(
        "--exit-on-stdin-close",
        action="store_true",
        help="shut down when stdin closes (used when started by the desktop app)",
    )
    serve.add_argument("--log-level", default="warning")

    openapi = commands.add_parser("openapi", help="print the API's OpenAPI schema as JSON")
    openapi.add_argument("-o", "--output", type=Path, help="write to a file instead of stdout")
    return parser


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "openapi":
        return _cmd_openapi(args, out)

    try:
        settings = load_settings(args.settings)
    except SettingsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    if args.command == "settings":
        return _cmd_settings(args, settings, out)
    if args.command == "engines":
        return _cmd_engines(args, out)
    if args.command == "convert":
        return _cmd_convert(args, settings, out)
    if args.command == "quality":
        return _cmd_quality(args, settings, out)
    if args.command == "tokens":
        return _cmd_tokens(args, settings, out)
    if args.command == "tokenizers":
        return _cmd_tokenizers(args, out)
    if args.command == "ai":
        return _cmd_ai(args, settings, out)
    if args.command == "bench":
        return _cmd_bench(args, settings, out)
    return _cmd_scan(args, settings, out)


def _cmd_bench(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    from dataopt.core.bench.build import BuildError, Latex, build_dataset
    from dataopt.core.bench.corpus import CorpusError, load_manifest, verify_dataset
    from dataopt.core.bench.report import render_report
    from dataopt.core.bench.runner import load_run

    try:
        if args.bench_command == "build":
            latex = Latex(args.latex, docker_image=args.docker)
            manifest = build_dataset(args.root, latex, log=lambda m: print(m, file=out))
            print(
                f"Built {len(manifest.documents)} documents, dataset {manifest.sha256()[:12]}.",
                file=out,
            )
            return EXIT_OK
        if args.bench_command == "verify":
            manifest = load_manifest(args.root)
            problems = verify_dataset(args.root, manifest)
            for problem in problems:
                print(problem, file=out)
            if problems:
                return EXIT_PROBLEMS
            print(
                f"{len(manifest.documents)} documents match the manifest, "
                f"dataset {manifest.sha256()[:12]}.",
                file=out,
            )
            return EXIT_OK
        if args.bench_command == "report":
            text = render_report([load_run(path) for path in args.results])
            if args.output:
                atomic_write_text(args.output, text)
                print(f"Wrote {args.output}", file=out)
            else:
                out.write(text)
            return EXIT_OK
        return _cmd_bench_run(args, settings, out)
    except (CorpusError, BuildError, _UsageError, ScanConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


def _cmd_bench_run(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    from dataopt.core.bench.runner import default_results_path, run_benchmark

    options = _job_options(args, settings)
    cancel = threading.Event()
    try:
        with _cancel_on_interrupt(cancel):
            run = run_benchmark(
                args.root,
                options,
                EngineManager(default_data_dir()),
                documents=args.document or None,
                keep_output=args.keep_output,
                cancel=cancel,
                on_event=_ProgressPrinter(out),
            )
    except (EngineSelectionError, UnknownEngineError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    path = args.results or default_results_path(args.root, run)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, run.model_dump_json(indent=2) + "\n")
    converted = sum(d.scores is not None for d in run.documents)
    print(f"Scored {converted}/{len(run.documents)} documents: {path}", file=out)
    return EXIT_OK if converted == len(run.documents) and not run.cancelled else EXIT_PROBLEMS


def _cmd_serve(args: argparse.Namespace) -> int:
    from dataopt.server.serve import ServeError, run_server

    try:
        run_server(
            host=args.host,
            port=args.port,
            settings_path=args.settings,
            exit_on_stdin_close=args.exit_on_stdin_close,
            log_level=args.log_level,
        )
    except ServeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    return EXIT_OK


def _cmd_openapi(args: argparse.Namespace, out: TextIO) -> int:
    from dataopt.server.api import ServerConfig, create_app

    # The schema does not depend on the token; a placeholder is enough.
    schema = create_app(ServerConfig(token="x" * 32)).openapi()
    text = json.dumps(schema, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        out.write(text)
    return EXIT_OK


def _cmd_settings(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    print(f"Settings file: {args.settings or default_settings_path()}", file=out)
    print(f"Data directory: {default_data_dir()}", file=out)
    print(settings.model_dump_json(indent=2), file=out)
    return EXIT_OK


def _scan(args: argparse.Namespace, settings: Settings) -> Manifest:
    options = settings.scan
    overrides: dict[str, Any] = {}
    if args.follow_symlinks:
        overrides["follow_symlinks"] = True
    if args.include_hidden:
        overrides["skip_hidden"] = False
    if overrides:
        options = options.model_copy(update=overrides)
    return scan_directory(args.input, args.output, options)


def _cmd_scan(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    try:
        manifest = _scan(args, settings)
    except ScanConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    inspections: dict[str, DocumentProperties] = {}
    if args.inspect:
        for entry in manifest.entries:
            result = inspect_document(
                entry.source_path,
                extract_text=False,
                min_chars_per_page=settings.inspection.min_chars_per_page,
            )
            inspections[entry.relative_path] = result.properties

    if args.json:
        _print_json(manifest, inspections, out)
    else:
        _print_report(manifest, inspections, out)

    failed = any(p.status is not InspectionStatus.OK for p in inspections.values())
    return EXIT_PROBLEMS if manifest.has_issues or failed else EXIT_OK


def _print_json(
    manifest: Manifest, inspections: dict[str, DocumentProperties], out: TextIO
) -> None:
    payload = {
        "manifest": manifest.model_dump(mode="json"),
        "inspections": {k: v.model_dump(mode="json") for k, v in inspections.items()},
    }
    json.dump(payload, out, indent=2)
    out.write("\n")


# --- human-readable report -------------------------------------------------------------

_Tree = dict[str, "_Tree | ManifestEntry"]


def _build_tree(entries: list[ManifestEntry]) -> _Tree:
    root: _Tree = {}
    for entry in entries:
        *dirs, name = entry.relative_path.split("/")
        node = root
        for part in dirs:
            child = node.setdefault(part + "/", {})
            assert isinstance(child, dict)
            node = child
        node[name] = entry
    return root


def _render_tree(
    node: _Tree,
    inspections: dict[str, DocumentProperties],
    out: TextIO,
    prefix: str = "",
) -> None:
    items = sorted(node.items(), key=lambda kv: kv[0].casefold())
    for index, (name, child) in enumerate(items):
        last = index == len(items) - 1
        branch = "└── " if last else "├── "
        if isinstance(child, dict):
            print(f"{prefix}{branch}{name}", file=out)
            _render_tree(child, inspections, out, prefix + ("    " if last else "│   "))
        else:
            notes = [_human_size(child.size_bytes)]
            props = inspections.get(child.relative_path)
            if props is not None:
                notes.append(_describe_properties(props))
            if child.issues:
                notes.append("⚠ " + ", ".join(_ISSUE_TEXT[i] for i in sorted(child.issues)))
            print(f"{prefix}{branch}{name}  ({'; '.join(notes)})", file=out)


def _describe_properties(props: DocumentProperties) -> str:
    if props.status is not InspectionStatus.OK:
        return f"⚠ {props.status.value.replace('_', ' ')}"
    fmt = FORMATS.get(props.format or "")
    if fmt is not None and not fmt.unit.numbered:
        text = "text" if props.text_layer is TextLayer.FULL else "no text"
        if props.tracked_changes:
            text += ", tracked changes"
        return text + (_describe_html(props.html) if props.html else "")
    unit = fmt.unit.value if fmt else "page"
    pages = f"{props.page_count} {unit}{'s' if props.page_count != 1 else ''}"
    layer = _TEXT_LAYER_TEXT[props.text_layer] if props.text_layer else "empty"
    if props.text_layer is TextLayer.PARTIAL:
        layer += f", no text on {unit}s {_page_ranges(props.pages_without_text)}"
    hidden = [p.number for p in props.pages if p.hidden]
    if hidden:
        layer += f", hidden {unit}s {_page_ranges(hidden)}"
    formulas = sum(p.sheet.formulas_without_value for p in props.pages if p.sheet)
    if formulas:
        layer += f", {formulas} formula{'s' if formulas != 1 else ''} without a value"
    return f"{pages}, {layer}" + (_describe_book(props.book) if props.book else "")


def _describe_html(page: HtmlInfo) -> str:
    notes = []
    if around := sum(page.left_out_chars.values()):
        notes.append(f"{around:,} characters of menus, sidebars, header and footer left out")
    if page.hidden_chars:
        notes.append(f"{page.hidden_chars:,} hidden characters left out")
    if not page.encoding_certain:
        notes.append(f"encoding uncertain (read as {page.encoding})")
    if page.script_built:
        notes.append("content may need a browser")
    return "".join(f", {note}" for note in notes)


def _describe_book(book: BookInfo) -> str:
    notes = []
    if book.unreadable:
        notes.append(f"unreadable sections {_page_ranges([s.number for s in book.unreadable])}")
    if book.auxiliary:
        notes.append(f"auxiliary sections {_page_ranges(book.auxiliary)}")
    if around := sum(book.left_out_chars.values()):
        notes.append(f"{around:,} characters of contents and page numbers left out")
    if book.hidden_chars:
        notes.append(f"{book.hidden_chars:,} hidden characters left out")
    if book.encoding_uncertain:
        notes.append(f"encoding uncertain in sections {_page_ranges(book.encoding_uncertain)}")
    if book.picture_book:
        notes.append("pages may be pictures")
    return "".join(f", {note}" for note in notes)


def _print_report(
    manifest: Manifest, inspections: dict[str, DocumentProperties], out: TextIO
) -> None:
    print(f"Input:  {manifest.input_root}", file=out)
    print(f"Output: {manifest.output_root}", file=out)
    print(file=out)
    print(f"{manifest.input_root.name}/", file=out)
    _render_tree(_build_tree(manifest.entries), inspections, out)
    print(file=out)

    total = sum(e.size_bytes for e in manifest.entries)
    files = f"{manifest.file_count} file{'s' if manifest.file_count != 1 else ''}"
    print(f"{files}, {_human_size(total)}", file=out)

    if inspections:
        ok = [p for p in inspections.values() if p.status is InspectionStatus.OK]
        layers = {layer: sum(p.text_layer is layer for p in ok) for layer in TextLayer}
        print(
            f"Pages: {sum(p.page_count for p in ok)}; text layer: "
            f"{layers[TextLayer.FULL]} full, {layers[TextLayer.PARTIAL]} partial, "
            f"{layers[TextLayer.NONE]} none; "
            f"{len(inspections) - len(ok)} could not be opened",
            file=out,
        )

    collisions = [e for e in manifest.entries if e.issues]
    if collisions:
        print(f"\n{len(collisions)} file(s) need attention before conversion.", file=out)
    if manifest.skipped:
        print(f"\nSkipped ({len(manifest.skipped)}):", file=out)
        for skipped in manifest.skipped:
            detail = f": {skipped.detail}" if skipped.detail else ""
            print(f"  - {skipped.path} [{skipped.reason.value}]{detail}", file=out)


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def _page_ranges(pages: list[int]) -> str:
    """[1, 2, 3, 7, 9, 10] -> '1-3, 7, 9-10'."""
    ranges: list[str] = []
    start = prev = None
    for page in [*pages, None]:
        if page is not None and prev is not None and page == prev + 1:
            prev = page
            continue
        if start is not None:
            ranges.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = page
    return ", ".join(ranges)


# --- engines --------------------------------------------------------------------------

_STATE_TEXT = {
    EngineState.AVAILABLE: "available",
    EngineState.UNAVAILABLE: "unavailable",
    EngineState.NOT_INSTALLED: "not installed",
    EngineState.OUTDATED: "outdated",
    EngineState.BROKEN: "broken",
    EngineState.UNCHECKED: "installed, not checked",
}


def _cmd_engines(args: argparse.Namespace, out: TextIO) -> int:
    manager = EngineManager(default_data_dir())
    if args.engines_command is not None:
        return _cmd_engine_action(args, manager, out)
    statuses = manager.statuses()
    records = {s.id: read_record(manager.data_dir, s.id) for s in statuses}
    if args.json:
        payload = []
        for status in statuses:
            record = records[status.id]
            payload.append(
                {
                    **status.model_dump(mode="json"),
                    "install": record.model_dump(mode="json", exclude={"packages"})
                    if record
                    else None,
                }
            )
        json.dump(payload, out, indent=2)
        out.write("\n")
        return EXIT_OK
    for status in statuses:
        _print_engine(status, records[status.id], out)
    return EXIT_OK


def _print_engine(status: EngineStatus, record: InstallRecord | None, out: TextIO) -> None:
    testing = "  [testing]" if status.testing else ""
    version = f" {status.info.version}" if status.info else ""
    print(f"{status.id}{version}: {_STATE_TEXT[status.state]}{testing}", file=out)
    print(f"  {status.name}", file=out)
    if status.location:
        print(f"  python: {status.location.python} ({status.location.source.value})", file=out)
    if record:
        backend = f", torch {record.torch_backend}" if record.torch_backend else ""
        if record.gpu:
            backend += f", for GPU {record.gpu}"
        print(
            f"  installed: {record.installed_at:%Y-%m-%d %H:%M} UTC from {record.source.value}"
            f"{backend}",
            file=out,
        )
        if record.models_prepared:
            print("  models: ready", file=out)
        else:
            reason = record.models_error or "not downloaded"
            print(f"  models: {reason} (run: dataopt engines prepare {status.id})", file=out)
    if status.info:
        info = status.info
        print(f"  license: {info.license}; devices: {', '.join(info.devices) or '-'}", file=out)
        for model_license in info.model_licenses:
            print(f"  model license: {model_license}", file=out)
        for problem in info.problems:
            print(f"  note: {problem}", file=out)
        if not info.models_ready:
            print(f"  models: run `dataopt engines prepare {status.id}`", file=out)
    if status.error:
        print(f"  error: {status.error}", file=out)
    if status.state is EngineState.OUTDATED:
        print(f"  run: dataopt engines update {status.id}", file=out)


def _cmd_engine_action(args: argparse.Namespace, manager: EngineManager, out: TextIO) -> int:
    def on_line(line: str) -> None:
        print(f"  {line}", file=out, flush=True)

    def on_progress(current: int, total: int | None, message: str | None) -> None:
        step = f"[{current}/{total}]" if total else f"[{current}]"
        print(f"  {step} {message or ''}".rstrip(), file=out, flush=True)

    def on_log(level: LogLevel, message: str) -> None:
        if level is not LogLevel.DEBUG:
            print(f"  {level.value}: {message}", file=out, flush=True)

    cancel = threading.Event()
    installer = EngineInstaller(manager, on_line=on_line, cancel=cancel)
    engine_id: str = args.engine
    try:
        manager.spec(engine_id)
        with _cancel_on_interrupt(cancel):
            if args.engines_command == "install":
                print(f"Installing {engine_id} into {manager.data_dir / 'engines'}", file=out)
                record = installer.install(
                    engine_id,
                    torch_backend=args.torch_backend,
                    skip_models=args.skip_models,
                    on_progress=on_progress,
                    on_log=on_log,
                )
                print(f"Installed {engine_id} ({len(record.packages)} packages).", file=out)
                if args.skip_models:
                    print(f"Models: run `dataopt engines prepare {engine_id}`.", file=out)
                    return EXIT_OK
                if record.models_error is not None:
                    print(
                        f"error: models are not ready: {record.models_error}\n"
                        f"Retry with `dataopt engines prepare {engine_id}`.",
                        file=sys.stderr,
                    )
                    return EXIT_PROBLEMS
                print("Models are ready.", file=out)
            elif args.engines_command == "update":
                print(f"Updating {engine_id} in {manager.data_dir / 'engines'}", file=out)
                record = installer.update(engine_id, on_progress=on_progress, on_log=on_log)
                print(f"Updated {engine_id} ({len(record.packages)} packages).", file=out)
                if record.models_error is not None:
                    print(
                        f"error: models are not ready: {record.models_error}\n"
                        f"Retry with `dataopt engines prepare {engine_id}`.",
                        file=sys.stderr,
                    )
                    return EXIT_PROBLEMS
                print("Models are ready.", file=out)
            elif args.engines_command == "prepare":
                print(f"Preparing models for {engine_id}", file=out)
                installer.prepare(engine_id, on_progress=on_progress, on_log=on_log)
                print("Models are ready.", file=out)
            else:
                if installer.uninstall(engine_id, keep_models=args.keep_models):
                    kept = " (models kept)" if args.keep_models else ""
                    print(f"Removed {engine_id}{kept}.", file=out)
                else:
                    print(f"{engine_id} has no managed install.", file=out)
    except UnknownEngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except InstallCancelled as exc:
        print(f"cancelled: {exc.message}", file=sys.stderr)
        return EXIT_INTERRUPTED
    except (UvNotFound, InstallLocked) as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return EXIT_USAGE
    except InstallError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        if exc.details:
            print(exc.details, file=sys.stderr)
        return EXIT_PROBLEMS
    return EXIT_OK


# --- convert --------------------------------------------------------------------------


class _UsageError(ValueError):
    pass


def _parse_pages(text: str) -> PageRange:
    first, sep, last = text.partition("-")
    try:
        if not sep:
            return PageRange(first=int(first), last=int(first))
        return PageRange(first=int(first or 1), last=int(last) if last else None)
    except ValueError as exc:
        raise _UsageError(f"invalid page range {text!r}: use e.g. 1-5, 3- or 7") from exc


def _parse_engine_options(items: list[str]) -> dict[str, Any]:
    options: dict[str, Any] = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or not key:
            raise _UsageError(f"invalid --option {item!r}: use KEY=VALUE")
        try:
            options[key] = json.loads(raw)
        except json.JSONDecodeError:
            options[key] = raw
    return options


def _job_options(args: argparse.Namespace, settings: Settings) -> JobOptions:
    try:
        return JobOptions(
            engine=args.engine,
            fallback_engines=args.fallback,
            convert=ConvertOptions(
                profile=ConversionProfile(args.profile),
                ocr=OcrMode(args.ocr),
                images=ImageMode(args.images),
                device=args.device,
                pages=_parse_pages(args.pages) if args.pages else None,
                engine_options=_parse_engine_options(args.option),
            ),
            existing_output=ExistingOutput.OVERWRITE if args.overwrite else ExistingOutput.SKIP,
            optimization=OptimizationMode(args.optimize),
            min_chars_per_page=settings.inspection.min_chars_per_page,
            tokenizer=args.tokenizer or settings.tokens.tokenizer,
        )
    except ValidationError as exc:
        raise _UsageError(str(exc)) from exc


@contextmanager
def _cancel_on_interrupt(cancel: threading.Event) -> Iterator[None]:
    """First Ctrl-C cancels the job cleanly; a second one aborts."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handle(signum: int, frame: FrameType | None) -> None:
        if cancel.is_set():
            signal.signal(signal.SIGINT, signal.default_int_handler)
            raise KeyboardInterrupt
        cancel.set()
        print("\nCancelling... (press Ctrl-C again to abort)", file=sys.stderr)

    previous = signal.signal(signal.SIGINT, handle)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def _cmd_convert(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    try:
        options = _job_options(args, settings)
        manifest = _scan(args, settings)
        entries = manifest.select(args.file or None)
    except (_UsageError, ScanConfigError, UnknownEntriesError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if not entries:
        print("No PDF files found.", file=sys.stderr if args.json else out)
        return EXIT_OK

    cancel = threading.Event()
    printer = None if args.json else _ProgressPrinter(out)
    try:
        with _cancel_on_interrupt(cancel):
            report = run_job(
                manifest,
                options,
                EngineManager(default_data_dir()),
                entries=entries,
                cancel=cancel,
                on_event=printer,
            )
    except (EngineSelectionError, UnknownEngineError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    if args.json:
        out.write(report.model_dump_json(indent=2) + "\n")
    summary = report.summary
    return EXIT_PROBLEMS if summary.failed or summary.cancelled else EXIT_OK


def _cmd_quality(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    from dataopt.core.quality_report import export_report, folder_quality, render_markdown
    from dataopt.core.results import ResultError, check_result
    from dataopt.core.token_report import report_tokens

    data_dir = default_data_dir()
    try:
        folder = folder_quality(data_dir, args.output)
        if args.recheck:
            stale = [
                f for f in folder.files if args.recheck == "all" or f.status is None or f.outdated
            ]
            for index, file in enumerate(stale, 1):
                print(f"[{index}/{len(stale)}] checking {file.relative_path}", file=sys.stderr)
                try:
                    check_result(data_dir, args.output, file.relative_path)
                except ResultError as exc:
                    print(f"  cannot check: {exc}", file=sys.stderr)
            if stale:
                folder = folder_quality(data_dir, args.output)
        if args.json and not args.report:
            out.write(folder.model_dump_json(indent=2) + "\n")
        else:
            tokens = report_tokens(
                data_dir, args.output, TokenizerManager(data_dir), settings.tokens.tokenizer
            )
            if args.report:
                destination = args.report.expanduser().absolute()
                path = export_report(data_dir, args.output, destination, tokens)
                print(f"Report: {path}", file=out)
            else:
                out.write(render_markdown(data_dir, args.output, tokens))
    except ResultError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    problems = folder.statuses[CheckStatus.FAIL] + folder.statuses[CheckStatus.WARN]
    return EXIT_PROBLEMS if problems else EXIT_OK


def _cmd_tokens(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    from dataopt.core.results import ResultError
    from dataopt.core.token_report import folder_tokens, render_markdown

    data_dir = default_data_dir()
    try:
        report = folder_tokens(
            data_dir,
            args.output,
            TokenizerManager(data_dir),
            args.tokenizer or settings.tokens.tokenizer,
        )
    except (ResultError, TokenizerError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.report:
        path = args.report.expanduser().absolute()
        if path.suffix.lower() not in (".md", ".json"):
            print("error: the report file must end in .md or .json", file=sys.stderr)
            return EXIT_USAGE
        text = (
            report.model_dump_json(indent=2) + "\n"
            if path.suffix.lower() == ".json"
            else render_markdown(report)
        )
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write {path}: {exc}", file=sys.stderr)
            return EXIT_USAGE
        print(f"Report: {path}", file=out)
    elif args.json:
        out.write(report.model_dump_json(indent=2) + "\n")
    else:
        out.write(render_markdown(report))
    return EXIT_PROBLEMS if report.not_counted else EXIT_OK


def _cmd_tokenizers(args: argparse.Namespace, out: TextIO) -> int:
    manager = TokenizerManager(default_data_dir())
    try:
        if args.tokenizers_command == "download":
            print(f"Downloading {args.tokenizer}...", file=sys.stderr)
            manager.download(args.tokenizer)
        elif args.tokenizers_command == "remove" and not manager.remove(args.tokenizer):
            print(f"{args.tokenizer} was not downloaded.", file=out)
    except TokenizerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_PROBLEMS
    statuses = manager.statuses()
    if args.json:
        out.write(json.dumps([s.model_dump(mode="json") for s in statuses], indent=2) + "\n")
        return EXIT_OK
    for status in statuses:
        state = {
            TokenizerState.AVAILABLE: "available",
            TokenizerState.NOT_DOWNLOADED: f"not downloaded (dataopt tokenizers download "
            f"{status.id})",
            TokenizerState.BROKEN: f"broken, download again (dataopt tokenizers download "
            f"{status.id})",
        }[status.state]
        print(f"{status.id:<12} {status.name}: {state}", file=out)
        print(f"{'':<12} {status.description}", file=out)
        if status.license:
            print(f"{'':<12} license: {status.license}", file=out)
    print("\nToken counts are local estimates, not usage measured by a provider's API.", file=out)
    return EXIT_OK


def _token_line(t: TokenCounts) -> str:
    method = "approximate" if t.method is TokenMethod.APPROXIMATION else "estimated"
    line = f"  tokens ({t.tokenizer}, {method}): converted {t.raw:,}"
    if t.optimized is not None:
        line += f" -> exported {t.exported:,}, saved {t.saved:,} ({t.reduction_percent:g} %)"
    if t.source is not None:
        line += f"; source text {t.source:,}"
    return line


class _ProgressPrinter:
    def __init__(self, out: TextIO) -> None:
        self.out = out
        self.live = sys.stderr.isatty()

    def __call__(self, event: JobEvent) -> None:
        if isinstance(event, FileStarted):
            print(f"[{event.index + 1}/{event.total}] {event.relative_path}", file=self.out)
        elif isinstance(event, FileProgress) and self.live:
            total = f"/{event.total}" if event.total else ""
            print(
                f"\r  {event.current}{total} {event.message or ''}\x1b[K",
                end="",
                file=sys.stderr,
                flush=True,
            )
        elif isinstance(event, FileFinished):
            if self.live:
                print("\r\x1b[K", end="", file=sys.stderr, flush=True)
            self._finished(event)
        elif isinstance(event, JobFinished):
            s = event.summary
            print(
                f"\nDone{' (cancelled)' if event.cancelled else ''}: {s.converted} converted, "
                f"{s.skipped} skipped, {s.failed} failed, {s.cancelled} cancelled; "
                f"{UnitTotals(s.pages, s.slides, s.sheets, s.sections).describe()}; "
                f"{s.fallbacks} with fallback engine",
                file=self.out,
            )
            if event.report_path:
                print(f"Report: {event.report_path}", file=self.out)

    def _finished(self, event: FileFinished) -> None:
        r = event.result
        if r.status is FileStatus.CONVERTED:
            fmt = format_of(r.relative_path)
            unit = fmt.unit if fmt else "page"
            pages = f"{r.page_count} {unit}{'s' if r.page_count != 1 else ''}"
            line = f"  converted -> {r.output_relative_path} ({r.engine_id} {r.engine_version}, "
            line += f"{pages}, {r.duration_s:.1f} s)"
        elif r.status is FileStatus.SKIPPED:
            line = f"  skipped ({r.skip_reason})"
        elif r.status is FileStatus.CANCELLED:
            line = "  cancelled"
        else:
            assert r.error is not None
            line = f"  FAILED at {r.error.stage.value}: [{r.error.code}] {r.error.message}"
        print(line, file=self.out)
        o = r.optimization
        if o is not None and o.status is VerificationStatus.VERIFIED:
            flagged = f", {o.flags} flagged for review" if o.flags else ""
            print(
                f"  optimized ({o.mode.value}): {o.changes} change{'s' if o.changes != 1 else ''}"
                f"{flagged}, verified",
                file=self.out,
            )
        if r.tokens is not None:
            print(_token_line(r.tokens), file=self.out)
        for warning in r.warnings:
            print(f"  warning [{warning.code}]: {warning.message}", file=self.out)
        if r.engine_warnings:
            print(f"  {len(r.engine_warnings)} engine warning(s), see the report", file=self.out)


def _cmd_ai(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    from dataopt.core.ai import (
        AIInputError,
        ProviderConfig,
        ProviderError,
        configured_task,
        open_provider,
        provider_statuses,
        read_ai_result,
        run_ai_task,
    )
    from dataopt.core.results import ResultError, result_dir

    if args.ai_command == "tasks":
        infos = [task.info() for task in TASKS.values()]
        if args.json:
            out.write(json.dumps([i.model_dump() for i in infos], indent=2) + "\n")
        for info in [] if args.json else infos:
            print(f"{info.id}  {info.name}: {info.description}", file=out)
        return EXIT_OK
    if args.ai_command == "providers":
        statuses = provider_statuses(settings.ai)
        if args.json:
            out.write(json.dumps([s.model_dump(mode="json") for s in statuses], indent=2) + "\n")
        elif not statuses:
            print("No providers configured (settings: ai.providers).", file=out)
        for status in [] if args.json else statuses:
            c = status.config
            where = "local" if status.local else "REMOTE"
            mark = " (default)" if status.default else ""
            state = "usable" if status.usable else f"not usable: {status.problem}"
            print(f"{c.id}{mark}  {c.model} at {c.base_url} [{where}]  {state}", file=out)
        return EXIT_OK

    task = configured_task(args.task, settings.ai.prompts)
    try:
        raw_dir = result_dir(default_data_dir(), args.output, args.file)
    except ResultError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.ai_command == "show":
        found = read_ai_result(raw_dir, task)
        if found is None:
            print(f"error: no {args.task} result for {args.file}", file=sys.stderr)
            return EXIT_USAGE
        _print_ai_result(found, args.json, out)
        return EXIT_OK

    if args.base_url:
        if not args.model:
            print("error: --base-url needs --model", file=sys.stderr)
            return EXIT_USAGE
        try:
            config = ProviderConfig(
                id="cli",
                base_url=args.base_url,
                model=args.model,
                api_key_env=args.api_key_env,
                allow_remote=args.allow_remote,
            )
        except ValidationError as exc:
            print(f"error: {exc.errors()[0]['msg']}", file=sys.stderr)
            return EXIT_USAGE
    else:
        configured = settings.ai.provider(args.provider)
        if configured is None:
            print(
                f"error: no provider {args.provider!r} configured"
                if args.provider
                else "error: no default provider; use --provider or --base-url and --model",
                file=sys.stderr,
            )
            return EXIT_USAGE
        config = configured
    try:
        provider = open_provider(config)
    except ProviderError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return EXIT_USAGE
    where = "this machine" if config.local else config.base_url
    print(f"Sending prose paragraphs to {config.model} on {where}...", file=sys.stderr)

    def progress(done: int, total: int) -> None:
        print(f"  {done}/{total} paragraphs", file=sys.stderr)

    cancel = threading.Event()
    with _cancel_on_interrupt(cancel):
        try:
            result = run_ai_task(
                raw_dir,
                task,
                provider,
                min_chars=args.min_chars,
                check_meaning=args.check_meaning,
                cancel=cancel.is_set,
                progress=progress,
            )
        except AIInputError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_USAGE
    _print_ai_result(result, args.json, out)
    return EXIT_OK if result.record.status == "completed" else EXIT_PROBLEMS


def _print_ai_result(result: AIResult, as_json: bool, out: TextIO) -> None:
    if as_json:
        out.write(result.model_dump_json(indent=2) + "\n")
        return
    r = result.record
    print(f"Task: {r.task} (version {r.task_version}), {r.provider.model}", file=out)
    print(f"Status: {r.status.value}" + (f" - {r.message}" if r.message else ""), file=out)
    if result.stale:
        print("Stale: the input, the task or its prompt changed since this run.", file=out)
    print(f"Input: {r.input} Markdown", file=out)
    if r.custom_prompt:
        print("Prompt: custom (edited in settings)", file=out)
    if r.meaning_checked:
        print("Meaning check: on (judged by the model, which can miss changes)", file=out)
    counts = ", ".join(f"{n} {s}" for s, n in sorted(r.counts.items())) or "none sent"
    print(f"Paragraphs: {counts}", file=out)
    if r.skipped:
        print("Not sent: " + ", ".join(f"{n} {k}" for k, n in sorted(r.skipped.items())), file=out)
    print(
        f"Estimated tokens: {r.estimated_tokens_before} -> {r.estimated_tokens_after} "
        "(local estimate, not API usage)",
        file=out,
    )
    if r.usage.prompt_tokens is not None or r.usage.completion_tokens is not None:
        print(
            f"Provider-reported usage: {r.usage.prompt_tokens} prompt, "
            f"{r.usage.completion_tokens} completion tokens",
            file=out,
        )
    for p in r.paragraphs:
        if p.reasons:
            page = f" (page {p.page})" if p.page else ""
            print(f"  line {p.line}{page}: {p.status.value}: {' '.join(p.reasons)}", file=out)
    print(r.note, file=out)


if __name__ == "__main__":
    sys.exit(main())
