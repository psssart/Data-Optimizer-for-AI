"""Job store (SQLite) and job queue, with the fake engine in real worker processes."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from dataopt.core.engines import EngineManager, EngineSpec
from dataopt.core.jobs import (
    INTERRUPTED_ON_CLOSE,
    INTERRUPTED_ON_START,
    FileUpdatedEvent,
    Job,
    JobConflict,
    JobFile,
    JobFileStatus,
    JobNotFound,
    JobQueue,
    JobRemovedEvent,
    JobStatus,
    JobStore,
    JobStoreError,
    JobStreamEvent,
    JobUpdatedEvent,
    SnapshotEvent,
    Subscription,
    SubscriptionClosed,
    summary_of,
)
from dataopt.core.jobs.store import SCHEMA_VERSION
from dataopt.core.manifest import Manifest
from dataopt.core.pipeline import FileResult, FileStatus, JobOptions
from dataopt.core.scanner import ScanOptions, scan_directory
from dataopt.core.testing import build_pdf
from dataopt.engine_sdk import ConvertOptions

SPECS = {
    "fake": EngineSpec("fake", "Fake", "dataopt.engines.fake", "dataopt-engine-fake", testing=True),
}
TEXT = "Some lecture text that is long enough to count as a text layer."


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "in"
    for rel in ["a.pdf", "b.pdf", "sub/c.pdf"]:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_pdf([[TEXT], [TEXT]]))
    return root


def _manifest(tree: Path) -> Manifest:
    return scan_directory(tree, tree.parent / "out", ScanOptions())


def _options(engine: str = "fake", **engine_options: Any) -> JobOptions:
    return JobOptions(engine=engine, convert=ConvertOptions(engine_options=engine_options))


def _job(job_id: str, status: JobStatus = JobStatus.QUEUED, files: int = 2) -> Job:
    return Job(
        id=job_id,
        status=status,
        created_at=datetime.now(UTC),
        input_root=Path("/in"),
        output_root=Path("/out"),
        options=_options(),
        summary=summary_of(_files(files)),
    )


def _files(n: int) -> list[JobFile]:
    return [JobFile(index=i, relative_path=f"{i}.pdf", output_relative_path=f"{i}.md") for i in
            range(n)]  # fmt: skip


# --- store ----------------------------------------------------------------------------


def test_store_round_trip(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = _job("j1")
    store.create(job, _files(2))
    assert store.get("j1") == job
    assert store.get("nope") is None

    result = FileResult.model_validate(
        {
            "relative_path": "0.pdf",
            "output_relative_path": "0.md",
            "status": "converted",
            "page_count": 3,
            "duration_s": 0.1,
        }
    )
    converted = _files(2)[0].model_copy(
        update={"status": JobFileStatus.CONVERTED, "result": result}
    )
    store.update_files("j1", [converted])
    files = store.files("j1")
    assert files[0] == converted and files[1].status is JobFileStatus.PENDING

    done = job.model_copy(
        update={
            "status": JobStatus.COMPLETED,
            "finished_at": datetime.now(UTC),
            "summary": summary_of(files),
            "current": None,
        }
    )
    store.update_job(done)
    assert store.get("j1") == done

    stats = store.stats()
    assert (stats.jobs, stats.converted, stats.files_processed, stats.pages_converted) == (
        1, 1, 1, 3,
    )  # fmt: skip

    store.create(_job("j2"), _files(1))
    assert [j.id for j in store.recent()] == ["j2", "j1"]
    assert store.delete("j1") and not store.delete("j1")
    assert store.files("j1") == []
    store.close()


def test_stats_count_pages_slides_and_sheets_apart(tmp_path: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    names = ["Lecture.pdf", "Talk.PPTX", "Report.docx", "Budget.xlsx", "Novel.epub"]
    files = [
        JobFile(index=i, relative_path=name, output_relative_path=f"{i}.md")
        for i, name in enumerate(names)
    ]
    store.create(_job("j1"), files)
    counts = {
        "Lecture.pdf": 3,
        "Talk.PPTX": 12,
        "Report.docx": 1,
        "Budget.xlsx": 4,
        "Novel.epub": 9,
    }
    store.update_files(
        "j1",
        [
            f.model_copy(
                update={
                    "status": JobFileStatus.CONVERTED,
                    "result": FileResult(
                        relative_path=f.relative_path,
                        output_relative_path=f.output_relative_path,
                        status=FileStatus.CONVERTED,
                        page_count=counts[f.relative_path],
                    ),
                }
            )
            for f in files
        ],
    )
    stats = store.stats()
    assert (stats.converted, stats.pages_converted, stats.slides_converted) == (5, 3, 12)
    assert (stats.sheets_converted, stats.sections_converted) == (4, 9)
    summary = summary_of(store.files("j1"))
    assert (summary.pages, summary.slides, summary.sheets, summary.sections) == (3, 12, 4, 9)
    store.close()


def test_store_marks_unfinished_jobs_interrupted(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    store = JobStore(path)
    store.create(_job("queued"), _files(1))
    store.create(_job("running", JobStatus.RUNNING), _files(2))
    running_file = _files(1)[0].model_copy(update={"status": JobFileStatus.RUNNING})
    store.update_files("running", [running_file])
    store.create(_job("done", JobStatus.COMPLETED), _files(1))
    store.close()

    store = JobStore(path)
    assert store.mark_interrupted("stopped") == 2
    assert store.get("done").status is JobStatus.COMPLETED  # type: ignore[union-attr]
    running = store.get("running")
    assert running is not None and running.status is JobStatus.INTERRUPTED
    assert running.error == "stopped" and running.finished_at is not None
    assert {f.status for f in store.files("running")} == {JobFileStatus.PENDING}
    store.close()


def test_store_refuses_newer_schema(tmp_path: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    JobStore(path).close()
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(JobStoreError, match="schema version"):
        JobStore(path)


# --- queue ----------------------------------------------------------------------------


@pytest.fixture
def jobs(tmp_path: Path) -> Iterator[JobQueue]:
    store = JobStore(tmp_path / "data" / "jobs.sqlite3")
    queue = JobQueue(
        store,
        lambda: EngineManager(tmp_path / "data", specs=SPECS, cancel_grace=2.0),
        progress_interval=0.0,
    )
    yield queue
    queue.close(timeout=10)
    store.close()


class _Mirror:
    """Applies stream events to a snapshot, like the UI does."""

    def __init__(self, subscription: Subscription) -> None:
        self.subscription = subscription
        self.jobs: dict[str, Job] = {}
        self.files: dict[str, dict[int, JobFile]] = {}
        self.events: list[JobStreamEvent] = []
        self.seq = -1

    def apply(self, event: JobStreamEvent) -> None:
        self.events.append(event)
        if isinstance(event, SnapshotEvent):
            self.jobs = {j.id: j for j in event.jobs}
        else:
            assert event.seq == self.seq + 1, "events must be consecutive"
            if isinstance(event, JobUpdatedEvent):
                self.jobs[event.job.id] = event.job
            elif isinstance(event, FileUpdatedEvent):
                self.files.setdefault(event.job_id, {})[event.file.index] = event.file
            elif isinstance(event, JobRemovedEvent):
                self.jobs.pop(event.job_id, None)
        self.seq = event.seq

    def until(self, done: Callable[[_Mirror], bool], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while not done(self):
            remaining = deadline - time.monotonic()
            assert remaining > 0, "timed out waiting for job events"
            event = self.subscription.get(timeout=remaining)
            if event is not None:
                self.apply(event)

    def until_status(self, job_id: str, *statuses: JobStatus) -> Job:
        self.until(lambda m: job_id in m.jobs and m.jobs[job_id].status in statuses)
        return self.jobs[job_id]


def test_job_runs_and_stream_matches_store(jobs: JobQueue, tree: Path) -> None:
    manifest = _manifest(tree)
    with jobs.subscribe() as sub:
        mirror = _Mirror(sub)
        job = jobs.submit(manifest, manifest.entries, _options(delay_per_page=0.02))
        assert job.status is JobStatus.QUEUED and job.summary.total == 3
        done = mirror.until_status(job.id, JobStatus.COMPLETED)

    assert isinstance(mirror.events[0], SnapshotEvent)
    statuses = [e.job.status for e in mirror.events if isinstance(e, JobUpdatedEvent)]
    assert statuses[0] is JobStatus.QUEUED and JobStatus.RUNNING in statuses
    progress = [e.job.current for e in mirror.events if isinstance(e, JobUpdatedEvent)]
    assert any(c is not None and c.engine_id == "fake" and c.total == 2 for c in progress)

    assert done.summary.converted == 3 and done.summary.pages == 6
    assert done.current is None and done.started_at and done.finished_at
    assert done.report_path is not None and done.report_path.is_file()
    assert (tree.parent / "out" / "sub" / "c.md").is_file()

    detail = jobs.get(job.id)
    assert detail is not None and detail.status is JobStatus.COMPLETED
    assert [f.status for f in detail.files] == [JobFileStatus.CONVERTED] * 3
    assert list(mirror.files[job.id].values()) == detail.files
    assert jobs.store.get(job.id) == done.model_copy(update={"cancel_requested": False})
    assert jobs.stats().converted == 3


def test_jobs_run_in_order_and_queued_job_cancels(jobs: JobQueue, tree: Path) -> None:
    manifest = _manifest(tree)
    with jobs.subscribe() as sub:
        mirror = _Mirror(sub)
        first = jobs.submit(manifest, manifest.entries, _options(delay_per_page=0.1))
        second = jobs.submit(manifest, manifest.entries[:1], _options())
        third = jobs.submit(manifest, manifest.entries[:1], _options())
        cancelled = jobs.cancel(second.id)
        assert cancelled.status is JobStatus.CANCELLED and cancelled.summary.cancelled == 1
        mirror.until_status(third.id, JobStatus.COMPLETED)
        assert mirror.jobs[first.id].status is JobStatus.COMPLETED
        assert mirror.jobs[first.id].finished_at <= mirror.jobs[third.id].started_at  # type: ignore[operator]

    assert [j.id for j in jobs.recent()] == [third.id, second.id, first.id]
    detail = jobs.get(second.id)
    assert detail is not None and detail.started_at is None
    assert [f.status for f in detail.files] == [JobFileStatus.CANCELLED]
    # Cancelling a finished job changes nothing.
    assert jobs.cancel(first.id).status is JobStatus.COMPLETED


def test_cancel_running_job(jobs: JobQueue, tree: Path) -> None:
    manifest = _manifest(tree)
    with jobs.subscribe() as sub:
        mirror = _Mirror(sub)
        job = jobs.submit(manifest, manifest.entries, _options(delay_per_page=0.3))

        def converting(m: _Mirror) -> bool:
            current = m.jobs[job.id].current if job.id in m.jobs else None
            return current is not None and current.engine_id is not None

        mirror.until(converting)
        assert jobs.cancel(job.id).cancel_requested
        with pytest.raises(JobConflict):
            jobs.delete(job.id)
        done = mirror.until_status(job.id, JobStatus.CANCELLED)
    assert done.cancel_requested and done.error is None
    assert done.summary.cancelled == 3 and done.summary.converted == 0
    detail = jobs.get(job.id)
    assert detail is not None
    assert {f.status for f in detail.files} == {JobFileStatus.CANCELLED}


def test_unusable_engine_fails_job(jobs: JobQueue, tree: Path) -> None:
    manifest = _manifest(tree)
    with jobs.subscribe() as sub:
        mirror = _Mirror(sub)
        job = jobs.submit(manifest, manifest.entries, _options("nope"))
        failed = mirror.until_status(job.id, JobStatus.FAILED)
    assert failed.error and "nope" in failed.error
    detail = jobs.get(job.id)
    assert detail is not None
    assert {f.status for f in detail.files} == {JobFileStatus.PENDING}


def test_delete(jobs: JobQueue, tree: Path) -> None:
    manifest = _manifest(tree)
    with jobs.subscribe() as sub:
        mirror = _Mirror(sub)
        job = jobs.submit(manifest, manifest.entries[:1], _options())
        mirror.until_status(job.id, JobStatus.COMPLETED)
        jobs.delete(job.id)
        mirror.until(lambda m: job.id not in m.jobs)
    assert jobs.get(job.id) is None
    with pytest.raises(JobNotFound):
        jobs.delete(job.id)
    with pytest.raises(JobNotFound):
        jobs.cancel(job.id)
    # The output stays.
    assert (tree.parent / "out" / "a.md").is_file()


def test_slow_subscriber_gets_new_snapshot(tmp_path: Path, tree: Path) -> None:
    store = JobStore(tmp_path / "jobs.sqlite3")
    jobs = JobQueue(store, lambda: EngineManager(tmp_path, specs=SPECS), max_backlog=3)
    try:
        manifest = _manifest(tree)
        sub = jobs.subscribe()
        for _ in range(3):
            jobs.submit(manifest, manifest.entries, _options("nope"))
        time.sleep(0.5)
        events = []
        while (event := sub.get(timeout=0.5)) is not None:
            events.append(event)
        assert isinstance(events[0], SnapshotEvent) and len(events) <= 4
        mirror = _Mirror(sub)
        for event in events:
            mirror.apply(event)
        assert len(mirror.jobs) == 3
    finally:
        jobs.close()
        store.close()


def test_close_interrupts_and_restart_keeps_history(tmp_path: Path, tree: Path) -> None:
    path = tmp_path / "jobs.sqlite3"
    store = JobStore(path)
    jobs = JobQueue(store, lambda: EngineManager(tmp_path, specs=SPECS, cancel_grace=2.0))
    manifest = _manifest(tree)
    sub = jobs.subscribe()
    mirror = _Mirror(sub)
    running = jobs.submit(manifest, manifest.entries, _options(delay_per_page=0.5))
    queued = jobs.submit(manifest, manifest.entries, _options())
    mirror.until_status(running.id, JobStatus.RUNNING)

    closer = threading.Thread(target=jobs.close, kwargs={"timeout": 20})
    closer.start()
    with pytest.raises(SubscriptionClosed):
        mirror.until(lambda _m: False)
    closer.join()

    for job_id in (running.id, queued.id):
        job = store.get(job_id)
        assert job is not None and job.status is JobStatus.INTERRUPTED
        assert job.error == INTERRUPTED_ON_CLOSE
    with pytest.raises(JobConflict):
        jobs.submit(manifest, manifest.entries, _options())
    with pytest.raises(SubscriptionClosed):
        jobs.subscribe().get(timeout=1)
    store.close()

    # A process that died without closing: the next start marks its jobs interrupted.
    store = JobStore(path)
    store.create(_job("left-running", JobStatus.RUNNING), _files(1))
    store.close()
    store = JobStore(path)
    restarted = JobQueue(store, lambda: EngineManager(tmp_path, specs=SPECS))
    try:
        job = restarted.get("left-running")
        assert job is not None and job.status is JobStatus.INTERRUPTED
        assert job.error == INTERRUPTED_ON_START
        assert {j.id for j in restarted.recent()} == {running.id, queued.id, "left-running"}
    finally:
        restarted.close()
        store.close()


def test_file_status_values_match() -> None:
    assert {s.value for s in FileStatus} <= {s.value for s in JobFileStatus}
