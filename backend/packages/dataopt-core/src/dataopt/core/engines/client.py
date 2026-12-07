"""Application side of the worker protocol: start a worker and talk to it."""

from __future__ import annotations

import collections
import contextlib
import logging
import os
import queue
import signal
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import IO, TypeVar

from pydantic import BaseModel, ValidationError

from dataopt.core.engines.process import kill_tree, new_group_kwargs
from dataopt.engine_sdk.engine import ErrorCode, LogLevel
from dataopt.engine_sdk.models import ConvertedDocument, ConvertRequest, EngineInfo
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
    WorkerMessage,
    decode_worker_message,
    encode,
)

logger = logging.getLogger(__name__)

DEFAULT_HELLO_TIMEOUT = 60.0
DEFAULT_INFO_TIMEOUT = 120.0
DEFAULT_CANCEL_GRACE = 10.0
"""Seconds a worker gets to stop after ``cancel`` before it is killed."""
STDERR_TAIL_LINES = 200

ProgressCallback = Callable[[int, int | None, str | None], None]
LogCallback = Callable[[LogLevel, str], None]


class WorkerError(Exception):
    code: str = ErrorCode.INTERNAL

    def __init__(self, message: str, *, details: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


class WorkerStartError(WorkerError):
    code = "worker_start_failed"


class WorkerCrashed(WorkerError):
    code = "worker_crashed"


class WorkerTimeout(WorkerError):
    code = "worker_timeout"


class WorkerStartTimeout(WorkerStartError):
    """The worker did not say hello in time (it was killed)."""


class WorkerProtocolError(WorkerError):
    code = "protocol_error"


class WorkerCancelled(WorkerError):
    code = ErrorCode.CANCELLED

    def __init__(self, message: str = "Conversion was cancelled.", *, killed: bool) -> None:
        super().__init__(message)
        self.killed = killed
        """True if the worker did not stop in time and was killed."""


class RequestFailed(WorkerError):
    """The engine reported an error for the request. The worker is still usable."""

    def __init__(self, code: str, message: str, details: str | None = None) -> None:
        super().__init__(message, details=details)
        self.code = code


class _Eof:
    pass


_EOF = _Eof()
_Result = TypeVar("_Result", bound=BaseModel)


@dataclass
class _Pending:
    request_id: str
    cancel_sent_at: float | None = None


class WorkerClient:
    """One worker process. Requests are sent one at a time.

    The worker runs in its own process group (POSIX) so that killing it also stops
    any helper processes the engine started.
    """

    def __init__(
        self,
        command: Sequence[str],
        *,
        name: str = "worker",
        env: Mapping[str, str] | None = None,
        hello_timeout: float = DEFAULT_HELLO_TIMEOUT,
        cancel_grace: float = DEFAULT_CANCEL_GRACE,
    ) -> None:
        self.command = list(command)
        self.name = name
        self.env = env
        self.hello_timeout = hello_timeout
        self.cancel_grace = cancel_grace
        self.hello: HelloMessage | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._messages: queue.Queue[WorkerMessage | _Eof] = queue.Queue()
        self._stderr: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL_LINES)
        self._threads: list[threading.Thread] = []
        self._request_lock = threading.Lock()

    # --- lifecycle -------------------------------------------------------------------

    def start(self) -> HelloMessage:
        env = dict(os.environ if self.env is None else self.env)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        try:
            self._proc = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                **new_group_kwargs(),
            )
        except OSError as exc:
            raise WorkerStartError(f"Cannot start {self.name}: {exc}") from exc

        assert self._proc.stdout is not None and self._proc.stderr is not None
        self._spawn(self._read_stdout, self._proc.stdout, "stdout")
        self._spawn(self._read_stderr, self._proc.stderr, "stderr")

        message = self._next_message(time.monotonic() + self.hello_timeout)
        if message is None:
            self.kill()
            raise WorkerStartTimeout(
                f"{self.name} did not start within {self.hello_timeout:.0f} s.",
                details=self.stderr_tail(),
            )
        if isinstance(message, _Eof):
            raise WorkerStartError(
                f"{self.name} exited during startup ({self._exit_description()}).",
                details=self.stderr_tail(),
            )
        if not isinstance(message, HelloMessage):
            self.kill()
            raise WorkerProtocolError(f"{self.name} sent {message.type!r} instead of 'hello'.")
        if message.protocol_version != PROTOCOL_VERSION:
            self.close()
            raise WorkerStartError(
                f"{self.name} speaks protocol version {message.protocol_version}; "
                f"this application needs version {PROTOCOL_VERSION}. "
                "Reinstall the engine to update it."
            )
        self.hello = message
        return message

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int | None:
        return None if self._proc is None else self._proc.pid

    def close(self, grace: float = 5.0) -> None:
        """Ask the worker to exit; kill it if it does not exit within ``grace`` seconds."""
        proc = self._proc
        if proc is None:
            return
        if proc.poll() is None:
            try:
                self._write(ShutdownMessage())
                assert proc.stdin is not None
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                self.kill()
        self._join_threads()

    def kill(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            logger.error("%s (pid %s) did not die after kill", self.name, proc.pid)
        self._join_threads()

    def __enter__(self) -> WorkerClient:
        if self._proc is None:
            self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def stderr_tail(self, lines: int = 40) -> str:
        return "\n".join(list(self._stderr)[-lines:])

    # --- requests --------------------------------------------------------------------

    def info(self, timeout: float = DEFAULT_INFO_TIMEOUT) -> EngineInfo:
        request_id = uuid.uuid4().hex
        with self._request_lock:
            self._write(GetInfoMessage(id=request_id))
            result = self._await(request_id, InfoMessage, deadline=time.monotonic() + timeout)
        return result.info

    def convert(
        self,
        request: ConvertRequest,
        *,
        on_progress: ProgressCallback | None = None,
        on_log: LogCallback | None = None,
        cancel: threading.Event | None = None,
        timeout: float | None = None,
    ) -> ConvertedDocument:
        """Convert one document.

        Raises ``WorkerCancelled`` when ``cancel`` is set (the worker is killed if it
        does not stop within ``cancel_grace``), ``RequestFailed`` for engine errors and
        ``WorkerCrashed`` if the process dies.
        """
        request_id = uuid.uuid4().hex
        with self._request_lock:
            self._write(ConvertMessage(id=request_id, request=request))
            result = self._await(
                request_id,
                ConvertedMessage,
                deadline=None if timeout is None else time.monotonic() + timeout,
                on_progress=on_progress,
                on_log=on_log,
                cancel=cancel,
            )
        return result.document

    def prepare(
        self,
        *,
        on_progress: ProgressCallback | None = None,
        on_log: LogCallback | None = None,
        cancel: threading.Event | None = None,
        timeout: float | None = None,
    ) -> None:
        """Ask the engine to download or verify its models. Same errors as ``convert``."""
        request_id = uuid.uuid4().hex
        with self._request_lock:
            self._write(PrepareMessage(id=request_id))
            self._await(
                request_id,
                PreparedMessage,
                deadline=None if timeout is None else time.monotonic() + timeout,
                on_progress=on_progress,
                on_log=on_log,
                cancel=cancel,
            )

    def _await(
        self,
        request_id: str,
        result_type: type[_Result],
        *,
        deadline: float | None,
        on_progress: ProgressCallback | None = None,
        on_log: LogCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> _Result:
        pending = _Pending(request_id)
        while True:
            now = time.monotonic()
            if cancel is not None and cancel.is_set() and pending.cancel_sent_at is None:
                pending.cancel_sent_at = now
                self._write(CancelMessage(id=request_id))
            if (
                pending.cancel_sent_at is not None
                and now - pending.cancel_sent_at > self.cancel_grace
            ):
                self.kill()
                raise WorkerCancelled(
                    f"{self.name} did not stop within {self.cancel_grace:.0f} s; killed it.",
                    killed=True,
                )
            if deadline is not None and now > deadline:
                self.kill()
                raise WorkerTimeout(f"{self.name} did not answer in time and was killed.")

            message = self._next_message(now + 0.05)
            if message is None:
                continue
            if isinstance(message, _Eof):
                raise WorkerCrashed(
                    f"{self.name} exited unexpectedly ({self._exit_description()}).",
                    details=self.stderr_tail(),
                )
            if isinstance(message, ProgressMessage):
                if on_progress is not None and message.id == request_id:
                    on_progress(message.current, message.total, message.message)
            elif isinstance(message, LogMessage):
                logger.log(_LOG_LEVELS[message.level], "%s: %s", self.name, message.message)
                if on_log is not None:
                    on_log(message.level, message.message)
            elif isinstance(message, ErrorMessage):
                if message.id is None:
                    raise WorkerProtocolError(f"{self.name} rejected a message: {message.message}")
                if message.id != request_id:
                    continue
                if message.code == ErrorCode.CANCELLED:
                    raise WorkerCancelled(message.message, killed=False)
                raise RequestFailed(message.code, message.message, message.details)
            elif isinstance(message, result_type) and getattr(message, "id", None) == request_id:
                return message

    # --- plumbing --------------------------------------------------------------------

    def _write(self, message: BaseModel) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise WorkerError(f"{self.name} is not running.")
        try:
            proc.stdin.write(encode(message))
            proc.stdin.flush()
        except OSError as exc:
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            raise WorkerCrashed(
                f"{self.name} is not accepting requests ({self._exit_description()}).",
                details=self.stderr_tail(),
            ) from exc

    def _next_message(self, deadline: float) -> WorkerMessage | _Eof | None:
        try:
            return self._messages.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            return None

    def _spawn(self, target: Callable[[IO[str]], None], stream: IO[str], label: str) -> None:
        thread = threading.Thread(
            target=target, args=(stream,), name=f"{self.name}-{label}", daemon=True
        )
        thread.start()
        self._threads.append(thread)

    def _read_stdout(self, stream: IO[str]) -> None:
        try:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    self._messages.put(decode_worker_message(line))
                except ValidationError:
                    # Not a protocol message; keep it with the diagnostics.
                    self._stderr.append(f"[stdout] {line.rstrip()}")
        finally:
            self._messages.put(_EOF)

    def _read_stderr(self, stream: IO[str]) -> None:
        for line in stream:
            text = line.rstrip()
            self._stderr.append(text)
            logger.debug("%s: %s", self.name, text)

    def _join_threads(self) -> None:
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=5)

    def _exit_description(self) -> str:
        proc = self._proc
        if proc is None:
            return "not started"
        try:
            code = proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return "still running"
        if code < 0:
            try:
                return f"killed by signal {signal.Signals(-code).name}"
            except ValueError:
                return f"killed by signal {-code}"
        return f"exit code {code}"


_LOG_LEVELS = {
    LogLevel.DEBUG: logging.DEBUG,
    LogLevel.INFO: logging.INFO,
    LogLevel.WARNING: logging.WARNING,
    LogLevel.ERROR: logging.ERROR,
}
