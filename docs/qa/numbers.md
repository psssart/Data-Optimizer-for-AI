# Numbers check

**Numbers** (`numbers`): are the numbers of the PDF text layer still in the Markdown? A changed
digit leaves every word in place, so text coverage cannot see it.

- Numbers: digit runs with `.` between them (`3.14`, `24.09.2026`), `,` only as a thousands
  separator (`12,345` → `12345`), after NFKC (superscript and full-width digits). Signs and single
  digits are not compared (a text layer cannot tell minus from dash; single digits are list
  markers and indices).
- Markdown is read as printed: link targets, image paths, tags, entities and escapes are dropped;
  inside math, spacing between digits does not separate them (`1 3` → `13`), `{,}` is a comma,
  and an unbraced script takes one character (`\log_5 125` is 5 and 125). Text layers run
  scripts into their base, so a missing number is also looked for with scripts joined
  (`10^{5}`, `5<sup>3</sup>` → `105`, `53`).
- Occurrences are counted over the whole Markdown (a value printed 5 times must be there 5
  times). Numbers in hidden blocks (`in_markdown: false`: footers, slide numbers) are excluded.
  Missing occurrences go to the pages whose Markdown segment has fewest of them.
- Charts: an evenly spaced run of 4+ numbers separated only by spaces (`-30 -20 -10 0 10`) reads
  as axis labels. On a page where the engine kept a picture, missing ones count as
  `numbers_in_charts` (a `pass` note, not missing); where it kept none, they stay missing and are
  reported as one `chart_labels_missing` finding (the chart may be lost).
- Per page: `fail` with 5+ missing numbers that are over 20% of the page's numbers, `warn` with
  any. Findings: `missing_number` with an excerpt (`[140]` marks it), `number_changed` when the
  page's Markdown has an unexpected number one digit, swap or insertion away (a likely misread),
  at most 5 per page plus `more_missing_numbers`, and `no_text_layer`.
- Limits: numbers in scans and pictures are not seen; a changed copy of a value that also occurs
  correctly elsewhere can go unnoticed; lost signs and decimal comma/point swaps are not detected.
