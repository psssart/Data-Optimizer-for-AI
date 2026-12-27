# Conversion pipeline (`dataopt.core.pipeline`)

`run_job(manifest, options, manager)` runs per file:

| # | Stage | Notes |
|---|---|---|
| 1–2 | scan, manifest | `dataopt.core.scanner` |
| – | prepare | case-collision → failed; existing output → another engine's copy or skipped, see [output-layout.md](output-layout.md#existing-output) |
| 3 | inspect | page count, text layer, baseline text with monospace lines; unreadable/encrypted documents fail here; a document with tracked changes gets a `tracked_changes` warning ([docx.md](formats/docx.md)), a workbook with formulas saved without a value a `formulas_without_value` warning ([xlsx.md](formats/xlsx.md)), a web page `hidden_text`, `encoding_uncertain` or `script_built_page` ([html.md](formats/html.md#warnings)), a book `unreadable_sections`, `hidden_text`, `encoding_uncertain` or `picture_book` ([epub.md](formats/epub.md#warnings)) |
| 4 | select engine | once per job, before any file is touched; an unusable requested engine aborts the job, unusable fallbacks are dropped and listed in `engines` |
| 5 | convert | requested engine, then fallbacks in order (only with `--fallback`); a format with one unnumbered unit (a Word document, a web page) is converted whole, its page range dropped with a `pages_ignored` warning |
| 6 | save raw | written to staging, then renamed into place |
| 7 | optimize | selected mode (`none`, `lossless`, `rules`) on the saved raw Markdown (and, for `rules`, its blocks and `baseline.json`) → `optimized.md` + `optimization.json`; an unverified result is an `optimization_unverified` warning, a crash `optimization_failed`; either way the raw Markdown is exported |
| 8 | quality | `dataopt.core.qa` on the saved raw output → `quality.json`; a check problem is a `quality_not_checked` warning, never a failed file |
| – | tokens | estimated tokens of the source's own text, raw and exported Markdown → `tokens.json`, `FileResult.tokens`; a tokenizer that cannot be loaded (once per job) is a `tokens_not_counted` warning, never a failed file |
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
| `POST /engines/{id}/install`, `/prepare`, `/update`, `/install/cancel`; `GET /engines/installs` | Install, download models, update an `outdated` engine (see [installation](engines/installation.md)), cancel; runs go on in the background. 404 `unknown_engine`, 409 `install_running`. |
| `GET /engines/{id}/removal` | Space a delete would free and, if it cannot happen now, why (`blocked`). 404 `unknown_engine`, 409 `not_installed`. |
| `DELETE /engines/{id}` | Delete the managed install and its models, prune the uv cache, fix the default engine and fallbacks → `{space_freed, default_engine, default_changed}`. 409 `engine_busy` while installing or used by a job, 409 `not_installed`, 500 `delete_failed`. |
| `POST /jobs` | `{input, output, files?, options}` → 201 queued job. Engines are checked and the folder rescanned first (`unknown_engine`, `invalid_directories`, `unknown_files`, `no_files`). |
| `GET /jobs`, `GET /jobs/stats`, `GET /jobs/{id}` | Recent jobs; history totals; one job with per-file results. |
| `POST /jobs/{id}/cancel`, `DELETE /jobs/{id}` | Cancel (queued: at once; running: the current conversion is stopped); remove from history (409 `job_active` while active). |
| `GET /jobs/events` | Server-sent events (`id`, `event`, JSON `data`), with a `: ping` heartbeat. |

Conversion defaults (engine, fallbacks, profile, OCR, device, overwrite) are stored in the
settings file (`conversion`); the File Explorer submits the ticked files with them.

## File-safety rules (implemented in `dataopt.core.scanner`)

- Output must differ from input; input must not be inside output.
- Output inside input is allowed and excluded from scanning.
- Hidden directories (including legacy `.dataopt/`) are skipped; symlinks are skipped unless enabled, with loop detection.
- Output paths that collide case-insensitively (`a.pdf` / `a.PDF`) are flagged, never auto-renamed.
- Scanning never opens, creates or modifies files.
