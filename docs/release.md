# CI and packaging

## Continuous integration (`.github/workflows/ci.yml`)

Runs on every push to `main`, every pull request and on demand; read-only token, no secrets,
no network access beyond installing dependencies. Three jobs:

| Job | Runners | Checks |
|---|---|---|
| Backend | Linux, Windows, macOS on Python 3.11; Linux on 3.13 | `uv sync --locked` (the lock file must be current), ruff lint and format of `backend/` and `packaging/` (Linux), licenses of the shipped Python packages (Linux), mypy strict, pytest, `dataopt bench verify` |
| Frontend | Linux | `npm ci`, the generated API client (`npm run gen:api`) must match the committed `openapi.json`/`schema.d.ts`, `npm run check` (tsc, Prettier, vitest), `npm run build` |
| Desktop shell | Linux, Windows, macOS | frontend build (embedded by `generate_context!`), licenses of the shipped crates and npm packages, `cargo fmt --check` (Linux), clippy with `-D warnings`, `cargo test`, all `--locked` |

Real engines are not installed in CI (multi-gigabyte environments and models): their adapter
and option tests run from source, and conversion tests skip without the engine. Engine
comparisons are `dataopt bench` runs on a real machine, not CI. `.gitattributes` keeps LF
line endings in Windows checkouts, because the benchmark manifest hashes text files byte for byte.
Run the same checks locally before pushing:

```sh
cd backend && uv run ruff check . ../packaging && uv run ruff format --check . ../packaging && uv run mypy && uv run pytest
cd apps/desktop && npm run check
cd apps/desktop/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
```

## Packaging (`packaging/build_backend.py`, `.github/workflows/release.yml`)

Release builds bundle the backend as a relocatable CPython, not a frozen executable: engine
installation runs `uv` and the app's own wheels, and a real interpreter keeps that working.
`python3 packaging/build_backend.py [--expect-version v0.1.0]` (stdlib only, needs `uv` on PATH)
builds `apps/desktop/src-tauri/resources/backend/` for the current OS and architecture:

| Path | Contents |
|---|---|
| `python/` | python-build-standalone CPython 3.12 (from `uv python install`) with the locked dependencies of `dataopt-server` (`uv export`, installed with `--require-hashes`), the app packages (`--no-deps`) and `uv` (the PyPI package, found with `uv.find_uv_bin()`) |
| `wheels/` | `dataopt-engine-sdk` and the three adapter wheels, used by the engine installer (`DATAOPT_ENGINE_WHEELS`) |
| `runtime.json` | version, Python, uv, platform, the wheels and the build time |

- The versions in `tauri.conf.json`, `package.json`, `Cargo.toml` and every `pyproject.toml` must
  agree (and match `--expect-version`, the release tag), or the build fails.
- Slimming (about 130 MB on Linux): pip, console scripts, headers, Tcl/Tk, `idlelib`, `test` and
  similar stdlib parts are removed, and so are `_dbm`/`_gdbm` (they link Berkeley DB, AGPL-3.0,
  and GNU dbm, GPL-3.0; the smoke test fails if either still imports, see `docs/licenses.md`), and on Linux `libpython` too when the interpreter works without
  it. No symlinks are left, because installers copy their targets.
- All bytecode is precompiled with `unchecked-hash` invalidation, and the server runs with `-B`:
  installers change file times, and the install directory may be read-only or signed. `-I`
  ignores the user's `PYTHON*` variables and site-packages.
- The build ends with a smoke test in a clean environment: `engines --json` must list the three
  engines, `serve` must answer `/api/v1/engines` and stop when stdin closes, and no `.pyc` may be
  written.
- `apps/desktop/src-tauri/tauri.release.conf.json` adds the directory as a resource. Plain
  `cargo` builds, `tauri dev` and CI do not need it. Local installers, from `apps/desktop`:
  `python3 packaging/third_party.py --out apps/desktop/src-tauri/resources/THIRD_PARTY_NOTICES.md`,
  then `npm run tauri -- build --config src-tauri/tauri.release.conf.json --bundles deb`.
- `packaging/third_party.py` checks every shipped Python package, Rust crate and npm package
  against the license policy and writes `THIRD_PARTY_NOTICES.md` (tables and license texts),
  which the release config installs next to the app. See `docs/licenses.md`.
- `release.yml` runs on `v*` tags and on demand. On Ubuntu 22.04 (the oldest supported glibc) it
  builds `.deb` and `.rpm` (no AppImage: it would redistribute GPL/LGPL system libraries), on
  Windows the NSIS `.exe` (no MSI: its uninstall cannot offer to delete the data, see below), on macOS (Apple silicon only) the
  `.dmg`, each after writing the notices (a disallowed license fails the build). `tauri.conf.json`
  lists the same bundle types, so a local `tauri build` makes them too. A first job extracts the version's `CHANGELOG.md` section (`packaging/release_notes.py`; none
  fails the run before anything is built). A tag also creates a **draft** GitHub release with the
  installers, `SHA256SUMS` and that section as its notes;
  only that job can write to the repository. The installers are **not code-signed** and the macOS
  build is not notarized: Windows SmartScreen warns, and macOS needs right-click → Open (or
  `xattr -dr com.apple.quarantine`) the first time.

## Uninstalling

What the app keeps outside its install directory: `<data dir>` (platformdirs, see
`dataopt.core.settings`: engines with their models and private uv cache, the job database,
`settings.json`) and Tauri's folder named after the identifier `ai.dataoptimizer.desktop` (logs,
WebView data).

| OS | Data dir |
|---|---|
| Windows | `%LOCALAPPDATA%\data-optimizer-for-ai` (settings included) |
| Linux | `~/.local/share/data-optimizer-for-ai`, settings in `~/.config/data-optimizer-for-ai` |
| macOS | `~/Library/Application Support/data-optimizer-for-ai` (settings included) |

Tauri's logs are listed in `docs/desktop-app.md`; on Windows its folder is
`%LOCALAPPDATA%\ai.dataoptimizer.desktop`.

- **Windows (NSIS):** the uninstall page's "Delete the application data" checkbox starts ticked
  and removes both folders. The hooks in `apps/desktop/src-tauri/windows/hooks.nsh` add the data
  dir to Tauri's own deletion, and tick the box by giving the uninstall entry `/DELETEAPPDATA`
  (the only way the template allows). Installing another version runs the old uninstaller
  through that entry, so the installer takes the flag off before its pages run and puts it back
  after installing: an upgrade keeps the engines. Updates (`/UPDATE`) never delete data. The hook
  file spells out the uninstall key, which holds the product name; a mismatch fails the build. A
  silent uninstall (`/S`) through the entry also deletes the data.
- **Linux and macOS:** no uninstall step can ask, so the data stays; deleting
  engines in Conversion Settings first, or the folders above afterwards, removes it.
