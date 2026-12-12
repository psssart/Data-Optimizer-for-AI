"""Token estimates of one converted file, cached as ``tokens.json`` in its raw directory.

Four texts are counted with the same tokenizer:

- ``source``: the source's own text (``baseline.json``: a PDF's text layer, a
  presentation's slide text and notes), the text before conversion. PDF pages without
  a text layer (scanned pages) add nothing, so it is a lower bound when there are any;
  they are counted in ``source_pages_without_text``. Empty slides are empty, not
  unknown, and are not counted there.
- ``raw``: the engine's Markdown (``raw.md``).
- ``optimized``: the optimized Markdown, only when its verification vouches for it.
- ``exported``: what is exported, the optimized Markdown if there is one, else the raw.

``saved`` is ``raw - exported``: the estimated reduction by optimization. Every number
is an estimate made by a local tokenizer (or an approximation) on the text alone, not a
count measured by a provider's API, which adds message formatting and may differ.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from dataopt.core.fsutil import atomic_write_text
from dataopt.core.inspection import BaselineSource
from dataopt.core.optimize import read_optimized
from dataopt.core.tokens.tokenizers import Tokenizer, TokenMethod

TOKENS_JSON = "tokens.json"
TOKENS_VERSION = 2
"""Bumped when counting changes, so cached counts are made again."""

_RAW_MARKDOWN = "raw.md"
_BASELINE_JSON = "baseline.json"


class TokenInputError(RuntimeError):
    """The raw output cannot be read."""


class TokenCounts(BaseModel):
    """Estimated tokens of one converted file. Never measured API usage."""

    tokenizer: str
    method: TokenMethod
    source: int | None
    """The source's own text; ``None`` when it was not stored."""
    source_pages: int = 0
    source_pages_without_text: int = 0
    raw: int
    optimized: int | None
    """``None`` when there is no verified optimized Markdown."""
    exported: int
    saved: int
    """``raw - exported``; negative if the exported Markdown has more tokens."""
    reduction_percent: float
    """``saved`` as a percentage of ``raw`` (0 when ``raw`` is 0)."""


class _Cached(BaseModel):
    inputs_sha256: str
    counts: TokenCounts


class _TokensFile(BaseModel):
    version: int
    tokenizers: dict[str, _Cached] = {}


def percent(saved: int, total: int) -> float:
    return round(100 * saved / total, 1) if total else 0.0


def _source(raw_dir: Path) -> tuple[str | None, int, int]:
    """The source text joined page by page, the page count and the pages whose text is
    unknown (no text layer)."""
    try:
        data = json.loads((raw_dir / _BASELINE_JSON).read_text(encoding="utf-8"))
        pages = [str(p["text"]) for p in data.get("pages", [])]
        source = BaselineSource(data.get("source", BaselineSource.PDF_TEXT_LAYER))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, 0, 0
    unknown = 0 if source.exact else sum(not p.strip() for p in pages)
    return "\n\n".join(pages), len(pages), unknown


def _digest(*texts: str | None) -> str:
    sha = hashlib.sha256(f"v{TOKENS_VERSION}".encode())
    for text in texts:
        data = b"\0none" if text is None else text.encode("utf-8")
        sha.update(hashlib.sha256(data).digest())
    return sha.hexdigest()


def _read_file(raw_dir: Path) -> _TokensFile:
    try:
        stored = _TokensFile.model_validate_json((raw_dir / TOKENS_JSON).read_bytes())
    except (OSError, ValidationError):
        return _TokensFile(version=TOKENS_VERSION)
    return stored if stored.version == TOKENS_VERSION else _TokensFile(version=TOKENS_VERSION)


def count_tokens(raw_dir: Path, tokenizer: Tokenizer) -> TokenCounts:
    """Count the file's texts, or return the cached counts when none of them changed.

    The cache is only an optimization: if it cannot be written, the counts are still
    returned. Raises ``TokenInputError`` when ``raw.md`` cannot be read.
    """
    try:
        raw = (raw_dir / _RAW_MARKDOWN).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TokenInputError(f"Cannot read {raw_dir / _RAW_MARKDOWN}: {exc}") from exc
    source, pages, empty_pages = _source(raw_dir)
    optimized = read_optimized(raw_dir)
    digest = _digest(source, raw, optimized)

    stored = _read_file(raw_dir)
    cached = stored.tokenizers.get(tokenizer.id)
    if cached is not None and cached.inputs_sha256 == digest:
        return cached.counts

    raw_tokens = tokenizer.count(raw)
    optimized_tokens = None if optimized is None else tokenizer.count(optimized)
    exported = raw_tokens if optimized_tokens is None else optimized_tokens
    counts = TokenCounts(
        tokenizer=tokenizer.id,
        method=tokenizer.method,
        source=None if source is None else tokenizer.count(source),
        source_pages=pages,
        source_pages_without_text=empty_pages,
        raw=raw_tokens,
        optimized=optimized_tokens,
        exported=exported,
        saved=raw_tokens - exported,
        reduction_percent=percent(raw_tokens - exported, raw_tokens),
    )
    stored.tokenizers[tokenizer.id] = _Cached(inputs_sha256=digest, counts=counts)
    with contextlib.suppress(OSError):
        atomic_write_text(raw_dir / TOKENS_JSON, stored.model_dump_json(indent=2) + "\n")
    return counts
