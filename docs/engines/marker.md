# Marker adapter (`dataopt-engine-marker`)

Marker 2.2.1 (with Surya 0.24 and Indra 1.2), no torch: layout, OCR and math run on ONNX
Runtime (Indra), the Surya OCR 2.5 VLM (GGUF) in a local `llama-server`.
`tests/test_marker_conversion.py` needs Marker and prepared models
(`DATAOPT_MARKER_TEST_MODELS`) and runs with the engine's Python; it covers the fast mode only.

| Profile | Marker mode | Models |
|---|---|---|
| fast | fast | Indra: layout, reading order, OCR where the text layer is missing or garbled, LaTeX |
| balanced | fast | same (Indra already does formulas and tables; the next mode needs the VLM) |
| high_accuracy | balanced | fast + the Surya VLM for tables, math and scanned or garbled pages |
| mathematics | balanced | same as high_accuracy |

`--option` overrides `mode` (also `vllm`: VLM OCR of every page, ignoring the text layer),
`llama_server` (binary path) and `pdftext_workers`. `--ocr off` means `no_ocr`, `--ocr force`
Marker's `force_ocr`. `languages` are ignored and reported. LLM-aided processing (`use_llm`,
remote APIs) is never enabled. Encrypted PDFs fail with `password_required` before Marker
runs (Marker takes no password).

- **License:** code Apache-2.0 (Marker, Surya, Indra). Weights (Surya, Indra): modified AI Pubs
  OpenRAIL-M: free for research, personal use and organizations under $5M funding/revenue;
  otherwise a commercial license from Datalab. Shown in the engine info.
- **llama.cpp is not bundled.** The VLM modes need `llama-server` from the engine option,
  `LLAMA_CPP_BINARY` or `PATH`; otherwise they fail with `engine_unavailable` and install hints.
  The fast profiles need none. MinerU's bundled llama.cpp build cannot load Surya's GGUF.
- **Configuration:** Marker and Surya read settings once per process; before the first import
  the worker points `HF_HOME` and `XDG_CACHE_HOME` (Marker's font) into the models directory,
  sets `HF_HUB_OFFLINE=1`, always selects the llama.cpp backend (Surya would otherwise pick
  vLLM in Docker on NVIDIA machines), drops `SURYA_INFERENCE_URL` (no external servers) and
  sets `LLAMA_CPP_NGL=0` for `cpu`. The device is fixed per worker, like MinerU.
- **Device:** Indra (layout, OCR, formulas, tables) runs on ONNX Runtime's CPU provider on
  purpose. On the CUDA provider it was slower: Lecture 13 (95 math pages), RTX 3070 Ti, 30-35 s
  on CUDA against 11-14 s on the CPU. Its models run as thousands of tiny calls of changing
  shape (text recognition 9-13 s on CUDA vs 1.4 s; the formula decoder's 4,000+ steps 7-9 s vs
  2.7 s); only detection was faster (1.3 s vs 2.2 s). cuDNN algorithm search and arena settings
  did not change this, and the CUDA packages would add ~2.8 GB. llama.cpp offloads the VLM to
  a GPU when its build supports one, so the device choice is `auto` or `cpu`.
- **VLM server:** started before converting, so a server that cannot start is an
  `engine_unavailable` error with its log path, not a silent fallback. Surya would start it in
  a new session; the adapter keeps it in the worker's process group, so killing the worker
  stops it, and keeps its lock, sentinel and log in `models/surya-server/` instead of the
  shared `~/.cache/datalab`. A server failing mid-conversion makes Marker fall back to Indra;
  the adapter counts these failures and reports `vlm_unavailable`.
- **Models** (`prepare`, ~1.4 GB): Indra (with math), Marker's font, the Surya GGUF and its
  vision projector, so every mode works offline; a marker file records the Marker version.
- **Progress and cancellation:** the adapter runs Marker's build steps itself (read, layout and
  OCR, structure, each processor, render), reports each as a stage and checks for cancellation
  between them. Layout and OCR is one step; inside it the grace kill is the backstop.
- **Output:** Markdown is Marker's own render (page headers and footers left out); every
  top-level block is kept with its page, bbox (points) and Marker type. Blocks Marker hides
  (text repeated from the previous page such as slide overlays, line numbers, margin notes)
  stay in the blocks with `in_markdown=false` and one `hidden_text_not_in_markdown` warning
  listing the pages. Images are JPEG files next to the Markdown, named as Marker links them.
  Measured on CPU (WSL, fast profile): the 95-page lecture in 17 s.
