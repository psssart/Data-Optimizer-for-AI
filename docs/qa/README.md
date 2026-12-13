# Quality checks (`dataopt.core.qa`)

Checks compare a conversion with its source using only the stored raw output (`raw.md`,
`document.json`, `baseline.json`, `run.json`), so they can be re-run any time, without the engine
or the PDF. They never change the Markdown: each reports `pass`, `warn`, `fail` or `unverifiable`
with findings for people to review. A report's status is the worst of its checks, where
`unverifiable` ranks above `pass`; a crashing check becomes `unverifiable` and the others still run.
`qa_version` is bumped when results change, so older reports can be told apart.

One file per check: [text-coverage.md](text-coverage.md), [numbers.md](numbers.md),
[formulas.md](formulas.md), [tables.md](tables.md), [code.md](code.md). A new check gets its own file.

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
