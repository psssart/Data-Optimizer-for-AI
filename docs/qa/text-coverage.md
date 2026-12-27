# Text coverage check

**Text coverage** (`text_coverage`): how much of the PDF text layer is found in the Markdown.

- Words: letter runs of 3+ letters, NFKC + casefold. Baseline line-end hyphenation and soft
  hyphens are joined. Markdown images, link targets, HTML tags and entities are dropped
  outside code (in code, `<table>` is text); inside
  math, LaTeX commands are separators (function names like `gcd`, `log` are kept) and spaced
  letters (`f o r`) are joined.
- A baseline word is found when a 3-word sequence containing it occurs in the Markdown (single
  words on pages with fewer than 3), so reordered columns match but scattered words do not. Gaps
  of up to 2 words between found words are accepted when those words occur in the Markdown.
  Words in blocks the engine hid on purpose (`in_markdown: false`) are excluded, not missing.
- Per page: `fail` above 15% missing (and 10+ words), `warn` above 3% (and 3+ words). Pages
  without a text layer are `unverifiable`; only the pages the engine was asked to convert count.
- Findings: `no_text_layer` (`source_unreadable` for a section of a book that can't be read), `low_page_coverage`, `missing_passage` (6+ consecutive missing
  words with an excerpt, at most 5 per page), capped at 100 per check (`findings_truncated`).
- `page_clutter_left_out` (a `pass` note) tells how much of a web page's menus, sidebars, header and
  footer the baseline leaves out ([html.md](../formats/html.md#what-is-not-content)), or of a book's table of contents and printed
  page numbers ([epub.md](../formats/epub.md#what-is-not-content)). It is no loss.
- Limits: it can only see what the text layer has (no OCR'd or image text), it does not check
  that numbers, formulas or tables are right (other checks), and it cannot see text the engine
  added.
