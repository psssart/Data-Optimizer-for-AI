# Overview

What the app is made of and the decisions everything else follows. Product requirements: `CLAUDE.md` (local, not in git).

## Key decisions

| Decision | Choice | Why |
|---|---|---|
| Engine isolation | Each engine runs in **its own virtual environment** as a **worker subprocess** (JSON lines over stdio). The core never imports engine libraries. | MinerU, Docling and Marker pin conflicting torch/transformers versions; process boundary keeps GPL/AGPL code out of the MIT app; killing a process is the only reliable cancellation. |
| Engine installation | Installed on demand by the app via a bundled `uv`, into the user data directory. Never bundled in installers. | Optional dependencies, license hygiene, small installers. |
| UI ↔ backend | FastAPI on `127.0.0.1`, random port, per-launch auth token; progress via SSE/WebSocket; TS client generated from OpenAPI. | Testable over HTTP, typed client, not exposed to the network. |
| Headless CLI | `dataopt` CLI over the same core. | Tests, benchmarks and CI do not depend on the UI. |
| Engine output | Raw Markdown **plus** a normalized block document with page references. | Provenance, header/footer detection, and QA all need page-level blocks. |
| Quality checks | Every check returns `pass | warn | fail | unverifiable`. | Scanned PDFs, PDF-level formula correctness, etc. cannot always be verified; uncertainty must be explicit. |
| Default engine | None until reproducible benchmarks exist; chosen from `dataopt bench` reports, never from claims. | Requirement §9. |
| Benchmark ground truth | Hand-written Markdown typeset by pdflatex (pinned TeX Live in Docker); PDFs and manifest committed. | The truth is exact, the PDFs reproducible byte for byte, and running needs no TeX. |
| AI-assisted optimization | Optional; OpenAI-compatible HTTP via the standard library; loopback servers only unless a provider sets `allow_remote`; keys only from environment variables; only prose paragraphs sent, with code, math and links masked; every answer checked mechanically; results stored apart in `ai/` and never exported automatically. | Local first, no mandatory external API, no new dependency; the original conversion is never overwritten and the meaning of a rewrite cannot be verified, so it is never applied silently. |
| First adapter | Docling (MIT code; Apache-2.0 / CDLA-Permissive-2.0 models, CPU-friendly). | Lowest license and install risk. |

## Repository layout

```
apps/desktop/            Tauri 2 + React + TS + Tailwind + shadcn/ui
backend/                 uv workspace (Python ≥ 3.11)
  packages/
    dataopt-core/        scanner, manifest, pipeline, optimize, qa, tokens, export, storage
    dataopt-engine-sdk/  engine interface, models, worker protocol (pydantic only)
    dataopt-server/      FastAPI app + CLI
    engines/dataopt-engine-{docling,mineru,marker}/
benchmarks/              corpus, ground-truth sources, built dataset (see benchmarks/README.md)
docs/                    one file per area (map in AGENTS.md), licenses (policy and audit)
packaging/               build_backend.py: the Python backend bundled into release builds;
                         third_party.py: license check and notices; licenses/: hand-kept notices;
                         release_notes.py: the version's CHANGELOG.md section
.github/                 CI and release workflows, Dependabot (actions only)
```

All Python packages share the `dataopt` namespace (`dataopt.core`, `dataopt.engine_sdk`, …).

## Phases

1. Foundation: workspace and tooling, scanner/manifest, baseline text extraction, config, SQLite, CLI, FastAPI skeleton, Tauri shell.
2. Engines: SDK and worker protocol, fake engine, Docling → MinerU → Marker adapters, engine manager.
3. Processing UX: queue, progress, cancellation, profiles, explorer, preview (done).
4. Quality assurance: check framework, text coverage, numbers, formulas, tables, code, quality reports (done).
5. Optimization and token analytics: lossless formatting (done), rule-based optimization (done), token analytics (done), AI-assisted optimization (done).
6. Release: benchmarks (done), CI (done), packaging (done), license audit (done).
