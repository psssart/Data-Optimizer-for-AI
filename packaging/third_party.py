"""Check the licenses of the third-party code the installers ship, and write its notices.

    python3 packaging/third_party.py --check [python] [rust] [npm]
    python3 packaging/third_party.py --out apps/desktop/src-tauri/resources/THIRD_PARTY_NOTICES.md

What is checked (the policy and the audit are in docs/licenses.md):

* python: the runtime dependencies of ``dataopt-server`` (``uv export --no-dev``), read from the
  environment of ``--python``: by default the bundled interpreter (packaging/build_backend.py)
  if it exists, else this one (``uv run`` in ``backend/``). Plus CPython and the native
  libraries of python-build-standalone (packaging/licenses/).
* rust: the crates the desktop binary links (normal dependencies of ``Cargo.lock``); all
  platforms with ``--check``, this platform's when writing notices.
* npm: the production packages of ``apps/desktop/package-lock.json`` (needs ``npm ci``).

Every license must be an SPDX expression that the allowlist satisfies; anything else fails
until it is reviewed and added to ``OVERRIDES``. Engines, their models and tokenizer files are
not shipped: the app downloads them on demand and shows their licenses first.

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND = REPO / "backend"
DESKTOP = REPO / "apps" / "desktop"
TAURI = DESKTOP / "src-tauri"
LICENSES = Path(__file__).resolve().parent / "licenses"
BUNDLED_PYTHON = (
    TAURI / "resources" / "backend" / "python" / "python.exe"
    if sys.platform == "win32"
    else TAURI / "resources" / "backend" / "python" / "bin" / "python3"
)
ECOSYSTEMS = ("python", "rust", "npm")

ALLOWED = {
    "0BSD", "Apache-2.0", "BlueOak-1.0.0", "BSD-2-Clause", "BSD-3-Clause", "BSL-1.0",
    "CC-BY-4.0", "CC0-1.0", "CNRI-Python", "ISC", "MIT", "MIT-0", "MPL-2.0", "PSF-2.0",
    "Python-2.0", "Unicode-3.0", "Unicode-DFS-2016", "Unlicense", "Zlib",
}  # fmt: skip
"""Permissive licenses, plus MPL-2.0 (file-level copyleft: fine while the files are shipped
unmodified, and their source is public). No GPL, LGPL or AGPL: see docs/licenses.md."""

OVERRIDES: dict[tuple[str, str], tuple[str, str]] = {
    ("python", "pypdfium2"): (
        "Apache-2.0 OR BSD-3-Clause",
        "Metadata says 'BSD-3-Clause, Apache-2.0, dependency licenses'. pypdfium2 is "
        "Apache-2.0 or BSD-3-Clause; the PDFium binary it ships and the libraries PDFium is "
        "built with are permissive (BSD-3-Clause, Apache-2.0, MIT, FTL, Unicode, libpng, "
        "libtiff, Zlib). Their texts are in the package and below.",
    ),
}
"""Reviewed licenses that metadata does not state as a usable SPDX expression:
(ecosystem, name) -> (expression, reason)."""

PYTHON_CLASSIFIERS = {
    "Apache Software License": "Apache-2.0",
    "BSD License": None,  # BSD-2 or BSD-3: ambiguous, needs an override
    "ISC License (ISCL)": "ISC",
    "MIT License": "MIT",
    "MIT No Attribution License (MIT-0)": "MIT-0",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "Python Software Foundation License": "PSF-2.0",
    "The Unlicense (Unlicense)": "Unlicense",
}
LEGACY_NAMES = {
    "MIT License": "MIT",
    "Apache 2.0": "Apache-2.0",
    "Apache License 2.0": "Apache-2.0",
}
LICENSE_FILE = re.compile(
    r"^(LICEN[CS]E|COPYING|NOTICE|COPYRIGHT|UNLICENSE|AUTHORS)([-._].*)?$", re.IGNORECASE
)


@dataclass
class Component:
    ecosystem: str
    name: str
    version: str
    license: str | None
    source: str = ""
    texts: list[tuple[str, str]] = field(default_factory=list)
    note: str = ""


def log(message: str) -> None:
    print(f"[third-party] {message}", file=sys.stderr, flush=True)


def run(args: list[str | Path], cwd: Path | None = None) -> str:
    result = subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"command failed ({result.returncode}): {' '.join(map(str, args))}")
    return result.stdout


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def license_files(directory: Path) -> list[tuple[str, str]]:
    if not directory.is_dir():
        return []
    return [
        (p.name, read_text(p))
        for p in sorted(directory.iterdir())
        if p.is_file() and LICENSE_FILE.match(p.name)
    ]


# --- SPDX expressions ----------------------------------------------------------------


def tokenize(expression: str) -> list[str]:
    return re.findall(r"\(|\)|[A-Za-z0-9.+:-]+", expression)


def parse(expression: str) -> object:
    """Parse an SPDX expression into nested ``("OR"|"AND", [..])`` tuples and id strings;
    ``WITH`` exceptions are kept on the id. Raises ``ValueError`` on anything else."""
    tokens = tokenize(expression)
    if "".join(tokens) != re.sub(r"\s+", "", expression):
        raise ValueError(f"not an SPDX expression: {expression!r}")
    position = 0

    def peek() -> str | None:
        return tokens[position] if position < len(tokens) else None

    def take() -> str:
        nonlocal position
        if position >= len(tokens):
            raise ValueError(f"unexpected end: {expression!r}")
        position += 1
        return tokens[position - 1]

    def operand() -> object:
        token = take()
        if token == "(":
            node = disjunction()
            if take() != ")":
                raise ValueError(f"missing ')': {expression!r}")
            return node
        if token.upper() in ("AND", "OR", "WITH", ")"):
            raise ValueError(f"unexpected {token!r}: {expression!r}")
        if (peek() or "").upper() == "WITH":
            take()
            return f"{token} WITH {take()}"
        return token

    def conjunction() -> object:
        items = [operand()]
        while (peek() or "").upper() == "AND":
            take()
            items.append(operand())
        return items[0] if len(items) == 1 else ("AND", items)

    def disjunction() -> object:
        items = [conjunction()]
        while (peek() or "").upper() == "OR":
            take()
            items.append(conjunction())
        return items[0] if len(items) == 1 else ("OR", items)

    node = disjunction()
    if position != len(tokens):
        raise ValueError(f"trailing {tokens[position]!r}: {expression!r}")
    return node


def satisfied(node: object) -> bool:
    if isinstance(node, str):
        return node.split(" WITH ")[0] in ALLOWED
    assert isinstance(node, tuple)
    operator, items = node
    results = [satisfied(item) for item in items]
    return any(results) if operator == "OR" else all(results)


def allowed(expression: str | None) -> bool:
    if not expression:
        return False
    try:
        return satisfied(parse(expression))
    except ValueError:
        return False


def is_expression(text: str) -> bool:
    try:
        parse(text)
    except ValueError:
        return False
    return len(text) < 200 and "\n" not in text


# --- Python --------------------------------------------------------------------------

READER = r"""
import importlib.metadata as md, json, platform, sys, sysconfig
from pathlib import Path
wanted = json.loads(sys.argv[1])
names = {d.metadata["Name"].lower().replace("_", "-"): d for d in md.distributions()}
out = {"python": platform.python_version(), "packages": {}, "cpython_license": None}
for name in wanted:
    dist = names.get(name)
    if dist is None:
        continue
    meta = dist.metadata
    files = []
    for f in dist.files or []:
        parts = [p.lower() for p in f.parts]
        if any(p.endswith(".dist-info") for p in parts[:-1]) and (
            "licenses" in parts or "license_files" in parts
            or f.name.upper().startswith(("LICEN", "COPYING", "NOTICE", "AUTHORS"))
        ):
            text = Path(f.locate()).read_text(encoding="utf-8", errors="replace")
            files.append(["/".join(f.parts[1:]), text])
    urls = [u.split(",", 1)[-1].strip() for u in (meta.get_all("Project-URL") or [])]
    out["packages"][name] = {
        "version": dist.version,
        "expression": meta.get("License-Expression"),
        "license": meta.get("License"),
        "classifiers": [c.split(" :: ")[-1] for c in (meta.get_all("Classifier") or [])
                        if c.startswith("License :: ")],
        "source": meta.get("Home-page") or (urls[0] if urls else ""),
        "files": files,
    }
stdlib = Path(sysconfig.get_paths()["stdlib"])
for candidate in (stdlib / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE.txt"):
    if candidate.is_file():
        out["cpython_license"] = candidate.read_text(encoding="utf-8", errors="replace")
        break
print(json.dumps(out))
"""


def exported_requirements() -> list[tuple[str, str, bool]]:
    """(name, version, has_marker) of the server's locked runtime dependencies."""
    text = run(
        ["uv", "export", "--frozen", "--no-dev", "--no-editable", "--no-emit-workspace",
         "--no-hashes", "--package", "dataopt-server", "--format", "requirements-txt"],
        cwd=BACKEND,
    )  # fmt: skip
    requirements = []
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)\s*(;.*)?", line.strip())
        if match:
            name = match.group(1).lower().replace("_", "-").replace(".", "-")
            requirements.append((name, match.group(2), bool(match.group(3))))
    if not requirements:
        raise SystemExit("uv export listed no requirements")
    return requirements


def python_license(name: str, info: dict[str, object]) -> str | None:
    expression = info.get("expression")
    if isinstance(expression, str) and expression.strip():
        return expression.strip()
    raw = info.get("license")
    if isinstance(raw, str) and raw.strip():
        raw = raw.strip()
        first = raw.splitlines()[0].strip()  # some put the whole text here: "MIT License\n\n..."
        if first in LEGACY_NAMES:
            return LEGACY_NAMES[first]
        if is_expression(raw):
            return raw
    classifiers = info.get("classifiers")
    if not isinstance(classifiers, list):
        return None
    mapped = {PYTHON_CLASSIFIERS.get(c) for c in classifiers}
    if len(mapped) == 1 and None not in mapped:
        return mapped.pop()
    return None


def python_components(python: Path) -> tuple[list[Component], str, str | None]:
    """The packages, the Python version and CPython's license text."""
    requirements = exported_requirements()
    names = [name for name, _, _ in requirements]
    data = json.loads(run([python, "-I", "-c", READER, json.dumps(names)]))
    components = []
    for name, version, has_marker in requirements:
        info = data["packages"].get(name)
        if info is None:
            if has_marker:
                continue  # an environment marker excludes it on this platform
            raise SystemExit(f"{name} {version} is not installed in {python}")
        if info["version"] != version:
            raise SystemExit(f"{name}: {info['version']} installed, {version} locked ({python})")
        components.append(
            Component(
                "python", name, version, python_license(name, info), str(info["source"] or ""),
                [(path, text) for path, text in info["files"]],
            )
        )  # fmt: skip
    return components, data["python"], data["cpython_license"]


# --- Rust ----------------------------------------------------------------------------


def host_triple() -> str:
    for line in run(["rustc", "-vV"]).splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit("rustc -vV printed no host triple")


def rust_components(all_platforms: bool) -> list[Component]:
    args: list[str | Path] = ["cargo", "metadata", "--format-version", "1", "--locked",
                              "--manifest-path", TAURI / "Cargo.toml"]  # fmt: skip
    if not all_platforms:
        args += ["--filter-platform", host_triple()]
    metadata = json.loads(run(args))
    packages = {p["id"]: p for p in metadata["packages"]}
    nodes = {n["id"]: n for n in metadata["resolve"]["nodes"]}
    members = set(metadata["workspace_members"])
    seen: set[str] = set()
    stack = list(members)
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        for dep in nodes[node]["deps"]:
            if any(kind["kind"] is None for kind in dep["dep_kinds"]):  # normal, not dev/build
                stack.append(dep["pkg"])
    components = []
    for package_id in sorted(seen - members, key=lambda i: (packages[i]["name"], i)):
        package = packages[package_id]
        expression = package.get("license")
        if expression:
            expression = re.sub(r"\s*/\s*", " OR ", expression)  # old "MIT/Apache-2.0"
        directory = Path(package["manifest_path"]).parent
        texts = license_files(directory)
        if package.get("license_file"):
            extra = directory / package["license_file"]
            if extra.is_file() and extra.name not in {n for n, _ in texts}:
                texts.append((extra.name, read_text(extra)))
        components.append(
            Component(
                "rust", package["name"], package["version"], expression,
                package.get("repository") or f"https://crates.io/crates/{package['name']}",
                texts,
            )
        )  # fmt: skip
    return components


# --- npm -----------------------------------------------------------------------------


def npm_components() -> list[Component]:
    lock = json.loads((DESKTOP / "package-lock.json").read_text(encoding="utf-8"))
    components = []
    for path, entry in sorted(lock["packages"].items()):
        if not path or entry.get("dev") or entry.get("devOptional") or entry.get("link"):
            continue
        name = entry.get("name") or path.rsplit("node_modules/", 1)[-1]
        directory = DESKTOP / path
        if not directory.is_dir():
            if entry.get("optional"):
                continue  # a platform-specific build for another OS
            raise SystemExit(f"{path} is missing: run `npm ci` in apps/desktop")
        manifest = json.loads((directory / "package.json").read_text(encoding="utf-8"))
        expression = entry.get("license") or manifest.get("license")
        if isinstance(expression, dict):
            expression = expression.get("type")
        repository = manifest.get("repository")
        if isinstance(repository, dict):
            repository = repository.get("url")
        source = str(repository or manifest.get("homepage") or "")
        source = re.sub(r"^git\+|\.git$", "", source)
        components.append(
            Component("npm", name, entry["version"], expression, source, license_files(directory))
        )
    return components


# --- policy and notices --------------------------------------------------------------


def apply_policy(components: list[Component]) -> list[str]:
    problems = []
    for component in components:
        override = OVERRIDES.get((component.ecosystem, component.name))
        if override:
            component.license, component.note = override
        if not allowed(component.license):
            stated = component.license or "no license stated"
            problems.append(
                f"{component.ecosystem}: {component.name} {component.version}: {stated}"
            )
    return problems


def fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}text\n{text.strip(chr(10))}\n{ticks}"


def notices(
    components: list[Component], python_version: str | None, cpython_license: str | None
) -> str:
    version = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))["version"]
    lines = [
        f"# Third-party notices: Data Optimizer for AI {version}",
        "",
        f"Generated by `packaging/third_party.py` for {sys.platform}/{platform.machine()}. "
        "It lists the third-party code in this installation and reproduces the license texts "
        "their authors ship. Conversion engines, their models and tokenizer files are not part "
        "of the installation: the app downloads them on demand and shows their licenses first.",
        "",
        "## Data Optimizer for AI",
        "",
        fence(read_text(REPO / "LICENSE")),
    ]
    titles = {"python": "Python packages", "rust": "Rust crates", "npm": "JavaScript packages"}
    for ecosystem, title in titles.items():
        group = [c for c in components if c.ecosystem == ecosystem]
        if not group:
            continue
        lines += ["", f"## {title} ({len(group)})", "", "| Name | Version | License | Source |"]
        lines.append("|---|---|---|---|")
        for c in group:
            lines.append(f"| {c.name} | {c.version} | {c.license} | {c.source} |")
        for c in group:
            if c.note:
                lines += ["", f"{c.name}: {c.note}"]
    if cpython_license:
        lines += ["", f"## Python {python_version} (CPython)", "", fence(cpython_license), ""]
        native = read_text(LICENSES / "python-build-standalone.md")
        lines.append(re.sub(r"^(#+) ", r"#\1 ", native, flags=re.MULTILINE).strip("\n"))

    # The same text (an MIT license with the same holder, Apache-2.0 ...) is printed once.
    texts: dict[str, tuple[str, list[str]]] = {}
    missing = []
    for c in components:
        if not c.texts:
            missing.append(c)
        for _, text in c.texts:
            key = hashlib.sha256(" ".join(text.split()).encode()).hexdigest()
            texts.setdefault(key, (text, []))[1].append(f"{c.name} {c.version}")
    lines += ["", "## License texts"]
    for index, (text, users) in enumerate(texts.values(), 1):
        names = ", ".join(sorted(set(users)))
        lines += ["", f"### {index}. Used by {names}", "", fence(text)]
    if missing:
        lines += [
            "",
            "## Packages without a license file",
            "",
            "These packages ship no license file. Their license is the one their metadata "
            "states (in the tables above); its standard text is at https://spdx.org/licenses/.",
            "",
        ]
        lines += [f"- {c.name} {c.version} ({c.ecosystem}): {c.license}" for c in missing]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("ecosystems", nargs="*", choices=[*ECOSYSTEMS, []], default=[])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="only check the licenses")
    mode.add_argument("--out", type=Path, help="write the notices file (all ecosystems)")
    parser.add_argument("--python", type=Path, help="interpreter with the backend installed")
    args = parser.parse_args(argv)
    selected = set(args.ecosystems or ECOSYSTEMS)
    if args.out and selected != set(ECOSYSTEMS):
        parser.error("--out covers every ecosystem")

    components: list[Component] = []
    python_version = cpython_license = None
    if "python" in selected:
        bundled = BUNDLED_PYTHON if BUNDLED_PYTHON.is_file() else None
        python = args.python or bundled or Path(sys.executable)
        log(f"python: dependencies of dataopt-server in {python}")
        found, python_version, cpython_license = python_components(python)
        if args.out and not cpython_license:
            raise SystemExit(f"No CPython LICENSE.txt next to {python}")
        components += found
    if "rust" in selected:
        log("rust: crates linked into the desktop binary")
        components += rust_components(all_platforms=bool(args.check))
    if "npm" in selected:
        log("npm: production packages of the desktop frontend")
        components += npm_components()

    problems = apply_policy(components)
    counts = ", ".join(
        f"{sum(c.ecosystem == e for c in components)} {e}" for e in ECOSYSTEMS if e in selected
    )
    if problems:
        log(f"checked {counts}: {len(problems)} not allowed by the policy (docs/licenses.md):")
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    log(f"checked {counts}: every license is allowed")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(notices(components, python_version, cpython_license), encoding="utf-8")
        log(f"wrote {args.out} ({args.out.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
