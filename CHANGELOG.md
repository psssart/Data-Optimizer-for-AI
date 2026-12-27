# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). The release workflow publishes the section of the
tagged version as the release notes.

## [Unreleased]

### Added

- **EPUB (`.epub`) input**, read by all three engines. Books are converted section by section in
  reading order, with their notes and images. The table of contents, printed page numbers and hidden
  text are left out, and the report tells how much. Copy-protected books are refused; sections that
  are missing or damaged get a warning that names them. Marker draws the sections into a PDF first
  and refuses books over 250 drawn pages (`max_pages`).
- Formulas that web pages and books have only as MathML are written as LaTeX. Docling's Markdown ran
  their characters together before (2/15 became `215`), and the checks did not see it.
- **HTML (`.html`, `.htm`, `.xhtml`) input**, read by all three engines. They get a cleaned copy of the
  page: menus, sidebars, page headers and footers and hidden text are left out, and the report
  tells how much. Images in the page or in its folder are kept; nothing is downloaded. Hidden text,
  an uncertain character encoding, pages a script may build and images left out get warnings.
  Marker draws the copy into a PDF first and refuses pages over 250 drawn pages (`max_pages`).
- Readings above Japanese characters (ruby) in web pages and books are written in brackets after them.
  Marker warns when a page or book has letters this computer has no font for, and refuses it when
  they are many.
- Preview shows books next to their Markdown, one section at a time, in the same locked-down frame as
  web pages. The section follows the Markdown.
- Preview shows web pages next to their Markdown, in a frame without scripts, links or network
  access, or as their HTML source. Images in the page or its folder are shown.
- **Excel (`.xlsx`, `.xlsm`) input**, read by all three engines. Each sheet becomes a page of the
  Markdown, its cells as Excel shows them (number formats applied, dates as ISO). Quality checks
  compare it with the sheet text read from the file; hidden sheets, rows and columns are content
  and flagged, empty sheets and formulas saved without a value get warnings. Docling and MinerU
  use their own readers (MinerU's patched to show cells as displayed). Marker draws the sheets
  into a PDF first and refuses workbooks over 20,000 cells (`max_cells`), so a fallback engine
  can take over.
- Quality checks for workbooks: numbers written as the stored value
  (`569108.1000000001` for `569,108.10`) match by value (`numbers_by_value`), sheets are not
  flagged as formulas or layouts read as tables, and the code check passes.
- Preview draws workbooks next to their Markdown: each sheet as a grid of the cells as converted,
  behind tabs that follow the Markdown, with hidden sheets, rows and columns greyed. Large sheets
  show their first 1,000 rows and 100 columns.

### Changed

- Lossless formatting (and so the rule-based mode) now compacts tables: padding around cells is
  removed and delimiter rows become `|---|` with their alignment kept, a verified change. On
  spreadsheets this saves 5–20 % of the estimated tokens. Inline code and math spans in tables
  are now found cell by cell.
- A calmer Convert screen: supported formats are listed behind an info button next to the title,
  file sizes are gone, and a queued job shows its engine and profile, with the date and the other
  conversion settings behind an info button.
- The Dashboard is hidden from the sidebar for now.

### Fixed

- In long documents, a phrase that comes up again much later no longer throws off which page the text
  after it belongs to, in Preview and in the checks that report per page.
- Quality checks no longer take text such as `<1776>` for an HTML tag and report it as missing.
- Quality checks read code as it is: `<table>`, `&amp;` or `$x` in code no longer count as a tag, an
  entity or math, and table cells with code are no longer taken for empty. Escaped brackets (`\[18\]`)
  are not math, and links with brackets in their text or address are recognized.
- The queue on the Convert screen no longer scrolls sideways: long folder names and progress
  messages are cut short, and paths in errors and warnings wrap.

## [0.2.0] - 2026-12-14

Word and PowerPoint input next to PDF, extracted images in the Markdown, and settings per engine.

**Upgrading from 0.1.0:** engines installed by 0.1.0 are marked *outdated* and cannot convert
until they are updated: use the amber update button next to the engine (or the one above the
list, which updates them all) in Conversion Settings, or `dataopt engines update <id>`.
Downloaded models are kept.

### Added

- **PowerPoint (`.pptx`) input**, read by all three engines. Each slide becomes a page of the
  Markdown; speaker notes count as content and hidden slides are included. Docling and MinerU
  use their own PowerPoint readers and need no models. Marker draws the slides into a PDF first
  (a page per slide, notes on their own page) and maps the pages back to slides. That path uses
  WeasyPrint, which needs the Pango library installed on Windows and macOS.
- **Word (`.docx`) input**, read by all three engines. A document has no stored pages, so it is
  one unit: counts, page markers and page links are left out for it. Quality checks compare it
  with its own text (body, tables, lists, equations, text boxes, then footnotes and endnotes;
  headers, footers, comments and the table of contents left out). Tracked changes are read as
  accepted and flagged with a `tracked_changes` warning. Docling and MinerU use their own Word
  readers and need no models; MinerU does not read footnotes and endnotes and says how many are
  missing (`notes_not_read`). Marker uses its own route (mammoth to HTML, WeasyPrint to PDF,
  then its PDF pipeline), which loses equations (`equations_not_read`) and needs Pango like
  presentations. Legacy `.doc` files are not read. The Preview screen lays the original
  document out next to its Markdown (docx-preview, in the app; no synced scrolling).
- Quality checks read a presentation's slide text and notes as an exact baseline: blank slides
  pass instead of being unverifiable, and code on slides is found by its monospace typeface.
- A format registry behind scanning, inspection, engine selection and the API (`GET
  /api/v1/formats`). The desktop app takes its file picker filter, labels and units from it, so
  further formats need no frontend changes for the basics.
- **Images:** pictures the engine extracts are exported next to the Markdown and linked from
  it. A new Images setting chooses between image files, a placeholder or nothing.
- **Settings per engine:** each engine keeps its own profile, OCR, images and device, and
  offers only the choices its profile supports. Engine cards show what each engine is good at
  (formulas, tables, images, OCR, layout, GPU), which one is recommended, and where each one
  is weak.
- **Uninstalling on Windows removes the engines too:** the uninstaller's "Delete the application
  data" box is ticked by default and also deletes the engines, their models, the settings and
  the job history. Installing a newer version over the app keeps them.
- **Engine updates:** when a new version of the app ships changed engine packages, an engine
  installed by an older version is marked `outdated`, and no conversion starts it, since its
  worker protocol may no longer match; releases that leave an engine's packages alone keep it
  as it is. An update button per engine, one that updates all outdated engines, `dataopt
  engines update <id>` and `POST /api/v1/engines/{id}/update` install it again with the same
  PyTorch backend and keep its models; a failed update leaves the old installation in place.
- **Editable AI prompts** in Settings, with writing tips and a reset to the default. Each AI
  result records the prompt it used and is marked stale when the prompt changes.
- **Optional meaning check for AI rewrites:** a second model pass judges whether each
  rewritten paragraph still says the same thing. It can be switched on in the review panel.

### Changed

- Folders are scanned for every supported format by default. A scan setting left at the old
  PDF-only default moves to the new default; a list the user changed is kept.
- A file whose format the chosen engine cannot read fails with `unsupported_format` and names
  the engines that read it; a fallback engine that reads it is used and reported.
- Totals count pages and slides apart ("12 pages, 30 slides") in the job summary, the quality
  report and the Dashboard; Word documents, which have no pages, are no longer counted as one.
  The API adds `slides` to job summaries and folder reports and `slides_converted` to job stats;
  `pages` now counts PDF pages only.
- A page range is ignored for a Word document, which is converted whole, with a
  `pages_ignored` warning.
- Counts, preview markers and reports say "slide" for presentations. Presentations are
  previewed as Markdown only, with a note.
- Rule-based optimization keeps repeated lines on slides and flags them: slide text has no page
  layout to confirm a header or footer.
- A better compress prompt: it aims for a target length, shows the model examples and keeps
  qualifiers, technical terms and garbled text as they are, without drifting from the
  original meaning.
- Settings and Conversion Settings save themselves as you change them, also when you switch
  screens, hide or close the window.
- The sidebar can be resized by dragging and folded to icons only; it remembers its width.
- Tidier Settings: the Scanning card hides the minimum-characters threshold, downloadable
  tokenizers are collapsed and show their size, and Remove buttons are icons.
- The File Explorer marks entries reached through a symbolic link, and skipped links point to
  the setting for following them.
- Windows ships only the NSIS `.exe` installer; the `.msi` is gone (its uninstall cannot offer
  to delete the engines). Installing 0.2.0 over an MSI install of 0.1.0 removes the old one.

### Fixed

- An AI run stops after the set number of failed requests in a row again, meaning-check
  requests included; the counter could be reset too early.
- Deleting an engine no longer waits for the space-freed estimate, which can take seconds for
  a large engine: the dialog's Delete button works while it is measured, and the delete does
  not measure again.

### Known limitations

- **The macOS build is untested.** It is built and packaged by CI, but no one has run it on a
  Mac yet. Please report what you find in an issue.
- The installers are not code-signed, and the macOS build is not notarized. On Windows,
  SmartScreen asks for confirmation; on macOS, open the app the first time with right-click → Open.
- No Intel macOS build, no AppImage and no Linux ARM build yet.
- Marker reads presentations and Word documents through WeasyPrint, which needs the Pango
  library. Linux has it; on Windows and macOS it has to be installed first (see the README).
- Legacy `.doc` and `.ppt` files are not read. Presentations are previewed as Markdown only, and
  the Word preview does not scroll in sync with the Markdown.
- Engines need several gigabytes of disk space for their environments and models. A CUDA GPU
  speeds them up a lot; MinerU and Marker are slow on CPU.
- Engine licenses differ from the app's. MinerU adds terms for large commercial use, and
  Marker's model weights restrict commercial use above revenue and funding limits. The app shows
  each license before installing.

## [0.1.0] - 2026-12-07

The first public release: PDF → Markdown, local-first, on Linux, Windows and macOS.

### Conversion

- Converts a folder of PDFs recursively into Markdown and mirrors the folder hierarchy
  (`Math/Calculus.pdf` → `Math/Calculus.md`). Original files are never modified, and output
  paths that collide case-insensitively are flagged, never renamed.
- Three interchangeable engines, each installed from the app on demand into its own managed
  environment: **Docling**, **MinerU** and **Marker**. The app picks each engine's device (CUDA
  GPU or CPU) automatically and checks the GPU during installation. Models are downloaded once,
  with retries on a slow connection, and conversion then runs offline; if a download fails, the
  engine card offers to download them again.
- Profiles that map to each engine's real options: Fast, Balanced, High Accuracy and Mathematics.
- A processing queue with live progress, cancellation and a job history (SQLite). Fallback to
  another engine is optional and always reported.
- A Convert screen with drag-and-drop, a file explorer and a Preview: the PDF (pdf.js) side by
  side with the Markdown, synced by page.

### Quality assurance

- Checks run against the PDF's own text layer:
  - text coverage
  - numeric values
  - formulas (formula pictures, LaTeX structure, symbols)
  - tables (shifted values, lost rows, layouts read as tables)
  - code listings, compared character by character
- Findings link to their source page. Uncertain results are flagged, never silently corrected.
- A Quality Report for an output folder (screen, `dataopt quality` CLI, Markdown and JSON export).
- The raw engine output is always kept, apart from the output folder.

### Optimization

- **Lossless formatting:** whitespace, line endings and heading markers only. It is verified
  independently, and every change is recorded with its line and source page.
- **Rule-based:** removes page headers, footers and page numbers only where the PDF text layer
  confirms them, and closes skipped heading levels. Unconfirmed headers and duplicate paragraphs
  are flagged for review rather than removed.
- **AI-assisted (optional):** compresses prose through an OpenAI-compatible provider. By default
  only local servers are used; a remote provider needs an explicit opt-in. Every answer is checked
  mechanically (numbers, structure, masked math and code), and rejected paragraphs keep their
  original text. Results are stored apart and never overwrite the conversion.

### Token analytics

- Local token estimates for the PDF text layer, the raw Markdown and the exported Markdown, per
  file and per folder, on the Dashboard, in the Preview and in the Quality Report.
- Tokenizers: an approximation, or `o200k_base` / `cl100k_base` (tiktoken) from a vocabulary
  downloaded on request and checked against a pinned SHA-256 hash. Estimates are always labelled
  as such and kept apart from usage that providers report.

### Benchmarks

- A reproducible benchmark (`dataopt bench`): a committed dataset typeset from ground-truth
  sources, scored for text, formulas, numbers, tables, code, headings, tokens and speed. The
  comparison reports give no overall winner.

### Packaging

- Installers: `.deb` and `.rpm` (Linux x86-64, glibc 2.35 or newer), NSIS `.exe` and `.msi`
  (Windows), and `.dmg` (macOS on Apple silicon). Each includes the app, a bundled Python 3.12
  backend and `THIRD_PARTY_NOTICES.md`.
- Every shipped dependency is permissively licensed (MPL-2.0 files unmodified), and CI checks
  this. See [docs/licenses.md](https://github.com/psssart/Data-Optimizer-for-AI/blob/main/docs/licenses.md).

### Known limitations

- **The macOS build is untested.** It is built and packaged by CI, but no one has run it on a
  Mac yet. Please report what you find in an issue.
- The installers are not code-signed, and the macOS build is not notarized. On Windows,
  SmartScreen asks for confirmation; on macOS, open the app the first time with right-click → Open.
- No Intel macOS build, no AppImage and no Linux ARM build yet.
- PDF is the only input format.
- Engines need several gigabytes of disk space for their environments and models. A CUDA GPU
  speeds them up a lot; MinerU and Marker are slow on CPU.
- Engine licenses differ from the app's. MinerU adds terms for large commercial use, and
  Marker's model weights restrict commercial use above revenue and funding limits. The app shows
  each license before installing.

[Unreleased]: https://github.com/psssart/Data-Optimizer-for-AI/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/psssart/Data-Optimizer-for-AI/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/psssart/Data-Optimizer-for-AI/releases/tag/v0.1.0
