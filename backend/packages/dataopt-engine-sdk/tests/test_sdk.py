from __future__ import annotations

import io
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TextIO

import pytest
from pydantic import ValidationError

from dataopt.engine_sdk import (
    Capabilities,
    ConversionCancelled,
    ConversionContext,
    ConversionEngine,
    ConvertedDocument,
    ConvertOptions,
    ConvertRequest,
    EngineError,
    EngineInfo,
    ErrorCode,
    LogLevel,
    PageRange,
    TaskContext,
    download_with_retries,
    source_format_of,
)
from dataopt.engine_sdk import engine as engine_module
from dataopt.engine_sdk.protocol import (
    PROTOCOL_VERSION,
    CancelMessage,
    ConvertedMessage,
    ConvertMessage,
    ErrorMessage,
    GetInfoMessage,
    HelloMessage,
    InfoMessage,
    PreparedMessage,
    PrepareMessage,
    ProgressMessage,
    ShutdownMessage,
    WorkerMessage,
    decode_parent_message,
    decode_worker_message,
    encode,
)
from dataopt.engine_sdk.worker import run_worker

# --- models ----------------------------------------------------------------------------


def test_page_range_clips_to_document() -> None:
    assert list(PageRange(first=2, last=10).pages(4)) == [2, 3, 4]
    assert list(PageRange(first=3).pages(5)) == [3, 4, 5]
    with pytest.raises(ValidationError):
        PageRange(first=5, last=2)


def test_convert_options_hide_password() -> None:
    options = ConvertOptions(password="secret")
    assert "secret" not in repr(options)
    assert options.for_report()["password"] == "***"
    assert ConvertOptions().for_report()["password"] is None
    with pytest.raises(ValidationError):
        ConvertOptions.model_validate({"unknown": 1})


def test_formats_default_to_pdf(tmp_path: Path) -> None:
    """Engines and applications that predate formats speak PDF."""
    assert Capabilities().formats == ("pdf",)
    assert Capabilities.model_validate({"formats": ["pdf", "pptx"]}).formats == ("pdf", "pptx")
    request = ConvertRequest(input_path=tmp_path / "a.pdf", workdir=tmp_path)
    assert request.source_format is None and source_format_of(request) == "pdf"
    deck = request.model_copy(update={"source_format": "pptx"})
    assert source_format_of(ConvertRequest.model_validate_json(deck.model_dump_json())) == "pptx"


# --- protocol --------------------------------------------------------------------------


def test_protocol_round_trip(tmp_path: Path) -> None:
    request = ConvertRequest(input_path=tmp_path / "a.pdf", workdir=tmp_path / "w")
    for message in [
        GetInfoMessage(id="1"),
        ConvertMessage(id="2", request=request),
        CancelMessage(id="2"),
        ShutdownMessage(),
    ]:
        line = encode(message)
        assert line.endswith("\n") and line.count("\n") == 1
        assert decode_parent_message(line) == message

    hello = HelloMessage(protocol_version=PROTOCOL_VERSION, engine_id="x", pid=1)
    assert decode_worker_message(encode(hello)) == hello


def test_protocol_rejects_garbage() -> None:
    with pytest.raises(ValidationError):
        decode_parent_message("not json")
    with pytest.raises(ValidationError):
        decode_worker_message('{"type": "nonsense"}')


# --- worker ----------------------------------------------------------------------------


class SlowEngine(ConversionEngine):
    """Pretends to convert ``pages`` pages; ``engine_options`` choose the behaviour."""

    id = "slow"

    def get_info(self) -> EngineInfo:
        return EngineInfo(id=self.id, name="Slow", version="1.0", license="MIT")

    prepare_fails = False

    def prepare(self, context: TaskContext) -> None:
        for step in (1, 2):
            context.raise_if_cancelled()
            context.report_progress(step, 2, f"model {step}")
        if self.prepare_fails:
            raise EngineError(ErrorCode.ENGINE_UNAVAILABLE, "no network")

    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        opts = request.options.engine_options
        if opts.get("fail"):
            raise EngineError(ErrorCode.UNSUPPORTED_DOCUMENT, "nope")
        if opts.get("explode"):
            raise RuntimeError("boom")
        pages = int(opts.get("pages", 2))
        for page in range(1, pages + 1):
            context.raise_if_cancelled()
            time.sleep(float(opts.get("delay", 0)))
            context.report_progress(page, pages, None)
        return ConvertedDocument(
            engine_id=self.id, engine_version="1.0", page_count=pages, markdown="# Done\n"
        )


class WorkerHarness:
    """Runs ``run_worker`` in a thread, connected through OS pipes."""

    def __init__(self) -> None:
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        self.to_worker: TextIO = open(in_w, "w", encoding="utf-8")  # noqa: SIM115
        self.from_worker: TextIO = open(out_r, encoding="utf-8")  # noqa: SIM115
        source = open(in_r, encoding="utf-8")  # noqa: SIM115
        output = open(out_w, "w", encoding="utf-8")  # noqa: SIM115

        def serve() -> None:
            try:
                run_worker(SlowEngine(), source, output)
            finally:
                output.close()
                source.close()

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()

    def send(self, line: str) -> None:
        self.to_worker.write(line)
        self.to_worker.flush()

    def receive(self) -> WorkerMessage:
        line = self.from_worker.readline()
        assert line, "worker closed its output"
        return decode_worker_message(line)

    def until(self, kind: type[WorkerMessage]) -> list[WorkerMessage]:
        seen = [self.receive()]
        while not isinstance(seen[-1], kind) and not isinstance(seen[-1], ErrorMessage):
            seen.append(self.receive())
        return seen

    def close(self) -> None:
        if not self.to_worker.closed:
            self.to_worker.close()
        self.thread.join(timeout=5)
        self.from_worker.close()


@pytest.fixture
def worker() -> Iterator[WorkerHarness]:
    harness = WorkerHarness()
    yield harness
    harness.close()


def _convert(tmp_path: Path, request_id: str, **engine_options: object) -> str:
    request = ConvertRequest(
        input_path=tmp_path / "in.pdf",
        workdir=tmp_path,
        options=ConvertOptions(engine_options=engine_options),
    )
    return encode(ConvertMessage(id=request_id, request=request))


def test_worker_says_hello_and_answers(worker: WorkerHarness, tmp_path: Path) -> None:
    hello = worker.receive()
    assert isinstance(hello, HelloMessage)
    assert hello.protocol_version == PROTOCOL_VERSION and hello.engine_id == "slow"

    worker.send(encode(GetInfoMessage(id="i")))
    info = worker.receive()
    assert isinstance(info, InfoMessage) and info.id == "i" and info.info.version == "1.0"

    worker.send(_convert(tmp_path, "c", pages=3))
    messages = worker.until(ConvertedMessage)
    progress = [m for m in messages if isinstance(m, ProgressMessage)]
    assert [(p.current, p.total) for p in progress] == [(1, 3), (2, 3), (3, 3)]
    done = messages[-1]
    assert isinstance(done, ConvertedMessage) and done.document.markdown == "# Done\n"


def test_worker_reports_errors(worker: WorkerHarness, tmp_path: Path) -> None:
    worker.receive()
    worker.send("this is not json\n")
    bad = worker.receive()
    assert isinstance(bad, ErrorMessage) and bad.id is None
    assert bad.code == ErrorCode.INVALID_REQUEST

    worker.send(_convert(tmp_path, "f", fail=True))
    failed = worker.until(ConvertedMessage)[-1]
    assert isinstance(failed, ErrorMessage) and failed.code == ErrorCode.UNSUPPORTED_DOCUMENT

    worker.send(_convert(tmp_path, "x", explode=True))
    crashed = worker.until(ConvertedMessage)[-1]
    assert isinstance(crashed, ErrorMessage) and crashed.code == ErrorCode.CONVERSION_FAILED
    assert crashed.details and "boom" in crashed.details

    # The worker keeps serving after errors.
    worker.send(_convert(tmp_path, "ok"))
    assert isinstance(worker.until(ConvertedMessage)[-1], ConvertedMessage)


def test_worker_cancels(worker: WorkerHarness, tmp_path: Path) -> None:
    worker.receive()
    worker.send(_convert(tmp_path, "c", pages=1000, delay=0.01))
    assert isinstance(worker.receive(), ProgressMessage)
    worker.send(encode(CancelMessage(id="c")))
    last = worker.until(ConvertedMessage)[-1]
    assert isinstance(last, ErrorMessage) and last.code == ErrorCode.CANCELLED


def test_worker_prepares(worker: WorkerHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    worker.receive()
    worker.send(encode(PrepareMessage(id="p")))
    messages = worker.until(PreparedMessage)
    progress = [m for m in messages if isinstance(m, ProgressMessage)]
    assert [(p.message, p.current, p.total) for p in progress] == [
        ("model 1", 1, 2),
        ("model 2", 2, 2),
    ]
    assert isinstance(messages[-1], PreparedMessage) and messages[-1].id == "p"

    monkeypatch.setattr(SlowEngine, "prepare_fails", True)
    worker.send(encode(PrepareMessage(id="q")))
    failed = worker.until(PreparedMessage)[-1]
    assert isinstance(failed, ErrorMessage) and failed.id == "q"
    assert failed.code == ErrorCode.ENGINE_UNAVAILABLE and failed.message == "no network"


def test_worker_stops_on_shutdown_and_eof(worker: WorkerHarness) -> None:
    worker.receive()
    worker.send(encode(ShutdownMessage()))
    worker.thread.join(timeout=5)
    assert not worker.thread.is_alive()

    eof = WorkerHarness()
    eof.receive()
    eof.to_worker.close()
    eof.thread.join(timeout=5)
    assert not eof.thread.is_alive()
    eof.close()


def test_run_worker_returns_on_empty_input() -> None:
    output = io.StringIO()
    assert run_worker(SlowEngine(), io.StringIO(""), output) == 0
    assert isinstance(decode_worker_message(output.getvalue()), HelloMessage)


def _flaky(failures: list[Exception]) -> tuple[list[int], Callable[[], None]]:
    calls: list[int] = []

    def download() -> None:
        calls.append(1)
        if failures:
            raise failures.pop(0)

    return calls, download


def test_download_retries_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module, "DOWNLOAD_RETRY_DELAYS", (0.0, 0.0))
    logs: list[tuple[LogLevel, str]] = []
    calls, download = _flaky([TimeoutError("read timed out"), ConnectionError("reset")])
    context = TaskContext(log=lambda level, message: logs.append((level, message)))
    download_with_retries("the OCR models", download, context)
    assert len(calls) == 3
    assert [level for level, _ in logs] == [LogLevel.WARNING] * 2
    assert "the OCR models failed (read timed out)" in logs[0][1]
    assert "attempt 2 of 3" in logs[0][1]


def test_download_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module, "DOWNLOAD_RETRY_DELAYS", (0.0,))
    calls, download = _flaky([TimeoutError("a"), TimeoutError("b"), TimeoutError("c")])
    with pytest.raises(EngineError, match="Cannot download Surya VLM after 2 attempts: b"):
        download_with_retries("Surya VLM", download, TaskContext())
    assert len(calls) == 2


def test_download_does_not_retry_other_errors() -> None:
    calls, download = _flaky([ValueError("bad spec")])
    with pytest.raises(EngineError, match="Cannot download Surya VLM: bad spec"):
        download_with_retries("Surya VLM", download, TaskContext())
    assert len(calls) == 1


def test_download_cancel_during_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module, "DOWNLOAD_RETRY_DELAYS", (60.0,))
    calls, download = _flaky([TimeoutError("a")])
    with pytest.raises(ConversionCancelled):
        download_with_retries("Surya VLM", download, TaskContext(is_cancelled=lambda: bool(calls)))
    assert len(calls) == 1
