"""Worker protocol: JSON lines over the worker's stdin and stdout.

The application starts ``python -m <engine module>`` inside the engine's environment.

1. The worker writes ``hello`` (protocol version, engine id, pid).
2. The application sends requests, one at a time: ``get_info``, ``prepare`` (download
   models) or ``convert``.
3. While working, the worker writes ``progress`` and ``log`` messages, then exactly
   one ``info``/``prepared``/``converted`` or ``error`` message carrying the request's id.
4. ``cancel`` may be sent at any time for the running request. ``shutdown``, or closing
   stdin, ends the worker.

Only protocol messages go to stdout. The worker redirects everything else (prints from
engine libraries, progress bars) to stderr, which the application keeps for diagnostics.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter

from dataopt.engine_sdk.engine import LogLevel
from dataopt.engine_sdk.models import ConvertedDocument, ConvertRequest, EngineInfo

PROTOCOL_VERSION = 1

# --- application -> worker --------------------------------------------------------------


class GetInfoMessage(BaseModel):
    type: Literal["get_info"] = "get_info"
    id: str


class ConvertMessage(BaseModel):
    type: Literal["convert"] = "convert"
    id: str
    request: ConvertRequest


class PrepareMessage(BaseModel):
    type: Literal["prepare"] = "prepare"
    id: str


class CancelMessage(BaseModel):
    type: Literal["cancel"] = "cancel"
    id: str


class ShutdownMessage(BaseModel):
    type: Literal["shutdown"] = "shutdown"


ParentMessage = Annotated[
    GetInfoMessage | PrepareMessage | ConvertMessage | CancelMessage | ShutdownMessage,
    Field(discriminator="type"),
]

# --- worker -> application --------------------------------------------------------------


class HelloMessage(BaseModel):
    type: Literal["hello"] = "hello"
    protocol_version: int
    engine_id: str
    pid: int


class ProgressMessage(BaseModel):
    type: Literal["progress"] = "progress"
    id: str
    current: int
    total: int | None = None
    message: str | None = None


class LogMessage(BaseModel):
    type: Literal["log"] = "log"
    id: str | None = None
    level: LogLevel
    message: str


class InfoMessage(BaseModel):
    type: Literal["info"] = "info"
    id: str
    info: EngineInfo


class ConvertedMessage(BaseModel):
    type: Literal["converted"] = "converted"
    id: str
    document: ConvertedDocument


class PreparedMessage(BaseModel):
    type: Literal["prepared"] = "prepared"
    id: str


class ErrorMessage(BaseModel):
    type: Literal["error"] = "error"
    id: str | None
    """``None`` when the failing line could not be parsed."""
    code: str
    message: str
    details: str | None = None
    """Traceback or other diagnostics for unexpected failures."""


WorkerMessage = Annotated[
    HelloMessage
    | ProgressMessage
    | LogMessage
    | InfoMessage
    | PreparedMessage
    | ConvertedMessage
    | ErrorMessage,
    Field(discriminator="type"),
]

_parent_adapter: TypeAdapter[ParentMessage] = TypeAdapter(ParentMessage)
_worker_adapter: TypeAdapter[WorkerMessage] = TypeAdapter(WorkerMessage)


def encode(message: BaseModel) -> str:
    """One protocol line, including the trailing newline."""
    return message.model_dump_json() + "\n"


def decode_parent_message(line: str) -> ParentMessage:
    """Raises ``pydantic.ValidationError`` for malformed lines."""
    return _parent_adapter.validate_json(line)


def decode_worker_message(line: str) -> WorkerMessage:
    """Raises ``pydantic.ValidationError`` for malformed lines."""
    return _worker_adapter.validate_json(line)
