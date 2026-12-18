# Excel workbooks (`.xlsx`) — design draft

Status: **planned, not implemented.** This file holds the engine check and the decisions for
XLSX support. Once the inspector lands, it becomes the format's doc like [docx.md](docx.md) and
[pptx.md](pptx.md).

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
| Values | **Displayed** text: `12.50%`, `$1,234.50`, dates as ISO `2024-12-14` | Raw values: `0.125`, `1234.5`, `2024-12-14 00:00:00` | Raw values, like MinerU |
| Formulas | Stored value (`2003`); none stored → empty | Stored value; none stored → empty | **Formula text** (`=SUM(B2:B4)`): the value is lost |
| Merged cells | Value repeated in every cell | HTML table with `colspan` | One cell (layout, then OCR) |
| Empty rows | Split the sheet into separate tables | Split it into separate tables; one-cell tables become paragraphs | One table per sheet |
| Line break in a cell | Becomes a space | Kept | Becomes a space |
| Rich text | Plain | Bold kept | Plain |
| 80,000 cells | 6.2 s, 1.08 M chars of Markdown | 6.7 s, 1.01 M chars | 153 s only to draw **1,001 PDF pages**; then layout and OCR models run on every page |

Other facts:

- Marker's environment has no openpyxl: Marker's `full` extra brings it, while our adapter
  pins only mammoth, python-pptx and WeasyPrint.
- MinerU also accepts `.xls` and `.ods` (via LibreOffice); Docling has a separate CSV backend.
- Docling pads table cells to the widest one. That padding is most of its 1.08 M characters, so
  token optimization matters more here than for any other format.

## Consequences for the design

- **Numbers check.** Engines write the same cell differently (`0.125` vs `12.50%`, `45640` vs
  `2024-12-14`). A baseline that holds only one form makes the other engines fail the numbers
  check on correct output.
- **Sheet numbering.** MinerU's page index skips hidden sheets. Its adapter has to map pages back
  to sheets by name, or every sheet after a hidden one is misnumbered.
- **Marker.** As it stands it loses formula values, and it is very slow on large sheets.

## Decisions (2026-12-18)

- **Extensions:** `.xlsx` and `.xlsm`. Macros are never run or read. A legacy `.xls` or an
  encrypted file fails inspection with a clear message, as `.doc` and `.ppt` do.
- **Unit:** `sheet`, numbered in workbook order, hidden sheets included. Totals count sheets
  apart from pages and slides.
- **Baseline holds displayed text:** each cell as Excel shows it, with its number format applied
  (`12.50%`, `$1,234.50`). Locale-dependent built-in date formats (such as 14) are written as
  ISO `2024-12-14`, which is what Docling writes. Custom formats are applied as written.
  Displayed text uses about as many tokens as the raw value and keeps the meaning (a share, a
  currency, a date). Where a format rounds, the hidden digits are counted and flagged, not
  dropped silently.
- **Formulas:** the stored value is used. A formula with no stored value is counted, and the
  pipeline adds a warning: those cells can't be checked.
- **Hidden sheets, rows and columns:** they are content, and they are flagged, as hidden slides
  are.
- **Docling:** its own displayed text; the adapter exports the invisible layer so hidden sheets
  are kept.
- **MinerU:** the adapter maps pages back to sheets by name and rewrites table cells to
  displayed text, matched by sheet and cell order. A mismatch is reported, never guessed. Each
  hidden sheet MinerU drops is a finding.
- **Marker:** the adapter uses a subclass of Marker's spreadsheet provider. It reads stored
  formula values, writes displayed text and adds openpyxl. A workbook over a size limit fails on
  Marker with a clear message; a configured fallback can take over.
- **Preview:** not in this feature. The Markdown is split by sheet, as for PPTX.

## Displayed text (`dataopt.engine_sdk.numfmt`)

The SDK formats a cell the way Excel shows it, so the core inspector and the adapters that read
the workbook themselves (MinerU, Marker) write the same text. It is pure Python, no openpyxl.

- `format_code(numFmtId, custom)` returns the format code: the workbook's custom codes first,
  then the built-in table. Callers pass the cell's `numFmtId`, not openpyxl's `number_format`
  string: openpyxl names built-in 14 `mm-dd-yy`, which would print a US date instead of ISO.
  Built-in dates and times whose look depends on the locale (14, 22, 27–36, 50–58) map to ISO
  `yyyy-mm-dd` and `yyyy-mm-dd hh:mm`; 5–8 use `$`; an unknown id is General.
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
    `yyyy-mm-dd` on a time of day). QA can then flag the cell instead of reporting a lost number.
  - `hidden` is set when the format shows nothing for a value that is there (`;;;`).

Docling applies only currency and percent formats and writes other numbers raw (`0.00` on
1234.5 gives `1234.5`, the baseline has `1234.50`). The numbers check has to compare these by
value; that is part of the QA step.
