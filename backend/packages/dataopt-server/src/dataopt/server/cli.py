"""``dataopt`` command-line interface.

Exit codes: 0 = success, 1 = completed but problems were found, 2 = invalid usage
or configuration.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from dataopt.core.inspection import DocumentProperties, InspectionStatus, TextLayer, inspect_pdf
from dataopt.core.manifest import EntryIssue, Manifest, ManifestEntry
from dataopt.core.scanner import ScanConfigError, scan_directory
from dataopt.core.settings import (
    Settings,
    SettingsError,
    default_data_dir,
    default_settings_path,
    load_settings,
)

EXIT_OK = 0
EXIT_PROBLEMS = 1
EXIT_USAGE = 2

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

    commands.add_parser("settings", help="show the settings file location and values")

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
    return _cmd_scan(args, settings, out)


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


def _cmd_scan(args: argparse.Namespace, settings: Settings, out: TextIO) -> int:
    options = settings.scan
    overrides: dict[str, Any] = {}
    if args.follow_symlinks:
        overrides["follow_symlinks"] = True
    if args.include_hidden:
        overrides["skip_hidden"] = False
    if overrides:
        options = options.model_copy(update=overrides)

    try:
        manifest = scan_directory(args.input, args.output, options)
    except ScanConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    inspections: dict[str, DocumentProperties] = {}
    if args.inspect:
        for entry in manifest.entries:
            result = inspect_pdf(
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
    pages = f"{props.page_count} page{'s' if props.page_count != 1 else ''}"
    layer = _TEXT_LAYER_TEXT[props.text_layer] if props.text_layer else "empty"
    if props.text_layer is TextLayer.PARTIAL:
        layer += f", no text on pages {_page_ranges(props.pages_without_text)}"
    return f"{pages}, {layer}"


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


if __name__ == "__main__":
    sys.exit(main())
