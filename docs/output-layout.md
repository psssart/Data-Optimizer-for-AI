# Output layout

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
                                  quality.json   quality report (see qa/README.md)
                                  optimized.md       optimized Markdown, only when verified
                                  optimization.json  mode, verification, every change (see optimization.md)
                                  tokens.json        cached token estimates per tokenizer (see tokens.md)
                                  ai/<task>.md       AI task result, never exported (see ai.md)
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

The raw directory keeps the `.pdf` suffix so `Calculus.pdf` never clashes with a folder `Calculus/`.

## Existing output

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
