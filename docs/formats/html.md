# HTML pages (`.html`, `.htm`, `.xhtml`)

Inspector: `dataopt.core.html_inspection`. Registered as `html`, name `HTML`, unit `document`, no
source preview. The page is read with `dataopt.engine_sdk.webpage`, which uses the standard library
only and lives in the SDK because engines can't import the core. No script runs and nothing is
fetched. The source file is never changed.

Real engines don't read HTML yet; only the Fake engine does, so other engines report
`unsupported_format`.

## Reading a page

- **Encoding:** the byte order mark, then the XML or `<meta>` declaration (in the first 4 KiB),
  then UTF-8. Labels mean what browsers take them to mean (`iso-8859-1` is Windows-1252). A page
  that fits none is read as Windows-1252 and its encoding is uncertain, as it is when bytes don't
  fit the declared one.
- **Tree:** tags browsers imply (`</p>`, `</li>`, `<tr>`) are implied, and wrongly nested tags lose
  no text. `.xhtml` files and pages with an XML declaration are read as XML, where `<div/>` is an
  empty element. Below 256 levels, deeper elements become siblings.
- **Refused:** files over 64 MiB and files with binary data (`invalid`).

## Baseline (`html_text`)

The text a browser shows, in reading order, as one unit. It is exact and has no layout.

| Content | Baseline |
|---|---|
| Blocks, list items, `<br>` | A line each. Spaces collapse as in browsers; list markers are left out. |
| Tables | A line per row, cells separated by a tab. A spanning cell is read once. A table that only arranges the page (`role="presentation"`, one cell, or holding headings, `<pre>` or other tables) is read as blocks. |
| `<pre>` | Its lines, with their spaces. |
| Code | A line mostly in `code`, `pre`, `kbd`, `samp` or `tt` is monospace, so code can be checked. |
| `<details>`, `hidden="until-found"` | Kept: collapsed text is content. |
| MathML, SVG | The formula's characters without annotations; the text of a drawing. |
| Labels and buttons | Kept. Values of fields and lists to choose from are left out. |
| Never shown: `<title>`, scripts, styles, `<noscript>`, `<template>`, fallbacks of frames and media | Left out. The title and the author, description, keywords and generator `<meta>` tags become metadata. |
| Image `alt` text | Left out; engines may write it. |

## What is not content

These are left out of the baseline and counted, in non-whitespace characters
(`DocumentProperties.html`, shown by `dataopt scan --inspect`):

- **Around the content** (`left_out_chars`): `nav` anywhere; `aside`, `header` and `footer` outside
  `article`, `main` and `section`; and the roles `navigation`, `complementary`, `banner` and
  `contentinfo` by the same rules. A header whose `h1` holds text is content, as it has the page's
  title, and so is an `aside` with another role, such as `note`. If nothing else is left, all of it
  is content. The counts are stored in `baseline.json` (`left_out`), and
  [text coverage](../qa/text-coverage.md) reports them as a note, not a loss.
- **Hidden text** (`hidden_chars`): the `hidden` attribute, inline `display: none` or
  `visibility: hidden`, and closed dialogs. This differs from Word and Excel, where hidden text is
  content: on the web it is mostly closed menus and dialogs.

Class names (`class="menu"`) are not guessed at, and stylesheets are not read: text hidden by a CSS
class counts as content.

## Warnings

| Code | When |
|---|---|
| `hidden_text` | The page has hidden text. |
| `encoding_uncertain` | The encoding is a guess, or some bytes did not fit it. |
| `script_built_page` | Under 200 characters of text and a script: a browser may build the content. A short page with, say, an analytics script gets it too. |

## Tests

`dataopt-engine-sdk/tests/test_webpage.py` (encoding, tree, text, what is left out) and
`dataopt-core/tests/test_html_inspection.py`.
