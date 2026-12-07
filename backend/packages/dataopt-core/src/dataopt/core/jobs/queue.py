"""The job queue: runs jobs one at a time on a background thread and streams their state.

Jobs run in submission order. One at a time, because each engine worker may hold a GPU
and several gigabytes of models; files inside a job are already processed in one worker.

Every change is stored in the ``JobStore`` (except engine progress, which is only kept in
memory) and published as a ``JobStreamEvent`` to every subscriber. A subscription starts
with a snapshot taken under the same lock as the events, so a client that applies the
events in order to the snapshot never misses or repeats a change.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dataopt.core.engines.manager import EngineManager, UnknownEngineError
from dataopt.core.jobs.models import (
    CurrentFile,
    FileUpdatedEvent,
    Job,
    JobDetail,
    JobFile,
    JobFileStatus,
    JobRemovedEvent,
    JobStats,
    JobStatus,
    JobStreamEvent,
    JobUpdatedEvent,
    SnapshotEvent,
    summary_of,
)
from dataopt.core.jobs.store import JobStore
from dataopt.core.manifest import Manifest, ManifestEntry
from dataopt.core.pipeline import (
    EngineSelectionError,
    FileFinished,
    FileProgress,
    FileStarted,
    JobEvent,
    JobFinished,
    JobOptions,
    new_job_id,
    run_job,
)

log = logging.getLogger(__name__)

INTERRUPTED_ON_START = "The application stopped before the job finished."
INTERRUPTED_ON_CLOSE = "The application was closed before the job finished."


class JobNotFound(KeyError):
    pass


class JobConflict(RuntimeError):
    """The operation needs a finished job (or an active one)."""


class SubscriptionClosed(Exception):
    pass


_CLOSED = object()


class Subscription:
    """Events for one client, in order. Use as a context manager or call ``close``."""

    def __init__(self, owner: JobQueue) -> None:
        self._owner = owner
        self._events: queue.SimpleQueue[Any] = queue.SimpleQueue()

    def get(self, timeout: float | None = None) -> JobStreamEvent | None:
        """The next event, or ``None`` after ``timeout`` seconds without one."""
        try:
            item = self._events.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is _CLOSED:
            raise SubscriptionClosed
        event: JobStreamEvent = item
        return event

    def _put(self, item: Any) -> None:
        self._events.put(item)

    def _backlog(self) -> int:
        return self._events.qsize()

    def _reset(self, snapshot: SnapshotEvent) -> None:
        """Too far behind: drop the backlog and start over from a snapshot."""
        while True:
            try:
                self._events.get_nowait()
            except queue.Empty:
                break
        self._events.put(snapshot)

    def close(self) -> None:
        self._owner._unsubscribe(self)

    def __enter__(self) -> Subscription:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


@dataclass
class _Active:
    job: Job
    files: list[JobFile]
    manifest: Manifest
    entries: list[ManifestEntry]
    cancel: threading.Event = field(default_factory=threading.Event)
    report_path: Path | None = None
    last_progress: float = 0.0


class JobQueue:
    def __init__(
        self,
        store: JobStore,
        manager_factory: Callable[[], EngineManager],
        *,
        progress_interval: float = 0.2,
        snapshot_limit: int = 100,
        max_backlog: int = 2000,
    ) -> None:
        self.store = store
        self._manager_factory = manager_factory
        self._progress_interval = progress_interval
        self._snapshot_limit = snapshot_limit
        self._max_backlog = max_backlog
        self._cond = threading.Condition(threading.RLock())
        self._active: dict[str, _Active] = {}
        self._pending: deque[str] = deque()
        self._subscriptions: set[Subscription] = set()
        self._seq = 0
        self._closed = False

        interrupted = store.mark_interrupted(INTERRUPTED_ON_START)
        if interrupted:
            log.warning("Marked %d unfinished job(s) from a previous run as interrupted.",
                        interrupted)  # fmt: skip
        self._thread = threading.Thread(target=self._run_loop, name="dataopt-jobs", daemon=True)
        self._thread.start()

    # --- commands ----------------------------------------------------------------------

    def submit(
        self, manifest: Manifest, entries: Sequence[ManifestEntry], options: JobOptions
    ) -> Job:
        """Queue a job for the given entries of the manifest."""
        files = [
            JobFile(
                index=i,
                relative_path=e.relative_path,
                output_relative_path=e.output_relative_path,
            )
            for i, e in enumerate(entries)
        ]
        job = Job(
            id=new_job_id(),
            status=JobStatus.QUEUED,
            created_at=datetime.now(UTC),
            input_root=manifest.input_root,
            output_root=manifest.output_root,
            options=options,
            summary=summary_of(files),
        )
        with self._cond:
            if self._closed:
                raise JobConflict("The job queue is shut down.")
            self.store.create(job, files)
            self._active[job.id] = _Active(job, files, manifest, list(entries))
            self._pending.append(job.id)
            self._publish_job(job)
            self._cond.notify_all()
        return job

    def cancel(self, job_id: str) -> Job:
        """Cancel a queued or running job. Finished jobs are returned unchanged."""
        with self._cond:
            active = self._active.get(job_id)
            if active is None:
                job = self.store.get(job_id)
                if job is None:
                    raise JobNotFound(job_id)
                return job
            if active.job.status is JobStatus.QUEUED:
                self._pending.remove(job_id)
                files = [
                    f.model_copy(update={"status": JobFileStatus.CANCELLED}) for f in active.files
                ]
                self._set_files(active, files)
                self._end(active, JobStatus.CANCELLED, cancel_requested=True)
                return active.job
            active.cancel.set()
            self._update(active, persist=False, cancel_requested=True)
            return active.job

    def delete(self, job_id: str) -> None:
        """Forget a finished job. Its output files and report are kept."""
        with self._cond:
            if job_id in self._active:
                raise JobConflict("Cancel the job before removing it.")
            if not self.store.delete(job_id):
                raise JobNotFound(job_id)
            self._publish(lambda seq: JobRemovedEvent(seq=seq, job_id=job_id))

    # --- queries -----------------------------------------------------------------------

    def get(self, job_id: str) -> JobDetail | None:
        with self._cond:
            active = self._active.get(job_id)
            if active is not None:
                return JobDetail(**dict(active.job), files=list(active.files))
        job = self.store.get(job_id)
        if job is None:
            return None
        return JobDetail(**dict(job), files=self.store.files(job_id))

    def recent(self, limit: int | None = None) -> list[Job]:
        """Newest first, with live progress for active jobs."""
        with self._cond:
            return self._jobs(limit or self._snapshot_limit)

    def engines_in_use(self) -> set[str]:
        """Engines of queued and running jobs, fallbacks included."""
        with self._cond:
            return {
                engine
                for active in self._active.values()
                for engine in (active.job.options.engine, *active.job.options.fallback_engines)
            }

    def stats(self) -> JobStats:
        return self.store.stats()

    def subscribe(self) -> Subscription:
        with self._cond:
            subscription = Subscription(self)
            if self._closed:
                subscription._put(_CLOSED)
                return subscription
            subscription._put(self._snapshot())
            self._subscriptions.add(subscription)
            return subscription

    def close(self, timeout: float = 30.0) -> None:
        """Stop: cancel the running job, mark queued ones interrupted, end subscriptions."""
        with self._cond:
            if self._closed:
                return
            self._closed = True
            while self._pending:
                active = self._active[self._pending.popleft()]
                self._end(active, JobStatus.INTERRUPTED, error=INTERRUPTED_ON_CLOSE)
            for active in self._active.values():
                active.cancel.set()
            self._cond.notify_all()
        self._thread.join(timeout)
        if self._thread.is_alive():
            log.warning("The running job did not stop within %.0f s.", timeout)
        with self._cond:
            for subscription in self._subscriptions:
                subscription._put(_CLOSED)
            self._subscriptions.clear()

    def _unsubscribe(self, subscription: Subscription) -> None:
        with self._cond:
            self._subscriptions.discard(subscription)

    # --- the worker thread -------------------------------------------------------------

    def _run_loop(self) -> None:
        while True:
            with self._cond:
                while not self._pending and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                active = self._active[self._pending.popleft()]
                self._update(active, status=JobStatus.RUNNING, started_at=datetime.now(UTC))
            self._execute(active)

    def _execute(self, active: _Active) -> None:
        job = active.job
        try:
            report = run_job(
                active.manifest,
                job.options,
                self._manager_factory(),
                entries=active.entries,
                cancel=active.cancel,
                on_event=lambda event: self._on_event(active, event),
                job_id=job.id,
            )
        except (EngineSelectionError, UnknownEngineError) as exc:
            self._finish(active, JobStatus.FAILED, error=str(exc))
        except Exception as exc:
            log.exception("Job %s failed", job.id)
            self._finish(active, JobStatus.FAILED, error=f"Internal error: {type(exc).__name__}: "
                         f"{exc}")  # fmt: skip
        else:
            status = JobStatus.CANCELLED if report.cancelled else JobStatus.COMPLETED
            self._finish(active, status, report_path=active.report_path)

    def _finish(self, active: _Active, status: JobStatus, **changes: Any) -> None:
        with self._cond:
            if status is JobStatus.CANCELLED and not active.job.cancel_requested:
                status = JobStatus.INTERRUPTED
                changes["error"] = INTERRUPTED_ON_CLOSE
            self._end(active, status, **changes)

    def _on_event(self, active: _Active, event: JobEvent) -> None:
        with self._cond:
            if isinstance(event, FileStarted):
                file = active.files[event.index].model_copy(
                    update={"status": JobFileStatus.RUNNING}
                )
                self._set_file(active, file)
                current = CurrentFile(index=event.index, relative_path=event.relative_path)
                self._update(active, persist=False, current=current)
            elif isinstance(event, FileProgress):
                current = CurrentFile(
                    index=event.index,
                    relative_path=event.relative_path,
                    engine_id=event.engine_id,
                    current=event.current,
                    total=event.total,
                    message=event.message,
                )
                now = time.monotonic()
                done = event.total is not None and event.current >= event.total
                if done or now - active.last_progress >= self._progress_interval:
                    active.last_progress = now
                    self._update(active, persist=False, current=current)
                else:
                    active.job = active.job.model_copy(update={"current": current})
            elif isinstance(event, FileFinished):
                result = event.result
                file = active.files[event.index].model_copy(
                    update={
                        "status": JobFileStatus(result.status.value),
                        "output_relative_path": result.output_relative_path,
                        "result": result,
                    }
                )
                self._set_file(active, file)
                still_current = active.job.current
                if still_current is not None and still_current.index == event.index:
                    still_current = None
                self._update(active, summary=summary_of(active.files), current=still_current)
            elif isinstance(event, JobFinished):
                active.report_path = event.report_path

    # --- state changes (called with the lock held) ------------------------------------

    def _update(self, active: _Active, *, persist: bool = True, **changes: Any) -> None:
        # Jobs are replaced, never mutated: published events must not change afterwards.
        active.job = active.job.model_copy(update=changes)
        if persist:
            self.store.update_job(active.job)
        self._publish_job(active.job)

    def _set_file(self, active: _Active, file: JobFile) -> None:
        files = list(active.files)
        files[file.index] = file
        active.files = files
        self.store.update_files(active.job.id, [file])
        self._publish(lambda seq: FileUpdatedEvent(seq=seq, job_id=active.job.id, file=file))

    def _set_files(self, active: _Active, files: list[JobFile]) -> None:
        active.files = files
        self.store.update_files(active.job.id, files)
        job_id = active.job.id
        for file in files:

            def make(seq: int, file: JobFile = file) -> JobStreamEvent:
                return FileUpdatedEvent(seq=seq, job_id=job_id, file=file)

            self._publish(make)

    def _end(self, active: _Active, status: JobStatus, **changes: Any) -> None:
        self._update(
            active,
            status=status,
            finished_at=datetime.now(UTC),
            current=None,
            summary=summary_of(active.files),
            **changes,
        )
        del self._active[active.job.id]

    def _publish_job(self, job: Job) -> None:
        self._publish(lambda seq: JobUpdatedEvent(seq=seq, job=job))

    def _publish(self, make: Callable[[int], JobStreamEvent]) -> None:
        self._seq += 1
        event = make(self._seq)
        for subscription in self._subscriptions:
            if subscription._backlog() >= self._max_backlog:
                subscription._reset(self._snapshot())
            else:
                subscription._put(event)

    def _snapshot(self) -> SnapshotEvent:
        return SnapshotEvent(seq=self._seq, jobs=self._jobs(self._snapshot_limit))

    def _jobs(self, limit: int) -> list[Job]:
        stored = self.store.recent(limit)
        live = {job_id: active.job for job_id, active in self._active.items()}
        jobs = [live.pop(job.id, job) for job in stored]
        # Active jobs are the newest, but never leave one out.
        jobs.extend(live.values())
        jobs.sort(key=lambda job: job.created_at, reverse=True)
        return jobs
