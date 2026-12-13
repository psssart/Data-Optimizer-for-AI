# AI-assisted optimization (`dataopt.core.ai`)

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
