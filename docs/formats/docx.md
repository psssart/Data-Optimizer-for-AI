# Word documents (`.docx`)

Inspector: `dataopt.core.docx_inspection` (standard library only, over
[`dataopt.core.ooxml`](README.md#office-open-xml)). Registered as `docx`, name `Word`, unit
`document`, previewable (see [Preview](#preview)). Only `.docx` is accepted: a legacy `.doc`, or one renamed to `.docx`,
fails inspection with a request to save it again as `.docx`.

## Preview

The Preview screen lays the document out next to its Markdown with
[docx-preview](https://github.com/VolodymyrBaydalka/docxjs) (Apache-2.0), in the app, from
`GET /results/source`. It shows the final view, as conversion reads it (tracked changes accepted,
no comments), with headers, footers and notes, and breaks pages where Word last did. It is an
approximation of Word's layout, not Word's own. As one unit the document has no page for the
panes to follow, so scrolling is not synced. The document is untrusted: its links never navigate,
embedded HTML parts (`altChunk`) are left out, and images and fonts are inlined as `data:` URLs,
so nothing is fetched. The library loads only when a Word document is shown.

## One unit

A `.docx` stores no pages. Page breaks only exist once an application lays the text out, and
engines don't agree on where they fall. The whole document is therefore one unit (`page` 1, see
[units](README.md#units)), sized from the page size of its last section (Letter when the file
gives none).

## Baseline (`docx_text`)

The baseline is exact (the file's own text) and has no layout. It is the body in reading order:

- paragraphs, one line each; a line break starts a new line;
- tables, one line per row, cells separated by a tab, a cell's paragraphs joined by spaces;
  nested tables are read in place;
- list items, without their generated numbers or bullets;
- equations, as the characters written in them;
- text boxes and shapes, after the paragraph they are anchored in. A box saved twice (DrawingML
  with a VML fallback) is read once;
- footnotes, then endnotes, after the body and separated from it by a blank line.

Headers, footers and comments are left out. So is text in charts, SmartArt and embedded objects,
because it lives in other parts.

| Content | Baseline |
|---|---|
| Tracked changes | Read as if all of them were accepted: insertions are kept, while deletions and the old place of moved text are left out. The document is flagged (`DocumentProperties.tracked_changes`, shown by `dataopt scan --inspect`), and the pipeline adds a `tracked_changes` warning, because engines may read them differently. |
| Fields | Their shown (cached) result is kept, such as a date, a page number or a cross-reference. |
| Table of contents | Left out because it repeats the headings: both a `TOC` field and a content control that Word marks as a table of contents. |
| Hidden text (`w:vanish`) | Kept, because it is in the file and engines differ on it. |
| Symbols (`w:sym`) | Left out, because they have no text. |

A line is monospace when most of its characters are in a monospace typeface, so code can be
checked. The typeface is taken from the run, then its character style, then its paragraph style
(following `basedOn`), then the document defaults. A theme font counts as proportional.

## Engines

All three engines read Word documents, each in its own way:

| Engine | How | What differs |
|---|---|---|
| [Docling](../engines/docling.md#word-documents-docx) | Its Word backend reads the XML; no models. | Notes are at the end of the Markdown, as in the baseline. |
| [MinerU](../engines/mineru.md#word-documents-docx) | Its own reader; no models. | Footnotes and endnotes are lost (`notes_not_read`). |
| [Marker](../engines/marker.md#word-documents-docx) | mammoth and WeasyPrint draw a PDF, which Marker's PDF pipeline reads. | Equations are lost (`equations_not_read`); needs Pango. |

All three keep the cached text of a table of contents, which the baseline leaves out. Page ranges
don't apply to the one unit.

## Tests

`dataopt.core.testing.build_docx` writes small documents from `Para`, `Table`, `TextBox` and `Raw`
blocks, with optional endnotes. The inspector's tests are in
`dataopt-core/tests/test_docx_inspection.py`.
