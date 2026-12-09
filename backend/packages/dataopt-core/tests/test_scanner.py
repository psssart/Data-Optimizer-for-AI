from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from dataopt.core.manifest import EntryIssue, SkipReason
from dataopt.core.scanner import (
    ScanConfigError,
    ScanOptions,
    output_relative_path,
    scan_directory,
)

PDF_BYTES = b"%PDF-1.4\n%fake\n"


def make_tree(root: Path, files: list[str]) -> None:
    for rel in files:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(PDF_BYTES)


def snapshot(root: Path) -> dict[str, tuple[int, bytes]]:
    return {
        str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def university(tmp_path: Path) -> Path:
    root = tmp_path / "University"
    make_tree(root, ["Lecture1.pdf", "Math/Calculus.pdf", "Math/Algebra/Linear.pdf"])
    (root / "notes.txt").write_text("not a pdf")
    return root


def test_claude_md_example_is_mirrored(university: Path, tmp_path: Path) -> None:
    manifest = scan_directory(university, tmp_path / "University_MD")

    assert manifest.file_count == 3
    assert [(e.relative_path, e.output_relative_path) for e in manifest.entries] == [
        ("Lecture1.pdf", "Lecture1.md"),
        ("Math/Algebra/Linear.pdf", "Math/Algebra/Linear.md"),
        ("Math/Calculus.pdf", "Math/Calculus.md"),
    ]
    linear = manifest.entries[1]
    assert manifest.output_path(linear) == (tmp_path / "University_MD/Math/Algebra/Linear.md")
    assert linear.source_path.is_absolute()
    assert linear.size_bytes == len(PDF_BYTES)
    assert not manifest.has_issues


def test_scanning_does_not_touch_files(university: Path, tmp_path: Path) -> None:
    before = snapshot(university)
    output = tmp_path / "out"
    scan_directory(university, output)
    assert snapshot(university) == before
    assert not output.exists(), "scanning must not create the output directory"


def test_extension_matching_is_case_insensitive(tmp_path: Path) -> None:
    make_tree(tmp_path / "in", ["A.PDF", "b.Pdf", "c.pdf.bak", ".pdf"])
    manifest = scan_directory(tmp_path / "in", tmp_path / "out", ScanOptions(skip_hidden=False))
    assert [e.output_relative_path for e in manifest.entries] == ["A.md", "b.md"]


def test_multi_dot_names_keep_inner_dots() -> None:
    assert output_relative_path("dir/report.v2.final.pdf") == "dir/report.v2.final.md"


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="needs case-sensitive FS")
def test_case_insensitive_output_collisions_are_flagged(tmp_path: Path) -> None:
    make_tree(tmp_path / "in", ["doc.pdf", "doc.PDF", "Doc.pdf", "other.pdf"])
    manifest = scan_directory(tmp_path / "in", tmp_path / "out")
    flagged = {e.relative_path for e in manifest.entries if EntryIssue.OUTPUT_COLLISION in e.issues}
    assert flagged == {"doc.pdf", "doc.PDF", "Doc.pdf"}
    assert manifest.has_issues


def test_output_inside_input_is_excluded(tmp_path: Path) -> None:
    root = tmp_path / "in"
    make_tree(root, ["a.pdf", "converted/old.pdf"])
    manifest = scan_directory(root, root / "converted")
    assert [e.relative_path for e in manifest.entries] == ["a.pdf"]
    assert [s.reason for s in manifest.skipped] == [SkipReason.OUTPUT_DIRECTORY]


def test_output_equal_to_input_is_rejected(university: Path) -> None:
    with pytest.raises(ScanConfigError, match="differ"):
        scan_directory(university, university)


def test_input_inside_output_is_rejected(university: Path) -> None:
    with pytest.raises(ScanConfigError, match="inside the output"):
        scan_directory(university, university.parent)


def test_missing_input_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScanConfigError, match="does not exist"):
        scan_directory(tmp_path / "missing", tmp_path / "out")


def test_hidden_and_internal_directories_are_skipped(tmp_path: Path) -> None:
    root = tmp_path / "in"
    make_tree(root, ["a.pdf", ".git/x.pdf", ".dataopt/raw.pdf"])
    manifest = scan_directory(root, tmp_path / "out")
    assert [e.relative_path for e in manifest.entries] == ["a.pdf"]
    assert {s.reason for s in manifest.skipped} == {SkipReason.HIDDEN}

    manifest = scan_directory(root, tmp_path / "out", ScanOptions(skip_hidden=False))
    assert [e.relative_path for e in manifest.entries] == [".git/x.pdf", "a.pdf"]


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlinks_are_skipped_by_default(tmp_path: Path) -> None:
    root = tmp_path / "in"
    external = tmp_path / "external"
    make_tree(root, ["a.pdf"])
    make_tree(external, ["e.pdf"])
    (root / "linked_dir").symlink_to(external, target_is_directory=True)
    (root / "linked.pdf").symlink_to(external / "e.pdf")

    manifest = scan_directory(root, tmp_path / "out")
    assert [e.relative_path for e in manifest.entries] == ["a.pdf"]
    assert {s.reason for s in manifest.skipped} == {SkipReason.SYMLINK}

    followed = scan_directory(root, tmp_path / "out", ScanOptions(follow_symlinks=True))
    assert [e.relative_path for e in followed.entries] == [
        "a.pdf",
        "linked.pdf",
        "linked_dir/e.pdf",
    ]
    assert manifest.links == []
    assert {(link.relative_path, link.target) for link in followed.links} == {
        ("linked.pdf", (external / "e.pdf").resolve()),
        ("linked_dir", external.resolve()),
    }


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_symlink_loops_terminate(tmp_path: Path) -> None:
    root = tmp_path / "in"
    make_tree(root, ["sub/a.pdf"])
    (root / "sub" / "loop").symlink_to(root, target_is_directory=True)
    manifest = scan_directory(root, tmp_path / "out", ScanOptions(follow_symlinks=True))
    assert [e.relative_path for e in manifest.entries] == ["sub/a.pdf"]
    assert [s.reason for s in manifest.skipped] == [SkipReason.SYMLINK_LOOP]


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX permissions required and not running as root",
)
def test_unreadable_directory_is_reported(tmp_path: Path) -> None:
    root = tmp_path / "in"
    make_tree(root, ["a.pdf", "locked/b.pdf"])
    locked = root / "locked"
    locked.chmod(0o000)
    try:
        manifest = scan_directory(root, tmp_path / "out")
    finally:
        locked.chmod(0o755)
    assert [e.relative_path for e in manifest.entries] == ["a.pdf"]
    assert [s.reason for s in manifest.skipped] == [SkipReason.PERMISSION_DENIED]


def test_single_file_input(university: Path, tmp_path: Path) -> None:
    manifest = scan_directory(university / "Math" / "Calculus.pdf", tmp_path / "out")

    assert manifest.input_root == (university / "Math").resolve()
    assert [(e.relative_path, e.output_relative_path) for e in manifest.entries] == [
        ("Calculus.pdf", "Calculus.md"),
    ]
    assert manifest.output_path(manifest.entries[0]) == (tmp_path / "out" / "Calculus.md")


def test_single_file_must_be_a_document(university: Path, tmp_path: Path) -> None:
    with pytest.raises(ScanConfigError, match="Not a supported document"):
        scan_directory(university / "notes.txt", tmp_path / "out")
    with pytest.raises(ScanConfigError, match="differ"):
        scan_directory(university / "Lecture1.pdf", university)
