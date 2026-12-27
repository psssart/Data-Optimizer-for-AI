# HTML pages (`.html`, `.htm`, `.xhtml`)

Inspector: `dataopt.core.html_inspection`. Registered as `html`, name `HTML`, unit `document`,
previewable (see [Preview](#preview)). The page is read with `dataopt.engine_sdk.webpage`, which uses the standard library
only and lives in the SDK because engines can't import the core. No script runs and nothing is
fetched. The source file is never changed.

All three engines read HTML, from a [cleaned copy](#the-cleaned-copy).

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
| `<pre>` | Its lines, with their spaces, as monospace, so code can be checked. Inline `code` is ordinary text. |
| `<details>`, `hidden="until-found"` | Kept: collapsed text is content. |
| MathML, SVG | The formula's characters without annotations, with a space between parts its layout sets apart (a fraction's, scripts, matrix cells): 2/15 is `2 15`; the text of a drawing. A formula saved twice, as MathML and as drawn (KaTeX, MathJax, Wikipedia), is read once. |
| Readings above characters (`<ruby>`) | In brackets after them, as browsers without ruby show them: `山路(やまみち)`. The cleaned copy has the same. |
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

## The cleaned copy

Engines have rules of their own about a page: Docling drops everything before the first heading,
MinerU keeps the part it scores highest. So that each gets the same content and none has to guess,
adapters don't pass on the page but a copy (`dataopt.engine_sdk.webpage_copy.cleaned_copy`), which
is in the work directory while the engine runs and removed afterwards:

- UTF-8, without what is [not content](#what-is-not-content), scripts, styles, frames, media, and
  attributes other than those that carry content (`class` only where it names a code language).
- `main`, `article`, `section` and the like, custom elements and tables that only arrange the page
  become `div`.
- A `<pre>` is plain text without the indentation all its lines share, as MinerU drops the first
  line's.
- Links within the page lose their address: the Markdown has no targets for them. In other
  addresses, percent-encoded letters are written as letters (`%D0%AF` is `Я`), which is the same
  address in a fraction of the tokens.
- Forms, buttons and labels become `div` and `span`, as MinerU leaves out their text.
- **Images:** embedded ones, and files in the page's folder or below, are embedded in the copy (PNG,
  JPEG, GIF, WebP, BMP, TIFF, recognized by content; 15 MiB each, 64 MiB together). Absolute paths,
  `..`, network paths and symbolic links that lead out are refused before the file is touched.
  Nothing is downloaded. What is left out is reported: `images_remote`, `images_outside_folder`,
  `images_not_found`, `images_unsupported`, `images_too_large`.
- **Marks:** a unique word stands for each formula and for listings, and the adapter puts
  the content back into the Markdown (`Marks.restore`). Docling can't read MathML, would escape the
  TeX, and joins the lines of code in list items, so it gets marks for those listings; Marker gets
  them for all, as it loses lines and indentation of drawn code, and for images, which it can take
  for scans. A mark the engine drops gives a
  `content_not_in_markdown` warning.
- **Formulas** behind marks are the page's own TeX or, without one, LaTeX made from the MathML
  (`dataopt.engine_sdk.mathml`): fractions, roots, scripts, limits, accents, matrices, fences. Symbols
  and Greek letters stay the characters they are, an unknown element is written as its content, and
  spacing is dropped. In a row of a Markdown table, `|` becomes `\vert`. MinerU gets the MathML and
  writes LaTeX itself.

## Engines

| Engine | How | What differs |
|---|---|---|
| [Docling](../engines/docling.md#html-pages) | Its HTML backend; no models. | Field values are in the Markdown; a remote image is a placeholder. |
| [MinerU](../engines/mineru.md#html-pages) | Its own reader; no models. | Fields are lost, and links from the site's root (`/a`) lose their address; a remote image is a link. |
| [Marker](../engines/marker.md#html-pages) | The copy drawn into a PDF, which Marker's PDF pipeline reads. | Links lose their address, nested lists their levels; wide or merged tables can come out wrong; needs Pango; slower. |

## Warnings

| Code | When |
|---|---|
| `hidden_text` | The page has hidden text. |
| `encoding_uncertain` | The encoding is a guess, or some bytes did not fit it. |
| `script_built_page` | Under 200 characters of text and a script: a browser may build the content. A short page with, say, an analytics script gets it too. |

## Preview

The Preview screen shows the page next to its Markdown (`PageView`), from
`GET /results/source/page` (`dataopt.core.html_preview`). It is the original page, menus and hidden
elements included, but it can only be looked at:

- The backend writes the page anew without scripts, event handlers, frames, embedded objects,
  media, linked stylesheets, redirects, and the addresses of links and forms. Links within the page
  stay. Images follow the rules of the [cleaned copy](#the-cleaned-copy); the others are counted
  ("2 images not shown").
- The page has a content security policy of its own that loads nothing.
- The frame has no permission at all (`sandbox=""`): no script, form, popup or navigation of the
  app.

A page whose look comes from linked stylesheets is shown plain, even if they are saved next to it.
A switch shows the page's source instead: the file as written, decoded, as text (its first 2 million
characters). As one unit the page has nothing for the panes to follow, so scrolling is not synced.

## Results on real pages (2026-12-25)

Eight public pages (two English and one Russian Wikipedia article, MDN, the Python tutorial, the Rust
book, a blog post, a GitHub repository) and four pages of installed documentation, fast profile:

| Engine | Page text found | Checks |
|---|---|---|
| Docling | 99.8–100 % | Two pages with a table warning. |
| MinerU | 98.4–100 % | A few table warnings; the first line of 4 listings lost its indentation. |
| Marker | 97.5–100 % | Large tables lost rows and numbers on 3 pages (`fail`). |

What is left:

- Menus that are not marked up as such stay, such as Wikipedia's list of languages.
- The tokens are mostly the text and its links: a page with thousands of links costs far more than
  its text.

## Tests

`dataopt-engine-sdk/tests/test_webpage.py` (encoding, tree, text, what is left out) and
`dataopt-core/tests/test_html_inspection.py`; the copy: `dataopt-engine-sdk/tests/test_webpage_copy.py`;
the preview: `dataopt-core/tests/test_html_preview.py`.
