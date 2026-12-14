# PowerPoint presentations (`.pptx`)

Inspector: `dataopt.core.pptx_inspection` (standard library only, over
[`dataopt.core.ooxml`](README.md#office-open-xml)). Registered as `pptx`, name `PowerPoint`, unit
`slide`, not previewable (the Preview screen shows the Markdown split by slide). Only `.pptx` is
accepted: a legacy `.ppt`, or one renamed to `.pptx`, fails inspection with a request to save it
again as `.pptx`; an encrypted file is reported as password protected. The inspector takes no
password.

## Slides

Slides are numbered in the order of the presentation's slide list, as PowerPoint shows them and
as the engines number them: a slide's number is the `page` of its blocks, baseline text and
findings (see [units](README.md#units)). Hidden slides ("Hide Slide") keep their number and are
marked `hidden`. Every slide has the presentation's slide size (`sldSz`, EMU / 12700 = pt).

## Baseline (`pptx_text`)

The baseline of a slide is all the text on it, in the slide's drawing order: text boxes,
placeholders, tables and groups. A line break starts a new line. Of alternative content
(`mc:AlternateContent`) only the first choice is read, so a shape saved twice, in a new form and
a fallback, is read once.

Speaker notes follow the slide's text: the notes page's body placeholder only, not its slide
image, slide number or header placeholders. Hidden slides and notes are content, so engines are
expected to keep them.

Text in charts, SmartArt and embedded objects lives in other parts and is left out.

The text is exact, unlike a PDF's text layer: there is no OCR threshold
(`min_chars_per_page` is ignored), so a slide has text as soon as it has one character, and a
blank slide passes the checks instead of being unverifiable.

A line is monospace when most of its characters are in runs that name a monospace typeface
(Consolas, Courier New, ...), so code on slides can be checked. Theme fonts (`+mn-lt`) and
inherited typefaces are not resolved: they count as proportional.

## Engines

All three engines read presentations, and Docling and MinerU need no models for them. How each
one does it: [Docling](../engines/docling.md#presentations-pptx),
[MinerU](../engines/mineru.md#presentations-pptx),
[Marker](../engines/marker.md#presentations-pptx).

## Tests

`dataopt.core.testing_pptx.build_pptx` writes small presentations from `Slide` entries (title,
body, code in Consolas, a table, notes, hidden). The inspector's tests are in
`dataopt-core/tests/test_pptx_inspection.py`.
