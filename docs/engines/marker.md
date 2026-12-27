# Marker adapter (`dataopt-engine-marker`)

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
`llama_server` (binary path), `pdftext_workers`, `max_cells` (workbooks, below) and `max_pages`
(HTML pages and books, below). `--ocr off` means `no_ocr`, `--ocr force`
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

## Presentations (.pptx)

Marker would write the slides out as HTML and lay them out as an A4 PDF with WeasyPrint, but its
own provider leaves speaker notes out and runs slides together across pages. The adapter draws
the PDF itself (`presentation.py`), with Marker's HTML for each shape: every slide starts a
landscape A4 page, its notes follow on a page of their own, and each page carries the slide's
anchor, so blocks get slide numbers and notes can be told from slide text (see
[pptx.md](../formats/pptx.md)). Hidden slides are included, their blocks marked with the invisible content layer and notes with
the notes layer. The pages are a layout
of the slide content, not pictures of the slides: shapes follow each other in the slide's order
and their positions are not kept. WeasyPrint needs the Pango library; without it the conversion fails
with `engine_unavailable` and a link to WeasyPrint's install notes.

## Word documents (.docx)

Marker's own route, used as it is: its `DocumentProvider` turns the document into HTML with
mammoth, WeasyPrint lays that out as an A4 PDF (so the Pango library is needed, as for
presentations), and Marker's PDF pipeline reads the PDF with the chosen profile.
`effective_options.document_pdf` says so. The drawn PDF's pages are not the document's: every
block is on the one unit, page 1, without a bbox (see [docx.md](../formats/docx.md)), and page
ranges are ignored. Before Marker runs, the adapter checks the file (an encrypted one fails with
`password_required`, a non-ZIP one with `unsupported_document`) and the libraries
(`engine_unavailable`). An empty result gives `empty_document`. Marker 2.2.1 with mammoth 1.13,
checked on generated test documents (`tests/test_marker_word.py`):

- **Kept:** body, headings, lists, text boxes, hidden text, tracked changes as accepted.
  Footnotes and endnotes that the body refers to come after the body, as a numbered list with
  mammoth's `↑` back-links; the references are `[1]`, `[2]`, …. Headers and footers are left
  out, as in the baseline.
- **Lost: equations.** mammoth drops OMML math. The adapter counts the equations in the body
  and the notes and warns with `equations_not_read`.
- **Differences from the baseline:** the cached text of a table of contents is kept; Marker
  sees the drawn page, so a small table can come out as paragraphs, short paragraphs can run
  together, and text in a code style is plain text (the code check warns).

## Workbooks (.xlsx)

Marker's own spreadsheet provider writes formulas instead of their stored values and raw numbers
instead of what Excel shows, and runs sheets together across pages (see the
[engine check](../formats/xlsx.md#engine-check-2026-12-18)). The adapter draws the PDF itself
(`workbook.py`), as for presentations: openpyxl reads the stored values (`data_only`), every
sheet starts a landscape A4 page with a `## Name` heading and one HTML table, and each page
carries the sheet's anchor, so blocks get sheet numbers. openpyxl is pinned by the adapter; an
engine installed before it needs a reinstall (`engine_unavailable` says so). Pango is needed,
as for presentations. `effective_options.cells_as_displayed` says so.

- **Cells** are written as the baseline has them, through the SDK's `numfmt.display_cell`
  (shared with MinerU): `12.50%`, `$1,234.50`, ISO dates, `TRUE`; error values as stored; rich
  text as plain text; line breaks and tabs as spaces. A formula saved without a value is empty.
- **Layout:** columns run from the sheet's first used column to its last; empty rows are left
  out; a merged range spans its columns (`colspan`) in its first row. Marker reads the drawn
  page, so sparse rows can come out as paragraphs instead of a table, and its Markdown escapes
  `$` as `\$`.
- **Sheets:** hidden sheets (and hidden rows and columns) are drawn; blocks of a hidden sheet
  get the invisible content layer, and the Markdown includes them. An empty sheet or a chart
  sheet still gets its page, so it gives `empty_sheet` and numbering stays by position. Page
  ranges select sheets. Comments, charts and pictures are not read.
- **Size cap:** every drawn page goes through the layout and OCR models. On the i7-11700KF
  (CPU, fast profile) 5,000 cells (63 pages) took 25-28 s, and drawing 80,000 cells alone took
  89 s for 1,002 pages. A workbook with more than `max_cells` cells with a value (default
  20,000, about 250 pages) fails with `unsupported_document` before anything is drawn, naming
  Docling and MinerU; a configured fallback engine then takes over.
- **Errors:** an encrypted workbook or a legacy `.xls` (OLE files) and a non-ZIP file fail with
  `unsupported_document`.

Tests: `tests/test_marker_workbook.py` (opening and tables need openpyxl, drawing needs Marker's
environment, conversion needs models).

## HTML pages

Marker's own `HTMLProvider` reads every file as UTF-8, blocks the images next to the page and draws
its menus. The adapter draws the [cleaned copy](../formats/html.md#the-cleaned-copy) into an A4 PDF
itself (`page.py`, WeasyPrint, so Pango is needed), and Marker's PDF pipeline reads it. Every block
is on the one unit, page 1, without a bbox, and page ranges are ignored.

- **Code, formulas and images** are marks on the drawn page, and their content is put back
  afterwards. Drawn code lost lines, indentation and numbers in our tests. Marker takes a page with
  only a picture (a book's cover) for a scan and writes what it recognizes in it instead of the
  picture, so the adapter saves the page's own image files (`images/picture-1.png`, the same picture
  once; BMP and TIFF as PNG).
- **Style:** Marker's font for everything (with a system's monospace font it lost underscores), no
  indents (it read terms and definitions as columns, in the wrong order) and dashes as bullets.
- **No page furniture:** a page drawn here has no headers, footers, line numbers or margin notes, but
  Marker took first and last paragraphs and marks for them and left them out. The adapter turns
  such blocks into text and skips the processors that look for them (`SKIPPED_PROCESSORS`).
- **Letters without a font:** a script no font on the computer has (often Chinese or Japanese) is not
  drawn at all. The adapter compares the letters of the drawn PDF with the page's: if more than 20 %
  are missing, it fails with `unsupported_document` before any model runs, and fewer give a
  `letters_not_drawn` warning. Arabic gets it too, as its joined shapes are not all read back.
- **Tag-like text** such as `<Vec>` is escaped (`&lt;Vec>`), as Markdown would take it for a tag. Names
  of tags Marker writes itself, such as `<br>`, stay as they are.
- **Lost:** link addresses, inline code and bold formatting, the levels of nested lists. Marker reads
  tables from the drawn page, so wide tables and merged cells can come out wrong; the table check
  reports it.
- **Size cap:** a page that takes more than `max_pages` drawn pages (default 250) fails with
  `unsupported_document` before any model runs, naming Docling and MinerU; a configured fallback
  engine then takes over. On the 11th Gen Intel(R) Core(TM) i7-11700KF @ 3.60GHz (fast profile), a 539 kB page of 66
  drawn pages took 23 s, 6 s of it drawing.

## EPUB books

The [cleaned copies](../formats/epub.md#the-cleaned-copy) of all sections are drawn into one PDF as
web pages are, with the same marks and limits, since Marker finds heading levels by comparing sizes
over the whole document. Each section is laid out by itself and starts a page, so every drawn page
belongs to one section. Page ranges select sections, and only those are drawn.

- **Size cap:** `max_pages` holds for the sections of the book together. Drawing stops as soon as they
  take more, before any model runs: after 13 s for *Moby Dick* and 33 s for a
  mathematics book, start included, on the i7-11700KF. A technical book of 22 sections took 21 s with
  the fast profile.
- **Images** embedded from a book are limited to 128 MiB together; the rest get an
  `images_too_large` warning.

Tests: `tests/test_marker_page.py` (drawing needs Marker's environment, conversion needs models).
