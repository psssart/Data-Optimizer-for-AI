"""AI task runs in the background, one at a time, with progress and cancellation.

Runs are kept in memory only (the result itself is stored by the runner next to the raw
output): the desktop app polls a run while it is active and then reads the stored result.
Cancelling stops before the next paragraph; a request already sent is waited for (up to
the provider's timeout). A cancelled or failed run still stores what it did, marked so.
"""

from __future__ import annotations

import queue
import threading
import time
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from dataopt.core.ai.providers import LLMProvider
from dataopt.core.ai.runner import AIInputError, RunStatus, run_ai_task
from dataopt.core.ai.tasks import AITask


class AIRunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"

    @property
    def active(self) -> bool:
        return self in (AIRunState.QUEUED, AIRunState.RUNNING)


class AIRun(BaseModel):
    id: str
    output: str
    """Output folder of the conversion."""
    file: str
    """Source PDF relative to the input folder (POSIX)."""
    variant: str | None = None
    """The engine id of a ``Name (engine).md`` result; ``None`` for ``Name.md``."""
    task: str
    provider: str
    state: AIRunState
    done: int = 0
    """Paragraphs sent so far."""
    total: int | None = None
    """Paragraphs to send; ``None`` until the run has started."""
    message: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    counts: dict[str, int] = {}
    """Sent paragraphs by status, once finished."""


class AIRunNotFound(KeyError):
    pass


class AIRunConflict(RuntimeError):
    """The same task is already queued or running for the file."""


_STATES = {
    RunStatus.COMPLETED: AIRunState.COMPLETED,
    RunStatus.CANCELLED: AIRunState.CANCELLED,
    RunStatus.FAILED: AIRunState.FAILED,
}


class _Work:
    def __init__(
        self,
        run_id: str,
        raw_dir: Path,
        task: AITask,
        provider: LLMProvider,
        min_chars: int,
        check_meaning: bool = False,
    ) -> None:
        self.run_id = run_id
        self.raw_dir = raw_dir
        self.task = task
        self.provider = provider
        self.min_chars = min_chars
        self.check_meaning = check_meaning
        self.cancel = threading.Event()


class AIRunManager:
    """One worker thread, started on the first run. ``keep`` finished runs are remembered."""

    def __init__(self, keep: int = 100) -> None:
        self._keep = keep
        self._lock = threading.Lock()
        self._runs: OrderedDict[str, AIRun] = OrderedDict()
        self._work: dict[str, _Work] = {}
        self._queue: queue.Queue[_Work | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._closed = False

    def start(
        self,
        *,
        raw_dir: Path,
        output: str,
        file: str,
        task: AITask,
        variant: str | None = None,
        provider: LLMProvider,
        provider_id: str,
        min_chars: int = 200,
        check_meaning: bool = False,
    ) -> AIRun:
        task_id = task.info().id
        with self._lock:
            if self._closed:
                raise RuntimeError("The AI run manager is closed.")
            for run in self._runs.values():
                if run.state.active and (run.output, run.file, run.variant, run.task) == (
                    output,
                    file,
                    variant,
                    task_id,
                ):
                    raise AIRunConflict(f"{task_id} is already running for {file}.")
            run = AIRun(
                id=uuid.uuid4().hex,
                output=output,
                file=file,
                variant=variant,
                task=task_id,
                provider=provider_id,
                state=AIRunState.QUEUED,
                created_at=datetime.now(UTC),
            )
            self._runs[run.id] = run
            work = _Work(run.id, raw_dir, task, provider, min_chars, check_meaning)
            self._work[run.id] = work
            self._forget_old()
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="ai-runs", daemon=True)
                self._thread.start()
        self._queue.put(work)
        return run.model_copy()

    def get(self, run_id: str) -> AIRun:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise AIRunNotFound(run_id)
            return run.model_copy()

    def list(
        self, output: str | None = None, file: str | None = None, variant: str | None = None
    ) -> list[AIRun]:
        """Newest first. With ``file``, only the runs on its result named by ``variant``."""
        with self._lock:
            runs = [
                r.model_copy()
                for r in reversed(self._runs.values())
                if (output is None or r.output == output)
                and (file is None or (r.file, r.variant) == (file, variant))
            ]
        return runs

    def cancel(self, run_id: str) -> AIRun:
        """A queued run stops at once, a running one before its next paragraph."""
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise AIRunNotFound(run_id)
            work = self._work.get(run_id)
            if work is not None:
                work.cancel.set()
            if run.state is AIRunState.QUEUED:
                self._finish(run, AIRunState.CANCELLED, "Cancelled before it started.")
            return run.model_copy()

    def wait(self, run_id: str, timeout: float = 10.0) -> AIRun:
        """Wait until a run has finished (for tests and the command line)."""
        deadline = time.monotonic() + timeout
        while True:
            run = self.get(run_id)
            if not run.state.active or time.monotonic() > deadline:
                return run
            time.sleep(0.02)

    def close(self, timeout: float = 30.0) -> None:
        """Cancel every run and stop the worker. Safe to call more than once."""
        with self._lock:
            self._closed = True
            for run_id, work in list(self._work.items()):
                work.cancel.set()
                run = self._runs[run_id]
                if run.state is AIRunState.QUEUED:
                    self._finish(run, AIRunState.CANCELLED, "The application closed.")
            thread = self._thread
        self._queue.put(None)
        if thread is not None:
            thread.join(timeout)

    # --- worker ---

    def _finish(self, run: AIRun, state: AIRunState, message: str | None) -> None:
        """Under the lock."""
        run.state = state
        run.message = message
        run.finished_at = datetime.now(UTC)
        self._work.pop(run.id, None)

    def _forget_old(self) -> None:
        """Under the lock."""
        finished = [r.id for r in self._runs.values() if not r.state.active]
        for run_id in finished[: max(0, len(finished) - self._keep)]:
            del self._runs[run_id]

    def _loop(self) -> None:
        while True:
            work = self._queue.get()
            if work is None:
                return
            with self._lock:
                run = self._runs.get(work.run_id)
                if run is None or run.state is not AIRunState.QUEUED:
                    continue
                run.state = AIRunState.RUNNING
            self._execute(work)

    def _execute(self, work: _Work) -> None:
        def progress(done: int, total: int) -> None:
            with self._lock:
                run = self._runs.get(work.run_id)
                if run is not None:
                    run.done, run.total = done, total

        state: AIRunState
        message: str | None
        counts: dict[str, int] = {}
        try:
            result = run_ai_task(
                work.raw_dir,
                work.task,
                work.provider,
                min_chars=work.min_chars,
                check_meaning=work.check_meaning,
                cancel=work.cancel.is_set,
                progress=progress,
            )
        except AIInputError as exc:
            state, message = AIRunState.FAILED, str(exc)
        except Exception as exc:  # a bug must not stop the worker
            state, message = AIRunState.FAILED, f"Unexpected error: {exc!r}"
        else:
            record = result.record
            state, message, counts = _STATES[record.status], record.message, record.counts
        with self._lock:
            run = self._runs.get(work.run_id)
            if run is not None:
                run.counts = counts
                if run.total is None:
                    run.total = 0
                self._finish(run, state, message)
