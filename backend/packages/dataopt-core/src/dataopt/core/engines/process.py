"""Child processes in their own group, so a kill takes their children too."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import Any


def new_group_kwargs() -> dict[str, Any]:
    """``Popen`` arguments that start the child as the leader of a new process group."""
    if sys.platform == "win32":
        flags: int = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        return {"creationflags": flags | getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen[Any]) -> None:
    """Kill a process started with ``new_group_kwargs`` and everything it started."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.poll() is None:
            proc.kill()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()
