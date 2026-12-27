<p align="center">
  <img src="apps/desktop/src-tauri/icons/128x128@2x.png" alt="Data Optimizer for AI logo" width="128">
</p>

<h1 align="center">Data Optimizer for AI</h1>

<p align="center">
  <strong>Turn folders of PDFs, PowerPoint decks and Word documents into clean Markdown for LLMs, and find out what got lost along the way.</strong>
</p>

<p align="center">
  <a href="../../releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/psssart/Data-Optimizer-for-AI?include_prereleases&sort=semver"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Platforms" src="https://img.shields.io/badge/platforms-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey">
</p>

---

If you've ever pasted a converted PDF into ChatGPT or Claude, you know the problem: the text
*looks* fine, but a formula has quietly lost its exponent, a table column has shifted by one,
or half a page is missing. Most converters don't tell you.

**Data Optimizer for AI** is a desktop app that converts whole folders of PDFs, PowerPoint
presentations and Word documents into Markdown with the engine of your choice (**Docling**, **MinerU** or
**Marker**), then checks the result against the original and reports anything that looks wrong: missing text, changed numbers,
broken formulas, damaged tables and code. Everything runs locally on your machine. No account,
no API key, no uploads.

> Less context. More knowledge. Minimal information loss.

## Features

**Conversion**
- Converts a whole folder tree at once and mirrors its structure: `Math/Calculus.pdf` becomes
  `Math/Calculus.md`.
- Reads **PDF**, **PowerPoint (`.pptx`)**, **Word (`.docx`)**, **Excel (`.xlsx`, `.xlsm`)**,
  **web pages (`.html`, `.htm`, `.xhtml`)** and **e-books (`.epub`)**.
  Presentations come out slide by slide, with speaker notes and hidden slides included. A Word
  document is read as a whole, footnotes and endnotes included; tracked changes are read as
  accepted and flagged. A workbook comes out sheet by sheet, cells as Excel shows them; hidden
  sheets, rows and columns are included and flagged.
  Web pages come out without their menus and hidden text, and nothing is downloaded: images are
  kept if they are in the page or its folder.
  Books come out section by section, with their notes and images and without the table of contents.
  Copy-protected (DRM) books can't be converted.
- Three interchangeable engines, installed from inside the app only when you need them. Run the
  same file through two engines and keep both results side by side as `Name.md` and
  `Name (marker).md`.
- Profiles that map to each engine's real options: **Fast**, **Balanced**, **High Accuracy** and
  **Mathematics**.
- Pictures the engine finds are saved next to the Markdown (`Name.assets/`) and linked from it,
  or marked with a placeholder, or left out: your choice.
- A processing queue with live progress, cancellation, and an optional fallback engine that's
  always reported, never silent.
- Uses your NVIDIA GPU automatically when one is available, and falls back to the CPU otherwise.

**Quality assurance**
- Every conversion is checked against the source's own text (a PDF's text layer, a slide's
  text and notes, a Word document's text and notes, a book's sections) for text coverage, numbers, formulas, tables and code listings.
- Each finding links to its source page, slide or section. Uncertain results are flagged for you to review, never
  silently "fixed".
- A side-by-side preview shows the PDF and the Markdown, scrolled in sync by page, a workbook's
  sheets as cell grids in sync by sheet, a book section by section, and a Word document or web page
  laid out next to its Markdown.
  Presentations are previewed as Markdown, split by slide.
- Quality reports for a whole output folder, exportable as Markdown or JSON.

**Optimization**
- **Lossless formatting:** tidies whitespace, line endings and headings, removes the padding in
  table cells and shortens table delimiter rows (up to a fifth fewer tokens on spreadsheets), and
  verifies that nothing else changed.
- **Rule-based:** removes page headers, footers and page numbers, but only where the PDF confirms
  them (on slides, repeated lines are flagged, never removed). Possible duplicates are flagged rather than deleted.
- **AI-assisted (optional):** compresses prose through any OpenAI-compatible provider, local by
  default. Every answer is checked for numbers, structure, math and code, and the result is
  stored separately: it never overwrites your conversion.

**Token analytics**
- Token estimates for the source text, the raw Markdown and the optimized Markdown, per file and per
  folder, with an approximate tokenizer or OpenAI's `o200k_base` / `cl100k_base`.
- Estimates are always labelled as estimates, never presented as measured API usage.

**Safe by design**
- Your source files are never modified, moved or deleted.
- Existing Markdown is never overwritten unless you ask for it.
- The engine's raw output is always kept, apart from your output folder, so an optimization can
  always be traced back.

## Installation

Download the installer for your system from the [latest release](../../releases/latest):

| System | Installer | Status |
|---|---|---|
| Windows (x64) | `.exe` | Tested |
| Linux (x64, glibc 2.35+, e.g. Ubuntu 22.04+) | `.deb` or `.rpm` | Built by CI |
| macOS (Apple silicon) | `.dmg` | **Not yet tested on a Mac** |

The installers aren't code-signed yet:

- **Windows:** SmartScreen will warn you. Click **More info**, then **Run anyway**.
- **macOS:** open the app the first time with right-click → **Open**. If you try the macOS build,
  please [open an issue](../../issues) and tell us how it went.

The installer contains the app and its Python backend. The conversion engines are downloaded
separately, from **Conversion Settings** in the app, when you first need them.

### Requirements

- **Disk space:** each engine takes roughly 2.5–4 GB on CPU, or 7–9 GB with GPU support,
  including its models.
- **GPU (optional):** an NVIDIA GPU with CUDA makes conversion much faster. Docling is usable on a
  CPU; MinerU and Marker are slow without a GPU.
- **Internet:** only to download engines, models and tokenizers. Conversion itself works offline.
- **Every format but PDF with Marker:** Marker reads presentations, Word documents, workbooks, web
  pages and books by laying them out with WeasyPrint, which needs the [Pango](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html)
  library. Linux has it; on macOS run `brew install pango`, and on Windows install it through
  MSYS2 or the GTK runtime. It also needs a font for the script of the text, such as Noto Sans CJK
  for Japanese, and refuses long books and web pages. Docling and MinerU read all of these without it, and without models.

## Quick start

1. Open the app, go to **Conversion Settings** and install an engine. **Docling** is a good first
   choice if you don't have a GPU.
2. On the **Convert** screen, pick (or drag in) a folder of documents and an output folder.
3. Choose a profile and, if you like, an optimization mode, then start the conversion.
4. Open any finished file in **Preview** to compare it with the source, or check the
   **Quality Report** to see which files need a closer look.

## Choosing an engine

Engines differ from document to document, so the app doesn't pick a winner for you. Try two on
a few of your own documents and compare them in Preview, or run the reproducible
[benchmark](benchmarks/README.md) included in the repository.

| Engine | Hardware | License |
|---|---|---|
| [Docling](https://github.com/docling-project/docling) | Works well on a CPU; faster with a GPU | MIT; models Apache-2.0 / CDLA-Permissive-2.0 |
| [MinerU](https://github.com/opendatalab/MinerU) | Slow on a CPU; a GPU is recommended | Apache-2.0 with additional terms for very large commercial use |
| [Marker](https://github.com/datalab-to/marker) | Slow on a CPU; a GPU is recommended | Apache-2.0; model weights free for research, personal use and smaller organizations |

The app shows each engine's license before installing it. If you use the app commercially, read
the MinerU and Marker terms first. Details are in [docs/licenses.md](docs/licenses.md).

## Command line

Everything the app does is also available from the `dataopt` CLI, which is handy for scripts
and batch jobs. From `backend/` in a source checkout:

```sh
uv run dataopt engines install docling
uv run dataopt convert ~/Papers ~/Papers_MD --engine docling --profile balanced --optimize rules
uv run dataopt quality ~/Papers_MD -o quality-report.md
uv run dataopt tokenizers download o200k_base
uv run dataopt tokens ~/Papers_MD --tokenizer o200k_base
```

See the [CLI reference](docs/cli.md) for every command and option.

## Where your data goes

Your output folder contains only the final Markdown files. Everything else (raw engine output,
quality data, optimization records and job history) is kept in the app's data folder:

- **Windows:** `%LOCALAPPDATA%\data-optimizer-for-ai`
- **Linux:** `~/.local/share/data-optimizer-for-ai`
- **macOS:** `~/Library/Application Support/data-optimizer-for-ai`

Nothing leaves your computer unless you set up a remote AI provider yourself, and that requires
an explicit opt-in.

## Building from source

You'll need [uv](https://docs.astral.sh/uv/), Node.js 22, Rust (stable) and the
[Tauri prerequisites](https://tauri.app/start/prerequisites/) for your OS.

```sh
# Development, with hot reload; the backend runs from the source tree
cd apps/desktop && npm ci && npm run tauri dev

# Release installers: bundle the Python backend, then build
python3 packaging/build_backend.py
cd apps/desktop && npm ci && npm run tauri -- build --config src-tauri/tauri.release.conf.json
```

The project is a Tauri 2 + React desktop app talking to a local Python (FastAPI) backend. Each
engine runs in its own isolated environment behind a common adapter interface, so adding a new
engine doesn't touch the rest of the app. [docs/overview.md](docs/overview.md) covers
the design; the other files in `docs/` cover one area each (pipeline, engines, quality checks,
packaging, …), listed in [AGENTS.md](AGENTS.md).

```
apps/desktop/   desktop app (Tauri 2, React, TypeScript, Tailwind, shadcn/ui)
backend/        Python backend: core pipeline, engine SDK, server and CLI, engine adapters
benchmarks/     reproducible engine benchmark with ground-truth documents
docs/           design documentation, one file per area, and licenses
packaging/      release build scripts
```

## Roadmap

Version 0.1 focused on **PDF → Markdown**; PowerPoint (`.pptx`), Word (`.docx`), Excel
(`.xlsx`), HTML and EPUB have been added since. Planned next:

- Drawing presentations next to their Markdown in Preview
- Signed installers, Intel macOS and Linux ARM builds
- More AI-assisted tasks, such as semantic deduplication

See the [changelog](CHANGELOG.md) for what's in each release.

## Contributing

Bug reports, test results (especially from macOS) and ideas are very welcome. Please
[open an issue](../../issues). If you're reporting a conversion problem, include the engine,
the profile and, if you can share it, the source file.

## License

Data Optimizer for AI is released under the [MIT License](LICENSE). The conversion engines and
their models are separate downloads under their own licenses; see
[docs/licenses.md](docs/licenses.md).
