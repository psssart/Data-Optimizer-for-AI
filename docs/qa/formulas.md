# Formulas check

**Formulas** (`formulas`): is each formula in the Markdown as math, well formed, and printing
what the PDF prints? Shared LaTeX reading (math spans outside code, printed symbols, structural
errors) lives in `dataopt.core.qa.latex`; coverage and numbers use its math pattern.

- Pictures: a visible `formula` block that is only image links (MinerU writes formulas as
  `![](…equation….jpg)`) is unreadable to a language model: one `formula_picture` finding per page.
- Structure: each `$…$`, `$$…$$`, `\[…\]`, `\(…\)` span is checked for unbalanced braces,
  `\left`/`\right` that do not pair at the same brace depth and `\begin`/`\end` mismatches
  (`formula_syntax`; the KaTeX-breaking errors Marker makes).
- Symbols: a formula prints letters, Greek letters (`\alpha` → α), function names (`\log`) and
  digits; environment names, labels, colours and lengths are skipped. A text layer has those
  symbols but not the layout, so the comparison is order-free: a sliding window over the page's
  text tokens finds the stretch holding most of them, its edges then move to miss fewest and add
  fewest. Letters Computer Modern uses for big operators (`∑` as `X`, `√` as `p`) are allowed.
  Symbols of the formula not in that stretch give `formula_differs` with both sides
  (`\sum_{i=0}` where the PDF has `k=0`). Formulas with fewer than 6 symbols are not compared;
  those missing over 40% are `formula_not_in_text_layer` (an `unverifiable` note, a picture in
  the PDF or not from this page). Formulas on no mapped page are compared with the best page.
- Per page: `fail` with 3+ differing or broken formulas that are over half of the page's, `warn`
  with any finding or picture, `unverifiable` when its formulas have no text layer to compare.
  At most 5 findings per page plus `more_formula_findings`, 100 per check.
- Limits: operators, relations, signs and layout are not compared (`a+b` read as `a-b`, a moved
  exponent); a wrong symbol that also occurs right beside the formula is not seen; rendering is
  only checked for the structural errors above.
