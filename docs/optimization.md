# Optimization (`dataopt.core.optimize`)

Optimization runs on the stored raw Markdown and never changes it: a mode writes `optimized.md`
and `optimization.json` next to `raw.md`. Modes are deterministic `Optimizer`s
(`optimize(OptimizeInput) → OptimizeResult`: the input is the Markdown, its blocks and the PDF
text layer per page; the result the text, the changes and the flags); the mode is a job option (`optimization`, default
`none`, stored in the settings' `conversion` defaults). Quality checks keep checking the raw
Markdown, the engine's own output.

- **Lossless formatting** (`lossless.py`), rules in the order they are applied:
  `byte_order_mark`, `line_endings` (CRLF/CR → LF), `heading_spacing` (one space after `#`),
  `trailing_whitespace` (except hard line breaks, indented code and inline spans that continue
  on the next line), `table_padding`, `table_delimiter`, `blank_lines` (runs → one),
  `block_spacing` (a blank line around headings and column-0 code fences, which end a
  paragraph anyway), `edge_blank_lines`, `final_newline`. Never touched: code, mathematics,
  HTML blocks, inline code and math spans (`structure.py`), list markers, the text of table
  cells, any other non-whitespace character.
- **Tables** (pipe tables as GFM reads them: a header row, a delimiter row with as many cells,
  then rows; every row must start and end with `|`, so tables in quotes, indented or without
  outer pipes are left alone). `table_padding` removes the spaces and tabs around each cell
  (`|  Tea | 3 |` → `|Tea|3|`; a cell ending in an unescaped backslash keeps one space so it
  does not escape the pipe), one change per table counting its rows. `table_delimiter` writes
  the delimiter row as three dashes per cell with its colons (`|:------|-----:|` →
  `|:---|---:|`); one dash would be a little shorter, but some Markdown readers need three.
  Inline code and math spans in a table are looked for cell by cell, as GFM splits the row
  first, so a `$` in one cell no longer protects the cells after it. Measured with
  `o200k_base` (i7-11700KF, WSL2): cells without spaces cost about 11 % fewer tokens than
  `| a | b |` on sheet tables. Savings are in [formats/xlsx.md](formats/xlsx.md#optimization).
- **Rule-based** (`rules.py`): `heading_levels` (a heading more than one level below its parent
  is raised to close the gap; top-level headings keep their level; only the `#` count changes),
  `repeated_header_footer`, then every lossless rule. Header/footer candidates are the first and
  last two text lines of each page's Markdown (pages from the block mapping), at most 120
  characters, no table rows, inline code, math or HTML. Lines are grouped with digits ignored;
  a group counts when its lines are the same text or each has a number equal to the page
  number plus one common offset (printed page numbers), and when it repeats on at least
  max(3, 10 % of the pages) pages (documents of 3+ pages). An occurrence is removed only where
  the PDF text layer (`baseline.json`) has it within the first or last three lines of the same
  page (a text under four characters must be a whole line there). Headings, and occurrences the
  PDF cannot confirm (no text layer, or elsewhere on the page), are kept and flagged
  `header_footer_kept`. Paragraphs of 50+ characters seen earlier are flagged
  `duplicate_paragraph`; which copy matters is for a person to decide, so nothing is removed.
  Change line numbers always refer to `raw.md`.
- **Verification** (`verify`), independent of the rules: the non-whitespace characters and the
  text of every protected part (`analyse().protected`) must be equal before and after. Content
  changes carry an `effect` (`remove_line`, `heading_level`, `table_delimiter`; formatting is
  `format`): each is checked against `raw.md` (its `before` must be that line, the line must
  not be protected, a heading change may only change the `#` count, a delimiter change must
  be on a table's delimiter row and keep its cells and alignment), applied to `raw.md`, and the comparison is made
  against that. A result that fails is discarded (no `optimized.md`), recorded as `failed` and
  the raw Markdown exported.
- **Record** (`OptimizationRecord`): mode, optimizer version, time, SHA-256 of `raw.md` and of
  `optimized.md`, verification (with the number of content changes), per-rule line counts, every change (rule,
  effect, line, source page from the block mapping, message, before/after) and every flag (rule,
  line, page, message, text). `read_optimized` trusts `optimized.md` only
  when both hashes still match; converting again with `none` removes both files.
- Job results carry an `OptimizationSummary` (mode, status, change, rule and flag counts); the
  CLI prints `optimized (rules): N changes, M flagged for review, verified`.
- Preview: an Optimized/Raw toggle (optimized by default) and a panel with the verification and
  the changes by rule (whitespace made visible, removed lines struck through) and the flags
  ("For review"), with page links into the PDF.
