# Source formats

The formats the app converts are registered in `dataopt.core.formats`, and nowhere else in the
core or the desktop app names one. One format's own rules (what its baseline holds, how it is
inspected) are in its own file here.

## The registry

A `SourceFormat` has:

- `id`: stable, e.g. `pdf`. Engines list the ids they read in `Capabilities.formats`.
- `name`, shown to people (`PDF`, `PowerPoint`).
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

## Units

Blocks, baseline text and findings carry a 1-based `page`. The format's `unit` says what it
counts:

| Unit | Meaning |
|---|---|
| `page` | A page of a laid-out document (PDF). |
| `slide` | A slide of a presentation. |
| `document` | The whole file is one unit (`page` 1): a format with no stored pages, such as a word-processor document, whose page breaks only exist once an application lays it out. |

A `document` unit is not numbered (`PageUnit.numbered`). Findings name it as "the document"
instead of "Page 1". The quality report and the desktop app leave out its count, page markers
and page links.
