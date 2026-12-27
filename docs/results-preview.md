# Results and preview (`dataopt.core.results`)

Results are read from the output folder's workspace in the app data directory
(`raw/*/run.json` and the job reports, see [output-layout.md](output-layout.md)), not from the job database, so folders
converted by the CLI preview the same way. Every path from the client is relative, checked (no
`..`, absolute paths, drive letters or backslashes) and resolved strictly inside the workspace.

| Endpoint | Purpose |
|---|---|
| `GET /results?output=` | Converted files: engine, profile, page count, conversion time, source size and mtime. |
| `GET /results/file?output&file` | One result: raw Markdown cut into page segments, the optimized Markdown's segments and `optimization_record` when there is a verified one, page-mapping stats, warnings, effective engine options, `source_state` (`unchanged`, `modified`, `missing`, `unknown`) and `export_state` (`same`, `differs`, `missing`; compared with what was exported: optimized or raw). |
| `GET /results/source?output&file` | The source document named by the job report, as its format's media type (404 `source_unknown` or `source_missing`). |
| `GET /results/source/sheets?output&file` | A workbook source's sheets as grids of displayed cells, capped in rows and columns (see [formats/xlsx.md](formats/xlsx.md#preview)); 422 `not_a_workbook` or `source_invalid`, and the 404s of `/results/source`. |
| `GET /results/source/page?output&file` | A web page source as one safe document for a sandboxed frame, with the number of images left out, and its HTML as text (see [formats/html.md](formats/html.md#preview)); 422 `not_a_web_page` or `source_invalid`, and the 404s of `/results/source`. |
| `GET /results/source/sections?output&file` | A book source's sections: number, first heading, whether auxiliary, why unreadable (see [formats/epub.md](formats/epub.md#preview)); 422 `not_a_book` or `source_invalid`, and the 404s of `/results/source`. |
| `GET /results/source/section?output&file&section` | One section of a book, as `/results/source/page` gives a web page; also 404 `section_not_found`. |
| `GET /results/asset?output&file&path` | An image linked from raw Markdown (png, jpg, gif, webp; no SVG), only from inside that file's raw directory. |
| `GET /results/quality?output&file` | The stored quality report of one file (404 `not_checked` when it has none). |
| `POST /results/quality?output&file` | Runs the quality checks again on the stored raw output, stores and returns the new `quality.json`. |
| `GET /results/report?output` | The folder's quality report (see [qa/README.md](qa/README.md#quality-report-dataoptcorequality_report)): per-file statuses and finding counts, totals by status and by check. No findings: they load per file. |
| `GET /results/report/markdown?output&tokenizer` | The same report as Markdown, with every stored finding and a token section (`tokenizer`, default the setting; `approx` when it cannot count). |
| `POST /results/report/export` `{output, path, tokenizer?}` | Writes the report to an absolute `.md` or `.json` path the user chose (400 `invalid_destination` for other paths, missing folders, or a converted Markdown file of the folder). |

Result summaries carry the quality summary (`null` when never checked); the detail carries
the full report.

- Segments (`dataopt.core.segments`, also used by quality checks) split `raw.md` at line starts where a block of a new page begins (blocks from
  `document.json` matched by their text). Joined in order they are `raw.md` exactly; text before
  the first located block has `page: null`. A match far ahead counts only if the blocks after it are
  not found before it, so a repeated phrase does not skip pages. Hidden blocks (left out by the engine) are counted.
- Preview screen (`src/screens/PreviewScreen.tsx`, lazily loaded so pdf.js stays out of the main
  bundle): `PdfView` draws only pages near the viewport, `MarkdownView` renders each segment
  (GFM, KaTeX math, engine HTML through `rehype-sanitize`; links never navigate) or shows the
  source. The pane the user scrolls drives the other one; page markers jump the PDF to a page.
  A workbook is drawn by `SheetView` from `/results/source/sheets`, its sheet tabs synced with
  the Markdown like pages (see [formats/xlsx.md](formats/xlsx.md#preview)), and a book section by
  section by `BookView` (see [formats/epub.md](formats/epub.md#preview)). A Word document is
  drawn by `DocxView` (see [formats/docx.md](formats/docx.md#preview)), without synced scrolling, and so is a
  web page, by `PageView` (see [formats/html.md](formats/html.md#preview)). The viewer is picked by the format's media type, for formats the
  backend marks `previewable`; others show the Markdown alone.
- pdf.js resources (cmaps, ICC profiles, standard fonts, wasm) are served from `/pdfjs/` by a
  Vite plugin and copied into `dist/`: nothing is fetched from a CDN.
- The File Explorer marks scanned PDFs that have a result as `converted` or `outdated` (size or
  mtime changed) and offers Preview; so does the queue for converted files.
