"""Job history in SQLite (``<data dir>/jobs.sqlite3``).

The database is history and state for the UI. The source of truth for a finished job
stays the JSON report in the output tree, so deleting a job here never touches files.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from dataopt.core.formats import UnitTotals, unit_of
from dataopt.core.jobs.models import Job, JobFile, JobFileStatus, JobStats, JobStatus, TokenTotals
from dataopt.core.pipeline.models import FileResult, FileStatus, JobOptions, JobSummary
from dataopt.core.tokens import TokenMethod, percent

DATABASE_FILE = "jobs.sqlite3"
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id           TEXT PRIMARY KEY,
    status       TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    input_root   TEXT NOT NULL,
    output_root  TEXT NOT NULL,
    options      TEXT NOT NULL,
    summary      TEXT NOT NULL,
    error        TEXT,
    report_path  TEXT
);
CREATE INDEX IF NOT EXISTS jobs_created ON jobs (created_at);
CREATE TABLE IF NOT EXISTS job_files (
    job_id               TEXT NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    idx                  INTEGER NOT NULL,
    relative_path        TEXT NOT NULL,
    output_relative_path TEXT NOT NULL,
    status               TEXT NOT NULL,
    page_count           INTEGER,
    result               TEXT,
    PRIMARY KEY (job_id, idx)
);
"""


class JobStoreError(RuntimeError):
    """The database cannot be opened or was written by a newer version."""


def default_database_path(data_dir: Path) -> Path:
    return data_dir / DATABASE_FILE


class JobStore:
    """Thread-safe: one connection, one lock. Writes are small and infrequent."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            self._migrate()
        except sqlite3.Error as exc:
            raise JobStoreError(f"Cannot open the job database {path}: {exc}") from exc
        self._lock = threading.Lock()

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise JobStoreError(
                f"The job database {self.path} has schema version {version}; this version "
                f"of the application supports up to {SCHEMA_VERSION}."
            )
        if version < SCHEMA_VERSION:
            self._conn.executescript(
                f"BEGIN; {_SCHEMA} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;"
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- writes ------------------------------------------------------------------------

    def create(self, job: Job, files: list[JobFile]) -> None:
        with self._lock, self._conn:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT INTO jobs (id, status, created_at, started_at, finished_at, input_root,"
                " output_root, options, summary, error, report_path)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job.id,
                    job.status.value,
                    _time(job.created_at),
                    _time(job.started_at),
                    _time(job.finished_at),
                    str(job.input_root),
                    str(job.output_root),
                    job.options.model_dump_json(),
                    job.summary.model_dump_json(),
                    job.error,
                    _path(job.report_path),
                ),
            )
            self._conn.executemany(
                "INSERT INTO job_files (job_id, idx, relative_path, output_relative_path,"
                " status, page_count, result) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(job.id, *_file_row(f)) for f in files],
            )

    def update_job(self, job: Job) -> None:
        """Store the mutable fields (status, times, summary, error, report)."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE jobs SET status = ?, started_at = ?, finished_at = ?, summary = ?,"
                " error = ?, report_path = ? WHERE id = ?",
                (
                    job.status.value,
                    _time(job.started_at),
                    _time(job.finished_at),
                    job.summary.model_dump_json(),
                    job.error,
                    _path(job.report_path),
                    job.id,
                ),
            )

    def update_files(self, job_id: str, files: list[JobFile]) -> None:
        with self._lock, self._conn:
            self._conn.execute("BEGIN")
            self._conn.executemany(
                "UPDATE job_files SET relative_path = ?, output_relative_path = ?, status = ?,"
                " page_count = ?, result = ? WHERE job_id = ? AND idx = ?",
                [(*_file_row(f)[1:], job_id, f.index) for f in files],
            )

    def delete(self, job_id: str) -> bool:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,)).rowcount > 0

    def mark_interrupted(self, message: str) -> int:
        """Jobs left queued or running by a previous process. Returns how many were changed."""
        now = _time(datetime.now(UTC))
        with self._lock, self._conn:
            self._conn.execute("BEGIN")
            rows = self._conn.execute(
                "SELECT id FROM jobs WHERE status IN (?, ?)",
                (JobStatus.QUEUED.value, JobStatus.RUNNING.value),
            ).fetchall()
            ids = [row[0] for row in rows]
            for job_id in ids:
                self._conn.execute(
                    "UPDATE jobs SET status = ?, finished_at = ?, error = ? WHERE id = ?",
                    (JobStatus.INTERRUPTED.value, now, message, job_id),
                )
                # A file that was running has no result; it did not finish.
                self._conn.execute(
                    "UPDATE job_files SET status = ? WHERE job_id = ? AND status = ?",
                    (JobFileStatus.PENDING.value, job_id, JobFileStatus.RUNNING.value),
                )
            return len(ids)

    # --- reads -------------------------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            row = self._conn.execute(_SELECT_JOB + " WHERE id = ?", (job_id,)).fetchone()
        return None if row is None else _job(row)

    def recent(self, limit: int = 100) -> list[Job]:
        """Newest first."""
        with self._lock:
            rows = self._conn.execute(
                _SELECT_JOB + " ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [_job(row) for row in rows]

    def files(self, job_id: str) -> list[JobFile]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT idx, relative_path, output_relative_path, status, result"
                " FROM job_files WHERE job_id = ? ORDER BY idx",
                (job_id,),
            ).fetchall()
        return [
            JobFile(
                index=idx,
                relative_path=rel,
                output_relative_path=out,
                status=JobFileStatus(status),
                result=None if result is None else FileResult.model_validate_json(result),
            )
            for idx, rel, out, status, result in rows
        ]

    def stats(self) -> JobStats:
        with self._lock:
            jobs = self._conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            counts = dict(
                self._conn.execute(
                    "SELECT status, COUNT(*) FROM job_files GROUP BY status"
                ).fetchall()
            )
            units = UnitTotals.of(
                (unit_of(relative_path), page_count)
                for relative_path, page_count in self._conn.execute(
                    "SELECT relative_path, page_count FROM job_files WHERE status = ?",
                    (FileStatus.CONVERTED.value,),
                )
            )
            # Only the latest conversion of each output file counts: converting a file
            # again must not add its tokens a second time.
            tokens = self._conn.execute(
                "WITH converted AS ("
                " SELECT json_extract(f.result, '$.tokens.tokenizer') AS tokenizer,"
                " json_extract(f.result, '$.tokens.method') AS method,"
                " json_extract(f.result, '$.tokens.raw') AS raw,"
                " json_extract(f.result, '$.tokens.exported') AS exported,"
                " ROW_NUMBER() OVER ("
                " PARTITION BY j.output_root, f.output_relative_path,"
                " json_extract(f.result, '$.tokens.tokenizer')"
                " ORDER BY j.created_at DESC, j.rowid DESC) AS newest"
                " FROM job_files f JOIN jobs j ON j.id = f.job_id"
                " WHERE f.status = ? AND json_extract(f.result, '$.tokens.tokenizer') IS NOT NULL)"
                " SELECT tokenizer, method, COUNT(*), SUM(raw), SUM(exported)"
                " FROM converted WHERE newest = 1"
                " GROUP BY tokenizer ORDER BY COUNT(*) DESC, tokenizer",
                (FileStatus.CONVERTED.value,),
            ).fetchall()
        processed = (FileStatus.CONVERTED, FileStatus.SKIPPED, FileStatus.FAILED)
        return JobStats(
            jobs=jobs,
            files_processed=sum(counts.get(s.value, 0) for s in processed),
            converted=counts.get(FileStatus.CONVERTED.value, 0),
            skipped=counts.get(FileStatus.SKIPPED.value, 0),
            failed=counts.get(FileStatus.FAILED.value, 0),
            cancelled=counts.get(FileStatus.CANCELLED.value, 0),
            pages_converted=units.pages,
            slides_converted=units.slides,
            sheets_converted=units.sheets,
            sections_converted=units.sections,
            tokens=[
                TokenTotals(
                    tokenizer=tokenizer,
                    method=TokenMethod(method),
                    files=files,
                    raw=raw,
                    exported=exported,
                    saved=raw - exported,
                    reduction_percent=percent(raw - exported, raw),
                )
                for tokenizer, method, files, raw, exported in tokens
            ],
        )


_SELECT_JOB = (
    "SELECT id, status, created_at, started_at, finished_at, input_root, output_root,"
    " options, summary, error, report_path FROM jobs"
)


def _job(row: tuple[str | None, ...]) -> Job:
    (job_id, status, created, started, finished, input_root, output_root, options, summary,
     error, report_path) = row  # fmt: skip
    assert job_id and status and created and input_root and output_root and options and summary
    try:
        parsed_options = JobOptions.model_validate_json(options)
        parsed_summary = JobSummary.model_validate_json(summary)
    except ValidationError as exc:
        # Option models change only together with a schema migration.
        raise JobStoreError(f"Job {job_id} cannot be read: {exc}") from exc
    return Job(
        id=job_id,
        status=JobStatus(status),
        created_at=datetime.fromisoformat(created),
        started_at=None if started is None else datetime.fromisoformat(started),
        finished_at=None if finished is None else datetime.fromisoformat(finished),
        input_root=Path(input_root),
        output_root=Path(output_root),
        options=parsed_options,
        summary=parsed_summary,
        error=error,
        report_path=None if report_path is None else Path(report_path),
    )


def _file_row(f: JobFile) -> tuple[int, str, str, str, int | None, str | None]:
    result = f.result
    return (
        f.index,
        f.relative_path,
        f.output_relative_path,
        f.status.value,
        None if result is None else result.page_count,
        None if result is None else result.model_dump_json(),
    )


def _time(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _path(value: Path | None) -> str | None:
    return None if value is None else str(value)
