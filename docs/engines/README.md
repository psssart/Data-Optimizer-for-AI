# Engine workers (`dataopt.engine_sdk`, `dataopt.core.engines`)

An engine is a `ConversionEngine` subclass (`get_info()`, `prepare(context)`, `convert(request, context)`) whose
package runs `dataopt.engine_sdk.worker.main(engine)` as `python -m <module>`. The core starts it
with `WorkerClient` and never imports engine code.

- **Protocol** (`engine_sdk.protocol`, version 1): one JSON object per line.
  - Requests on stdin: `get_info`, `prepare`, `convert`, `cancel`, `shutdown`.
  - Messages on stdout: `hello` (first line, carries the protocol version; a mismatch is
    refused), `info`, `progress`, `log`, `prepared`, `converted`, `error`.
- **Models:** `prepare` downloads or verifies everything the engine needs to convert
  offline, into `DATAOPT_ENGINE_MODELS_DIR` (`models_dir()` in the SDK), which the manager
  sets for every worker. It reports progress and can be cancelled like a conversion.
  Each download step goes through the SDK's `download_with_retries`: a network error (an
  `OSError`) is retried three times, after 5, 15 and 45 s, and finished files are skipped, so
  each retry resumes where the last one stopped.
  `get_info` must stay cheap and report `available=False` with a reason while models are
  missing, plus `models_ready=False` so the UI offers "Download models" (`POST
  /engines/{id}/prepare`, a background run polled and cancelled like an install) and the CLI
  names `dataopt engines prepare <id>`. The reason itself names no command.
- **First engine becomes the default:** when an install or model download from the app
  succeeds and the default engine is unset, unknown or not installed, the engine becomes the
  default if its worker reports it can run (`engines/defaults.py`; the run reports
  `selected_as_default`). An installed default is never replaced, even if it cannot run now.
- **Stdout isolation:** the worker moves the protocol to a private copy of fd 1 and points
  fd 1 at stderr, so `print()` and native libraries cannot corrupt the stream. Stderr is kept
  (tail) for error details.
- **Stdin isolation:** requests are read from a private copy of fd 0, and fd 0 becomes the
  null device. On Windows the blocked reader thread holds the C runtime's lock for the fd it
  reads; `import torch` loading numpy's OpenBLAS under an antivirus hook (Avast) waited for
  that lock forever while holding the DLL loader lock.
- **Cancellation:** `cancel` sets the context flag (`context.raise_if_cancelled()`). If the
  worker has not answered within `cancel_grace` (10 s) its whole process group is killed.
  Request timeouts kill the same way. A crashed worker is restarted for the next file.
- **Orphans:** when stdin closes (parent gone), the worker cancels the current request and
  exits after 30 s at most.
- **Work directory:** each conversion gets an empty `workdir`; engine assets must stay inside it
  (`raw.md`, `document.json`, `baseline.json`, `run.json`, `quality.json`, `export.json` are
  reserved names, `RESERVED_WORKDIR_NAMES`). The pipeline checks the listed assets and warns
  (`asset_outside_workdir`, `asset_reserved_name`, `asset_missing`) instead of failing.
- **Images** (`ConvertOptions.images`, `ImageMode`): `files` saves pictures in the work
  directory, lists them as assets and links them from the Markdown, as `![alt](path)` or, inside
  HTML tables, `<img src="path">`, with paths relative to the work directory. `placeholder`
  replaces each picture with `<!-- image -->` and `off` leaves pictures out; neither writes image
  files. Only the Markdown differs between modes: detection, the text around pictures and
  captions stay the same. The SDK's `engine_sdk.images` finds, rewrites and replaces these
  links. An engine advertises pictures with the `images` capability; how the exported Markdown
  links them is in [../output-layout.md](../output-layout.md#images).

Which Python runs an engine (`EngineManager`, first match wins):

1. `DATAOPT_ENGINE_<ID>_PYTHON` (id upper-cased, `-` → `_`), e.g. `DATAOPT_ENGINE_DOCLING_PYTHON`.
2. The managed venv `<data dir>/engines/<id>/venv` (created by the installer, see [installation.md](installation.md)).
3. The current interpreter, if the engine module is importable there (dev/test setups).

The data directory is the platform user-data dir; `DATAOPT_DATA_DIR` overrides it.
Registered engines: `fake` (testing only; copies the PDF text layer, the text of a presentation's
slides and notes, a Word document's text with its tables as Markdown tables, and a workbook's
sheets as Markdown tables of displayed text (`numfmt`), one page per sheet, and a web page's text
as the SDK's `webpage` reads it, and a book's sections as its `book` does; `untidy=true`
adds the trailing whitespace and blank-line runs real engines leave; `fake-alt` reads PDF only),
`docling`, `mineru`, `marker`.

Installing and deleting engines: [installation.md](installation.md). Each adapter has its own file
(profiles, options, models and their licenses, device, cancellation, output):
[docling.md](docling.md), [mineru.md](mineru.md), [marker.md](marker.md). A new engine gets its own file.
