# Architecture

Status: Phase 1 done except the SQLite job store. Phase 2 in progress: engine SDK, worker protocol, fake engine, engine manager and the conversion pipeline (CLI only) are done; real adapters, engine installation and the job store come next. Requirements live in `CLAUDE.md`.

## Key decisions

| Decision | Choice | Why |
|---|---|---|
| Engine isolation | Each engine runs in **its own virtual environment** as a **worker subprocess** (JSON lines over stdio). The core never imports engine libraries. | MinerU, Docling and Marker pin conflicting torch/transformers versions; process boundary keeps GPL/AGPL code out of the MIT app; killing a process is the only reliable cancellation. |
| Engine installation | Installed on demand by the app via a bundled `uv`, into the user data directory. Never bundled in installers. | Optional dependencies, license hygiene, small installers. |
| UI ↔ backend | FastAPI on `127.0.0.1`, random port, per-launch auth token; progress via SSE/WebSocket; TS client generated from OpenAPI. | Testable over HTTP, typed client, not exposed to the network. |
| Headless CLI | `dataopt` CLI over the same core. | Tests, benchmarks and CI do not depend on the UI. |
| Engine output | Raw Markdown **plus** a normalized block document with page references. | Provenance, header/footer detection, and QA all need page-level blocks. |
| Quality checks | Every check returns `pass | warn | fail | unverifiable`. | Scanned PDFs, PDF-level formula correctness, etc. cannot always be verified; uncertainty must be explicit. |
| Default engine | None until reproducible benchmarks exist. | Requirement §9. |
| First adapter | Docling (MIT code, Apache-2.0 models, CPU-friendly). | Lowest license and install risk. |

## Repository layout

```
apps/desktop/            Tauri 2 + React + TS + Tailwind + shadcn/ui
backend/                 uv workspace (Python ≥ 3.11)
  packages/
    dataopt-core/        scanner, manifest, pipeline, optimize, qa, tokens, export, storage
    dataopt-engine-sdk/  engine interface, models, worker protocol (pydantic only)
    dataopt-server/      FastAPI app + CLI
    engines/dataopt-engine-{docling,mineru,marker}/
benchmarks/              dataset manifest, LaTeX-generated ground truth, runner
docs/                    architecture, ADRs, licenses
```

All Python packages share the `dataopt` namespace (`dataopt.core`, `dataopt.engine_sdk`, …).

## Sidecar protocol (desktop app ↔ `dataopt serve`)

1. The app generates a random token (≥ 32 chars) and starts
   `dataopt serve --port 0 --exit-on-stdin-close` with `DATAOPT_TOKEN` in the environment
   (never on the command line).
2. The server binds `127.0.0.1` (non-loopback hosts are refused) and prints one JSON line
   on stdout: `{"event":"ready","host":"127.0.0.1","port":<n>,"pid":<n>,"api_version":"v1"}`.
   Logs go to stderr.
3. Requests to `/api/v1/*` need `Authorization: Bearer <token>`; only `/api/v1/health` is
   public. `Host` must be loopback; CORS allows only the Tauri origins and the Vite dev server.
4. Errors use `{"error": {"code": ..., "message": ...}}` (request validation errors: FastAPI's 422).
5. When the app exits or crashes, the server's stdin closes and it shuts down.

`dataopt openapi -o <file>` exports the schema used to generate the TypeScript client.

## Desktop app (`apps/desktop`)

- The Rust side (`src-tauri/src/backend.rs`) implements the handshake above. It starts the server
  on a background thread at launch and reports `starting | ready | failed` to the UI through the
  `backend_status` command and `backend-status` events. `restart_backend` restarts the server.
- Which server is started:
  1. `DATAOPT_SERVER_CMD` (path to a `dataopt` executable), if set.
  2. Otherwise, in debug builds, `uv run --frozen --project backend dataopt serve …`.
  3. Release builds will bundle a frozen server (Phase 6). Until then they need the variable.
- The UI calls the API directly over HTTP with a typed client
  (`openapi-typescript` + `openapi-fetch`). The CSP allows `connect-src http://127.0.0.1:*`.
- `npm run gen:api` regenerates `src/api/openapi.json` and `src/api/schema.d.ts` from the backend.
  Both are committed, so API changes show up in review.

Development (from `apps/desktop`):

| Command | Purpose |
|---|---|
| `npm run tauri dev` | Run the app with hot reload; the backend starts automatically. |
| `npm run check` | Type check, Prettier, and unit tests (vitest). |
| `cargo test` / `cargo clippy` (in `src-tauri`) | Sidecar launcher tests. |

## Engine workers (`dataopt.engine_sdk`, `dataopt.core.engines`)

An engine is a `ConversionEngine` subclass (`get_info()`, `convert(request, context)`) whose
package runs `dataopt.engine_sdk.worker.main(engine)` as `python -m <module>`. The core starts it
with `WorkerClient` and never imports engine code.

- **Protocol** (`engine_sdk.protocol`, version 1): one JSON object per line.
  - Requests on stdin: `get_info`, `convert`, `cancel`, `shutdown`.
  - Messages on stdout: `hello` (first line, carries the protocol version; a mismatch is
    refused), `info`, `progress`, `log`, `converted`, `error`.
- **Stdout isolation:** the worker moves the protocol to a private copy of fd 1 and points
  fd 1 at stderr, so `print()` and native libraries cannot corrupt the stream. Stderr is kept
  (tail) for error details.
- **Cancellation:** `cancel` sets the context flag (`context.raise_if_cancelled()`). If the
  worker has not answered within `cancel_grace` (10 s) its whole process group is killed.
  Request timeouts kill the same way. A crashed worker is restarted for the next file.
- **Orphans:** when stdin closes (parent gone), the worker cancels the current request and
  exits after 30 s at most.
- **Work directory:** each conversion gets an empty `workdir`; engine assets must stay inside it
  (`raw.md`, `document.json`, `baseline.json`, `run.json` are reserved names).

Which Python runs an engine (`EngineManager`, first match wins):

1. `DATAOPT_ENGINE_<ID>_PYTHON` (id upper-cased, `-` → `_`), e.g. `DATAOPT_ENGINE_DOCLING_PYTHON`.
2. The managed venv `<data dir>/engines/<id>/venv` (created by the installer in a later step).
3. The current interpreter, if the engine module is importable there (dev/test setups).

The data directory is the platform user-data dir; `DATAOPT_DATA_DIR` overrides it.
Registered engines: `fake` (testing only; copies the PDF text layer).

## Conversion pipeline (`dataopt.core.pipeline`)

`run_job(manifest, options, manager)` runs per file:

| # | Stage | Notes |
|---|---|---|
| 1–2 | scan, manifest | `dataopt.core.scanner` |
| – | prepare | case-collision → failed; existing output → skipped (unless overwrite) |
| 3 | inspect | page count, text layer, baseline text; unreadable/encrypted PDFs fail here |
| 4 | select engine | once per job, before any file is touched; an unusable requested engine aborts the job, unusable fallbacks are dropped and listed in `engines` |
| 5 | convert | requested engine, then fallbacks in order (only with `--fallback`) |
| 6 | save raw | written to staging, then renamed into place |
| 7–9 | optimize, QA, report | later phases; the export is the raw Markdown for now |
| 10 | export | atomic write; never outside the output tree or into `.dataopt/` |

- One file's failure never stops the job; errors carry stage, code, engine and details.
- **Fallback is always reported:** `fallback_used`, every `attempts[]` entry with its error,
  and a `fallback_used` warning naming the reason.
- **Cancel:** the running conversion is cancelled; files not started are `cancelled`. A file
  whose engine already finished is still saved.
- Progress is a stream of typed events (`job_started`, `file_started`, `file_progress`,
  `file_finished`, `job_finished`) for the CLI now and the API/SSE later.

## Output layout

```
<output>/                                mirrored tree of final .md files
<output>/.dataopt/raw/<rel.pdf>/raw.md        engine Markdown, byte for byte
                               document.json  blocks with page references, assets, warnings
                               baseline.json  PDF text layer per page (for QA)
                               run.json       provenance: source hash, engine + version, options, attempts
                               assets/        extracted images etc.
<output>/.dataopt/reports/<job_id>.json  job report (per-file results, summary)
<output>/.dataopt/tmp/                   staging, removed after each file and job
```

The raw directory keeps the `.pdf` suffix so `Calculus.pdf` never clashes with a folder `Calculus/`.
Known gap: exported Markdown does not link extracted assets yet (`assets_not_exported` warning).

## CLI

| Command | Purpose |
|---|---|
| `dataopt scan IN OUT` | Show what would be converted. |
| `dataopt engines [--json]` | List engines, where their Python comes from, availability, license. |
| `dataopt convert IN OUT --engine ID` | Convert. Options: `--fallback ID` (repeatable), `--profile`, `--ocr`, `--device`, `--pages 1-5`, `--option KEY=VALUE` (JSON or text, engine-specific), `--file REL` (repeatable), `--overwrite`, `--json` (print the report). |

`convert` exit codes: 0 all converted or skipped, 1 some file failed or was cancelled,
2 usage error or unusable engine. The first Ctrl-C cancels cleanly, the second aborts.

## File-safety rules (implemented in `dataopt.core.scanner`)

- Output must differ from input; input must not be inside output.
- Output inside input is allowed and excluded from scanning.
- Hidden directories and `.dataopt/` are skipped; symlinks are skipped unless enabled, with loop detection.
- Output paths that collide case-insensitively (`a.pdf` / `a.PDF`) are flagged, never auto-renamed.
- Scanning never opens, creates or modifies files.

## Phases

1. Foundation: workspace and tooling, scanner/manifest, baseline text extraction, config, SQLite, CLI, FastAPI skeleton, Tauri shell.
2. Engines: SDK and worker protocol, fake engine, Docling → MinerU → Marker adapters, engine manager.
3. Processing UX: queue, progress, cancellation, profiles, explorer, preview.
4. Quality assurance.
5. Optimization and token analytics.
6. Release: benchmarks, packaging, CI, license audit.
