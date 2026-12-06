# Benchmarks

A reproducible comparison of the conversion engines on the same documents. It is the
basis for choosing a default engine or profile (`CLAUDE.md` §9): no default is chosen from
claims about an engine, only from runs of this benchmark.

## Layout

```
corpus.toml           the documents: id, description, categories, layout; scans
sources/<id>.md       the ground truth, written by hand: what a perfect conversion gives
dataset/tex/<id>.tex  generated from the source (committed, for reference)
dataset/pdf/<id>.pdf  typeset by pdflatex; scans are image-only copies (committed)
dataset/manifest.json SHA-256 of every PDF and source, page counts, the TeX version
Dockerfile            the pinned TeX Live used to build the PDFs
results/              benchmark runs (JSON), local; not committed (.gitignore)
```

Every PDF is generated from its Markdown source, so the ground truth is exact, not a
transcription of a PDF found somewhere. The sources are original writing: no copyrighted
documents are included.

The corpus covers ordinary prose, a two-column scientific paper, lecture notes with
theorems and proofs, complex equations (integrals, sums, matrices, cases, aligned
derivations), a three-column newsletter, tables, code, mixed English, German, French and
Russian, and two greyscale scans without a text layer (prose at 200 dpi, slightly turned;
the math lecture at 300 dpi).

## Running

The dataset is committed, so running the benchmark needs no TeX. From `backend/`:

```sh
uv run dataopt bench verify ../benchmarks           # the dataset matches its manifest
uv run dataopt bench run ../benchmarks --engine mineru --profile balanced
uv run dataopt bench run ../benchmarks --engine marker --profile balanced
uv run dataopt bench report ../benchmarks/results/*.json -o report.md
```

`bench run` accepts the options of `dataopt convert` (`--profile`, `--ocr`, `--device`,
`--option KEY=VALUE`, `--optimize`, `--tokenizer`) plus `--document ID` (repeatable) to run a
subset and `--keep-output DIR` to keep the converted Markdown for inspection. Engines must
be installed first (`dataopt engines install ID`). Each run writes
`results/<date>-<engine>-<profile>[-<optimization>].json` (never overwriting) with the
dataset hash, the TeX version, the engine version, the effective engine options, the machine
(CPU, NVIDIA GPUs) and the scores of every document. Nothing else is written into this
folder; the conversion runs in a temporary folder that is removed afterwards.

The conversion is an ordinary job, with the same stages, options and optimization as in the
app, so the scores describe what users get.

Exit codes: `run` 0 every document scored, 1 some document failed or the run was
cancelled, 2 usage error (dataset changed, unknown document, unusable engine). `verify` 0
or 1 (differences printed).

## Rebuilding the dataset

Only needed after changing `corpus.toml`, a source or the generator. With Docker:

```sh
docker build -t dataopt-bench-tex benchmarks
cd backend && uv run dataopt bench build ../benchmarks --docker dataopt-bench-tex
```

or with a local TeX Live (`--latex pdflatex`, the default). The build is deterministic: the
same sources, generator and TeX give byte-identical PDFs and the same dataset hash (the
first 12 hex digits are printed and shown in reports). A different TeX version can change
the PDFs, so results are only comparable for the same dataset hash; the report warns
when they differ. Nothing in `dataset/` changes unless every document builds.
Lines sticking into the margin by more than 3 pt fail the build.

## Metrics

Every score compares the exported Markdown with the ground truth Markdown. A score is
`n/a` when the document has nothing of that kind.

| Metric | Meaning |
|---|---|
| Text recall / precision | Words (letters and digits, case-folded) of the truth found in the output, and of the output found in the truth, regardless of order. |
| Reading order | Share of truth words found in the same order (longest matching blocks); drops when columns are read across. |
| Formulas exact / similarity | Each truth formula, inline and display separately, against the most similar formula of the output, after normalizing spacing, braces, sizing commands and a few synonyms (`\le` = `\leq`, `\dfrac` = `\frac`, …). Exact is the share identical after normalization; similarity the mean best match. |
| Number recall / spurious | Numbers of two or more digits as a multiset: found, and extra ones in the output. |
| Tables found / cell recall / rows exact | For each truth table, the output table sharing most cells: found when it has at least half of them; cells found in any position; rows reproduced cell for cell. |
| Code in blocks / anywhere | Lines of the truth's code blocks found inside code blocks of the output, and anywhere in it. |
| Heading recall | Truth headings found as headings, whatever their level. |
| Tokens / ground truth | Estimated tokens of the output divided by those of the truth. Below 1 can mean lost content as well as a compact output, so it is not ranked. |
| Seconds per page | Time of the successful engine attempt divided by pages, as a median. |

The report has **no overall score**: which engine is better depends on what the documents
contain. It shows every metric for all documents, per category and per document; means
are taken only over documents that every compared run converted, and failures and
fallbacks are listed separately. Values are bold only where runs differ.

## Caveats

- The documents are generated by LaTeX with Computer Modern fonts. Real documents (other
  fonts, Word exports, scanned books) may behave differently; the scores are evidence about
  this corpus, not universal rankings.
- The first document of a run includes starting the engine and loading its models, hence
  medians for speed. Speeds depend on the machine; compare them only between runs on the
  same machine (the report notes when machines differ).
- Token numbers are local estimates with the chosen tokenizer, not measured API usage.
- Engines with stochastic components may score slightly differently from run to run.
