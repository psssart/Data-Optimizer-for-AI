"""Finding the machine's NVIDIA GPUs, for choosing what to install and to explain devices.

Asks ``nvidia-smi``, which comes with the NVIDIA driver on Linux and Windows, and inside
WSL2 is provided by the Windows driver under ``/usr/lib/wsl/lib``. No GPU library is
loaded, so the check is cheap and safe in any process.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

WSL_NVIDIA_SMI = Path("/usr/lib/wsl/lib/nvidia-smi")


@dataclass(frozen=True)
class NvidiaGpu:
    name: str
    memory_mib: int | None
    """Total memory, if the driver reports it."""

    def describe(self) -> str:
        memory = f", {self.memory_mib / 1024:.0f} GB" if self.memory_mib else ""
        return f"{self.name}{memory}"


def find_nvidia_smi() -> Path | None:
    found = shutil.which("nvidia-smi")
    if found:
        return Path(found)
    if sys.platform == "linux" and WSL_NVIDIA_SMI.is_file():
        return WSL_NVIDIA_SMI
    return None


def detect_nvidia_gpus(timeout: float = 10.0) -> list[NvidiaGpu]:
    """The NVIDIA GPUs the driver reports; empty without a driver or on any failure."""
    if sys.platform == "darwin":
        return []
    smi = find_nvidia_smi()
    if smi is None:
        return []
    try:
        completed = subprocess.run(
            [str(smi), "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    return parse_nvidia_smi(completed.stdout)


def parse_nvidia_smi(output: str) -> list[NvidiaGpu]:
    """Parse ``--query-gpu=name,memory.total --format=csv,noheader,nounits`` output."""
    gpus: list[NvidiaGpu] = []
    for line in output.splitlines():
        name, _, memory = line.strip().rpartition(",")
        if not name:
            continue
        try:
            memory_mib: int | None = int(float(memory.strip()))
        except ValueError:
            memory_mib = None  # "[N/A]" on some laptop and WSL drivers
        gpus.append(NvidiaGpu(name=name.strip(), memory_mib=memory_mib))
    return gpus


def gpu_unused_message(
    engine: str,
    gpu_support_installed: bool,
    reason: str | None = None,
    detect: Callable[[], list[NvidiaGpu]] | None = None,
) -> str | None:
    """Why an engine ran on the CPU on a machine with an NVIDIA GPU; ``None`` without one.

    ``engine`` is the engine id, ``gpu_support_installed`` whether its GPU packages are
    there (if not, reinstalling adds them), ``reason`` what the GPU runtime reported.
    """
    gpus = (detect or detect_nvidia_gpus)()
    if not gpus:
        return None
    found = f"This computer has an NVIDIA GPU ({gpus[0].describe()}), but {engine} ran on the CPU"
    if not gpu_support_installed:
        return (
            f"{found}: it was installed without GPU support. Install it again to use the "
            f"GPU: dataopt engines install {engine}"
        )
    return f"{found}: the GPU runtime could not use it ({reason or 'no reason given'})."


WSL_DRIVER_DIR = Path("/usr/lib/wsl/lib")
LINUX_LIB_DIRS = (Path("/usr/lib/x86_64-linux-gnu"), Path("/usr/lib/aarch64-linux-gnu"))


def stray_wsl_cuda_driver() -> Path | None:
    """A Linux NVIDIA driver library installed inside WSL2, next to the Windows driver's.

    WSL's ``libcuda`` then loads that driver's PTX JIT compiler, and CUDA runtimes newer
    than it crash on their first call. Under WSL only the Windows driver's libraries, in
    ``/usr/lib/wsl/lib``, should be present.
    """
    if sys.platform != "linux" or not WSL_DRIVER_DIR.is_dir():
        return None
    for directory in LINUX_LIB_DIRS:
        for name in ("libnvidia-ptxjitcompiler.so.1", "libcuda.so.1"):
            path = directory / name
            if path.exists():
                return path
    return None
