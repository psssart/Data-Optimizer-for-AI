# Docling adapter (`dataopt-engine-docling`)

Not a uv workspace member: its dependencies (torch, transformers 5, …) are resolved only in its
own environment. Its tests run from source in the main environment (options, model-marker
logic); `tests/test_conversion.py` needs Docling and a prepared models directory
(`DATAOPT_DOCLING_TEST_MODELS`) and is run with the engine's Python.

`prepare` downloads four model groups: layout, TableFormer and CodeFormula from Hugging Face,
and the RapidOCR models from modelscope.cn, which Docling reads with a 30 s timeout.

| Profile | PDF backend | Tables | Formulas → LaTeX | Code blocks |
|---|---|---|---|---|
| fast | pypdfium2 | TableFormer fast | off | off |
| balanced | docling-parse | TableFormer accurate | off | off |
| high_accuracy | docling-parse | TableFormer accurate | on | on |
| mathematics | docling-parse | TableFormer accurate | on | off |

`--option` overrides single settings (`backend`, `tables`, `table_mode`, `formulas`, `code`,
`num_threads`, `document_timeout`). OCR is RapidOCR in `auto` mode (`--ocr force` → full-page
OCR); `languages` are ignored and reported. Formulas not decoded appear as
`<!-- formula-not-decoded -->` and are reported per page. Measured on an RTX 3070 Ti (mathematics
profile, models loaded): an 11-page formula-heavy PDF in 28 s, a 38-page lecture in 5 s.

Device: `auto` lets Docling pick CUDA, then MPS, then the CPU. The installer installs Docling
with `--torch-backend auto`, so NVIDIA machines get CUDA PyTorch. `effective_options` reports
`device_used` (and `device_reason` when it fell back to the CPU), and a `gpu_unused` warning
names the NVIDIA GPU when `auto` ended on the CPU (a CPU-only PyTorch build, or CUDA failing).

- **Models** (`prepare`, ~1.2 GB, Docling 2.156.0) with the licenses from their model cards:
  docling-layout-heron (Apache-2.0), docling-models / TableFormer (CDLA-Permissive-2.0),
  CodeFormulaV2 (CDLA-Permissive-2.0), PP-OCRv6 via RapidOCR (Apache-2.0; downloaded from
  modelscope.cn, not Hugging Face). A marker file records the Docling version; a mismatch makes
  the engine unavailable until `prepare` runs again. Downloads use `HF_HUB_DISABLE_XET=1`
  (Xet transfers stalled).
- **Offline:** conversions load models only from the models directory
  (`artifacts_path`, remote services off). `USE_HUB_KERNELS=NO` stops transformers from
  fetching compiled kernels from Hugging Face when the formula model loads on a GPU.
- **Cancellation:** Docling ignores exceptions from progress callbacks, so a watcher sets the
  running pipeline's `document_timeout` to 0. Docling stops feeding pages, drains the queued ones
  (~8 s for a 200-page PDF on a GPU) and returns a partial result, which is discarded. The
  converter stays usable; the 10 s grace kill is the backstop.
- **Output notes:** Markdown comes from Docling's own export (`<` in text becomes `&lt;`; block
  text is not escaped). Page headers/footers are excluded from the Markdown but kept as blocks.
  Converters are cached per settings (models load once per worker), except for password-
  protected files.

## Presentations (.pptx)

Docling's PowerPoint backend reads the XML directly: no models, no OCR, so the profile, OCR and
device settings change nothing. A slide's number is the page (see [pptx.md](../formats/pptx.md)).
Speaker notes (Docling's notes layer) and hidden slides (its invisible layer) are content here,
so the Markdown has them where their slide is; Docling's own Markdown export would leave them
out. Cancellation is checked before and after reading, which takes seconds and cannot be
stopped midway.

## Word documents (.docx)

Docling's Word backend reads the XML directly: no models, no OCR, and the profile changes
nothing (`effective_options.backend` says so). The document is one unit, page 1 (see
[docx.md](../formats/docx.md)). Docling 2.156.0, checked on generated test documents:

- **Layers:** hidden text (`w:vanish`) goes to Docling's invisible layer and footnotes,
  endnotes, headers and footers to its furniture layer. The Markdown holds the body and the
  hidden text, then the footnotes and endnotes at the end, where the baseline has them.
  Headers and footers stay out of the Markdown as `page_header` / `page_footer` blocks.
- **Content:** tracked changes are read as accepted. Equations become inline LaTeX, text in a
  code style becomes a fenced code block, line breaks become Markdown hard breaks (`  \n`),
  text boxes are kept. Title is `#`, Heading 1 `##`, Heading 2 `###`.
- **Differences from the baseline:** the cached text of a table of contents is kept, so it
  shows as extra text. DrawingML shapes are not rendered as pictures: Docling needs LibreOffice
  for that and logs it.

## Workbooks (.xlsx)

Docling's Excel backend reads the workbook with openpyxl (stored formula values): no models, no
OCR, and the profile changes nothing (`effective_options.backend`). A sheet's position in the
workbook is the page, chart sheets and hidden sheets included, as in the inspector (see
[xlsx.md](../formats/xlsx.md)); a sheet range selects sheets. Docling 2.156.0, checked on
generated workbooks:

- **Sheet names:** Docling writes none. The adapter adds a `## Name` heading (a heading block,
  level 2) before each sheet's content, in the sheet's content layer. An empty sheet gets no
  heading and an `empty_sheet` warning.
- **Layers:** a hidden sheet goes to Docling's invisible layer, cell comments to its notes layer
  (as `[author: Ann]: text`, after their sheet). Both are in the Markdown; comments are extra
  text, since the baseline has none. Docling gives comments no page; the adapter gives them
  their sheet's.
- **Tables:** empty rows and columns split a sheet into separate tables, a merged value is
  repeated in every cell it covers, a line break in a cell becomes a space. Cells are padded to
  the widest one in their column. A chart becomes an image placeholder, its type (`Bar chart`)
  and its data as a table; no chart image is drawn (that needs LibreOffice), so with image files
  on it gives an `image_not_saved` warning.
- **Cell text, compared with the baseline (displayed text):** currency, percent and dates are
  written as shown (built-in date format 14 as ISO, custom date formats as formatted). Other
  number formats come out as the stored value: `1234567` for `#,##0`, `3.14159` for `0.00`,
  `0.3333333333333333` for General, `True` for `TRUE`, `1 day, 12:00:00` for `[h]:mm`. The
  numbers check has to compare these by value.

## HTML pages

Docling's HTML backend reads the [cleaned copy](../formats/html.md#the-cleaned-copy), without models.
The adapter turns off its rule that everything before the first heading is page furniture
(`infer_furniture`) and both of its image fetches, and passes the copy as a stream: given a path,
Docling turns relative links into absolute paths of this computer. It percent-encodes addresses
again, so the adapter writes their letters back. The page is one unit, every block
on page 1.

## EPUB books

Each section goes through the HTML backend as a page of its own, from the
[cleaned copy](../formats/epub.md#the-cleaned-copy); its number is the page. Pictures are named
`images/section-3-picture-1.png`. Docling's own EPUB backend is not used: it reads sections only as
UTF-8 or UTF-16 and keeps the contents page.
