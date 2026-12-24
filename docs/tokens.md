# Token analytics (`dataopt.core.tokens`, `dataopt.core.token_report`)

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
- **Counts** (`count_tokens(raw_dir, tokenizer)` → `TokenCounts`): `source` (the file's own
  text from `baseline.json`: a PDF's text layer, a presentation's slide text and notes, a Word
  document's text and notes; a lower bound when PDF pages have no text layer,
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
  picks the default (only downloaded ones). The Dashboard (hidden from the sidebar for now) has an "Estimated tokens saved" card:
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
