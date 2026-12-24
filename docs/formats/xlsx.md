# Excel workbooks (`.xlsx`, `.xlsm`)

Inspector: `dataopt.core.xlsx_inspection` (standard library only, over
[`dataopt.core.ooxml`](README.md#office-open-xml)). Registered as `xlsx`, name `Excel`, unit
`sheet`, previewable (see [Preview](#preview)).
`.xlsx` and `.xlsm` are accepted. The macros of an `.xlsm` are never read or run. A legacy
`.xls`, or one renamed to `.xlsx`, fails inspection with a request to save it again as `.xlsx`;
an encrypted workbook is `password_protected`.

## Sheets

Each sheet is one unit (see [units](README.md#units)), numbered in the workbook's order as on its
tabs. Hidden sheets (`hidden` and `veryHidden`) keep their number and are marked `hidden` in
`PageInfo`, as hidden slides are. A sheet has no page size (`width_pt` and `height_pt` are 0).
A chart sheet is an empty sheet. Each sheet's `PageInfo.sheet` is a `SheetInfo`:

| Field | Counts |
|---|---|
| `name` | the tab's name |
| `cells` | cells with a value, or a formula |
| `hidden_rows`, `hidden_columns` | hidden rows and columns that hold a value |
| `hidden_values` | values the number format shows as nothing (`;;;`) |
| `rounded_values` | values the number format shows with fewer digits than stored |
| `formulas_without_value` | formulas saved without a computed value |

`dataopt scan --inspect` lists hidden sheets and formulas without a value per file.

## Baseline (`xlsx_text`)

The baseline is exact (the file's own values). Its only layout is rows and columns. Each sheet
is its cells as Excel shows them:

- one line per row that has a value, in row order; empty rows are left out;
- cells separated by tabs, from the sheet's first used column. An empty cell in between stays
  an empty field, and empty cells at the end of a row are left out;
- each value has its number format applied (`12.50%`, `$1,234.50`, ISO dates; see
  [Displayed text](#displayed-text-dataoptengine_sdknumfmt)). Booleans are `TRUE` and `FALSE`,
  and error values (`#DIV/0!`) are written as stored;
- rich text gives its plain text. Phonetic readings (`rPh`) are left out, and `_xHHHH_` escapes
  are decoded;
- a line break or tab inside a cell becomes a space, so a row stays one line;
- a merged range holds its value in its first cell only.

Hidden rows, columns and sheets are content: they are in the baseline and flagged, never
dropped. Comments, charts, pictures, headers and footers are left out, as are defined names and
data validation lists.

Formulas give their stored value, the one Excel computed when it last saved the file. A formula
saved without one (a file written by a script, never opened in Excel) leaves its cell empty,
whether the `<v>` element is missing or empty (openpyxl writes `<v></v>`). It
is counted, and the pipeline adds a `formulas_without_value` warning: those cells can't be
checked, and saving the workbook in Excel stores the values. Nothing is recalculated.

Worksheets are parsed as a stream (`ET.iterparse`), one row at a time, so a large sheet is never
held as one XML tree. No cell cap applies: the 64 MiB limit on one part (`MAX_PART_BYTES`) bounds
the work.

## Displayed text (`dataopt.engine_sdk.numfmt`)

The SDK formats a cell the way Excel shows it, so the core inspector and the adapters that read
the workbook themselves (MinerU, Marker) write the same text. It is pure Python, no openpyxl.

- `format_code(numFmtId, custom)` returns the format code: the workbook's custom codes first,
  then the built-in table. Callers pass the cell's `numFmtId`, not openpyxl's `number_format`
  string: openpyxl names built-in 14 `mm-dd-yy`, which would print a US date instead of ISO.
  Built-in dates and times whose look depends on the locale (14, 22, 27–36, 50–58) map to ISO
  `yyyy-mm-dd` and `yyyy-mm-dd hh:mm`; 5–8 use `$`; an unknown id is General.
- `display_cell(cell, date1904=)` does both for an openpyxl cell (the adapters' case); it
  returns `None` for empty cells, error values and rich text, which callers write themselves.
- `display(value, code, date1904=)` returns `Displayed(text, rounded, hidden)`.
  - Sections `pos;neg;zero;text`, conditions (`[>=100]`), colours and locale tags
    (`[$€-407]` keeps `€`) are honoured. A negative value in its own section is shown without
    the minus sign, as Excel does; the section writes `(…)` or `-` itself.
  - Numbers: `0 # ?`, grouping, scaling commas (`#,##0,"k"`, `0.0,,"M"`), `%`, `E+00`,
    fractions (`# ?/?`, `# ??/16`). Rounding is half away from zero on the decimal value.
  - General: up to 15 significant digits; scientific notation outside 1E-9 to 1E15. It is not
    cut to the column's width, which Excel does on screen.
  - Dates: the 1900 system with its fake 1900-02-29 (serial 60) and day 0, and the 1904 system.
    Month and day names are English whatever the locale. A negative or out-of-range serial
    falls back to General text.
  - Layout codes: `_x` (padding) prints nothing, `*x` (fill) prints one space.
  - `rounded` is set when the text shows fewer digits than the value holds (`0.00` on 1.2345,
    `yyyy-mm-dd` on a time of day, `h:mm` on a time with seconds). Times are compared to the
    millisecond, as Excel keeps them: 9:30 stored as a day fraction carries binary noise below
    that and is not rounded. QA can then flag the cell instead of reporting a lost number.
  - `hidden` is set when the format shows nothing for a value that is there (`;;;`).

Docling applies only currency and percent formats and writes other numbers raw (`0.00` on
1234.5 gives `1234.5`, the baseline has `1234.50`). The numbers check has to compare these by
value; that is part of the QA step.

## Engine check (2026-12-18)

Engine versions are the ones pinned today: Docling 2.156.0, MinerU 4.3.0, Marker 2.2.1. They
were run directly, outside our adapters, on a generated workbook. It had three sheets (the second
one hidden), number formats (percent, currency, date), formulas with and without a stored value,
a boolean, an error value, merged cells, a hidden row and column, a cell far from the others,
a line break in a cell and rich text. Timings are from an i7-11700KF (16 threads, 23 GB, WSL2),
CPU only, on a workbook with a 40-column sheet and a 20,000 × 4 sheet (80,000 cells, 485 KB).

| | Docling | MinerU | Marker |
|---|---|---|---|
| How | Its Excel backend (openpyxl, `data_only`); no models | DocVortex `XlsxModel` (openpyxl); no models | openpyxl → HTML → WeasyPrint PDF (A4 landscape) → its full PDF pipeline with models |
| Units | One page per sheet, sized in cells | One page per **visible** sheet | Flowing A4 pages: a sheet spans pages, a page can hold sheets |
| Sheet names | Not written | `## Sheet` headings | `# Sheet` headings |
| Hidden sheet | Kept, in the `invisible` content layer (dropped by the default export, as for PPTX) | **Dropped**: page numbers then shift | Kept |
| Hidden rows and columns | Kept | Kept | Kept |
| Values | **Displayed** text for currency, percent and dates (`12.50%`, `$1,234.50`, `2024-12-14`); other numbers raw (see [docling.md](../engines/docling.md#workbooks-xlsx)) | Raw values: `0.125`, `1234.5`, `2024-12-14 00:00:00` | Raw values, like MinerU |
| Formulas | Stored value (`2003`); none stored → empty | Stored value; none stored → empty | **Formula text** (`=SUM(B2:B4)`): the value is lost |
| Merged cells | Value repeated in every cell | HTML table with `colspan` | One cell (layout, then OCR) |
| Empty rows | Split the sheet into separate tables | Split it into separate tables; one-cell tables become paragraphs | One table per sheet |
| Line break in a cell | Becomes a space | Kept | Becomes a space |
| Rich text | Plain | Bold kept | Plain |
| 80,000 cells | 6.2 s, 1.08 M chars of Markdown | 6.7 s, 1.01 M chars | 153 s only to draw **1,001 PDF pages**; then layout and OCR models run on every page |

Other facts:

- Marker's environment had no openpyxl: Marker's `full` extra brings it. The adapter now pins
  it.
- MinerU also accepts `.xls` and `.ods` (via LibreOffice); Docling has a separate CSV backend.
- Docling pads table cells to the widest one. That padding is most of its 1.08 M characters, so
  token optimization matters more here than for any other format (see
  [Optimization](#optimization)).

Why the baseline holds displayed text: engines write the same cell differently (`0.125` vs
`12.50%`, `45640` vs `2024-12-14`), so one form has to be chosen and the adapters brought to it.
Displayed text uses about as many tokens as the raw value and keeps its meaning (a share, a
currency, a date).

## Engines

The Fake engine (testing only) reads every sheet, hidden ones included, as one page: a
`## Name` heading and a Markdown table from the first used column to the last, its first row
the header, values shown through `numfmt` as in the baseline. An empty sheet gives an
`empty_sheet` warning.

**Docling** writes Docling's own cell text (displayed for currency, percent and dates, raw for
other numbers), a `## Name` heading the adapter adds per sheet, hidden sheets and cell comments;
details in [docling.md](../engines/docling.md#workbooks-xlsx).

**MinerU** writes the same cell text as the baseline: the adapter hooks MinerU's reader so
that it shows each value through `numfmt`, reads hidden sheets as well and numbers its pages by
the sheet's position in the workbook (a chart sheet is an empty page). Details in
[mineru.md](../engines/mineru.md#workbooks-xlsx).

**Marker** draws the sheets into a PDF itself, a page per sheet, cells as in the baseline, and
reads it with its models; a workbook over `max_cells` cells (default 20,000) fails so a
fallback engine can take over. Details in [marker.md](../engines/marker.md#workbooks-xlsx).

## Quality checks

All five checks run against the sheet text, with three adjustments for workbooks:

- **numbers:** a number that some engine wrote as the stored value (Docling's `569108.1000000001`,
  `158.5714285714286`, `247` for `569,108.10`, `158.571`, `247.000`) is found by value and listed
  in one `numbers_by_value` note. See [numbers](../qa/numbers.md);
- **tables:** a sheet is a table by nature, so only malformed tables are reported for structure,
  and rows are compared by their letters alone. See [tables](../qa/tables.md);
- **code:** cells record no fonts and a workbook holds no code listings, so the check passes
  without comparing.

On a three-sheet test workbook (prices, percentages, dates, scientific values, a formula without
a value), and on workbooks with hidden, empty, chart and one-cell sheets, every check passes for
all three engines. Notes left: Docling's 50 numbers matched by value, and a
`table_not_in_text_layer` note for the table Docling builds from a chart sheet's data (a chart
sheet has no cells in the sheet text).

## Optimization

Sheet tables are where lossless formatting saves the most: it removes cell padding and shortens
delimiter rows ([optimization](../optimization.md)), and every result passes verification.
Estimated `o200k_base` tokens, raw → lossless (i7-11700KF, WSL2, CPU only; 2026-12-18):

| Workbook | Docling | MinerU | Marker |
|---|---|---|---|
| Three-sheet test workbook (sales) | 2,126 → 1,698 (−20 %) | 1,927 → 1,707 (−11 %) | 2,028 → 1,731 (−15 %) |
| 80,000 cells, two sheets | 418,568 → 358,523 (−14 %); 1.08 → 0.85 MB | 378,523 → 358,523 (−5 %); 1.01 → 0.85 MB | not converted (over `max_cells`) |

On the 80,000-cell workbook both engines end with the same Markdown. Formatting it takes
0.2 s. Docling's stored values (`569108.1000000001`) are left as they are: rewriting them needs
the sheet text and is a content change.

## Preview

The Preview screen draws a workbook from its cells, not from its bytes: `read_sheet_grids` reads
each sheet with the inspector's code, so a cell shows exactly the text the baseline has, and
`GET /results/source/sheets` serves the grids (see [results-preview.md](../results-preview.md)).
No spreadsheet library is involved; formatting, merged cells, charts and pictures are not drawn.

- `SheetView` shows one sheet at a time behind tabs in workbook order; a tab is a page of the
  Markdown, so the tabs and the Markdown follow each other with synced scrolling.
- Columns are lettered and rows numbered as in Excel. Only rows with a value are listed, from the
  first used column to the last; a jump in the row numbers is a run of empty rows.
- Hidden sheets, rows and columns are shown greyed and labelled, since the conversion reads them.
- A grid holds at most 1,000 rows with a value and 100 columns per sheet (`MAX_PREVIEW_ROWS`,
  `MAX_PREVIEW_COLUMNS`); a note says how many there are. The Markdown has them all.
- A source that is no longer a readable workbook gives 422 `source_invalid`.

The 80,000-cell test workbook (a 20,001 × 4 sheet and a 5 × 40 one) is read in 0.95 s into
96 KB of JSON (i7-11700KF, WSL2).

## Tests

`dataopt.core.testing.build_xlsx` writes workbooks from `Sheet` and `Cell` specs: number formats
(built-in ids or custom codes), formulas with or without a stored value, error values, inline and
rich strings, hidden sheets, rows and columns, merged ranges, the 1904 date system and `.xlsm`.
openpyxl reads what it writes. Inspector and preview grid tests: `tests/test_xlsx_inspection.py`; formatting
tests: `dataopt-engine-sdk/tests/test_numfmt.py`.
