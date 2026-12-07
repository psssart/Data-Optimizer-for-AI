<p align="center"><img src="apps/desktop/src-tauri/icons/128x128@2x.png" alt="Data Optimizer for AI logo" width="128"></p>

# Data Optimizer for AI

**Make your data AI-ready.**

An open-source, local-first toolkit for converting, cleaning, structuring, and optimizing data for Large Language Models (LLMs).

Transform documents and files into compact, structured, AI-friendly formats while minimizing information loss.

### Core Features

- **Multi-Engine Conversion** — choose between specialized document processing engines.
- **Batch Processing** — recursively process directories while preserving the original folder structure.
- **Smart Optimization** — reduce unnecessary content and token consumption without sacrificing important information.
- **Loss Detection** — detect potential information loss, including changes to formulas, numbers, tables, and code.
- **Quality Reports** — inspect conversion quality, token statistics, and detected changes.
- **Local-First** — process files locally without requiring cloud services or API keys.
- **Extensible Architecture** — add new formats, conversion engines, and optimization strategies.

### Supported Formats

Initial focus: PDF → Markdown.

Planned: DOCX, PPTX, XLSX, HTML, EPUB, and more.

### Philosophy

Less context. More knowledge. Minimal information loss.

Built for ChatGPT, Claude, Gemini, local LLMs, and other AI-powered workflows.
### Install

Installers for Linux (`.deb`, `.rpm`), Windows (NSIS `.exe`, `.msi`) and macOS (Apple silicon `.dmg`) are attached to each [GitHub release](../../releases). They include the app and its Python backend. Conversion engines (Docling, MinerU, Marker) are installed from the app, on demand, into your user data directory. Each shows its license before installing; some (MinerU, Marker's models) restrict commercial use. The installers include `THIRD_PARTY_NOTICES.md`; see [docs/licenses.md](docs/licenses.md).

The installers are not code-signed yet. On Windows, SmartScreen asks for confirmation. On macOS, open the app the first time with right-click → Open.

The macOS build has not been tested on a Mac yet. If you try it, please report how it went in an issue.

### Build from source

Requirements: [uv](https://docs.astral.sh/uv/), Node.js 22, Rust (stable) and the [Tauri prerequisites](https://tauri.app/start/prerequisites/) for your OS.

```sh
# Development: hot reload, the backend runs from the source tree
cd apps/desktop && npm ci && npm run tauri dev

# Installers: bundle the Python backend, then build
python3 packaging/build_backend.py
cd apps/desktop && npm ci && npm run tauri -- build --config src-tauri/tauri.release.conf.json
```

See [docs/architecture.md](docs/architecture.md) for the design, the packaging details and the checks CI runs.
