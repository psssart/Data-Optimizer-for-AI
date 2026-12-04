"""WorkerClient against real worker processes (the fake engine)."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from dataopt.core.engines import (
    RequestFailed,
    WorkerCancelled,
    WorkerClient,
    WorkerCrashed,
    WorkerStartError,
    WorkerTimeout,
)
from dataopt.core.testing import build_pdf
from dataopt.engine_sdk import ConvertOptions, ConvertRequest, ErrorCode

FAKE = [sys.executable, "-m", "dataopt.engines.fake"]


@pytest.fixture
def worker() -> Iterator[WorkerClient]:
    client = WorkerClient(FAKE, name="fake", cancel_grace=1.0)
    client.start()
    yield client
    client.close()


def _request(tmp_path: Path, pages: int = 2, **engine_options: object) -> ConvertRequest:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(build_pdf([[f"Page {n}"] for n in range(1, pages + 1)]))
    workdir = tmp_path / "work"
    workdir.mkdir(exist_ok=True)
    return ConvertRequest(
        input_path=pdf, workdir=workdir, options=ConvertOptions(engine_options=engine_options)
    )


def test_hello_info_and_convert(worker: WorkerClient, tmp_path: Path) -> None:
    assert worker.hello is not None and worker.hello.engine_id == "fake"
    assert worker.info().id == "fake"

    progress: list[tuple[int, int | None]] = []
    logs: list[str] = []
    document = worker.convert(
        _request(tmp_path, pages=3),
        on_progress=lambda c, t, _m: progress.append((c, t)),
        on_log=lambda _level, text: logs.append(text),
    )
    assert document.markdown == "Page 1\n\nPage 2\n\nPage 3\n"
    assert progress == [(1, 3), (2, 3), (3, 3)]
    assert logs == ["converted 3 pages"]
    # The same process serves the next request.
    assert worker.convert(_request(tmp_path)).page_count == 2


def test_stdout_noise_does_not_break_protocol(worker: WorkerClient, tmp_path: Path) -> None:
    document = worker.convert(_request(tmp_path, stdout_noise=True))
    assert document.page_count == 2
    time.sleep(0.1)
    assert "noise from print()" in worker.stderr_tail()
    assert "noise from the C level" in worker.stderr_tail()


def test_engine_error(worker: WorkerClient, tmp_path: Path) -> None:
    with pytest.raises(RequestFailed) as failed:
        worker.convert(_request(tmp_path, fail=True))
    assert failed.value.code == ErrorCode.CONVERSION_FAILED
    assert worker.alive


def test_crash(worker: WorkerClient, tmp_path: Path) -> None:
    with pytest.raises(WorkerCrashed):
        worker.convert(_request(tmp_path, crash=True))
    assert not worker.alive


def test_cancel_stops_cleanly(worker: WorkerClient, tmp_path: Path) -> None:
    cancel = threading.Event()
    with pytest.raises(WorkerCancelled) as cancelled:
        worker.convert(
            _request(tmp_path, pages=200, delay_per_page=0.02),
            on_progress=lambda *_: cancel.set(),
            cancel=cancel,
        )
    assert not cancelled.value.killed
    assert worker.alive


def test_cancel_kills_stubborn_worker(worker: WorkerClient, tmp_path: Path) -> None:
    cancel = threading.Event()
    started = time.monotonic()
    with pytest.raises(WorkerCancelled) as cancelled:
        worker.convert(
            _request(tmp_path, pages=500, delay_per_page=0.02, ignore_cancel=True),
            on_progress=lambda *_: cancel.set(),
            cancel=cancel,
        )
    assert cancelled.value.killed
    assert not worker.alive
    assert time.monotonic() - started < 8


def test_timeout(worker: WorkerClient, tmp_path: Path) -> None:
    with pytest.raises(WorkerTimeout):
        worker.convert(_request(tmp_path, pages=100, delay_per_page=0.05), timeout=0.3)


def test_start_failures(tmp_path: Path) -> None:
    with pytest.raises(WorkerStartError):
        WorkerClient([str(tmp_path / "no-such-python")]).start()
    with pytest.raises(WorkerStartError) as exited:
        WorkerClient([sys.executable, "-c", "import sys; sys.exit(3)"]).start()
    assert "exit" in exited.value.message

    script = (
        "import json, os; print(json.dumps({'type': 'hello', 'protocol_version': 99, "
        "'engine_id': 'x', 'pid': os.getpid()}), flush=True); input()"
    )
    with pytest.raises(WorkerStartError) as version:
        WorkerClient([sys.executable, "-c", script]).start()
    assert "protocol version 99" in version.value.message
