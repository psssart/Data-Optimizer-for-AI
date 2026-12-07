"""Worker process side of the protocol (see ``dataopt.engine_sdk.protocol``).

An engine package exposes ``python -m dataopt.engines.<id>`` whose ``__main__`` calls
``main(TheEngine())``.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
import traceback
from typing import NoReturn, TextIO

from pydantic import BaseModel, ValidationError

from dataopt.engine_sdk.engine import (
    ConversionCancelled,
    ConversionContext,
    ConversionEngine,
    EngineError,
    ErrorCode,
    LogLevel,
    TaskContext,
)
from dataopt.engine_sdk.protocol import (
    PROTOCOL_VERSION,
    CancelMessage,
    ConvertedMessage,
    ConvertMessage,
    ErrorMessage,
    GetInfoMessage,
    HelloMessage,
    InfoMessage,
    LogMessage,
    PreparedMessage,
    PrepareMessage,
    ProgressMessage,
    ShutdownMessage,
    decode_parent_message,
    encode,
)

ORPHAN_EXIT_AFTER = 30.0
"""Seconds a worker keeps running after its parent disappeared (stdin closed)."""


class _Worker:
    def __init__(self, engine: ConversionEngine, output: TextIO) -> None:
        self.engine = engine
        self.output = output
        self.write_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.requests: queue.Queue[GetInfoMessage | PrepareMessage | ConvertMessage | None] = (
            queue.Queue()
        )
        self.cancelled_ids: set[str] = set()
        self.current_id: str | None = None
        self.current_cancel: threading.Event | None = None
        self.stopping = threading.Event()

    def send(self, message: BaseModel) -> None:
        line = encode(message)
        with self.write_lock:
            self.output.write(line)
            self.output.flush()

    # --- stdin reader thread ---------------------------------------------------------

    def read(self, source: TextIO, orphan_exit_after: float | None) -> None:
        reached_eof = True
        for line in source:
            if not line.strip():
                continue
            try:
                message = decode_parent_message(line)
            except ValidationError as exc:
                self.send(
                    ErrorMessage(
                        id=None,
                        code=ErrorCode.INVALID_REQUEST,
                        message=f"Malformed message: {exc.errors()[0]['msg']}",
                    )
                )
                continue
            if isinstance(message, CancelMessage):
                self.cancel(message.id)
            elif isinstance(message, ShutdownMessage):
                reached_eof = False
                break
            else:
                self.requests.put(message)

        self.stopping.set()
        with self.state_lock:
            if self.current_cancel is not None:
                self.current_cancel.set()
        self.requests.put(None)
        if reached_eof and orphan_exit_after is not None:
            # The parent is gone. Give the engine time to stop cleanly, then exit anyway.
            time.sleep(orphan_exit_after)
            os._exit(1)

    def cancel(self, request_id: str) -> None:
        with self.state_lock:
            self.cancelled_ids.add(request_id)
            if self.current_id == request_id and self.current_cancel is not None:
                self.current_cancel.set()

    # --- main thread -------------------------------------------------------------------

    def serve(self) -> None:
        while True:
            message = self.requests.get()
            if message is None or self.stopping.is_set():
                return
            if isinstance(message, GetInfoMessage):
                self.handle_get_info(message)
            else:
                self.handle_task(message)

    def handle_get_info(self, message: GetInfoMessage) -> None:
        try:
            info = self.engine.get_info()
        except Exception as exc:
            self.send(_unexpected_error(message.id, ErrorCode.INTERNAL, exc))
            return
        self.send(InfoMessage(id=message.id, info=info))

    def handle_task(self, message: PrepareMessage | ConvertMessage) -> None:
        """Run a long, cancellable request: ``prepare`` or ``convert``."""
        request_id = message.id
        cancel = threading.Event()
        with self.state_lock:
            self.current_id = request_id
            self.current_cancel = cancel
            if request_id in self.cancelled_ids:
                cancel.set()

        def report_progress(current: int, total: int | None, text: str | None) -> None:
            self.send(ProgressMessage(id=request_id, current=current, total=total, message=text))

        def log(level: LogLevel, text: str) -> None:
            self.send(LogMessage(id=request_id, level=level, message=text))

        result: BaseModel
        try:
            if cancel.is_set():
                raise ConversionCancelled()
            if isinstance(message, PrepareMessage):
                self.engine.prepare(
                    TaskContext(
                        report_progress=report_progress, log=log, is_cancelled=cancel.is_set
                    )
                )
                result = PreparedMessage(id=request_id)
            else:
                context = ConversionContext(
                    workdir=message.request.workdir,
                    report_progress=report_progress,
                    log=log,
                    is_cancelled=cancel.is_set,
                )
                document = self.engine.convert(message.request, context)
                result = ConvertedMessage(id=request_id, document=document)
        except EngineError as exc:
            self.send(ErrorMessage(id=request_id, code=exc.code, message=exc.message))
        except Exception as exc:
            code = (
                ErrorCode.INTERNAL
                if isinstance(message, PrepareMessage)
                else ErrorCode.CONVERSION_FAILED
            )
            self.send(_unexpected_error(request_id, code, exc))
        else:
            self.send(result)
        finally:
            with self.state_lock:
                self.current_id = None
                self.current_cancel = None
                self.cancelled_ids.discard(request_id)


def _unexpected_error(request_id: str, code: ErrorCode, exc: Exception) -> ErrorMessage:
    return ErrorMessage(
        id=request_id,
        code=code,
        message=f"{type(exc).__name__}: {exc}",
        details=traceback.format_exc(),
    )


def run_worker(
    engine: ConversionEngine,
    source: TextIO,
    output: TextIO,
    *,
    orphan_exit_after: float | None = None,
) -> int:
    """Serve requests from ``source`` until shutdown or end of input. Returns an exit code.

    ``orphan_exit_after`` makes the process exit (``os._exit``) that many seconds after
    the input ends, even if the engine ignores cancellation. Use it only in a real
    worker process.
    """
    worker = _Worker(engine, output)
    worker.send(
        HelloMessage(protocol_version=PROTOCOL_VERSION, engine_id=engine.id, pid=os.getpid())
    )
    reader = threading.Thread(
        target=worker.read,
        args=(source, orphan_exit_after),
        name="dataopt-worker-stdin",
        daemon=True,
    )
    reader.start()
    worker.serve()
    return 0


def main(engine: ConversionEngine) -> NoReturn:
    """Entry point of a worker process.

    File descriptor 1 is pointed at stderr before the engine runs, so output from
    engine libraries cannot corrupt the protocol stream; protocol messages go to a
    private duplicate of the original stdout.

    Likewise requests are read from a private duplicate of stdin, and descriptor 0
    becomes the null device. On Windows the reader thread, blocked reading a descriptor,
    holds the C runtime's lock for it; a library that touched descriptor 0 while loading
    would wait for that lock forever, holding the DLL loader lock. Seen when ``import
    torch`` loaded numpy's OpenBLAS under an antivirus hook.
    """
    sys.stdout.flush()
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    request_fd = os.dup(0)
    null_fd = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null_fd, 0)
    os.close(null_fd)
    output = open(protocol_fd, "w", encoding="utf-8", newline="\n")  # noqa: SIM115
    source = open(request_fd, encoding="utf-8")  # noqa: SIM115
    try:
        code = run_worker(engine, source, output, orphan_exit_after=ORPHAN_EXIT_AFTER)
    finally:
        output.close()
        source.close()
    sys.exit(code)
