# Code check

**Code** (`code`): is each code listing of the PDF a code block in the Markdown, unchanged,
with its line breaks and indentation?
Listings come from the font: inspection records, per page, the text-layer lines whose
characters are at least 80% in a monospace font (the descriptor's FixedPitch flag, or a name
such as Courier, `*Mono*`, Consolas, Menlo, CMTT/SFTT) with the line's left edge and character
advance (`monospace` in `baseline.json`). Consecutive monospace lines (blank lines allowed) form
a listing; a lone line counts only with 20+ characters and code punctuation (`(){}[];=<>$|&`);
monospace lines repeated on half the pages (3+) apart from digits are running headers/footers.

- Located by its lines (3+ characters, half of them needed): in a fenced block of the page's
  Markdown, else in an inline code span (a one-line listing: fine), else in the page's text
  outside fences (`code_not_fenced`), else in hidden blocks (`code_hidden`), else
  `code_missing` (`fail` with 3+ lines).
- Compared character by character (whitespace ignored, NFKC, typographic quotes and dashes as
  ASCII, Markdown escapes and entities resolved outside code): PDF lines with characters lost or
  gained are `code_differs`, quoting the PDF line and what stands for it (MinerU's lost `{`,
  Marker's dropped `}`). Lines that do not start a line in the Markdown are joined
  (`code_lines_joined` in a block, part of `code_not_fenced` otherwise).
- Indentation, in code blocks: the PDF's (left edge minus the listing's, over the advance) and
  the Markdown's (tabs as 4) are compared as ranks, so 2- or 4-space and tab indentation all
  match; a flat block for an indented listing is `code_indentation_lost` (MinerU), other
  differences `code_indentation_differs`.
- Per page: `fail` when listings lost or changed 3+ lines that are over a quarter of their lines,
  `warn` with any finding; pages without a text layer that have code blocks are `unverifiable`.
  At most 5 findings per page plus `more_code_findings`, 100 per check. Conversions from before
  monospace lines were recorded are `unverifiable`: convert again.
- Workbooks (`xlsx_text`): cells record no fonts and a workbook holds no listings, so the check
  passes without comparing; cell text, code included, is text coverage's job.
- Limits: code set in a proportional font is not seen, and Markdown code blocks with no
  monospace text on their page are not compared; a fence language is not checked; whitespace
  inside a line is not compared.
- An HTML page or a book marks its listings (`<pre>`), so neighbouring ones are compared apart
  (`MonospaceLine.starts`), and one of numbers only is the line numbers beside another. A code block
  may start a list item (fence after `1.`).
