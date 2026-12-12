"""The interface every conversion engine adapter implements."""

from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import ClassVar

from dataopt.engine_sdk.models import ConvertedDocument, ConvertRequest, EngineInfo


class ErrorCode(StrEnum):
    """Machine-readable failure reasons shared by engines, workers and the pipeline."""

    INVALID_REQUEST = "invalid_request"
    INVALID_OPTIONS = "invalid_options"
    ENGINE_UNAVAILABLE = "engine_unavailable"
    PASSWORD_REQUIRED = "password_required"
    UNSUPPORTED_DOCUMENT = "unsupported_document"
    UNSUPPORTED_FORMAT = "unsupported_format"
    """The engine does not read this kind of file at all (see ``Capabilities.formats``)."""
    CONVERSION_FAILED = "conversion_failed"
    CANCELLED = "cancelled"
    INTERNAL = "internal"


class EngineError(Exception):
    """A failure the engine understands and can describe."""

    def __init__(self, code: ErrorCode | str, message: str) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = message


class ConversionCancelled(EngineError):
    def __init__(self, message: str = "Conversion was cancelled.") -> None:
        super().__init__(ErrorCode.CANCELLED, message)


class LogLevel(StrEnum):
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


def _ignore_progress(current: int, total: int | None, message: str | None) -> None:
    return None


def _ignore_log(level: LogLevel, message: str) -> None:
    return None


def _never_cancelled() -> bool:
    return False


@dataclass(kw_only=True)
class TaskContext:
    """What an engine may use during a long task (conversion, model download).

    Engines must check ``is_cancelled`` (or call ``raise_if_cancelled``) between pages
    or other units of work. A worker that ignores cancellation is killed after a grace
    period, so the check makes cancellation clean, not merely possible.
    """

    report_progress: Callable[[int, int | None, str | None], None] = field(default=_ignore_progress)
    """``(current, total, message)``; ``total`` is ``None`` when unknown."""
    log: Callable[[LogLevel, str], None] = field(default=_ignore_log)
    is_cancelled: Callable[[], bool] = field(default=_never_cancelled)

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise ConversionCancelled()


@dataclass(kw_only=True)
class ConversionContext(TaskContext):
    workdir: Path


MODELS_DIR_ENV_VAR = "DATAOPT_ENGINE_MODELS_DIR"
"""Set by the application for every worker: where the engine keeps its model weights."""


def models_dir() -> Path | None:
    """The engine's model directory, or ``None`` when run outside the application."""
    value = os.environ.get(MODELS_DIR_ENV_VAR)
    return Path(value) if value else None


DOWNLOAD_RETRY_DELAYS = (5.0, 15.0, 45.0)
"""Seconds to wait before each retry of a model download that failed on the network.

Model servers time out now and then on a slow connection (Docling reads modelscope.cn with a
30 s timeout). Hugging Face and the engines' own downloaders skip finished files, so a retry
resumes where the last attempt stopped.
"""

_CANCEL_POLL_SECONDS = 0.1


def download_with_retries(label: str, download: Callable[[], object], context: TaskContext) -> None:
    """Run one model download step, retrying network errors after ``DOWNLOAD_RETRY_DELAYS``.

    Network errors are ``OSError``s (requests' and huggingface_hub's errors derive from it).
    Any other error, and the last network error, becomes an ``EngineError`` naming ``label``.
    Cancellation is honoured while waiting.
    """
    attempts = len(DOWNLOAD_RETRY_DELAYS) + 1
    for attempt in range(1, attempts + 1):
        try:
            download()
            return
        except OSError as exc:
            if attempt == attempts:
                raise EngineError(
                    ErrorCode.INTERNAL,
                    f"Cannot download {label} after {attempts} attempts: {exc}",
                ) from exc
            delay = DOWNLOAD_RETRY_DELAYS[attempt - 1]
            context.log(
                LogLevel.WARNING,
                f"downloading {label} failed ({exc}); retrying in {delay:g} s"
                f" (attempt {attempt + 1} of {attempts})",
            )
            deadline = time.monotonic() + delay
            while (left := deadline - time.monotonic()) > 0:
                context.raise_if_cancelled()
                time.sleep(min(_CANCEL_POLL_SECONDS, left))
            context.raise_if_cancelled()
        except Exception as exc:
            raise EngineError(ErrorCode.INTERNAL, f"Cannot download {label}: {exc}") from exc


class ConversionEngine(ABC):
    """A PDF-to-Markdown engine adapter.

    Adapters run inside the engine's own virtual environment, in a worker process
    started by the application (see ``dataopt.engine_sdk.worker``). They may import
    heavy libraries freely; the application never imports them.
    """

    id: ClassVar[str]
    """Stable engine id, e.g. ``docling``. Must match the application's engine registry."""

    @abstractmethod
    def get_info(self) -> EngineInfo:
        """Describe the engine. Must be cheap: no model loading, no downloads.

        Report ``available=False`` with a reason in ``problems`` when models are missing.
        """

    def prepare(self, context: TaskContext) -> None:
        """Download or verify everything the engine needs to convert offline.

        Called after installation and on request, never during a conversion. Must be
        safe to repeat. Store models under ``models_dir()``.
        """
        return None

    @abstractmethod
    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        """Convert one document.

        Write assets (images) under ``request.workdir``, preferably in ``assets/``, and
        list them in the result. Raise ``EngineError`` for expected failures.
        """
