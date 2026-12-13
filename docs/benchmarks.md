# Benchmarks (`dataopt.core.bench`)

`benchmarks/README.md` describes the corpus, metrics and caveats; this is the code.

- `corpus`: `corpus.toml` (documents with layout, scans derived from a document) and
  `dataset/manifest.json` (SHA-256 of every PDF and source, page counts, TeX version);
  `verify_dataset` lists every difference. The dataset hash covers the manifest.
- `tex`: the generator, Markdown (headings, paragraphs, lists, tables, code, inline and
  display math) to LaTeX; anything it cannot typeset faithfully is refused (`SourceError`),
  never approximated.
- `build`: runs `pdflatex` locally or in a Docker image (`--network none`), fails on text in
  the margin, makes scans with pdfium (greyscale, optional skew, no text layer) with the
  date and file id fixed so builds are byte-identical; writes `dataset/` only after every
  document built.
- `runner`: `run_benchmark` refuses a changed dataset, runs an ordinary `run_job` on a
  temporary output folder (removed with its workspace unless `--keep-output`), and scores
  each exported Markdown; `BenchmarkRun` records dataset hash, engine version, effective
  options, machine and per-document times and scores.
- `metrics`: text recall, precision and order; formulas (normalized token sequences, exact
  and similarity); numbers; tables (cells, rows); code; headings; token ratio.
- `report`: Markdown comparison of runs; no overall score; means only over documents every
  run converted; warns about different datasets, machines, tokenizers, cancelled runs.
