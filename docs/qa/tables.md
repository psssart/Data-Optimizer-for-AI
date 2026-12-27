# Tables check

**Tables** (`tables`): is each table a real table, well formed, with all the rows of the PDF?
Tables are GFM pipe tables and HTML `<table>`s (colspan/rowspan laid out) outside code, plus
visible `table` blocks the engine wrote as pictures or as fenced preformatted text.

- Not tables: engines read formulas, diagrams and slide layouts as tables. A table with math
  (LaTeX, `\$`, pieces of big symbols and stretched brackets such as `∑︂`, `(︃`) that is over 30%
  empty, malformed or at most 3 rows is `table_from_formula`; one with nothing below its first
  row `table_empty`; one with 8+ cells over half empty `table_sparse` (Marker's flowcharts).
- Malformed: rows with another cell count than the header, the `|---|` line repeated inside
  (`table_malformed`), and values in a column filled in at most a quarter of 4+ rows
  (`table_stray_cells`: Marker's truth tables with shifted values).
- Pictures are one `table_picture` warning per page; preformatted text is a `table_as_text`
  note (`pass`) and its lines are still compared.
- Rows: each row's letters and digits (NFKC, casefolded, `\alpha` → α) are found in the page's
  text layer in table order, one cursor per page. With at least half the rows found, the PDF lines
  between the first and last row that the rows do not cover, and up to 3 lines right before and
  after, are lost when they occur fewer times in the whole Markdown than in the PDF text (so a
  repeated `T T T` row that lost one copy counts): `table_rows_missing`,
  `table_lines_missing_before` (a lost header), `table_lines_missing_after` (lost last rows).
  Lines of hidden blocks and running headers/footers (the same line apart from digits on half
  the pages, 3+) are skipped. Tables not found are `table_not_in_text_layer` notes.
- Workbooks (`xlsx_text`): a sheet is a table by nature, and one-row, sparse or `$`-filled sheets
  are normal, so only `table_malformed` is reported for structure. Rows are compared by their
  letters alone (`letters`): Docling writes stored values (`569108.1000000001` for
  `569,108.10`) and numbers are the numbers check's job. Rows of numbers only are not compared.
- Per page: `fail` when a table lost 3+ lines that are over a quarter of its rows, `warn` with any
  finding, `unverifiable` when its tables have no text layer. At most 5 findings per page plus
  `more_table_findings`, 100 per check.
- Limits: a text layer read column by column cannot be located; changed cell values are left to
  coverage and numbers; content that is in the Markdown but outside the table (MinerU writing the
  header and last row as paragraphs) is not reported; a line next to a table dropped for another
  reason is reported as a possible lost row; rows under 3 letters and digits are not compared.
- In an HTML page or a book, a table whose rows are rows of a table in the source is not judged by its look: one
  with a single row or many empty cells is fine. Others, which the engine made of something else, are.
