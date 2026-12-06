"""End-to-end: start the real server as a subprocess, the same way the desktop app will."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

from dataopt.server.serve import ServeError, ensure_loopback

TOKEN = "s" * 43


def start_server(
    tmp_path: Path, env_token: str | None
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    env = {k: v for k, v in os.environ.items() if k != "DATAOPT_TOKEN"}
    if env_token is not None:
        env["DATAOPT_TOKEN"] = env_token
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "dataopt.server.cli",
            "--settings",
            str(tmp_path / "settings.json"),
            "serve",
            "--port",
            "0",
            "--exit-on-stdin-close",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None
    line = proc.stdout.readline()
    assert line, "server exited before becoming ready"
    return proc, json.loads(line)


def stop(proc: subprocess.Popen[str]) -> int:
    assert proc.stdin is not None
    proc.stdin.close()
    try:
        return proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise


def test_sidecar_handshake_and_shutdown_on_stdin_close(tmp_path: Path) -> None:
    proc, ready = start_server(tmp_path, env_token=TOKEN)
    try:
        assert ready["event"] == "ready"
        assert ready["host"] == "127.0.0.1"
        if sys.platform == "win32":
            # A venv's python.exe is a launcher that runs the interpreter as its child.
            assert isinstance(ready["pid"], int) and ready["pid"] > 0
        else:
            assert ready["pid"] == proc.pid
        assert "token" not in ready, "a token supplied by the parent must not be echoed"

        base = f"http://127.0.0.1:{ready['port']}/api/v1"
        assert httpx.get(f"{base}/health").json()["status"] == "ok"
        assert httpx.get(f"{base}/settings").status_code == 401
        authed = httpx.get(f"{base}/settings", headers={"Authorization": f"Bearer {TOKEN}"})
        assert authed.status_code == 200
    finally:
        code = stop(proc)
    assert code == 0


def test_generated_token_is_reported_when_not_supplied(tmp_path: Path) -> None:
    proc, ready = start_server(tmp_path, env_token=None)
    try:
        token = ready["token"]
        assert len(token) >= 32
        response = httpx.get(
            f"http://127.0.0.1:{ready['port']}/api/v1/settings",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
    finally:
        stop(proc)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "127.0.0.5"])
def test_loopback_hosts_are_accepted(host: str) -> None:
    ensure_loopback(host)


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "::", "example.com"])
def test_non_loopback_hosts_are_refused(host: str) -> None:
    with pytest.raises(ServeError):
        ensure_loopback(host)
