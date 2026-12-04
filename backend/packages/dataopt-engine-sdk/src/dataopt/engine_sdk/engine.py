"""The interface every conversion engine adapter implements."""

from __future__ import annotations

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


@dataclass
class ConversionContext:
    """What an engine may use while converting.

    Engines must check ``is_cancelled`` (or call ``raise_if_cancelled``) between pages
    or other units of work. A worker that ignores cancellation is killed after a grace
    period, so the check makes cancellation clean, not merely possible.
    """

    workdir: Path
    report_progress: Callable[[int, int | None, str | None], None] = field(default=_ignore_progress)
    """``(current, total, message)``; ``total`` is ``None`` when unknown."""
    log: Callable[[LogLevel, str], None] = field(default=_ignore_log)
    is_cancelled: Callable[[], bool] = field(default=_never_cancelled)

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise ConversionCancelled()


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
        """Describe the engine. Must be cheap: no model loading, no downloads."""

    @abstractmethod
    def convert(self, request: ConvertRequest, context: ConversionContext) -> ConvertedDocument:
        """Convert one document.

        Write assets (images) under ``request.workdir``, preferably in ``assets/``, and
        list them in the result. Raise ``EngineError`` for expected failures.
        """
