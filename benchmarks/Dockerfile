# TeX Live for building the benchmark PDFs (`dataopt bench build --docker <image>`).
# Only pdflatex and the packages the generated .tex files use; no network at build time.
#
#   docker build -t dataopt-bench-tex benchmarks
FROM debian:trixie-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        texlive-latex-base \
        texlive-latex-recommended \
        texlive-fonts-recommended \
        texlive-lang-cyrillic \
        cm-super \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work
