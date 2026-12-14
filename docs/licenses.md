# Licenses

This document covers what the installers ship, the license policy for it, the results of the
audit (December 2026, version 0.2.0), and what the app downloads later under its own terms. This
is an engineering review, not legal advice.

The app itself is MIT (`LICENSE`).

## What ships and what does not

| Part | Shipped in the installers | License source |
|---|---|---|
| Desktop shell (Rust crates linked into the binary) | yes | `Cargo.lock`, normal dependencies |
| Frontend (npm production packages, bundled by Vite) | yes | `package-lock.json`, non-dev entries |
| Bundled Python: CPython 3.12 (python-build-standalone) and its native libraries | yes | CPython `LICENSE.txt`, `packaging/licenses/python-build-standalone.md` |
| Backend Python packages (dependencies of `dataopt-server`, plus `uv`) | yes | package metadata and license files |
| System webview (WebKitGTK, WebView2, WKWebView) and system libraries | no, they come from the OS | |
| Conversion engines (Docling, MinerU, Marker), their dependencies (PyTorch and others) | no, installed on demand into the user data directory | engine info in the app |
| Engine models | no, downloaded on demand by `prepare` | engine info in the app |
| Tokenizer vocabularies (`*.tiktoken`) | no, downloaded on demand from Settings | tokenizer list in the app |

## Policy

Everything shipped must have a license from this list, or an SPDX expression the list satisfies
(any one choice of an `OR`, every part of an `AND`):

MIT, MIT-0, Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, 0BSD, Zlib, Unlicense, CC0-1.0,
BSL-1.0, BlueOak-1.0.0, Unicode-3.0, Unicode-DFS-2016, PSF-2.0, Python-2.0, CNRI-Python,
CC-BY-4.0, and MPL-2.0.

- No GPL, LGPL or AGPL code is shipped. Then the installers carry no source-offer obligation, and
  anyone can redistribute them under the app's MIT terms plus the notices.
- MPL-2.0 is file-level copyleft. It is allowed because those files are shipped unmodified and
  their source is public. Any change to them would have to be published.
- A missing or unclear license fails the check. After a review, add an entry to `OVERRIDES` in
  `packaging/third_party.py` with the reason.

## Enforcement: `packaging/third_party.py`

```sh
python3 packaging/third_party.py --check                  # python, rust and npm
python3 packaging/third_party.py --check rust npm
python3 packaging/third_party.py --out apps/desktop/src-tauri/resources/THIRD_PARTY_NOTICES.md
```

- **python** reads the dependencies of `dataopt-server` (`uv export --frozen --no-dev`) from an
  interpreter where they are installed: `--python`, otherwise the bundled one if it has been
  built, otherwise the current one. Each package's license comes from `License-Expression`, then
  `License` (an SPDX expression or a known name such as "MIT License"), then the license
  classifiers. The installed versions must match the lock file.
- **rust** walks the normal dependencies of the desktop crate in `cargo metadata --locked`. Build
  and dev dependencies don't end up in the binary. `--check` covers every platform; notices cover
  the build platform. The old `MIT/Apache-2.0` syntax is read as `OR`.
- **npm** reads the production entries of `package-lock.json` and their license files from
  `node_modules` (`npm ci` first). Optional platform builds for other systems are skipped.
- `--out` writes `THIRD_PARTY_NOTICES.md` in this order: the app's license; tables of every
  component (name, version, license, source); the CPython license and the native-library notices;
  then every license file the components ship, each identical text printed once with the
  components that use it. A component that ships no license file is listed with its declared
  license.

CI runs `--check python` (backend job) and `--check rust npm` (desktop job) on Linux. The release
workflow writes the notices after building the backend, so a disallowed license fails the release.
`tauri.release.conf.json` installs the notices next to the app (`THIRD_PARTY_NOTICES.md` in the
resource directory). The generated file is not committed.

## Audit results (0.2.0)

| Part | Count | Licenses found |
|---|---|---|
| Python packages | 23 | MIT, BSD-3-Clause, Apache-2.0, PSF-2.0, CNRI-Python (regex), MPL-2.0 (certifi), MIT OR Apache-2.0 (uv), pypdfium2 (see below) |
| Rust crates | 261 on Linux, 387 across all platforms | MIT and/or Apache-2.0 for most; also Unicode-3.0, MPL-2.0, Zlib, ISC, BSD-2/3-Clause, Unlicense, 0BSD |
| npm packages | 230 on Linux | MIT for most; also ISC, Apache-2.0, 0BSD, BSD-2-Clause, MIT AND Zlib (pako) |
| CPython and native libraries | 12 | see `packaging/licenses/python-build-standalone.md` |

Findings and decisions:

- **Berkeley DB (AGPL-3.0) removed.** python-build-standalone builds the `_dbm` extension
  against Berkeley DB 6, which is AGPL-3.0. Shipping it would put the whole installer under AGPL
  terms. Nothing in the app uses `dbm`. `packaging/build_backend.py` deletes `_dbm` (and `_gdbm`,
  GPL-3.0, in case a build has it), and its smoke test fails if either can still be imported.
  `dbm` and `shelve` fall back to `dbm.dumb`.
- **No AppImage.** An AppImage bundles the system libraries the webview needs (about 240 MB on
  Ubuntu 22.04): GTK, WebKitGTK, GStreamer and others under LGPL, and libjbig under GPL-2.0+.
  Redistributing them would require offering their exact source. Linux releases are `.deb` and
  `.rpm`, which declare those libraries as package dependencies instead. An AppImage can return
  together with a matching source archive.
- **Tcl/Tk and X11 removed.** These libraries are permissive, but the app doesn't use them; this
  removal is about size.
- **readline is libedit (BSD), not GNU readline (GPL)**, in python-build-standalone.
- **pypdfium2** declares "BSD-3-Clause, Apache-2.0, dependency licenses". pypdfium2 is
  Apache-2.0 or BSD-3-Clause. The PDFium binary it ships and the libraries PDFium is built with
  (FreeType, HarfBuzz, ICU, libjpeg-turbo, libpng, libtiff, LittleCMS, OpenJPEG, zlib, abseil and
  others) are permissive. The package ships their license texts, and the notices include them.
- **MPL-2.0, unmodified:** certifi (Python); cssparser, cssparser-macros, dtoa-short, option-ext,
  selectors (Rust).
- **Packages without a license file** (they declare MIT, BSD-3-Clause, MPL-2.0 or
  Apache-2.0 OR MIT): alloc-stdlib, dlopen2, dlopen2_derive, libappindicator-sys, selectors,
  react-remove-scroll-bar, rehype-katex, remark-math, @napi-rs/canvas platform builds. The
  notices list them with their declared license.
- **jszip** (pulled in by docx-preview, Apache-2.0, for the Word preview) is dual-licensed
  MIT OR GPL-3.0-or-later; the app uses it under MIT.
- **The app's own Python wheels** (`dataopt-*`) declare MIT. The app's `LICENSE` heads the
  notices.
- **Unsigned installers** are a trust and usability issue, not a licensing one.

## Downloaded later, under their own terms

Before installing or downloading, the app shows each item's license (engine info, `dataopt
engines`, `dataopt tokenizers`). The user accepts those terms, not the app's. Details are in
`docs/engines/` (one file per engine):

| Item | Code | Models or data |
|---|---|---|
| Docling | MIT | Apache-2.0 and CDLA-Permissive-2.0 |
| MinerU | Apache-2.0 with additional terms (MinerU Open Source License: a commercial license above 100M MAU or $20M monthly revenue, attribution for online services). Older releases were AGPL-3.0 | MinerU-4 ONNX and torch models, Apache-2.0 (PaddleOCR-derived) |
| Marker | Apache-2.0 (Marker, Surya, Indra) | Surya and Indra weights under a modified AI Pubs OpenRAIL-M: free for research, personal use and organizations under the revenue and funding limits; a commercial license from Datalab otherwise |
| Tokenizer vocabularies | `tiktoken` (MIT) | OpenAI encodings, MIT (tiktoken) |

Engine environments also install third-party packages such as PyTorch, which have their own
licenses. For PowerPoint and Word files, Marker's environment adds python-pptx (MIT), mammoth
and its dependency cobble (BSD-2-Clause) and WeasyPrint (BSD-3-Clause); WeasyPrint loads the
system's Pango library (LGPL), which the user installs and the project never ships. Reading `.pptx` in the core uses only the standard library, so the
installers gained no dependency. They are installed into the user's data directory and never redistributed by the
project.

## Updating

When a dependency changes, CI reruns the check. If a new license is not on the list, review it,
then either add it to `ALLOWED` (and to this document's policy) or add an override with the
reason. For CPython, `packaging/licenses/python-build-standalone.md` is maintained by hand. Check
it when the python-build-standalone release changes: its release notes list the library versions,
and `ls python/lib/python3.12/lib-dynload` in the bundle shows which extension modules are not
built in.
