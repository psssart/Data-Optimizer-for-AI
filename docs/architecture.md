# Architecture

Status: approved plan; Phase 1 done except the SQLite job store (added with the pipeline in Phase 2). Requirements live in `CLAUDE.md`.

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

## Output layout

```
<output>/                    mirrored tree of final .md files
<output>/.dataopt/<rel>/     raw engine output, normalized blocks, change log, QA report
```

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
