"""Save an AI result where the user chooses: never automatically, never over a conversion."""

from __future__ import annotations

from pathlib import Path

from dataopt.core.ai.runner import read_ai_result
from dataopt.core.ai.tasks import AITask
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.results import ResultError, list_results, result_dir


def export_ai_result(
    data_dir: Path,
    output_root: Path,
    relative_path: str,
    task: AITask,
    destination: Path,
    variant: str | None = None,
) -> Path:
    """Write the stored result of ``task`` on one converted file to ``destination``.

    The destination must be an absolute ``.md`` path outside the app data and must not be
    one of the folder's converted Markdown files: the export of a conversion is only ever
    written by a conversion. A stale result is saved as it is; the caller says so.
    """
    raw_dir = result_dir(data_dir, output_root, relative_path, variant)
    found = read_ai_result(raw_dir, task)
    if found is None:
        raise ResultError("no_ai_result", f"No {task.info().id} result for {relative_path}.")
    if not destination.is_absolute() or destination.suffix.lower() != ".md":
        raise ResultError(
            "invalid_destination", f"Save the result as an absolute .md path: {destination}"
        )
    if not destination.parent.is_dir():
        raise ResultError("invalid_destination", f"No such folder: {destination.parent}")
    if destination.is_dir():
        raise ResultError("invalid_destination", f"{destination} is a folder.")
    target = destination.resolve()
    if target.is_relative_to(data_dir.expanduser().resolve()):
        raise ResultError(
            "invalid_destination",
            f"{destination} is inside the application data, where raw outputs are kept.",
        )
    root = output_root.expanduser().resolve()
    for summary in list_results(data_dir, output_root):
        if root.joinpath(*summary.output_relative_path.split("/")).resolve() == target:
            raise ResultError(
                "invalid_destination",
                f"{destination} is the converted Markdown of {summary.relative_path}; "
                "choose another name for the AI result.",
            )
    try:
        atomic_write_text(destination, found.text)
    except OSError as exc:
        raise ResultError("invalid_destination", f"Cannot write {destination}: {exc}") from exc
    return destination
