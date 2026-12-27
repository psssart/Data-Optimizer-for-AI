# EPUB books (`.epub`)

Inspector: `dataopt.core.epub_inspection`. Registered as `epub`, name `EPUB`, unit `section`,
previewable (see [Preview](#preview)). The book is read with `dataopt.engine_sdk.book`, which uses the standard library only
and lives in the SDK because engines can't import the core. Nothing is extracted to disk or fetched,
and the source file is never changed.

All three engines read books, from a [cleaned copy](#the-cleaned-copy) of each section.

## Reading a book

- **Package:** `META-INF/container.xml` names the package document (OPF), whose spine is the reading
  order. Each file in it is a section, numbered from 1; a file listed twice is read once, at its first
  place. The title, authors, subjects, description, language and publisher become metadata.
- **Names:** addresses are matched as written, then percent-decoded, then ignoring case and the way
  accents are composed. None leads out of the archive.
- **Sections** are read as XHTML with `dataopt.engine_sdk.webpage` (see
  [html.md](html.md#reading-a-page)), so damaged markup loses no text. SVG pages are read too. For
  another type the manifest's fallback is used, if it has one.
- **Repaired:** a bare `&` or an HTML entity in the package document.
- **Copy protection (DRM):** a book whose sections are encrypted (`META-INF/encryption.xml`, or in the
  zip) fails with `copy_protected`. Protection is never removed. Obfuscated fonts are no protection.
- **Unreadable sections:** one that is missing, damaged or of an unknown type keeps its number and
  has no text. Its text is unknown, so the quality checks call it `unverifiable`. If no section can
  be read, the book fails.
- **Refused** (`invalid`): files that are no zip, books without a package or a reading order, XML that
  declares entities, over 50,000 files, over 256 MiB of sections. A file in the book over 64 MiB is
  not read.

## Baseline (`epub_text`)

The text of each section by the rules of [HTML pages](html.md#baseline-html_text): exact, without
layout, listings (`<pre>`) as monospace lines. Different from a web page:

- `aside`, `header` and `footer` are content: books put notes, boxes and epigraphs there.
- **Notes** are content and stay where they stand, hidden ones too (reading systems show them as
  pop-ups). A note is an element of type `footnote`, `endnote` or `rearnote` (`epub:type` or `role`),
  or one a `noteref` link in the same file points to.
- **Auxiliary sections** (`linear="no"`) are content, listed in `BookInfo.auxiliary`.

## What is not content

Left out and counted, in non-whitespace characters (`DocumentProperties.book`, shown by
`dataopt scan --inspect`; `left_out` in `baseline.json`):

| Kind | What |
|---|---|
| `contents` | `nav` elements, and elements marked as table of contents, landmarks or page list. The whole file when the book calls it its contents page (navigation file, landmarks, EPUB 2 guide, `<body>`) and at least two thirds of its text are links; some books name the file of their first chapter there. The navigation file is counted even outside the reading order. |
| `page_number` | Marks of where the printed book's pages began (`pagebreak`), up to 12 characters. |
| `hidden_chars` | Hidden text other than notes, by the rules of [HTML pages](html.md#what-is-not-content). |

A contents page that is not marked as one is text.

## The cleaned copy

Engines don't get the book but, one section after the other, the
[cleaned copy](html.md#the-cleaned-copy) web pages get (`dataopt.engine_sdk.book_copy`). Their own
EPUB readers are not used: they differ in what they take for content. Different from a web page:

- **Images** are read from the book. `images_not_found` and the other image warnings count over the
  whole book; `images_protected` are encrypted ones. SVG pictures are not read
  (`images_unsupported`).
- **Covers:** an SVG drawing without text that only shows pictures becomes those pictures.
- **Links** to other places in the book lose their address, as the Markdown has no targets for them.
- **Joining:** for Docling and MinerU, `convert_book` joins the sections' Markdown with a blank line and gives blocks,
  pictures and warnings the section's number as their page. Picture files are named after the
  section, and two sections writing the same file is an error. Marker gets all sections as one
  document (`BookContent`).
- Sections without text and images (contents pages) and unreadable ones are not given to the engine.
- An engine error in a section fails the book and names the section, so a fallback engine can take
  over.

## Engines

| Engine | How | What differs |
|---|---|---|
| [Docling](../engines/docling.md#epub-books) | Its HTML backend; no models. | MathML becomes [LaTeX](html.md#the-cleaned-copy) made by the adapter. |
| [MinerU](../engines/mineru.md#epub-books) | Its HTML reader; no models. | MathML becomes LaTeX by MinerU's own rules. |
| [Marker](../engines/marker.md#epub-books) | The sections drawn into one PDF, which Marker's PDF pipeline reads. | Refuses books over 250 drawn pages (`max_pages`); links lose their address, nested lists their levels; needs Pango; slower. |

## Preview

The Preview screen shows the book one section at a time (`BookView`), picked from a list or with the
arrows, and synced with the Markdown. `GET /results/source/sections` lists the sections with their
first heading (`dataopt.core.epub_preview`), `GET /results/source/section` gives one, made safe by the
rules of [web pages](html.md#preview) and shown in the same locked-down frame, or as its source.

- It is the section as in the book: contents pages, navigation and hidden text are there too. Hidden
  notes are shown, as the conversion reads them.
- Linked stylesheets are not applied, so a section looks plainer than in a reading system.
- Images follow the rules of the [cleaned copy](#the-cleaned-copy); the others are counted.
- A section is loaded when it is shown, and the last 8 are kept.
- A section that can't be read is in the list and says why.

## Results on real books (2026-12-27)

Docling 2.156.0 and MinerU 4.3.0 on two Project Gutenberg novels (8 and 28 sections) and three of the
IDPF's EPUB 3 samples: a technical book with 102 listings (22), a poem with endnotes and obfuscated
fonts (1) and a mathematics book (94). On the 11th Gen Intel(R) Core(TM) i7-11700KF, CPU only, a
book took 1 to 12 s with Docling and MinerU, 24 s for the mathematics book with MinerU, start
included.

All checks passed, with one exception: MinerU on the mathematics book got a warning for 2 of 3,971
numbers, a false alarm (`{825,826}`, a set of two numbers, reads like 825826). All 2,240 compared
formulas of that book, which has only MathML, match its text with both engines.

Marker 2.2.1 (fast profile) passed all checks on the technical book (21 s) and the poem (11 s), and
refused *Moby Dick* and the mathematics book as over 250 pages. *Pride and Prejudice* was not tried.

## Warnings

| Code | When |
|---|---|
| `unreadable_sections` | Sections can't be read; the first five are named. |
| `hidden_text` | The book has hidden text other than notes. |
| `encoding_uncertain` | In some sections, bytes did not fit the encoding. |
| `picture_book` | Under 200 characters of text, but pictures or a fixed layout. |

## Tests

`dataopt-engine-sdk/tests/test_book.py` (package, protection, what is left out) and
`dataopt-core/tests/test_epub_inspection.py`; the copy and the joining:
`dataopt-engine-sdk/tests/test_book_copy.py`; the preview:
`dataopt-core/tests/test_epub_preview.py`; real conversions in the engines' conversion tests.
`dataopt.engine_sdk.testing_book` builds small books.
