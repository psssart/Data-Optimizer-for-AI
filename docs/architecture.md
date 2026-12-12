# Architecture

Status: Phase 1 done. Phase 2 in progress: engine SDK, worker protocol, fake engine, engine manager, conversion pipeline, engine installer, the Docling, MinerU and Marker adapters and the job queue (SQLite history, jobs API with live progress, queue and conversion-settings screens) are done. Phase 3: the results API and the Preview screen (pdf.js next to the raw Markdown, synced by page) are done. Phase 4 is done: the check framework, text coverage, numbers, formulas, tables, code and the quality report of an output folder (screen, CLI, export). Phase 5 is done: lossless formatting (verified, every change recorded; Preview shows the optimized or raw Markdown) and rule-based optimization (page headers and footers confirmed by the PDF text layer, heading levels; duplicates flagged) and token analytics (local estimates of source, converted and exported Markdown; Settings, Dashboard, Preview and Quality Report) are done, and AI-assisted optimization (providers, the `compress` task with mechanical checks, results stored apart; background runs with progress and cancel, provider settings and a review panel with Copy and Save as in the Preview). Phase 6: the reproducible benchmark (LaTeX-generated dataset with exact ground truth, `dataopt bench`, comparison reports) continuous integration (GitHub Actions on Linux, Windows and macOS) packaging (a bundled relocatable Python backend, installers for each OS, a release workflow) and the license audit (a policy check in CI and release, third-party notices in the installers, see `docs/licenses.md`) are done. Source formats: PowerPoint (`.pptx`) next to PDF, behind a format registry (inspection, engine capabilities, `GET /formats`, a desktop app driven by that list) and read by all three engines. Requirements live in `CLAUDE.md`.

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
| Source formats | One registry (`dataopt.core.formats`) names every input format: extensions, media type, unit (page or slide), inspector, whether the app can preview it. Engines declare the format ids they read. The API lists the formats; the desktop app takes picker filters, labels and units from that list. | New formats are a backend change: a registry entry, an inspector and engine support, with no format named anywhere else in the core and no frontend change for the basics. |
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
docs/                    architecture, licenses (policy and audit)
packaging/               build_backend.py: the Python backend bundled into release builds;
                         third_party.py: license check and notices; licenses/: hand-kept notices;
                         release_notes.py: the version's CHANGELOG.md section
.github/                 CI and release workflows, Dependabot (actions only)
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
  2. The bundled backend (the `backend/` resource, see Packaging):
     `python -I -B -m dataopt.server.cli serve …`, with `DATAOPT_ENGINE_WHEELS` pointing at its
     `wheels/` unless already set, and `PYTHONHOME`/`PYTHONPATH` cleared (a launcher such as an AppImage may set both).
  3. Otherwise, in debug builds, `uv run --frozen --project backend dataopt serve …`. A release
     build without a bundled backend reports an error.
- On Windows the server starts without a console window. In release builds its stderr goes to
  `backend.log` in the app's log directory (Linux `~/.local/share/ai.dataoptimizer.desktop/logs`,
  macOS `~/Library/Logs/ai.dataoptimizer.desktop`, Windows `%LOCALAPPDATA%\ai.dataoptimizer.desktop\logs`),
  overwritten at each start; startup errors name it.
- The UI calls the API directly over HTTP with a typed client
  (`openapi-typescript` + `openapi-fetch`). The CSP allows `connect-src http://127.0.0.1:*`.
- Live job updates come from `GET /api/v1/jobs/events` (server-sent events). `EventSource`
  cannot send the auth header, so `src/api/sse.ts` reads the stream with `fetch` and reconnects
  with backoff; `JobsProvider` applies events with the pure reducer in `src/jobs/state.ts`.
- `npm run gen:api` regenerates `src/api/openapi.json` and `src/api/schema.d.ts` from the backend.
  Both are committed, so API changes show up in review.

Development (from `apps/desktop`):

| Command | Purpose |
|---|---|
| `npm run tauri dev` | Run the app with hot reload; the backend starts automatically. |
| `npm run check` | Type check, Prettier, and unit tests (vitest). |
| `cargo test` / `cargo clippy` (in `src-tauri`) | Sidecar launcher tests. |

## Source formats (`dataopt.core.formats`)

The registry is the only place that knows which document formats exist. Each `SourceFormat`
has a stable `id`, a display `name`, lower-case `extensions`, a `media_type`, a `unit` (`page`
or `slide`: what `page_count` and the blocks' `page` count), `previewable` (the desktop app can
draw the source next to its Markdown) and an inspector that returns page count, text-layer
class and baseline text.

| Format | Extensions | Unit | Inspector | Preview | Engines |
|---|---|---|---|---|---|
| PDF | `.pdf` | page | `inspection.inspect_pdf` (pypdfium2 text layer) | pdf.js | Docling, MinerU, Marker |
| PowerPoint | `.pptx` | slide | `pptx_inspection.inspect_pptx` (standard library only) | Markdown only | Docling, MinerU, Marker |

- **Scanning:** the scanner collects every registered extension (any letter case). The
  `scan.extensions` setting is `null` (every supported format) unless the user narrowed it;
  settings v3 turned the old `[".pdf"]` default into `null`, so new formats are picked up.
- **Engines:** `Capabilities.formats` lists the format ids an engine reads (default `("pdf",)`)
  and `ConvertRequest.format` names the input's format. A file goes only to the engines of the
  chain that read its format; each one left out is an attempt failed with `unsupported_format`,
  a fallback that reads it is reported as a fallback, and a file no chosen engine reads fails
  at `select_engine` with the engines that would read it.
- **API:** `GET /api/v1/formats` returns `FormatInfo` for each format. Result summaries carry
  `source_format` and `unit`; `/results/source` serves the source as its format's media type.
- **Desktop app:** `useFormats` loads the list once per client. `src/lib/formats.ts` builds the
  file picker filter, names ("PDF or PowerPoint"), counts ("3 files (2 PDF, 1 PowerPoint)"), the
  unit labels of preview markers, queue rows and quality rows, and decides whether a source is
  previewable. A source that is not shows its Markdown on its own, split by unit, with a note.

### PowerPoint presentations

A `.pptx` is a zip of XML parts; the inspector reads it with `zipfile` and `ElementTree`, so the
core needs no Office dependency.

- **Slides** are numbered in the order of the presentation's slide list, as PowerPoint shows
  them. Hidden slides are converted and keep their number; the inspector marks them `hidden`.
- **Baseline:** each slide's text (text boxes, placeholders, tables and groups in drawing
  order) followed by its speaker notes. Speaker notes are content: every engine puts them in the
  Markdown. Text in charts, SmartArt and embedded objects lives in other parts and is not in
  the baseline. Encrypted presentations (an OLE container) fail inspection as password protected.
- **Exact baseline:** unlike a PDF text layer, slide text has no OCR threshold. A slide has text
  when it has any character, and a blank slide passes text coverage and numbers instead of
  being `unverifiable`.
- **Code** on slides is found by its monospace typeface (Consolas, Courier New, ...), recorded
  as monospace lines like a PDF's.
- **Rule-based optimization** never removes repeated lines on slides: slide text has no layout
  to confirm a header or footer, so every occurrence is kept and flagged `header_footer_kept`.
- **Content layers:** engines tag blocks of speaker notes `content_layer: notes` and blocks of
  hidden slides `invisible` in their metadata; `effective_options` reports
  `markdown_includes_hidden_slides`.
- **Tests:** `dataopt.core.testing.build_pptx` writes small but complete presentations from
  Python data (title, body, Consolas code, a table, notes, hidden slides) with the standard
  library, so no package ships binary fixtures.

## Engine workers (`dataopt.engine_sdk`, `dataopt.core.engines`)

An engine is a `ConversionEngine` subclass (`get_info()`, `prepare(context)`, `convert(request, context)`) whose
package runs `dataopt.engine_sdk.worker.main(engine)` as `python -m <module>`. The core starts it
with `WorkerClient` and never imports engine code.

- **Protocol** (`engine_sdk.protocol`, version 1): one JSON object per line.
  - Requests on stdin: `get_info`, `prepare`, `convert`, `cancel`, `shutdown`.
  - Messages on stdout: `hello` (first line, carries the protocol version; a mismatch is
    refused), `info`, `progress`, `log`, `prepared`, `converted`, `error`.
- **Models:** `prepare` downloads or verifies everything the engine needs to convert
  offline, into `DATAOPT_ENGINE_MODELS_DIR` (`models_dir()` in the SDK), which the manager
  sets for every worker. It reports progress and can be cancelled like a conversion.
  Each download step goes through the SDK's `download_with_retries`: a network error (an
  `OSError`) is retried three times, after 5, 15 and 45 s, and finished files are skipped, so
  each retry resumes where the last one stopped.
  `get_info` must stay cheap and report `available=False` with a reason while models are
  missing, plus `models_ready=False` so the UI offers "Download models" (`POST
  /engines/{id}/prepare`, a background run polled and cancelled like an install) and the CLI
  names `dataopt engines prepare <id>`. The reason itself names no command.
- **First engine becomes the default:** when an install or model download from the app
  succeeds and the default engine is unset, unknown or not installed, the engine becomes the
  default if its worker reports it can run (`engines/defaults.py`; the run reports
  `selected_as_default`). An installed default is never replaced, even if it cannot run now.
- **Stdout isolation:** the worker moves the protocol to a private copy of fd 1 and points
  fd 1 at stderr, so `print()` and native libraries cannot corrupt the stream. Stderr is kept
  (tail) for error details.
- **Stdin isolation:** requests are read from a private copy of fd 0, and fd 0 becomes the
  null device. On Windows the blocked reader thread holds the C runtime's lock for the fd it
  reads; `import torch` loading numpy's OpenBLAS under an antivirus hook (Avast) waited for
  that lock forever while holding the DLL loader lock.
- **Cancellation:** `cancel` sets the context flag (`context.raise_if_cancelled()`). If the
  worker has not answered within `cancel_grace` (10 s) its whole process group is killed.
  Request timeouts kill the same way. A crashed worker is restarted for the next file.
- **Orphans:** when stdin closes (parent gone), the worker cancels the current request and
  exits after 30 s at most.
- **Work directory:** each conversion gets an empty `workdir`; engine assets must stay inside it
  (`raw.md`, `document.json`, `baseline.json`, `run.json`, `quality.json`, `optimized.md`,
  `optimization.json` are reserved names).

Which Python runs an engine (`EngineManager`, first match wins):

1. `DATAOPT_ENGINE_<ID>_PYTHON` (id upper-cased, `-` → `_`), e.g. `DATAOPT_ENGINE_DOCLING_PYTHON`.
2. The managed venv `<data dir>/engines/<id>/venv` (created by the installer, below).
3. The current interpreter, if the engine module is importable there (dev/test setups).

The data directory is the platform user-data dir; `DATAOPT_DATA_DIR` overrides it.
Registered engines: `fake` (testing only; copies the source's baseline text, PDF or PPTX; `untidy=true` adds the
trailing whitespace and blank-line runs real engines leave), `docling`, `mineru`, `marker`.

## Engine installation (`dataopt.core.engines.installer`)

`EngineInstaller` builds an engine's environment with uv (`DATAOPT_UV`, else the `uv`
PyPI package's binary, else `uv` on `PATH`):

```
<data dir>/engines/<id>/
  venv/          uv venv --relocatable --managed-python, Python from the spec (3.12): always
                 uv's own CPython in <data dir>/python, never one installed on the machine
  models/        filled by the worker's `prepare`
  install.json   source, torch backend, `uv pip freeze`, models_prepared / models_error
  size.json      last measured size, stamped with the mtimes of venv/, models/, install.json
  .lock          held during install / uninstall (stale locks of dead processes are taken over; checked with `OpenProcess` on Windows)
<data dir>/engines/.uv-cache/   uv's cache for all engine installs (`DATAOPT_UV_CACHE_DIR` overrides)
```

uv hardlinks installed files to its cache. With the user's global uv cache, an engine's files
would be shared with it, so deleting the engine would free little. The private cache is shared
only between engines, so removing an engine and then the cache files nobody else links to frees
about the engine's size. Engines installed before the private cache keep their links to the
global one until reinstalled. Installs set `UV_LINK_MODE=hardlink`, so macOS (where uv would
otherwise clone) counts the same way as Linux and Windows.

**Size.** `EngineStatus.size` carries a rough `estimate` (and `estimate_gpu` for engines that can
add CUDA PyTorch) from the spec, shown before install. These are Linux x86-64 measurements:

| Engine | CPU | With NVIDIA GPU |
|---|---|---|
| Docling | 2.5 GB | 7.4 GB |
| MinerU | 4.0 GB | 9.3 GB |
| Marker | 2.4 GB | — |

The CUDA stack (CUDA PyTorch, `nvidia-*` wheels, Triton) is about 5 GB of that. Windows figures
are still to come. Once installed, `measured` is the size of `<data dir>/engines/<id>/`, each
hardlinked file counted once and symlinks not followed (`engines/size.py`). The walk takes a few
seconds for a large install, so the result is kept in `size.json`. A probed status measures if
the stamp moved, and a quick status (`probe=false`) only reads `size.json`. Engines not installed
by the application (`DATAOPT_ENGINE_<ID>_PYTHON`, development) get no measured size.

1. Create `venv.partial-*`, `uv pip install` the adapter: from the source checkout
   (editable SDK + adapter) or, when `DATAOPT_ENGINE_WHEELS` is set, from that wheel directory
   (packaged app). Engines that use PyTorch get `--torch-backend` (`auto` lets uv pick the CUDA
   build from the driver; `cpu`, `cu118` … `cu130` force one). Engines with a `cuda_extra`
   (MinerU) get it, and with it PyTorch, when `nvidia-smi` reports an NVIDIA GPU with at least
   4 GB (`auto`, the default) or a CUDA backend is forced; `cpu` leaves it out. The installer
   prints what it found, and the install record keeps the extras and the GPU.
2. Start the worker from the new environment and ask for `get_info`. Only if that works does
   it replace `venv/`, so a failed, broken or cancelled install leaves the previous one working.
   This catches builds that install but crash: on a WSL machine (driver 621.47), uv 0.13's
   `auto` picked PyTorch `cu132` wheels that segfault in `torch.cuda.is_available()`; `cu130`
   works. The same machine had a stray Linux NVIDIA user-space driver (apt
   `libnvidia-compute-580`, pulled in by `nvidia-cuda-toolkit`) next to WSL's: WSL's `libcuda`
   then loads the wrong `libnvidia-ptxjitcompiler`, and CUDA runtimes newer than the driver's
   JIT (13.5) segfault in `cudaGetDeviceCount`. Under WSL only the Windows driver's libraries
   (`/usr/lib/wsl/lib`) should be present.
   For environments with PyTorch the installer then asks a CUDA build for the GPU in a process
   of its own (the worker starts without touching CUDA); a crash fails the install, keeps the
   previous environment and, under WSL, names the stray driver library. A CUDA build that
   simply finds no GPU is kept, and the engine runs on the CPU.
   Both checks (the worker's info and the CUDA probe) can be cancelled, print a "still waiting"
   line every minute and get 15 minutes each: the first start loads gigabytes of new files, and
   an antivirus (Windows Defender, Avast) may hold each one while it scans it. A check that runs
   out of time keeps the install with a note that it is unchecked: failing would delete the
   files, and the next try would be just as slow.
3. Run `prepare`. A model download failure keeps the install and is recorded in
   `models_error`; `dataopt engines prepare <id>` retries.

Uninstall removes the directory (optionally keeping `models/`), then prunes the private uv
cache: an unpacked wheel (`.uv-cache/archive-v0/<entry>/`) is deleted when none of its files is
linked from anywhere else (`nlink` 1). uv simply unpacks a pruned wheel again on the next
install. Pruning is skipped while any engine's `.lock` is live, since uv may be about to link
from an entry nothing links to yet, and never touches a cache set with `DATAOPT_UV_CACHE_DIR`
(it may be the user's own). Cancellation kills uv's process group or cancels `prepare`.

**Delete from the app.** Conversion Settings shows a delete button for engines the application
installed (`location.source == "managed"`). The confirm dialog first asks
`GET /engines/{id}/removal` for the space freed: a file counts when all of its links are in the
engine's directory or in cache entries only that engine uses (on Windows `st_nlink` comes from
`os.stat`, as `DirEntry.stat` reports 0). Deletion is refused (409 `engine_busy`, and `blocked`
in the preview) while the engine is installing or downloading models, or while a queued or
running job uses it as its engine or a fallback. `DELETE /engines/{id}` then uninstalls, drops
the engine from the fallbacks and, if it was the default, makes the first other installed
engine the default (or none), reporting `default_changed` so the form follows.

## Docling adapter (`dataopt-engine-docling`)

Not a uv workspace member: its dependencies (torch, transformers 5, …) are resolved only in its
own environment. Its tests run from source in the main environment (options, model-marker
logic); `tests/test_conversion.py` needs Docling and a prepared models directory
(`DATAOPT_DOCLING_TEST_MODELS`) and is run with the engine's Python.

`prepare` downloads four model groups: layout, TableFormer and CodeFormula from Hugging Face,
and the RapidOCR models from modelscope.cn, which Docling reads with a 30 s timeout.

| Profile | PDF backend | Tables | Formulas → LaTeX | Code blocks |
|---|---|---|---|---|
| fast | pypdfium2 | TableFormer fast | off | off |
| balanced | docling-parse | TableFormer accurate | off | off |
| high_accuracy | docling-parse | TableFormer accurate | on | on |
| mathematics | docling-parse | TableFormer accurate | on | off |

`--option` overrides single settings (`backend`, `tables`, `table_mode`, `formulas`, `code`,
`num_threads`, `document_timeout`). OCR is RapidOCR in `auto` mode (`--ocr force` → full-page
OCR); `languages` are ignored and reported. Formulas not decoded appear as
`<!-- formula-not-decoded -->` and are reported per page. Measured on an RTX 3070 Ti (mathematics
profile, models loaded): an 11-page formula-heavy PDF in 28 s, a 38-page lecture in 5 s.

Device: `auto` lets Docling pick CUDA, then MPS, then the CPU. The installer installs Docling
with `--torch-backend auto`, so NVIDIA machines get CUDA PyTorch. `effective_options` reports
`device_used` (and `device_reason` when it fell back to the CPU), and a `gpu_unused` warning
names the NVIDIA GPU when `auto` ended on the CPU (a CPU-only PyTorch build, or CUDA failing).

- **Models** (`prepare`, ~1.2 GB, Docling 2.156.0) with the licenses from their model cards:
  docling-layout-heron (Apache-2.0), docling-models / TableFormer (CDLA-Permissive-2.0),
  CodeFormulaV2 (CDLA-Permissive-2.0), PP-OCRv6 via RapidOCR (Apache-2.0; downloaded from
  modelscope.cn, not Hugging Face). A marker file records the Docling version; a mismatch makes
  the engine unavailable until `prepare` runs again. Downloads use `HF_HUB_DISABLE_XET=1`
  (Xet transfers stalled).
- **Offline:** conversions load models only from the models directory
  (`artifacts_path`, remote services off). `USE_HUB_KERNELS=NO` stops transformers from
  fetching compiled kernels from Hugging Face when the formula model loads on a GPU.
- **Cancellation:** Docling ignores exceptions from progress callbacks, so a watcher sets the
  running pipeline's `document_timeout` to 0. Docling stops feeding pages, drains the queued ones
  (~8 s for a 200-page PDF on a GPU) and returns a partial result, which is discarded. The
  converter stays usable; the 10 s grace kill is the backstop.
- **Output notes:** Markdown comes from Docling's own export (`<` in text becomes `&lt;`; block
  text is not escaped). Page headers/footers are excluded from the Markdown but kept as blocks.
  Converters are cached per settings (models load once per worker), except for password-
  protected files.
- **PowerPoint:** read by Docling's PowerPoint backend (python-pptx, no models, so profiles,
  OCR and device do not apply). Each slide is a page; speaker notes and hidden slides are in the
  Markdown and tagged by content layer, and tables render whatever their layer.

## MinerU adapter (`dataopt-engine-mineru`)

MinerU 4.3.0. Small models (layout, OCR, formulas, tables) run on ONNX Runtime, or on PyTorch
when the adapter's `cuda` extra (`mineru[torch]`) is installed, which the installer does on
machines with an NVIDIA GPU; the MinerU2.5-Pro VLM (1.2B, GGUF) runs on llama.cpp. Like Docling it is not a
workspace member; `tests/test_mineru_conversion.py` needs MinerU and prepared models
(`DATAOPT_MINERU_TEST_MODELS`) and runs with the engine's Python.

| Profile | MinerU tier | Models |
|---|---|---|
| fast | flash | layout + OCR where needed; no formula/table models |
| balanced | basic | layout, OCR, formula (LaTeX) and table models |
| high_accuracy | standard | basic + the VLM |
| mathematics | standard | same as high_accuracy (the VLM is MinerU's best formula recognizer) |

`--option` overrides `tier` (also `advanced`), `image_analysis` (advanced only; adds generated
image descriptions and is reported as such) and `window_size` (pages per window, default 8).
`--ocr force/off` maps to MinerU's `ocr`/`txt` parse modes; `languages` are ignored and reported.
Passwords are not supported by MinerU: encrypted PDFs fail with `password_required`.

- **License:** code Apache-2.0 with additional terms (MinerU Open Source License: a commercial
  license above 100M MAU or $20M monthly revenue, attribution for online services; AGPL before
  3.1.0). Models: MinerU-4_models_onnx (Apache-2.0, PaddleOCR-derived), with the `cuda` extra
  also MinerU-4_models_torch (Apache-2.0, 0.85 GB), and
  MinerU2.5-Pro-2605-1.2B-GGUF (see its model card before redistribution).
- **Configuration:** MinerU reads `MINERU_*` variables once per process. The worker sets them
  before the first import: `MINERU_HOME` (config, device calibration) and the model base dir
  inside the models directory, `MINERU_MODEL_SOURCE=local` (offline), llama.cpp VLM,
  LLM-aided features off. The device is fixed per worker (`cpu` or `auto`; `cuda`/`mps` are
  treated as `auto` with a warning). `cpu` forces ONNX on the CPU; `auto` lets MinerU choose the
  small-model backend: PyTorch when it is installed and finds a GPU (CUDA), otherwise ONNX on
  WebGPU/DirectML or the CPU. llama.cpp picks Vulkan/Metal or the CPU; it has no CUDA build, and
  under WSL neither WebGPU nor Vulkan reaches the GPU, so there the VLM runs on the CPU.
  `effective_options` reports MinerU's actual choice (`small_backend`, `device_used`,
  `accelerator`, `device_reason`), and a `gpu_unused` warning names the NVIDIA GPU when the
  models ran on the CPU anyway (with the fix: reinstall, or PyTorch's reason). Measured on an
  RTX 3070 Ti under WSL, balanced profile, 83-page lecture: 25 s with CUDA, 86 s on the CPU,
  same output.
- **Models** (`prepare`, ~2.0 GB; environment ~0.7 GB): both repositories are downloaded so
  every tier works offline; a marker file records the MinerU version and the small-model
  backend. With PyTorch on a GPU the PyTorch models are downloaded too; a conversion that would
  need them but finds them missing (GPU support installed after `prepare`) fails with
  `engine_unavailable` and asks for `dataopt engines prepare mineru`.
- **Progress and cancellation:** MinerU has neither hook. The adapter wraps the function that
  announces each processing window: it reports `pages a-b` and raises `ConversionCancelled`
  there, which MinerU lets through after cleaning up. Cancelling therefore waits for the
  current window (~12 s on CPU for 8 pages); the flash path has no windows, so the grace kill
  is the backstop. MinerU's loguru output goes to the worker log.
- **Output:** Markdown is MinerU's own render (page headers, footers, page numbers and margin
  text left out); every top-level block is kept with its page and bbox (MinerU's normalized
  boxes scaled to points), margin text with a warning. Images are written to `images/` in the
  raw directory. Measured on CPU (WSL, mathematics profile): a 95-page lecture in 187 s.
- **PowerPoint:** read by MinerU's own PowerPoint reader (no models). Slides are pages, hidden
  slides included, speaker notes become plain paragraphs tagged `content_layer: notes`. MinerU
  parses the whole presentation; a slide range (`--pages`) is applied afterwards.

## Marker adapter (`dataopt-engine-marker`)

Marker 2.2.1 (with Surya 0.24 and Indra 1.2), no torch: layout, OCR and math run on ONNX
Runtime (Indra), the Surya OCR 2.5 VLM (GGUF) in a local `llama-server`.
`tests/test_marker_conversion.py` needs Marker and prepared models
(`DATAOPT_MARKER_TEST_MODELS`) and runs with the engine's Python; it covers the fast mode only.

| Profile | Marker mode | Models |
|---|---|---|
| fast | fast | Indra: layout, reading order, OCR where the text layer is missing or garbled, LaTeX |
| balanced | fast | same (Indra already does formulas and tables; the next mode needs the VLM) |
| high_accuracy | balanced | fast + the Surya VLM for tables, math and scanned or garbled pages |
| mathematics | balanced | same as high_accuracy |

`--option` overrides `mode` (also `vllm`: VLM OCR of every page, ignoring the text layer),
`llama_server` (binary path) and `pdftext_workers`. `--ocr off` means `no_ocr`, `--ocr force`
Marker's `force_ocr`. `languages` are ignored and reported. LLM-aided processing (`use_llm`,
remote APIs) is never enabled. Encrypted PDFs fail with `password_required` before Marker
runs (Marker takes no password).

- **License:** code Apache-2.0 (Marker, Surya, Indra). Weights (Surya, Indra): modified AI Pubs
  OpenRAIL-M: free for research, personal use and organizations under $5M funding/revenue;
  otherwise a commercial license from Datalab. Shown in the engine info.
- **llama.cpp is not bundled.** The VLM modes need `llama-server` from the engine option,
  `LLAMA_CPP_BINARY` or `PATH`; otherwise they fail with `engine_unavailable` and install hints.
  The fast profiles need none. MinerU's bundled llama.cpp build cannot load Surya's GGUF.
- **Configuration:** Marker and Surya read settings once per process; before the first import
  the worker points `HF_HOME` and `XDG_CACHE_HOME` (Marker's font) into the models directory,
  sets `HF_HUB_OFFLINE=1`, always selects the llama.cpp backend (Surya would otherwise pick
  vLLM in Docker on NVIDIA machines), drops `SURYA_INFERENCE_URL` (no external servers) and
  sets `LLAMA_CPP_NGL=0` for `cpu`. The device is fixed per worker, like MinerU.
- **Device:** Indra (layout, OCR, formulas, tables) runs on ONNX Runtime's CPU provider on
  purpose. On the CUDA provider it was slower: Lecture 13 (95 math pages), RTX 3070 Ti, 30-35 s
  on CUDA against 11-14 s on the CPU. Its models run as thousands of tiny calls of changing
  shape (text recognition 9-13 s on CUDA vs 1.4 s; the formula decoder's 4,000+ steps 7-9 s vs
  2.7 s); only detection was faster (1.3 s vs 2.2 s). cuDNN algorithm search and arena settings
  did not change this, and the CUDA packages would add ~2.8 GB. llama.cpp offloads the VLM to
  a GPU when its build supports one, so the device choice is `auto` or `cpu`.
- **VLM server:** started before converting, so a server that cannot start is an
  `engine_unavailable` error with its log path, not a silent fallback. Surya would start it in
  a new session; the adapter keeps it in the worker's process group, so killing the worker
  stops it, and keeps its lock, sentinel and log in `models/surya-server/` instead of the
  shared `~/.cache/datalab`. A server failing mid-conversion makes Marker fall back to Indra;
  the adapter counts these failures and reports `vlm_unavailable`.
- **Models** (`prepare`, ~1.4 GB): Indra (with math), Marker's font, the Surya GGUF and its
  vision projector, so every mode works offline; a marker file records the Marker version.
- **Progress and cancellation:** the adapter runs Marker's build steps itself (read, layout and
  OCR, structure, each processor, render), reports each as a stage and checks for cancellation
  between them. Layout and OCR is one step; inside it the grace kill is the backstop.
- **Output:** Markdown is Marker's own render (page headers and footers left out); every
  top-level block is kept with its page, bbox (points) and Marker type. Blocks Marker hides
  (text repeated from the previous page such as slide overlays, line numbers, margin notes)
  stay in the blocks with `in_markdown=false` and one `hidden_text_not_in_markdown` warning
  listing the pages. Images are JPEG files next to the Markdown, named as Marker links them.
  Measured on CPU (WSL, fast profile): the 95-page lecture in 17 s.
- **PowerPoint** (`presentation.py`): Marker only reads PDFs, so the adapter draws the slides
  into a PDF itself: python-pptx reads them (shapes as in Marker's own `PowerPointProvider`, line
  breaks inside a paragraph kept), WeasyPrint lays them out, one page per slide and speaker notes
  on a page of their own, hidden slides included. Marker then converts that PDF with the
  profile's mode, and the adapter maps each page back to its slide and tags notes and
  hidden-slide blocks by content layer. Blank pages, which crashed some Marker processors, are
  handled. **WeasyPrint needs the system's Pango library:** Linux distributions have it, on
  macOS it comes from Homebrew (`brew install pango`), on Windows from MSYS2 or the GTK runtime
  ([WeasyPrint's first steps](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html)).
  Without it a presentation fails with `engine_unavailable` and a link to that page; PDFs are
  not affected.

## Conversion pipeline (`dataopt.core.pipeline`)

`run_job(manifest, options, manager)` runs per file:

| # | Stage | Notes |
|---|---|---|
| 1–2 | scan, manifest | `dataopt.core.scanner` |
| – | prepare | case-collision → failed; existing output → another engine's copy or skipped, see Existing output |
| 3 | inspect | by the file's format: page or slide count, text layer, baseline text with monospace lines; unreadable/encrypted files fail here |
| 4 | select engine | once per job, before any file is touched; an unusable requested engine aborts the job, unusable fallbacks are dropped and listed in `engines`; per file, engines that do not read its format are left out (`unsupported_format`, see Source formats) |
| 5 | convert | requested engine, then fallbacks in order (only with `--fallback`) |
| 6 | save raw | written to staging, then renamed into place |
| 7 | optimize | selected mode (`none`, `lossless`, `rules`) on the saved raw Markdown (and, for `rules`, its blocks and `baseline.json`) → `optimized.md` + `optimization.json`; an unverified result is an `optimization_unverified` warning, a crash `optimization_failed`; either way the raw Markdown is exported |
| 8 | quality | `dataopt.core.qa` on the saved raw output → `quality.json`; a check problem is a `quality_not_checked` warning, never a failed file |
| – | tokens | estimated tokens of the source text (PDF text layer or slide text), raw and exported Markdown → `tokens.json`, `FileResult.tokens`; a tokenizer that cannot be loaded (once per job) is a `tokens_not_counted` warning, never a failed file |
| 9 | report | job report with each file's quality summary |
| 10 | export | the verified optimized Markdown, else the raw Markdown; atomic write; never outside the output tree |

- One file's failure never stops the job; errors carry stage, code, engine and details.
- **Fallback is always reported:** `fallback_used`, every `attempts[]` entry with its error,
  and a `fallback_used` warning naming the reason.
- **Cancel:** the running conversion is cancelled; files not started are `cancelled`. A file
  whose engine already finished is still saved.
- Progress is a stream of typed events (`job_started`, `file_started`, `file_progress`,
  `file_finished`, `job_finished`) for the CLI now and the API/SSE later.

## Jobs (`dataopt.core.jobs`) and the jobs API

- `JobStore`: job history in `<data dir>/jobs.sqlite3` (WAL, `PRAGMA user_version` schema
  version; a newer database is refused, not changed). It holds history and UI state only: the
  JSON report in the output tree stays the record of a finished job, and removing a job from
  the history never touches files.
- `JobQueue`: one worker thread runs jobs in submission order. Statuses: `queued`, `running`,
  `completed` (every file processed; some may have failed), `cancelled`, `failed` (the job
  could not run, e.g. unusable engine), `interrupted` (the app stopped; set on the next start
  for jobs left queued or running, and on shutdown).
- Live progress (`current`: file, engine, page n/m) is throttled and never stored.
- Subscribers get a `snapshot` of recent jobs first, then `job_updated`, `file_updated` and
  `job_removed` events with increasing `seq`. A subscriber that falls behind gets a new
  snapshot instead of an unbounded backlog.

| Endpoint | Purpose |
|---|---|
| `GET /engines?include_testing=&probe=` | Engine statuses, licenses, capabilities, problems. Each installed engine's worker is started to answer, in parallel; `probe=false` answers at once, with installed engines `unchecked`. |
| `GET /engines/{id}` | One engine's status (starts its worker when installed). The UI lists engines with `probe=false`, then checks each one this way. |
| `GET /engines/{id}/removal` | Space a delete would free and, if it cannot happen now, why (`blocked`). 404 `unknown_engine`, 409 `not_installed`. |
| `DELETE /engines/{id}` | Delete the managed install and its models, prune the uv cache, fix the default engine and fallbacks → `{space_freed, default_engine, default_changed}`. 409 `engine_busy` while installing or used by a job, 409 `not_installed`, 500 `delete_failed`. |
| `POST /jobs` | `{input, output, files?, options}` → 201 queued job. Engines are checked and the folder rescanned first (`unknown_engine`, `invalid_directories`, `unknown_files`, `no_files`). |
| `GET /jobs`, `GET /jobs/stats`, `GET /jobs/{id}` | Recent jobs; history totals; one job with per-file results. |
| `POST /jobs/{id}/cancel`, `DELETE /jobs/{id}` | Cancel (queued: at once; running: the current conversion is stopped); remove from history (409 `job_active` while active). |
| `GET /jobs/events` | Server-sent events (`id`, `event`, JSON `data`), with a `: ping` heartbeat. |

Conversion defaults (engine, fallbacks, profile, OCR, device, overwrite) are stored in the
settings file (`conversion`); the File Explorer submits the ticked files with them.

## Results and preview (`dataopt.core.results`)

Results are read from the output folder's workspace in the app data directory
(`raw/*/run.json` and the job reports, see Output layout), not from the job database, so folders
converted by the CLI preview the same way. Every path from the client is relative, checked (no
`..`, absolute paths, drive letters or backslashes) and resolved strictly inside the workspace.

| Endpoint | Purpose |
|---|---|
| `GET /formats` | Source formats (see Source formats): id, name, extensions, media type, unit, previewable. |
| `GET /results?output=` | Converted files: engine, profile, source format, page or slide count and its unit, conversion time, source size and mtime. |
| `GET /results/file?output&file` | One result: raw Markdown cut into page segments, the optimized Markdown's segments and `optimization_record` when there is a verified one, page-mapping stats, warnings, effective engine options, `source_state` (`unchanged`, `modified`, `missing`, `unknown`) and `export_state` (`same`, `differs`, `missing`; compared with what was exported: optimized or raw). |
| `GET /results/source?output&file` | The source file named by the job report, served as its format's media type (404 `source_unknown` or `source_missing`). |
| `GET /results/asset?output&file&path` | An image linked from raw Markdown (png, jpg, gif, webp; no SVG), only from inside that file's raw directory. |
| `GET /results/quality?output&file` | The stored quality report of one file (404 `not_checked` when it has none). |
| `POST /results/quality?output&file` | Runs the quality checks again on the stored raw output, stores and returns the new `quality.json`. |
| `GET /results/report?output` | The folder's quality report (see Quality report): per-file statuses and finding counts, totals by status and by check. No findings: they load per file. |
| `GET /results/report/markdown?output&tokenizer` | The same report as Markdown, with every stored finding and a token section (`tokenizer`, default the setting; `approx` when it cannot count). |
| `POST /results/report/export` `{output, path, tokenizer?}` | Writes the report to an absolute `.md` or `.json` path the user chose (400 `invalid_destination` for other paths, missing folders, or a converted Markdown file of the folder). |

Result summaries carry the quality summary (`null` when never checked); the detail carries
the full report.

- Segments (`dataopt.core.segments`, also used by quality checks) split `raw.md` at line starts where a block of a new page begins (blocks from
  `document.json` matched by their text). Joined in order they are `raw.md` exactly; text before
  the first located block has `page: null`. Hidden blocks (left out by the engine) are counted.
- Preview screen (`src/screens/PreviewScreen.tsx`, lazily loaded so pdf.js stays out of the main
  bundle): `PdfView` draws only pages near the viewport, `MarkdownView` renders each segment
  (GFM, KaTeX math, engine HTML through `rehype-sanitize`; links never navigate) or shows the
  source. The pane the user scrolls drives the other one; page markers jump the PDF to a page.
- pdf.js resources (cmaps, ICC profiles, standard fonts, wasm) are served from `/pdfjs/` by a
  Vite plugin and copied into `dist/`: nothing is fetched from a CDN.
- The File Explorer marks scanned PDFs that have a result as `converted` or `outdated` (size or
  mtime changed) and offers Preview; so does the queue for converted files.

## Quality checks (`dataopt.core.qa`)

Checks compare a conversion with its source using only the stored raw output (`raw.md`,
`document.json`, `baseline.json`, `run.json`), so they can be re-run any time, without the engine
or the PDF. They never change the Markdown: each reports `pass`, `warn`, `fail` or `unverifiable`
with findings for people to review. A report's status is the worst of its checks, where
`unverifiable` ranks above `pass`; a crashing check becomes `unverifiable` and the others still run.
`qa_version` is bumped when results change, so older reports can be told apart.

**Text coverage** (`text_coverage`): how much of the PDF text layer is found in the Markdown.

- Words: letter runs of 3+ letters, NFKC + casefold. Baseline line-end hyphenation and soft
  hyphens are joined. Markdown images, link targets, HTML tags and entities are dropped; inside
  math, LaTeX commands are separators (function names like `gcd`, `log` are kept) and spaced
  letters (`f o r`) are joined.
- A baseline word is found when a 3-word sequence containing it occurs in the Markdown (single
  words on pages with fewer than 3), so reordered columns match but scattered words do not. Gaps
  of up to 2 words between found words are accepted when those words occur in the Markdown.
  Words in blocks the engine hid on purpose (`in_markdown: false`) are excluded, not missing.
- Per page: `fail` above 15% missing (and 10+ words), `warn` above 3% (and 3+ words). Pages
  without a text layer are `unverifiable`; only the pages the engine was asked to convert count.
- Findings: `no_text_layer`, `low_page_coverage`, `missing_passage` (6+ consecutive missing
  words with an excerpt, at most 5 per page), capped at 100 per check (`findings_truncated`).
- Limits: it can only see what the text layer has (no OCR'd or image text), it does not check
  that numbers, formulas or tables are right (other checks), and it cannot see text the engine
  added.

**Numbers** (`numbers`): are the numbers of the PDF text layer still in the Markdown? A changed
digit leaves every word in place, so text coverage cannot see it.

- Numbers: digit runs with `.` between them (`3.14`, `24.09.2026`), `,` only as a thousands
  separator (`12,345` → `12345`), after NFKC (superscript and full-width digits). Signs and single
  digits are not compared (a text layer cannot tell minus from dash; single digits are list
  markers and indices).
- Markdown is read as printed: link targets, image paths, tags, entities and escapes are dropped;
  inside math, spacing between digits does not separate them (`1 3` → `13`), `{,}` is a comma,
  and an unbraced script takes one character (`\log_5 125` is 5 and 125). Text layers run
  scripts into their base, so a missing number is also looked for with scripts joined
  (`10^{5}`, `5<sup>3</sup>` → `105`, `53`).
- Occurrences are counted over the whole Markdown (a value printed 5 times must be there 5
  times). Numbers in hidden blocks (`in_markdown: false`: footers, slide numbers) are excluded.
  Missing occurrences go to the pages whose Markdown segment has fewest of them.
- Charts: an evenly spaced run of 4+ numbers separated only by spaces (`-30 -20 -10 0 10`) reads
  as axis labels. On a page where the engine kept a picture, missing ones count as
  `numbers_in_charts` (a `pass` note, not missing); where it kept none, they stay missing and are
  reported as one `chart_labels_missing` finding (the chart may be lost).
- Per page: `fail` with 5+ missing numbers that are over 20% of the page's numbers, `warn` with
  any. Findings: `missing_number` with an excerpt (`[140]` marks it), `number_changed` when the
  page's Markdown has an unexpected number one digit, swap or insertion away (a likely misread),
  at most 5 per page plus `more_missing_numbers`, and `no_text_layer`.
- Limits: numbers in scans and pictures are not seen; a changed copy of a value that also occurs
  correctly elsewhere can go unnoticed; lost signs and decimal comma/point swaps are not detected.

**Formulas** (`formulas`): is each formula in the Markdown as math, well formed, and printing
what the PDF prints? Shared LaTeX reading (math spans outside code, printed symbols, structural
errors) lives in `dataopt.core.qa.latex`; coverage and numbers use its math pattern.

- Pictures: a visible `formula` block that is only image links (MinerU writes formulas as
  `![](…equation….jpg)`) is unreadable to a language model: one `formula_picture` finding per page.
- Structure: each `$…$`, `$$…$$`, `\[…\]`, `\(…\)` span is checked for unbalanced braces,
  `\left`/`\right` that do not pair at the same brace depth and `\begin`/`\end` mismatches
  (`formula_syntax`; the KaTeX-breaking errors Marker makes).
- Symbols: a formula prints letters, Greek letters (`\alpha` → α), function names (`\log`) and
  digits; environment names, labels, colours and lengths are skipped. A text layer has those
  symbols but not the layout, so the comparison is order-free: a sliding window over the page's
  text tokens finds the stretch holding most of them, its edges then move to miss fewest and add
  fewest. Letters Computer Modern uses for big operators (`∑` as `X`, `√` as `p`) are allowed.
  Symbols of the formula not in that stretch give `formula_differs` with both sides
  (`\sum_{i=0}` where the PDF has `k=0`). Formulas with fewer than 6 symbols are not compared;
  those missing over 40% are `formula_not_in_text_layer` (an `unverifiable` note, a picture in
  the PDF or not from this page). Formulas on no mapped page are compared with the best page.
- Per page: `fail` with 3+ differing or broken formulas that are over half of the page's, `warn`
  with any finding or picture, `unverifiable` when its formulas have no text layer to compare.
  At most 5 findings per page plus `more_formula_findings`, 100 per check.
- Limits: operators, relations, signs and layout are not compared (`a+b` read as `a-b`, a moved
  exponent); a wrong symbol that also occurs right beside the formula is not seen; rendering is
  only checked for the structural errors above.

**Tables** (`tables`): is each table a real table, well formed, with all the rows of the PDF?
Tables are GFM pipe tables and HTML `<table>`s (colspan/rowspan laid out) outside code, plus
visible `table` blocks the engine wrote as pictures or as fenced preformatted text.

- Not tables: engines read formulas, diagrams and slide layouts as tables. A table with math
  (LaTeX, `\$`, pieces of big symbols and stretched brackets such as `∑︂`, `(︃`) that is over 30%
  empty, malformed or at most 3 rows is `table_from_formula`; one with nothing below its first
  row `table_empty`; one with 8+ cells over half empty `table_sparse` (Marker's flowcharts).
- Malformed: rows with another cell count than the header, the `|---|` line repeated inside
  (`table_malformed`), and values in a column filled in at most a quarter of 4+ rows
  (`table_stray_cells`: Marker's truth tables with shifted values).
- Pictures are one `table_picture` warning per page; preformatted text is a `table_as_text`
  note (`pass`) and its lines are still compared.
- Rows: each row's letters and digits (NFKC, casefolded, `\alpha` → α) are found in the page's
  text layer in table order, one cursor per page. With at least half the rows found, the PDF lines
  between the first and last row that the rows do not cover, and up to 3 lines right before and
  after, are lost when they occur fewer times in the whole Markdown than in the PDF text (so a
  repeated `T T T` row that lost one copy counts): `table_rows_missing`,
  `table_lines_missing_before` (a lost header), `table_lines_missing_after` (lost last rows).
  Lines of hidden blocks and running headers/footers (the same line apart from digits on half
  the pages, 3+) are skipped. Tables not found are `table_not_in_text_layer` notes.
- Per page: `fail` when a table lost 3+ lines that are over a quarter of its rows, `warn` with any
  finding, `unverifiable` when its tables have no text layer. At most 5 findings per page plus
  `more_table_findings`, 100 per check.
- Limits: a text layer read column by column cannot be located; changed cell values are left to
  coverage and numbers; content that is in the Markdown but outside the table (MinerU writing the
  header and last row as paragraphs) is not reported; a line next to a table dropped for another
  reason is reported as a possible lost row; rows under 3 letters and digits are not compared.

**Code** (`code`): is each code listing of the PDF a code block in the Markdown, unchanged,
with its line breaks and indentation?
Listings come from the font: inspection records, per page, the text-layer lines whose
characters are at least 80% in a monospace font (the descriptor's FixedPitch flag, or a name
such as Courier, `*Mono*`, Consolas, Menlo, CMTT/SFTT) with the line's left edge and character
advance (`monospace` in `baseline.json`). Consecutive monospace lines (blank lines allowed) form
a listing; a lone line counts only with 20+ characters and code punctuation (`(){}[];=<>$|&`);
monospace lines repeated on half the pages (3+) apart from digits are running headers/footers.

- Located by its lines (3+ characters, half of them needed): in a fenced block of the page's
  Markdown, else in an inline code span (a one-line listing: fine), else in the page's text
  outside fences (`code_not_fenced`), else in hidden blocks (`code_hidden`), else
  `code_missing` (`fail` with 3+ lines).
- Compared character by character (whitespace ignored, NFKC, typographic quotes and dashes as
  ASCII, Markdown escapes and entities resolved outside code): PDF lines with characters lost or
  gained are `code_differs`, quoting the PDF line and what stands for it (MinerU's lost `{`,
  Marker's dropped `}`). Lines that do not start a line in the Markdown are joined
  (`code_lines_joined` in a block, part of `code_not_fenced` otherwise).
- Indentation, in code blocks: the PDF's (left edge minus the listing's, over the advance) and
  the Markdown's (tabs as 4) are compared as ranks, so 2- or 4-space and tab indentation all
  match; a flat block for an indented listing is `code_indentation_lost` (MinerU), other
  differences `code_indentation_differs`.
- Per page: `fail` when listings lost or changed 3+ lines that are over a quarter of their lines,
  `warn` with any finding; pages without a text layer that have code blocks are `unverifiable`.
  At most 5 findings per page plus `more_code_findings`, 100 per check. Conversions from before
  monospace lines were recorded are `unverifiable`: convert again.
- Limits: code set in a proportional font is not seen, and Markdown code blocks with no
  monospace text on their page are not compared; a fence language is not checked; whitespace
  inside a line is not compared.

The Preview shows the report under the result info (findings jump both panes to their page,
Re-check calls the endpoint); the queue and explorer show each checked file's status.

## Quality report (`dataopt.core.quality_report`)

The report of an output folder is built only from the stored `quality.json` and `run.json`
of its files: cheap, and it changes nothing. Files never checked (`not_checked`) or checked by
an older `QA_VERSION` (`outdated`) are counted, not checked; checking them again is a separate,
explicit step (the screen's "Check stale files", `dataopt quality --recheck`).

- `FolderQualityReport`: per file the overall and per-check status and finding counts (findings
  left out of a stored report included); totals by overall status, per check the files by status,
  findings and the most frequent finding codes; pages; the worst status.
- Markdown (`render_markdown`): summary, the not-lossless disclaimer, tables of files by status,
  checks and files, then every finding of each flagged file, worst first, with page and
  excerpt. JSON export is the `FolderQualityReport` itself.
- Quality Report screen (`src/screens/QualityScreen.tsx`): status cards and the checks table
  filter the file list (worst first, searchable); expanding a file loads its findings, whose page
  links open the Preview at that page (`PreviewTarget.page`). "Check stale files" re-checks
  never-checked and outdated files one by one through `POST /results/quality` (stoppable);
  "Copy as Markdown" and "Save report…" (native save dialog, written by the backend).
- Token estimates (`token_report.markdown_section`) are a `## Token estimates` section of the
  Markdown report and `FolderQualityReport.tokens` in JSON export, made with the settings'
  tokenizer, or the approximation when that one is not downloaded (the section names it).

## Optimization (`dataopt.core.optimize`)

Optimization runs on the stored raw Markdown and never changes it: a mode writes `optimized.md`
and `optimization.json` next to `raw.md`. Modes are deterministic `Optimizer`s
(`optimize(OptimizeInput) → OptimizeResult`: the input is the Markdown, its blocks and the PDF
text layer per page; the result the text, the changes and the flags); the mode is a job option (`optimization`, default
`none`, stored in the settings' `conversion` defaults). Quality checks keep checking the raw
Markdown, the engine's own output.

- **Lossless formatting** (`lossless.py`), rules in the order they are applied:
  `byte_order_mark`, `line_endings` (CRLF/CR → LF), `heading_spacing` (one space after `#`),
  `trailing_whitespace` (except hard line breaks, indented code and inline spans that continue
  on the next line), `blank_lines` (runs → one), `block_spacing` (a blank line around headings
  and column-0 code fences, which end a paragraph anyway), `edge_blank_lines`,
  `final_newline`. Never touched: code, mathematics, HTML blocks, inline code and math spans
  (`structure.py`), list markers, tables, any non-whitespace character.
- **Rule-based** (`rules.py`): `heading_levels` (a heading more than one level below its parent
  is raised to close the gap; top-level headings keep their level; only the `#` count changes),
  `repeated_header_footer`, then every lossless rule. Header/footer candidates are the first and
  last two text lines of each page's Markdown (pages from the block mapping), at most 120
  characters, no table rows, inline code, math or HTML. Lines are grouped with digits ignored;
  a group counts when its lines are the same text or each has a number equal to the page
  number plus one common offset (printed page numbers), and when it repeats on at least
  max(3, 10 % of the pages) pages (documents of 3+ pages). An occurrence is removed only where
  the PDF text layer (`baseline.json`) has it within the first or last three lines of the same
  page (a text under four characters must be a whole line there). Headings, and occurrences the
  PDF cannot confirm (no text layer, or elsewhere on the page), are kept and flagged
  `header_footer_kept`. Paragraphs of 50+ characters seen earlier are flagged
  `duplicate_paragraph`; which copy matters is for a person to decide, so nothing is removed.
  Change line numbers always refer to `raw.md`.
- **Verification** (`verify`), independent of the rules: the non-whitespace characters and the
  text of every protected part (`analyse().protected`) must be equal before and after. Content
  changes carry an `effect` (`remove_line`, `heading_level`; formatting is `format`): each is
  checked against `raw.md` (its `before` must be that line, the line must not be protected, a
  heading change may only change the `#` count), applied to `raw.md`, and the comparison is made
  against that. A result that fails is discarded (no `optimized.md`), recorded as `failed` and
  the raw Markdown exported.
- **Record** (`OptimizationRecord`): mode, optimizer version, time, SHA-256 of `raw.md` and of
  `optimized.md`, verification (with the number of content changes), per-rule line counts, every change (rule,
  effect, line, source page from the block mapping, message, before/after) and every flag (rule,
  line, page, message, text). `read_optimized` trusts `optimized.md` only
  when both hashes still match; converting again with `none` removes both files.
- Job results carry an `OptimizationSummary` (mode, status, change, rule and flag counts); the
  CLI prints `optimized (rules): N changes, M flagged for review, verified`.
- Preview: an Optimized/Raw toggle (optimized by default) and a panel with the verification and
  the changes by rule (whitespace made visible, removed lines struck through) and the flags
  ("For review"), with page links into the PDF.

## Token analytics (`dataopt.core.tokens`, `dataopt.core.token_report`)

Every token number is an **estimate** made locally on the text alone, never usage measured by a
provider's API: a request adds instructions and message formatting, and providers may count
differently. The UI, CLI, reports and `TokenCounts` say so (`ESTIMATE_NOTE`); actual API usage
is not measured anywhere yet.

- **Tokenizers** (`TokenizerManager`, registry `TOKENIZERS`): `approx` (UTF-8 bytes ÷ 4, no
  download, the default), `o200k_base` (GPT-4o, GPT-4.1, o-series) and `cl100k_base` (GPT-4,
  GPT-3.5). The BPE tokenizers run with `tiktoken` (MIT) from a vocabulary file downloaded on
  request from `openaipublic.blob.core.windows.net/encodings/<id>.tiktoken` into
  `<data>/tokenizers/<id>.tiktoken`, checked against a pinned SHA-256 before it is stored and
  again when loaded (a changed file is `broken`). tiktoken's own network cache is never used,
  so counting works offline once downloaded. States: `available`, `not_downloaded`, `broken`.
  More providers' tokenizers (Anthropic models have no public local tokenizer) can be added as
  specs.
- **Counts** (`count_tokens(raw_dir, tokenizer)` → `TokenCounts`): `source` (the PDF text
  layer from `baseline.json`, a lower bound when pages have no text layer,
  `source_pages_without_text`), `raw` (`raw.md`), `optimized` (only a verified `optimized.md`),
  `exported`, `saved = raw - exported`, `reduction_percent`. Cached per tokenizer in
  `tokens.json` next to `raw.md`, keyed by a SHA-256 of the three texts and `TOKENS_VERSION`, so
  re-optimizing or re-converting recounts; an unwritable cache only costs time.
- **Folder** (`folder_tokens` → `FolderTokenReport`): per-file counts (from the cache, counted
  when stale) and totals; files that cannot be read are `not_counted`. `report_tokens` falls
  back to `approx` when the chosen tokenizer cannot be loaded (quality reports).
- **History** (`GET /jobs/stats` → `JobStats.tokens`): converted/exported/saved totals per
  tokenizer over the stored job results, never mixed across tokenizers.
- The default tokenizer is a setting (`tokens.tokenizer`) and a job option
  (`JobOptions.tokenizer`, `convert --tokenizer`).
- **UI**: Settings lists the tokenizers (state, license, source) with Download/Remove and
  picks the default (only downloaded ones). The Dashboard's "Estimated tokens saved" card shows
  the history totals of the default tokenizer, else of the one that counted the most files.
  The Preview shows a file's converted → exported tokens, saved, and the PDF text layer; when the
  default tokenizer cannot count it uses `approx` and says so. The Quality Report has a token
  section (totals, per-file table) with a tokenizer select among the downloaded ones; Copy and
  Save pass that tokenizer, so a saved report has the numbers on screen.

| Endpoint | Purpose |
|---|---|
| `GET /tokenizers` | Tokenizer statuses (state, source URL, license, stored file). |
| `POST /tokenizers/{id}/download`, `DELETE /tokenizers/{id}` | Download and verify a vocabulary (502 `download_failed`, also on a hash mismatch: nothing is stored); remove it (204). |
| `GET /results/tokens?output=&tokenizer=` | `FolderTokenReport` of an output folder (409 `not_downloaded`, 404 unknown tokenizer). |
| `GET /results/file/tokens?output=&file=&tokenizer=` | `TokenCounts` of one converted file. |

## AI-assisted optimization (`dataopt.core.ai`)

Optional and off until a provider is configured. It never replaces the conversion: the input is
the exported text (the verified `optimized.md`, else `raw.md`), the output goes to
`ai/<task>.md` + `ai/<task>.json` in the raw directory, and `raw.md`, the optimization result
and the exported Markdown are never changed. Nothing exports an AI result automatically.

- **Providers** (`providers`): `ProviderConfig` in `Settings.ai.providers` (`id`, `name`,
  `kind=openai_compatible`, `base_url`, `model`, `api_key_env`, `allow_remote`, `timeout_s`,
  `max_output_tokens`) and `ai.default_provider`. `POST {base_url}/chat/completions` with
  `urllib` (temperature 0, no streaming), so Ollama, llama.cpp, LM Studio, vLLM and hosted
  services work without a new dependency. A server that is not on a loopback address is
  refused (`remote_not_allowed`) unless the provider sets `allow_remote`; loopback requests
  ignore proxy settings; redirects are never followed; keys are read from the named
  environment variable and never stored or returned. Errors are `ProviderError(code, fatal)`:
  unreachable, refused credentials, bad requests and redirects stop a run; timeouts, 5xx and
  unreadable answers fail one paragraph.
- **Paragraphs** (`paragraphs`): only runs of prose lines are sent; headings, code, math, HTML
  blocks, tables, link definitions and possible indented code are not (counted by reason in
  `skipped`), nor paragraphs shorter than `min_chars` (200). Inline code and math, link targets,
  autolinks, bare URLs, inline HTML and footnote references are replaced by `⟦n⟧` placeholders.
- **Checks** (`check_rewrite` + the task's own): the answer must keep every placeholder exactly
  once, the same set of numbers, one paragraph, no new headings/code/math/HTML/tables, the same
  list and quote markers; an answer cut off at the output limit is rejected. `compress` also
  requires fewer (estimated) tokens. A rejected or failed paragraph keeps its original text and
  records the reasons and the answer. The meaning is not verified; every record says so (`note`).
- **Tasks** (`tasks`): `compress` (version 1) for now. Semantic deduplication and context
  optimization are later tasks of the same shape; a changed prompt bumps `version`, which makes
  older results stale.
- **Runner** (`run_ai_task`): sends paragraphs one at a time with cancel and progress; a fatal
  error or `max_failures` (3) failures in a row stop the run, later paragraphs are `not_sent`.
  `AIRecord`: task and version, provider (id, model, URL, local), times, input (`raw` or
  `optimized`) and SHA-256s, status (`completed`, `cancelled`, `failed`), per-paragraph line,
  page, status, reasons, before/after and usage; counts; the provider-reported usage (measured
  by the provider) kept apart from the local estimated tokens before and after.
  `read_ai_result` returns it with `stale` when the input or the task version changed, and
  nothing when `ai/<task>.md` does not match its record.
- **Background runs** (`runs`): `AIRunManager` runs one task at a time on its own worker
  thread, apart from the conversion queue (a run needs no engine and mostly waits on the
  provider). Runs are kept in memory only (`AIRun`: state `queued`/`running`/`completed`/
  `cancelled`/`failed`, paragraphs `done` of `total`, message, counts); the desktop app polls
  one while it is active and then reads the stored result. The same task cannot run twice at
  once for a file (409 `ai_run_active`). Cancel stops a queued run at once and a running one
  before its next paragraph; what was done is stored, marked `cancelled`. Closing the server
  cancels every run.
- **Export** (`export_ai_result`): only on request, to a path the user chose: an absolute `.md`
  path in an existing folder, outside the app data and not any converted Markdown of the output
  folder (`invalid_destination`). A stale result is saved as it is; the UI says it is outdated.
- **Desktop app**: Settings → *AI providers* adds, edits and removes providers and chooses the
  default (a remote server needs *Allow this remote server*, with a warning that documents are
  sent to it; usability shown for the saved settings). Preview → *AI compression*: provider,
  Run/Cancel with progress, the result's status and `outdated` badge, provider, counts, local
  token estimates next to the provider-measured usage, the note, every sent paragraph with its
  page, status, reasons and before/after, and Copy or Save as….

| Endpoint | Purpose |
|---|---|
| `GET /ai/tasks` | Task ids, names, descriptions, versions. |
| `GET /ai/providers` | Configured providers, whether each is local, default and usable now (nothing is sent to check). |
| `GET /results/file/ai?output=&file=&task=` | `AIResult` of one converted file (404 `no_ai_result`, `unknown_task`). |
| `POST /ai/runs` | Start a run: `{output, file, task, provider?, min_chars}` → `AIRun` (404 `unknown_task`, `no_provider`, `unknown_provider`, result errors; 409 provider codes such as `remote_not_allowed`, `missing_api_key`, and `ai_run_active`). |
| `GET /ai/runs?output=&file=` | Runs kept in memory, newest first. |
| `GET /ai/runs/{id}`, `POST /ai/runs/{id}/cancel` | One run (404 `run_not_found`); cancel it. |
| `POST /results/file/ai/export` | Save a stored result to `{path}` chosen by the user (404 `no_ai_result`, 400 `invalid_destination`). |

## Output layout

The output folder belongs to the user and holds only the exported Markdown. Everything else
lives in a workspace per output folder in the app data directory (`dataopt.core.workspace`;
`~/.local/share/data-optimizer-for-ai`, `%LOCALAPPDATA%\data-optimizer-for-ai`,
`~/Library/Application Support/data-optimizer-for-ai`,
or `DATAOPT_DATA_DIR`), keyed by a hash of the folder's resolved path:

```
<output>/                                     mirrored tree of final .md files, nothing else
<data>/outputs/<key>/output.json              which output folder this workspace belongs to
<data>/outputs/<key>/raw/<rel.pdf>/raw.md        engine Markdown, byte for byte
                                  document.json  blocks with page references, assets, warnings
                                  baseline.json  PDF text layer per page, monospace lines (for QA)
                                  run.json       provenance: source hash, engine + version, options, attempts
                                  quality.json   quality report (see Quality checks)
                                  optimized.md       optimized Markdown, only when verified
                                  optimization.json  mode, verification, every change (see Optimization)
                                  tokens.json        cached token estimates per tokenizer (see Token analytics)
                                  ai/<task>.md       AI task result, never exported (see AI-assisted optimization)
                                  ai/<task>.json     its record: provider, checks per paragraph, usage
                                  images/ assets/ extracted images (engine-specific name)
<data>/outputs/<key>/variants/<engine>/<rel.pdf>/   the same, for a `Name (engine).md` copy
<data>/outputs/<key>/reports/<job_id>.json    job report (per-file results, summary)
<data>/outputs/<key>/tmp/                     staging, removed after each file and job
<data>/tokenizers/<id>.tiktoken               downloaded tokenizer vocabularies (SHA-256 pinned)
```

Moving or renaming an output folder detaches it from its workspace: the Markdown is unaffected,
but previews of earlier conversions are no longer found (relinking and a storage cleanup view
are future Settings features). Folders converted by earlier builds kept this data in
`<output>/.dataopt/`; it is not migrated and can be deleted.

The raw directory keeps the source's suffix (`.pdf`, `.pptx`) so `Calculus.pdf` never clashes with a folder `Calculus/`.

### Existing output

A file whose Markdown already exists is not skipped just because it exists: converting it with
another engine keeps both, as `Name.md` and `Name (engine).md` (lowercase engine id), so engines
can be compared side by side. Which engine made `Name.md` comes from the workspace's `run.json`
(`dataopt.core.pipeline.stages.choose_output`); a copy's raw output lives under
`variants/<engine>/`, so neither conversion replaces the other's. A result is identified by its
source path plus `variant` (the engine of a copy, `null` for `Name.md`); every results, quality,
token and AI endpoint takes an optional `variant` query parameter.

| Situation (Overwrite off) | Result |
|---|---|
| `Name (engine).md` exists and the app made it | skipped, `output_exists` |
| `Name.md` absent | `Name.md` |
| `Name.md` made by this engine | skipped, `output_exists` |
| `Name.md` with no record of its engine (made by hand, or by an earlier build) | skipped, `output_exists_unknown_engine` |
| `Name.md` by another engine, `Name (engine).md` is another PDF's output | skipped, `variant_name_taken` |
| `Name.md` by another engine, `Name (engine).md` exists with no record | skipped, `variant_exists_unknown_engine` |
| `Name.md` by another engine | `Name (engine).md` |

With Overwrite on, the engine's own `Name (engine).md` is replaced when the app made it, else
`Name.md`. Files the app has no record of are never replaced unless Overwrite is on, and a
`Name (engine).md` with no record never at all. The choice is made again with the engine that
actually ran, so a fallback is named after itself; when its target already exists the file is
skipped with a `fallback_output_exists` warning.
Known gap: exported Markdown does not link extracted assets yet (`assets_not_exported` warning).

## CLI

| Command | Purpose |
|---|---|
| `dataopt scan IN OUT` | Show what would be converted (every supported format). |
| `dataopt engines [--json]` | List engines, where their Python comes from, install record, model state, licenses. |
| `dataopt engines install ID [--torch-backend B] [--skip-models]` | Create the managed environment and download models. |
| `dataopt engines prepare ID` | Download or verify models (retry after a failed download). |
| `dataopt engines uninstall ID [--keep-models]` | Remove the managed environment, then the private uv cache entries no engine uses. |
| `dataopt quality OUT [--recheck outdated\|all] [--json] [-o FILE]` | Quality report of an output folder as Markdown (or `--json`); `--recheck` checks never-checked and outdated (or all) files first; `-o` writes it to a `.md` or `.json` file. |
| `dataopt tokens OUT [--tokenizer ID] [--json] [-o FILE]` | Token estimates of an output folder (per file and totals) as Markdown, `--json`, or a `.md`/`.json` file. |
| `dataopt tokenizers [--json]`, `dataopt tokenizers download\|remove ID` | List tokenizers with state and license; download (SHA-256 verified) or remove a vocabulary. |
| `dataopt ai [--json] tasks\|providers` | List AI tasks; list configured providers and whether each is usable. |
| `dataopt ai [--json] run OUT FILE [--task compress] [--provider ID \| --base-url URL --model M [--api-key-env VAR] [--allow-remote]] [--min-chars N]` | Run a task on one converted file (sends its prose to the provider; Ctrl-C cancels) and print the result summary. |
| `dataopt ai [--json] show OUT FILE [--task compress]` | Show the stored result (with `stale`). |
| `dataopt bench build ROOT [--latex CMD \| --docker IMAGE]` | Generate LaTeX from the sources, build PDFs and scans, write the manifest. |
| `dataopt bench verify ROOT` | Check the dataset against its manifest. |
| `dataopt bench run ROOT --engine ID [convert options] [--document ID] [-o FILE] [--keep-output DIR]` | Convert and score the dataset; writes `results/<date>-<run>.json`. |
| `dataopt bench report RESULTS… [-o FILE]` | Compare runs as Markdown. |
| `dataopt convert IN OUT --engine ID` | Convert. Options: `--fallback ID` (repeatable), `--profile`, `--ocr`, `--device`, `--pages 1-5`, `--option KEY=VALUE` (JSON or text, engine-specific), `--file REL` (repeatable), `--overwrite`, `--optimize none\|lossless\|rules`, `--tokenizer ID`, `--json` (print the report). Each file prints its token estimates. |

`convert` exit codes: 0 all converted or skipped, 1 some file failed or was cancelled,
2 usage error or unusable engine. `quality`: 0 nothing failed or warned, 1 some file failed or
warned, 2 usage error. `tokens`: 0 every file counted, 1 some file not counted, 2 usage error
or tokenizer not downloaded. `bench run`: 0 every document scored, 1 some failed or cancelled, 2 usage error (changed dataset, unknown document, unusable engine); `bench verify`: 0 matches, 1 differences, 2 no dataset. `tokenizers`: 0 done, 1 download failed. `ai run`: 0 completed, 1 cancelled or failed, 2 usage error (no provider, remote not allowed, missing key, nothing converted). `engines install/prepare/uninstall`: 0 done, 1 failed
(details printed), 2 usage error, uv missing or engine locked, 130 cancelled. The first Ctrl-C cancels cleanly, the second aborts.

## Benchmarks (`dataopt.core.bench`)

`benchmarks/README.md` describes the corpus, metrics and caveats; this is the code.

- `corpus`: `corpus.toml` (documents with layout, scans derived from a document) and
  `dataset/manifest.json` (SHA-256 of every PDF and source, page counts, TeX version);
  `verify_dataset` lists every difference. The dataset hash covers the manifest.
- `tex`: the generator, Markdown (headings, paragraphs, lists, tables, code, inline and
  display math) to LaTeX; anything it cannot typeset faithfully is refused (`SourceError`),
  never approximated.
- `build`: runs `pdflatex` locally or in a Docker image (`--network none`), fails on text in
  the margin, makes scans with pdfium (greyscale, optional skew, no text layer) with the
  date and file id fixed so builds are byte-identical; writes `dataset/` only after every
  document built.
- `runner`: `run_benchmark` refuses a changed dataset, runs an ordinary `run_job` on a
  temporary output folder (removed with its workspace unless `--keep-output`), and scores
  each exported Markdown; `BenchmarkRun` records dataset hash, engine version, effective
  options, machine and per-document times and scores.
- `metrics`: text recall, precision and order; formulas (normalized token sequences, exact
  and similarity); numbers; tables (cells, rows); code; headings; token ratio.
- `report`: Markdown comparison of runs; no overall score; means only over documents every
  run converted; warns about different datasets, machines, tokenizers, cancelled runs.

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
  Windows NSIS and MSI, on macOS (Apple silicon only) the
  `.dmg`, each after writing the notices (a disallowed license fails the build). A first job extracts the version's `CHANGELOG.md` section (`packaging/release_notes.py`; none
  fails the run before anything is built). A tag also creates a **draft** GitHub release with the
  installers, `SHA256SUMS` and that section as its notes;
  only that job can write to the repository. The installers are **not code-signed** and the macOS
  build is not notarized: Windows SmartScreen warns, and macOS needs right-click → Open (or
  `xattr -dr com.apple.quarantine`) the first time.

## File-safety rules (implemented in `dataopt.core.scanner`)

- Output must differ from input; input must not be inside output.
- Output inside input is allowed and excluded from scanning.
- Hidden directories (including legacy `.dataopt/`) are skipped; symlinks are skipped unless enabled, with loop detection.
- Output paths that collide case-insensitively (`a.pdf` / `a.PDF`) are flagged, never auto-renamed.
- Scanning never opens, creates or modifies files.

## Phases

1. Foundation: workspace and tooling, scanner/manifest, baseline text extraction, config, SQLite, CLI, FastAPI skeleton, Tauri shell.
2. Engines: SDK and worker protocol, fake engine, Docling → MinerU → Marker adapters, engine manager.
3. Processing UX: queue, progress, cancellation, profiles, explorer, preview (done).
4. Quality assurance: check framework, text coverage, numbers, formulas, tables, code, quality reports (done).
5. Optimization and token analytics: lossless formatting (done), rule-based optimization (done), token analytics (done), AI-assisted optimization (done).
6. Release: benchmarks (done), CI (done), packaging (done), license audit (done).
