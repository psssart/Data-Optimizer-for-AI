"""Run the API server as a sidecar of the desktop app.

Handshake with the parent process:

1. The parent generates a random token and passes it in the ``DATAOPT_TOKEN``
   environment variable (never on the command line, where other users could see
   it in the process list). If it is missing, a token is generated and included
   in the ready message, which is convenient during development.
2. The server binds to loopback; with ``port=0`` the OS picks a free port.
3. Once it accepts connections, the server prints exactly one JSON line on stdout:
   ``{"event": "ready", "host": ..., "port": ..., "pid": ..., "api_version": ...}``.
   Logs go to stderr, so stdout stays machine-readable.
4. With ``exit_on_stdin_close``, the server shuts down when its stdin reaches EOF,
   so it never outlives a crashed parent.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import secrets
import socket
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

import uvicorn

from dataopt.server.api import API_VERSION, ServerConfig, close_app, create_app

TOKEN_ENV_VAR = "DATAOPT_TOKEN"


class ServeError(RuntimeError):
    pass


def ensure_loopback(host: str) -> None:
    if host == "localhost":
        return
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ServeError(f"Invalid host {host!r}; use 127.0.0.1 or ::1.") from exc
    if not address.is_loopback:
        raise ServeError(
            f"Refusing to listen on non-loopback address {host}: "
            "the API gives access to local files."
        )


class _SidecarServer(uvicorn.Server):
    def __init__(
        self,
        config: uvicorn.Config,
        ready_message: dict[str, object],
        ready_out: TextIO,
        before_shutdown: Callable[[], None],
    ) -> None:
        super().__init__(config)
        self._ready_message = ready_message
        self._ready_out = ready_out
        self._before_shutdown = before_shutdown

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if not self.should_exit:
            self._ready_out.write(json.dumps(self._ready_message) + "\n")
            self._ready_out.flush()

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        # First stop the running job and end the event streams; uvicorn would otherwise
        # wait for those open responses until its graceful-shutdown timeout.
        await asyncio.to_thread(self._before_shutdown)
        await super().shutdown(sockets=sockets)


def _watch_stdin(server: uvicorn.Server) -> None:
    try:
        while sys.stdin.buffer.read(4096):
            pass
    except (OSError, ValueError):
        pass
    server.should_exit = True


def run_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    settings_path: Path | None = None,
    exit_on_stdin_close: bool = False,
    log_level: str = "warning",
    ready_out: TextIO | None = None,
) -> None:
    ensure_loopback(host)
    env_token = os.environ.get(TOKEN_ENV_VAR)
    token = env_token or secrets.token_urlsafe(32)

    app = create_app(ServerConfig(token=token, settings_path=settings_path))
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        sock = socket.create_server((host, port), family=family)
    except OSError as exc:
        raise ServeError(f"Cannot listen on {host}:{port}: {exc}") from exc
    bound_port = sock.getsockname()[1]

    ready: dict[str, object] = {
        "event": "ready",
        "host": host,
        "port": bound_port,
        "pid": os.getpid(),
        "api_version": API_VERSION,
    }
    if env_token is None:
        ready["token"] = token

    config = uvicorn.Config(
        app, log_level=log_level, access_log=False, lifespan="off", timeout_graceful_shutdown=5
    )
    server = _SidecarServer(config, ready, ready_out or sys.stdout, lambda: close_app(app))
    if exit_on_stdin_close:
        threading.Thread(target=_watch_stdin, args=(server,), daemon=True).start()
    server.run(sockets=[sock])
