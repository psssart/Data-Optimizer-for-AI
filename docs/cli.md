# CLI

| Command | Purpose |
|---|---|
| `dataopt scan IN OUT` | Show what would be converted. |
| `dataopt engines [--json]` | List engines, where their Python comes from, install record, model state, licenses. |
| `dataopt engines install ID [--torch-backend B] [--skip-models]` | Create the managed environment and download models. |
| `dataopt engines update ID` | Install an `outdated` engine (made by another app version) again with the same settings; models are kept. |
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
