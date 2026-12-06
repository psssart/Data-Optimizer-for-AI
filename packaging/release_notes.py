"""Print or write the CHANGELOG.md section of the app's version, for the GitHub release notes.

    python3 packaging/release_notes.py [--version 0.1.0] [--out release-notes.md]

The version defaults to the one in tauri.conf.json (packaging/build_backend.py checks that every
manifest and the tag agree). Fails if CHANGELOG.md has no non-empty section for it, so a release
cannot go out without notes. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CHANGELOG = REPO / "CHANGELOG.md"
TAURI_CONF = REPO / "apps" / "desktop" / "src-tauri" / "tauri.conf.json"


def section(changelog: str, version: str) -> str:
    """The body of ``## [version]`` up to the next ``## `` heading or the link definitions."""
    heading = re.compile(rf"^## \[{re.escape(version)}\](?:\s|$).*$", re.MULTILINE)
    match = heading.search(changelog)
    if match is None:
        raise SystemExit(f"CHANGELOG.md has no '## [{version}]' section")
    rest = changelog[match.end() :]
    end = re.search(r"^(## |\[[^\]]+\]: )", rest, re.MULTILINE)
    body = (rest[: end.start()] if end else rest).strip()
    if not body:
        raise SystemExit(f"CHANGELOG.md's '## [{version}]' section is empty")
    return body + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", help="default: the version in tauri.conf.json")
    parser.add_argument("--out", type=Path, help="write here instead of printing")
    args = parser.parse_args(argv)
    version = args.version or json.loads(TAURI_CONF.read_text(encoding="utf-8"))["version"]
    notes = section(CHANGELOG.read_text(encoding="utf-8"), version)
    if args.out:
        args.out.write_text(notes, encoding="utf-8")
        print(f"[release-notes] {version}: {len(notes.splitlines())} lines → {args.out}")
    else:
        sys.stdout.write(notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
