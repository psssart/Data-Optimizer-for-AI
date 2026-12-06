"""Build the backend that the desktop installers bundle.

Produces ``apps/desktop/src-tauri/resources/backend/`` (or ``--out``):

    python/        a relocatable CPython (python-build-standalone, as ``uv python install``
                   fetches it) with dataopt-server and its locked dependencies installed
    wheels/        dataopt-engine-sdk and the engine adapters; the engine installer reads
                   them through DATAOPT_ENGINE_WHEELS (their own dependencies come from PyPI)
    runtime.json   what was built: versions, platform, Python, uv

The desktop app starts ``python -I -m dataopt.server.cli serve ...`` from it (see
``backend.rs``). Standard library only; needs ``uv`` on PATH. Run from anywhere:

    python3 packaging/build_backend.py [--expect-version 0.1.0] [--skip-smoke-test]

The result is for the platform the script runs on; build each installer on its own OS.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "backend"
DESKTOP = REPO / "apps" / "desktop"
DEFAULT_OUT = DESKTOP / "src-tauri" / "resources" / "backend"
PYTHON_VERSION = "3.12"
"""The bundled interpreter. Engine environments use their own (see the engine installer)."""

APP_PACKAGES = ["dataopt-engine-sdk", "dataopt-core", "dataopt-server"]
ENGINE_ADAPTERS = ["dataopt-engine-docling", "dataopt-engine-mineru", "dataopt-engine-marker"]
PYTHON_FLAGS = ["-I", "-B"]
"""How the app starts the interpreter (backend.rs): isolated from the user's Python
environment variables and site-packages, and never writing bytecode."""
MARKER = ".dataopt-backend-build"
"""Marks an output directory this script made, so it is the only kind it deletes."""

# Not needed by a headless server (stdlib packages, under Lib/ or lib/python3.x/).
PRUNE_STDLIB = ["idlelib", "tkinter", "turtledemo", "test", "ensurepip", "lib2to3"]
# Top-level directories of the distribution: headers, import libraries, man pages, terminfo.
PRUNE_TOP = ["include", "libs", "share", "tcl", "lib/pkgconfig"]
KEEP_SCRIPTS = {"uv", "uv.exe"}
"""Console scripts carry the build machine's paths; the uv binary is the one the app needs."""
TK_FILE = re.compile(r"^(_tkinter.*|(lib)?(tcl|tk)\d.*\.(so|dylib|dll|lib|a)|libtcl\d.*)$")
TK_DIR = re.compile(r"^(tcl|tk|itcl|thread|tdbc\w*)\d[\d.]*$", re.IGNORECASE)
COPYLEFT_MODULES = {"_dbm": "Berkeley DB 6 (AGPL-3.0)", "_gdbm": "GNU dbm (GPL-3.0)"}
"""Extension modules that link copyleft libraries into the runtime. Nothing uses them (``dbm``
falls back to ``dbm.dumb``), so they are removed; see docs/licenses.md."""
COPYLEFT_FILE = re.compile(r"^_g?dbm\b.*\.(so|pyd)$")
FULL_VERSION_DIR = re.compile(r"^cpython-\d+\.\d+\.\d+")


def log(message: str) -> None:
    print(f"[build-backend] {message}", flush=True)


def run(args: list[str | Path], cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
    printable = " ".join(str(a) for a in args)
    log(f"$ {printable}")
    result = subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        env=env,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"command failed ({result.returncode}): {printable}")
    return result.stdout


# --- versions ------------------------------------------------------------------------


def project_version(pyproject: Path) -> str:
    with pyproject.open("rb") as f:
        return str(tomllib.load(f)["project"]["version"])


def check_versions(expected: str | None) -> str:
    """Every package and the desktop app carry the same version; return it."""
    versions = {
        "apps/desktop/src-tauri/tauri.conf.json": json.loads(
            (DESKTOP / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
        )["version"],
        "apps/desktop/package.json": json.loads(
            (DESKTOP / "package.json").read_text(encoding="utf-8")
        )["version"],
    }
    cargo = (DESKTOP / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', cargo, re.MULTILINE)
    versions["apps/desktop/src-tauri/Cargo.toml"] = match.group(1) if match else "?"
    for name in APP_PACKAGES:
        path = BACKEND / "packages" / name / "pyproject.toml"
        versions[str(path.relative_to(REPO))] = project_version(path)
    for name in ENGINE_ADAPTERS:
        path = BACKEND / "packages" / "engines" / name / "pyproject.toml"
        versions[str(path.relative_to(REPO))] = project_version(path)
    distinct = set(versions.values())
    if expected is not None:
        distinct.add(expected)
    if len(distinct) != 1:
        lines = "\n".join(f"  {v:10} {k}" for k, v in sorted(versions.items()))
        wanted = f" (expected {expected})" if expected else ""
        raise SystemExit(f"Versions differ{wanted}:\n{lines}")
    return distinct.pop()


# --- steps ---------------------------------------------------------------------------


def clean(out: Path) -> None:
    if out.exists():
        if not (out / MARKER).is_file() and any(out.iterdir()):
            raise SystemExit(f"{out} exists and was not made by this script; not deleting it.")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).write_text("generated by packaging/build_backend.py\n", encoding="utf-8")


def install_python(work: Path, out: Path) -> Path:
    """Fetch the standalone CPython and copy it to ``out/python``; return its executable."""
    downloads = work / "pythons"
    run(["uv", "python", "install", PYTHON_VERSION, "--install-dir", downloads, "--no-bin"])
    # uv also adds a cpython-3.12-<platform> alias of the newest patch release: a symlink on
    # Linux and macOS, a junction on Windows (not a symlink to is_symlink()). Take the full version.
    candidates = sorted(
        p for p in downloads.iterdir() if p.is_dir() and FULL_VERSION_DIR.match(p.name)
    )
    if len(candidates) != 1:
        raise SystemExit(f"Expected one CPython in {downloads}, found {candidates}")
    target = out / "python"
    shutil.copytree(candidates[0], target, symlinks=True)
    for marker in target.rglob("EXTERNALLY-MANAGED"):
        marker.unlink()  # a private interpreter: we install into it
    if sys.platform != "win32":
        # bin/python3 -> python3.12: make python3 the real file, the name the app starts.
        bin_dir = target / "bin"
        real = (bin_dir / "python3").resolve()
        (bin_dir / "python3").unlink()
        real.rename(bin_dir / "python3")
    python = interpreter(target)
    if not python.is_file():
        raise SystemExit(f"No interpreter at {python}")
    return python


def interpreter(python_dir: Path) -> Path:
    if sys.platform == "win32":
        return python_dir / "python.exe"
    return python_dir / "bin" / "python3"


def stdlib_dir(python: Path) -> Path:
    out = run([python, "-I", "-c", "import sysconfig; print(sysconfig.get_paths()['stdlib'])"])
    return Path(out.strip())


def site_packages(python: Path) -> Path:
    out = run([python, "-I", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"])
    return Path(out.strip())


def remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def interpreter_works(python: Path) -> bool:
    result = subprocess.run(
        [str(python), "-I", "-c", "import ssl, sqlite3, ctypes, dataopt.server.cli"],
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


def slim(python: Path, python_dir: Path) -> None:
    """Remove what the server never uses, and every symlink: installers copy their targets,
    which would duplicate the interpreter."""
    stdlib, packages = stdlib_dir(python), site_packages(python)
    for name in PRUNE_STDLIB:
        remove(stdlib / name)
    for name in PRUNE_TOP:
        remove(python_dir / name)
    for path in packages.iterdir():
        if path.name == "pip" or path.name.startswith("pip-"):
            remove(path)
    scripts = python_dir / ("Scripts" if sys.platform == "win32" else "bin")
    for path in scripts.iterdir():
        if path.name not in KEEP_SCRIPTS and path != python:
            remove(path)
    for path in sorted(python_dir.rglob("*"), reverse=True):  # children before parents
        if path.is_symlink():
            path.unlink()  # aliases such as libpython3.12.so -> libpython3.12.so.1.0
        elif path.is_dir() and TK_DIR.match(path.name):
            remove(path)
        elif path.is_file() and (TK_FILE.match(path.name) or COPYLEFT_FILE.match(path.name)):
            path.unlink()
    # The interpreter is linked statically on Linux and macOS; libpython is only for
    # embedding. Drop it only if the interpreter still works without it.
    for library in [*python_dir.glob("lib/libpython3*"), *python_dir.glob("lib/Python*")]:
        aside = library.with_name(library.name + ".removed")
        library.rename(aside)
        if interpreter_works(python):
            remove(aside)
        else:
            aside.rename(library)
    if not interpreter_works(python):
        raise SystemExit("The interpreter does not work after slimming it.")
    for module, library in COPYLEFT_MODULES.items():
        probe = subprocess.run([str(python), "-I", "-c", f"import {module}"], capture_output=True)
        if probe.returncode == 0:
            raise SystemExit(f"{module} is built into this interpreter and links {library}.")
    links = [p for p in python_dir.rglob("*") if p.is_symlink()]
    if links:
        raise SystemExit(f"Symlinks left in the runtime: {links[:5]}")
    compile_bytecode(python, python_dir)


def compile_bytecode(python: Path, python_dir: Path) -> None:
    """Compile every module ahead of time. ``unchecked-hash`` files stay valid when an
    installer changes file times; the app runs Python with ``-B``, so it never writes any
    (an install directory may be read-only, and on macOS the app is signed)."""
    for path in python_dir.rglob("__pycache__"):
        shutil.rmtree(path)
    result = subprocess.run(
        [str(python), "-I", "-m", "compileall", "-q", "-j", "0",
         "--invalidation-mode", "unchecked-hash", str(python_dir)],
        capture_output=True, encoding="utf-8", errors="replace", check=False,
    )  # fmt: skip
    if result.returncode != 0:
        # A few packages ship files that are not meant to compile (templates, py2 samples).
        log("compileall reported files it cannot compile:\n" + result.stdout[-2000:])


def install_app(python: Path, work: Path) -> None:
    requirements = work / "requirements.txt"
    run(
        [
            "uv", "export", "--frozen", "--no-dev", "--no-editable", "--no-emit-workspace",
            "--package", "dataopt-server", "--format", "requirements-txt",
            "--output-file", requirements,
        ],
        cwd=BACKEND,
    )  # fmt: skip
    app_wheels = work / "app-wheels"
    for name in APP_PACKAGES:
        run(["uv", "build", "--wheel", "--package", name, "--out-dir", app_wheels], cwd=BACKEND)
    pip = ["uv", "pip", "install", "--python", python, "--compile-bytecode", "--no-config"]
    run([*pip, "--require-hashes", "-r", requirements])
    run([*pip, "--no-deps", *sorted(app_wheels.glob("*.whl"))])


def build_engine_wheels(out: Path) -> None:
    wheels = out / "wheels"
    run(["uv", "build", "--wheel", "--package", "dataopt-engine-sdk", "--out-dir", wheels],
        cwd=BACKEND)  # fmt: skip
    for name in ENGINE_ADAPTERS:
        adapter = BACKEND / "packages" / "engines" / name
        run(["uv", "build", "--wheel", "--out-dir", wheels, adapter])
    for leftover in wheels.glob(".gitignore"):
        leftover.unlink()


def describe(python: Path, version: str, out: Path) -> dict[str, object]:
    python_version = run([python, "-I", "-c", "import sys; print(sys.version.split()[0])"]).strip()
    uv_version = run(
        [python, "-I", "-c", "from importlib.metadata import version; print(version('uv'))"]
    ).strip()
    info: dict[str, object] = {
        "version": version,
        "python": python_version,
        "uv": uv_version,
        "platform": sys.platform,
        "machine": platform.machine(),
        "wheels": sorted(p.name for p in (out / "wheels").glob("*.whl")),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (out / "runtime.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return info


def size_of(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


# --- smoke test ----------------------------------------------------------------------


def smoke_test(python: Path, out: Path) -> None:
    """Start the server like the app does, call the API, and list the engines."""
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="dataopt-smoke-") as data:
        env = {
            k: v for k, v in os.environ.items() if not k.startswith(("DATAOPT_", "PYTHON", "UV_"))
        }
        env.update(
            DATAOPT_DATA_DIR=data,
            DATAOPT_ENGINE_WHEELS=str(out / "wheels"),
            DATAOPT_TOKEN="smoke-test-token-0123456789abcdef",
        )
        cli = [python, *PYTHON_FLAGS, "-m", "dataopt.server.cli"]
        listing = json.loads(run([*cli, "engines", "--json"], env=env))
        ids = {engine["id"] for engine in listing}
        missing = {"docling", "mineru", "marker"} - ids
        if missing:
            raise SystemExit(f"Smoke test: engines missing from the listing: {sorted(missing)}")

        server = subprocess.Popen(
            [*cli, "serve", "--port", "0", "--exit-on-stdin-close"],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            encoding="utf-8", errors="replace",
        )  # fmt: skip
        try:
            assert server.stdout is not None and server.stdin is not None
            ready = json.loads(server.stdout.readline())
            base = f"http://{ready['host']}:{ready['port']}/api/v1"
            request = urllib.request.Request(
                f"{base}/engines", headers={"Authorization": f"Bearer {env['DATAOPT_TOKEN']}"}
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                if response.status != 200:
                    raise SystemExit(f"Smoke test: GET /engines returned {response.status}")
            server.stdin.close()
            server.wait(timeout=30)
        finally:
            if server.poll() is None:
                server.kill()
        written = [p for p in out.rglob("*.pyc") if p.stat().st_mtime > started]
        if written:
            raise SystemExit(f"Smoke test: the server wrote bytecode: {written[:3]}")
        log(f"smoke test passed: engines {sorted(ids)}, server answered on {base}")


# --- main ----------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--expect-version", help="fail unless every package has this version (release tag)"
    )
    parser.add_argument("--skip-smoke-test", action="store_true")
    args = parser.parse_args(argv)

    if shutil.which("uv") is None:
        raise SystemExit("uv is required: https://docs.astral.sh/uv/")
    expected = args.expect_version.removeprefix("v") if args.expect_version else None
    version = check_versions(expected)
    out: Path = args.out.resolve()
    log(f"building backend {version} for {sys.platform}/{platform.machine()} into {out}")

    clean(out)
    with tempfile.TemporaryDirectory(prefix="dataopt-build-") as tmp:
        work = Path(tmp)
        python = install_python(work, out)
        install_app(python, work)
        slim(python, out / "python")
    build_engine_wheels(out)
    info = describe(python, version, out)
    if not args.skip_smoke_test:
        smoke_test(python, out)
    log(f"done: Python {info['python']}, uv {info['uv']}, {size_of(out) / 1e6:.0f} MB in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
