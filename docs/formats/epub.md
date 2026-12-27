# EPUB books (`.epub`)

Inspector: `dataopt.core.epub_inspection`. Registered as `epub`, name `EPUB`, unit `section`, not
previewable. The book is read with `dataopt.engine_sdk.book`, which uses the standard library only
and lives in the SDK because engines can't import the core. Nothing is extracted to disk or fetched,
and the source file is never changed.

Only the Fake engine reads books so far; with Docling, MinerU or Marker a book fails with
`unsupported_format`.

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

## Warnings

| Code | When |
|---|---|
| `unreadable_sections` | Sections can't be read; the first five are named. |
| `hidden_text` | The book has hidden text other than notes. |
| `encoding_uncertain` | In some sections, bytes did not fit the encoding. |
| `picture_book` | Under 200 characters of text, but pictures or a fixed layout. |

## Tests

`dataopt-engine-sdk/tests/test_book.py` (package, protection, what is left out) and
`dataopt-core/tests/test_epub_inspection.py`. `dataopt.engine_sdk.testing_book` builds small books.
