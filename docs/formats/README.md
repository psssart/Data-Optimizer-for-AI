# Source formats

The formats the app converts are registered in `dataopt.core.formats`, and nowhere else in the
core or the desktop app names one. One format's own rules (what its baseline holds, how it is
inspected) are in its own file here: [pptx.md](pptx.md), [docx.md](docx.md),
[xlsx.md](xlsx.md), [html.md](html.md), [epub.md](epub.md).

## The registry

A `SourceFormat` has:

- `id`: stable, e.g. `pdf`. Engines list the ids they read in `Capabilities.formats`.
- `name`, shown to people (`PDF`, `PowerPoint`, `Word`, `Excel`, `HTML`, `EPUB`).
- `extensions`: lower case with the dot; matched in any letter case.
- `media_type`.
- `unit`: what its numbered units are called (see below).
- `previewable`: the Preview screen can draw the source next to its Markdown.
- `inspect`: its inspector, which reads properties and the baseline text.

The scanner collects the registered extensions, `inspect_document` runs the file's inspector,
and `GET /formats` lists the formats for the desktop app. The pipeline leaves out engines that
don't read a file's format and records each as a skipped `unsupported_format` attempt
(`engines_for` in `dataopt.core.pipeline.stages`).

Adding a format means registering it with an inspector and teaching engines to declare it.

## Office Open XML

Office formats (`.pptx`, `.docx`, `.xlsx`) are zip packages of XML parts. Their inspectors share
`dataopt.core.ooxml`, which reads them with the standard library only:

- `inspect_package` opens the file and turns every failure into a failed inspection, worded
  from the format's `PackageKind` ("Not a valid Word document: ..."). An OLE compound file is
  reported as password protected when it holds `EncryptionInfo`, otherwise as a legacy binary
  file (`.ppt`, `.doc`, `.xls`) to save again in the new format.
- `read_part` refuses a part over 64 MiB (`MAX_PART_BYTES`) and any DTD or entity declaration,
  which Office never writes, so a crafted file can't expand entities. `parse` reads a part with
  it into one tree; a large part (a worksheet) is parsed as a stream from its bytes instead.
- `main_part`, `related_part` and `relationships` follow the package's relationships; external
  targets are ignored.
- `metadata` reads the core properties (title, author, dates) under the keys PDFs use.

Engines can't import the core, so the Fake engine keeps its own small reader of these formats
(`dataopt.engines.fake.ooxml`).

## Units

Blocks, baseline text and findings carry a 1-based `page`. The format's `unit` says what it
counts:

| Unit | Meaning |
|---|---|
| `page` | A page of a laid-out document (PDF). |
| `slide` | A slide of a presentation. |
| `sheet` | A worksheet of a spreadsheet workbook, hidden ones included. |
| `section` | A file of a book's reading order (EPUB), usually a chapter. |
| `document` | The whole file is one unit (`page` 1): a format with no stored pages, such as a word-processor document, whose page breaks only exist once an application lays it out, or a web page. |

A `document` unit is not numbered (`PageUnit.numbered`). Findings name it as "the document"
instead of "Page 1". The quality report and the desktop app leave out its count, page markers
and page links.

Totals over many files (a job's summary, the folder quality report, the history stats behind the
Dashboard) count pages, slides, sheets and sections apart (`pages`, `slides`, `sheets` and `sections`, `UnitTotals` in
`dataopt.core.formats`), so they read "12 pages, 30 slides, 4 sheets". A `document` unit adds to
none of them: the file is already counted as a file.
