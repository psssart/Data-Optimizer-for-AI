# AGENTS.md

Data Optimizer for AI: a local-first desktop app (Tauri 2 + React) with a Python backend
(FastAPI, `dataopt` CLI) that converts documents to Markdown for LLMs, checks what was lost and
optimizes the result.

## Reading the docs

- Docs are split by area. Read only the file for the area you are changing; open a linked file
  only when the task actually crosses into it. Don't read `docs/` end to end.
- Start from the map below. `docs/overview.md` (key decisions, repo layout) is for changes that
  cut across areas or touch architecture.

| Area | Doc | Code |
|---|---|---|
| Key decisions, repo layout, phases | `docs/overview.md` | |
| Desktop app, sidecar handshake, UI dev commands | `docs/desktop-app.md` | `apps/desktop` |
| Engine SDK, worker protocol, engine manager | `docs/engines/README.md` | `dataopt.engine_sdk`, `dataopt.core.engines` |
| Engine install, uninstall, size | `docs/engines/installation.md` | `dataopt.core.engines.installer` |
| One engine adapter | `docs/engines/<engine>.md` | `backend/packages/engines/dataopt-engine-<engine>` |
| Source formats, format registry, units | `docs/formats/README.md` | `dataopt.core.formats` |
| One format's inspector and baseline | `docs/formats/<format>.md` | `dataopt.core.<format>_inspection` |
| Pipeline stages, jobs, jobs API, file safety | `docs/pipeline.md` | `dataopt.core.pipeline`, `.jobs`, `.scanner` |
| Workspace and output folder, existing output | `docs/output-layout.md` | `dataopt.core.workspace` |
| Results API, Preview screen | `docs/results-preview.md` | `dataopt.core.results`, `PreviewScreen.tsx` |
| Quality framework, folder report | `docs/qa/README.md` | `dataopt.core.qa`, `.quality_report` |
| One quality check | `docs/qa/<check>.md` | `dataopt.core.qa` |
| Lossless and rule-based optimization | `docs/optimization.md` | `dataopt.core.optimize` |
| Token estimates, tokenizers | `docs/tokens.md` | `dataopt.core.tokens`, `.token_report` |
| AI-assisted optimization | `docs/ai.md` | `dataopt.core.ai` |
| CLI commands, exit codes | `docs/cli.md` | `dataopt.server` |
| Benchmark code | `docs/benchmarks.md`, `benchmarks/README.md` | `dataopt.core.bench` |
| CI, packaging, releases | `docs/release.md` | `.github/`, `packaging/` |
| License policy and audit | `docs/licenses.md` | `packaging/third_party.py` |

## Keeping the docs current

- A change that alters behaviour updates its area's doc in the same step. Describe what the code
  does now, with the facts behind decisions (measurements name the machine).
- A new area (a format, an engine, a check, a screen) gets its own file and a row in the map
  above. Split a file past ~200 lines by subtopic rather than growing it.
- Each doc states its own facts once; others link to it instead of repeating them.

## Rules for every change

- Never modify, move or delete the user's source files; outputs only go to the output tree and
  the workspace.
- Never silently drop extracted content or claim lossless conversion. Report uncertainty
  (`warn`, `unverifiable`, flags) instead of correcting it quietly.
- Conversion, optimization and AI results stay separate; raw engine output is always kept.
- The core never imports engine libraries; engines run in their own environments as workers.
- Local first: no mandatory network or external API. Downloads are explicit, show a license and
  are verified.
- Prefer deterministic transformations. Every change to content is recorded and verifiable.
- Supports Linux, Windows and macOS: mind paths, case-insensitive filesystems and process handling.
- Work in small steps, each with tests; don't build a whole feature in one go.
- Before finishing, run the checks for what you touched:
  - backend: `cd backend && uv run ruff check . ../packaging && uv run ruff format --check . ../packaging && uv run mypy && uv run pytest`
  - frontend: `cd apps/desktop && npm run check`; after an API change, `npm run gen:api` and keep the generated files
  - desktop shell: `cd apps/desktop/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test`
- Don't commit. Summarize the step and propose one commit message; the maintainer commits.
