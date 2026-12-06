"""NVIDIA GPU detection through nvidia-smi."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from dataopt.engine_sdk import hardware
from dataopt.engine_sdk.hardware import NvidiaGpu, detect_nvidia_gpus, parse_nvidia_smi


def test_parse_nvidia_smi() -> None:
    output = "NVIDIA GeForce RTX 3070 Ti, 8192\nNVIDIA A100-SXM4-80GB, 81920\n\nTesla, [N/A]\n"
    assert parse_nvidia_smi(output) == [
        NvidiaGpu("NVIDIA GeForce RTX 3070 Ti", 8192),
        NvidiaGpu("NVIDIA A100-SXM4-80GB", 81920),
        NvidiaGpu("Tesla", None),
    ]
    assert parse_nvidia_smi("") == []
    assert NvidiaGpu("RTX", 8192).describe() == "RTX, 8 GB"
    assert NvidiaGpu("RTX", None).describe() == "RTX"


def test_detect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hardware, "find_nvidia_smi", lambda: Path("nvidia-smi"))

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="RTX, 8192\n", stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    assert detect_nvidia_gpus() == [NvidiaGpu("RTX", 8192)]

    def fail(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        raise OSError("no driver")

    monkeypatch.setattr(subprocess, "run", fail)
    assert detect_nvidia_gpus() == []

    monkeypatch.setattr(hardware, "find_nvidia_smi", lambda: None)
    assert detect_nvidia_gpus() == []


def test_no_nvidia_on_macos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(hardware, "find_nvidia_smi", lambda: Path("nvidia-smi"))
    assert detect_nvidia_gpus() == []


def test_stray_wsl_cuda_driver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wsl = tmp_path / "wsl"
    lib = tmp_path / "lib"
    lib.mkdir()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(hardware, "WSL_DRIVER_DIR", wsl)
    monkeypatch.setattr(hardware, "LINUX_LIB_DIRS", (lib,))
    (lib / "libcuda.so.1").write_text("")
    assert hardware.stray_wsl_cuda_driver() is None  # not WSL
    wsl.mkdir()
    assert hardware.stray_wsl_cuda_driver() == lib / "libcuda.so.1"
    (lib / "libcuda.so.1").unlink()
    assert hardware.stray_wsl_cuda_driver() is None
