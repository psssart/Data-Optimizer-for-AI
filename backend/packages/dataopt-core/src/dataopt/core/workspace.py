"""Where the app keeps its own data about an output folder.

The output folder holds only the exported Markdown: it belongs to the user. Raw engine
output, job reports and staging live in the app data directory, one workspace per
output folder, keyed by the folder's resolved path::

    <data dir>/outputs/<key>/output.json          which output folder this is
                             raw/<rel.pdf>/...    raw.md, document.json, run.json, images
                             variants/<engine>/<rel.pdf>/...
                                                  the same, for ``Name (engine).md``: a file
                                                  converted again by another engine, kept
                                                  next to the first conversion
                             reports/<job>.json   job reports
                             tmp/                 staging, removed after each file and job

Moving or renaming the output folder starts a new, empty workspace: the exported
Markdown is unaffected, previews of the old conversions are no longer found.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from dataopt.core.fsutil import atomic_write_text

OUTPUTS_DIR = "outputs"
WORKSPACE_JSON = "output.json"
VARIANTS_DIR = "variants"

_VARIANT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def valid_variant(variant: str) -> bool:
    """An engine id usable in ``Name (variant).md`` and as a directory name."""
    return bool(_VARIANT.match(variant))


def output_key(output_root: Path) -> str:
    """A stable directory name for an output folder (case-folded where paths are)."""
    resolved = os.path.normcase(str(output_root.expanduser().resolve()))
    return hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:20]


@dataclass(frozen=True)
class Workspace:
    root: Path
    output_root: Path

    @property
    def raw_root(self) -> Path:
        return self.root / "raw"

    @property
    def variants_root(self) -> Path:
        return self.root / VARIANTS_DIR

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def tmp_dir(self) -> Path:
        return self.root / "tmp"

    def raw_dir(self, relative_path: str, variant: str | None = None) -> Path:
        """``Math/Calculus.pdf`` -> ``<workspace>/raw/Math/Calculus.pdf``.

        Named after the source file (with extension) so the raw directory of
        ``Calculus.pdf`` never clashes with a source folder called ``Calculus``. With
        ``variant`` (an engine id): the raw directory of ``Math/Calculus (variant).md``.
        """
        base = self.raw_root if variant is None else self.variants_root / variant
        return base.joinpath(*PurePosixPath(relative_path).parts)

    def ensure(self) -> None:
        """Create the workspace and record its output folder, for people browsing it."""
        marker = self.root / WORKSPACE_JSON
        if marker.exists():
            return
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {"output_root": str(self.output_root.expanduser().resolve())}
        atomic_write_text(marker, json.dumps(payload, ensure_ascii=False, indent=2))


def workspace_for(data_dir: Path, output_root: Path) -> Workspace:
    """The workspace of an output folder. Nothing is created."""
    return Workspace(
        root=data_dir / OUTPUTS_DIR / output_key(output_root),
        output_root=output_root,
    )
