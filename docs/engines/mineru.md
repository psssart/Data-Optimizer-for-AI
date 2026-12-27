# MinerU adapter (`dataopt-engine-mineru`)

MinerU 4.3.0. Small models (layout, OCR, formulas, tables) run on ONNX Runtime, or on PyTorch
when the adapter's `cuda` extra (`mineru[torch]`) is installed, which the installer does on
machines with an NVIDIA GPU; the MinerU2.5-Pro VLM (1.2B, GGUF) runs on llama.cpp. Like Docling it is not a
workspace member; `tests/test_mineru_conversion.py` needs MinerU and prepared models
(`DATAOPT_MINERU_TEST_MODELS`) and runs with the engine's Python.

| Profile | MinerU tier | Models |
|---|---|---|
| fast | flash | layout + OCR where needed; no formula/table models |
| balanced | basic | layout, OCR, formula (LaTeX) and table models |
| high_accuracy | standard | basic + the VLM |
| mathematics | standard | same as high_accuracy (the VLM is MinerU's best formula recognizer) |

`--option` overrides `tier` (also `advanced`), `image_analysis` (advanced only; adds generated
image descriptions and is reported as such) and `window_size` (pages per window, default 8).
`--ocr force/off` maps to MinerU's `ocr`/`txt` parse modes; `languages` are ignored and reported.
Passwords are not supported by MinerU: encrypted PDFs fail with `password_required`.

- **License:** code Apache-2.0 with additional terms (MinerU Open Source License: a commercial
  license above 100M MAU or $20M monthly revenue, attribution for online services; AGPL before
  3.1.0). Models: MinerU-4_models_onnx (Apache-2.0, PaddleOCR-derived), with the `cuda` extra
  also MinerU-4_models_torch (Apache-2.0, 0.85 GB), and
  MinerU2.5-Pro-2605-1.2B-GGUF (see its model card before redistribution).
- **Configuration:** MinerU reads `MINERU_*` variables once per process. The worker sets them
  before the first import: `MINERU_HOME` (config, device calibration) and the model base dir
  inside the models directory, `MINERU_MODEL_SOURCE=local` (offline), llama.cpp VLM,
  LLM-aided features off. The device is fixed per worker (`cpu` or `auto`; `cuda`/`mps` are
  treated as `auto` with a warning). `cpu` forces ONNX on the CPU; `auto` lets MinerU choose the
  small-model backend: PyTorch when it is installed and finds a GPU (CUDA), otherwise ONNX on
  WebGPU/DirectML or the CPU. llama.cpp picks Vulkan/Metal or the CPU; it has no CUDA build, and
  under WSL neither WebGPU nor Vulkan reaches the GPU, so there the VLM runs on the CPU.
  `effective_options` reports MinerU's actual choice (`small_backend`, `device_used`,
  `accelerator`, `device_reason`), and a `gpu_unused` warning names the NVIDIA GPU when the
  models ran on the CPU anyway (with the fix: reinstall, or PyTorch's reason). Measured on an
  RTX 3070 Ti under WSL, balanced profile, 83-page lecture: 25 s with CUDA, 86 s on the CPU,
  same output.
- **Models** (`prepare`, ~2.0 GB; environment ~0.7 GB): both repositories are downloaded so
  every tier works offline; a marker file records the MinerU version and the small-model
  backend. With PyTorch on a GPU the PyTorch models are downloaded too; a conversion that would
  need them but finds them missing (GPU support installed after `prepare`) fails with
  `engine_unavailable` and asks for `dataopt engines prepare mineru`.
- **Progress and cancellation:** MinerU has neither hook. The adapter wraps the function that
  announces each processing window: it reports `pages a-b` and raises `ConversionCancelled`
  there, which MinerU lets through after cleaning up. Cancelling therefore waits for the
  current window (~12 s on CPU for 8 pages); the flash path has no windows, so the grace kill
  is the backstop. MinerU's loguru output goes to the worker log.
- **Output:** Markdown is MinerU's own render (page headers, footers, page numbers and margin
  text left out); every top-level block is kept with its page and bbox (MinerU's normalized
  boxes scaled to points), margin text with a warning. Images are written to `images/` in the
  raw directory. Measured on CPU (WSL, mathematics profile): a 95-page lecture in 187 s.

## Presentations (.pptx)

MinerU reads PPTX with its own reader: no models, no OCR, a page per slide, hidden slides
included (see [pptx.md](../formats/pptx.md)). It parses a presentation whole, because it rejects
page ranges for anything but PDF, so the adapter drops the slides outside the requested range
afterwards; a range starting past the last slide is an error. Speaker notes come as page
footnotes, which MinerU renders as HTML; the adapter turns them into plain paragraphs marked
with the notes content layer.

## Word documents (.docx)

MinerU reads DOCX with its own reader (DocVortex): no models, no OCR, and the profile changes
nothing (`effective_options.backend` says so). It rejects page ranges for anything but PDF, so
the whole document is read. It returns a page per section; the adapter merges them into the
one unit, page 1 (see [docx.md](../formats/docx.md)). MinerU 4.3.0, checked on generated test
documents:

- **Kept:** body, headings (Title `#`, Heading 1 `##`, …, rendered bold), lists, tables,
  text boxes, inline equations as LaTeX, hidden text. Tracked changes are read as accepted.
  Headers and footers are `page_header` / `page_footer` blocks, not in the Markdown.
- **Lost: footnotes and endnotes.** The reader has no code for them. The adapter counts the
  notes in the package (`word/footnotes.xml`, `word/endnotes.xml`, separators and empty notes
  left out) and warns with `notes_not_read`; the text coverage check reports the missing
  words as well. Use Docling when the notes matter.
- **Differences from the baseline:** the cached text of a table of contents is kept (extra
  text); text in a code style is plain paragraphs, not a code block, so the code check warns.

## Workbooks (.xlsx)

MinerU reads XLSX with its own reader (DocVortex, on openpyxl): no models, no OCR, the profile
changes nothing, and the whole workbook is read (the adapter keeps the requested sheets
afterwards). Left alone, it reads only visible worksheets, numbers its pages by them and writes
stored values (`0.125`, `2024-12-14 00:00:00`; see [xlsx.md](../formats/xlsx.md)). While a
workbook is read, the adapter patches two methods of DocVortex's `XlsxConverter` and restores
them afterwards:

- **Every worksheet is read**, hidden ones too; their blocks carry the `invisible` content
  layer, as in the Docling adapter. MinerU's pages are matched to the sheets it read, in order,
  and numbered by the sheet's position in the workbook. A chart sheet, which MinerU skips, is an
  empty page; a page count that does not match the sheets read fails the conversion rather than
  guessing.
- **Cells are written as Excel shows them**, through `dataopt.engine_sdk.numfmt`, so the text is
  the baseline's (`12.50%`, `$1,234.50`, `2024-12-14`, `TRUE`). Error values and rich text stay
  as MinerU writes them. openpyxl gives a workbook's own format the id of a built-in whose code
  it repeats, so such a format is shown as that built-in (it matters only for the short date,
  14, which the baseline writes as ISO).
- A MinerU whose reader lacks either method fails with `engine_unavailable`; MinerU is pinned,
  so this shows only after an upgrade.

The rest is MinerU's: a `## Sheet` heading per sheet, but only when more than one sheet has
values; empty rows split a sheet into tables, and a one-cell table becomes a paragraph; merged
cells become an HTML table with `colspan`; line breaks and bold are kept. Cell comments are not
read. An empty sheet (or a chart sheet) gives an `empty_sheet` warning.

## HTML pages

MinerU's own HTML reader reads the [cleaned copy](../formats/html.md#the-cleaned-copy), without
models. The adapter hooks its choice of the main content (`select_auto_content`), so the whole copy
is read; a MinerU without that function fails with `engine_unavailable`. The `<a id>` line MinerU
writes before each heading is left out, since nothing links to it. The page is one unit, every block
on page 1. MinerU never fetches images; remote ones stay links when images are files.

## EPUB books

Each section goes through the HTML reader as a page of its own, from the
[cleaned copy](../formats/epub.md#the-cleaned-copy). The adapter gives MinerU's page the section's
number, which MinerU also names pictures after. MinerU's own EPUB reader is not used, so that what is
content is decided in one place.
