"""Tokenizers for token estimates, and the local copies of their vocabularies.

Every count made here is an estimate of what a model would read, made locally: nothing
is sent to a provider. ``approx`` needs nothing and is always available. The BPE
vocabularies of OpenAI's tokenizers are public files; they are downloaded only when the
user asks for them, checked against a pinned SHA-256 and stored in the app data
directory (``tokenizers/<id>.tiktoken``). Loading never downloads anything.

Anthropic publishes no local tokenizer for current Claude models, so none is offered:
the only way to know their counts is the provider's token-counting API (a measurement,
not an estimate, and a future feature).
"""

from __future__ import annotations

import base64
import hashlib
import math
import threading
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from dataopt.core.fsutil import atomic_write_bytes

TOKENIZERS_DIR = "tokenizers"
DEFAULT_TOKENIZER = "approx"
MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024
DOWNLOAD_TIMEOUT_S = 60.0


class TokenizerError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TokenMethod(StrEnum):
    """How a count was estimated. Both are estimates: neither is measured API usage."""

    APPROXIMATION = "approximation"
    """No tokenizer: UTF-8 bytes divided by four."""
    TOKENIZER = "tokenizer"
    """A local copy of the provider's tokenizer, on the text alone (no chat formatting)."""


class Tokenizer(Protocol):
    id: str
    method: TokenMethod

    def count(self, text: str) -> int: ...


@dataclass(frozen=True)
class TokenizerSpec:
    id: str
    name: str
    description: str
    method: TokenMethod
    url: str | None = None
    sha256: str | None = None
    size: int | None = None
    """Bytes of the vocabulary file; exact, since the file is pinned by its hash."""
    pat_str: str = ""
    special_tokens: dict[str, int] = field(default_factory=dict)
    license: str | None = None

    @property
    def file_name(self) -> str:
        return f"{self.id}.tiktoken"


class TokenizerState(StrEnum):
    AVAILABLE = "available"
    NOT_DOWNLOADED = "not_downloaded"
    BROKEN = "broken"
    """The stored file does not match the pinned hash; download it again."""


class TokenizerStatus(BaseModel):
    id: str
    name: str
    description: str
    method: TokenMethod
    state: TokenizerState
    downloadable: bool
    """Has a vocabulary file that must be downloaded once (and can be removed)."""
    size: int | None = None
    """Bytes of the vocabulary file, downloaded or not; ``None`` when there is none."""
    source_url: str | None
    license: str | None
    path: str | None
    """The stored vocabulary file, when downloaded."""


class ApproxTokenizer:
    """UTF-8 bytes / 4, rounded up: about one token per four characters of English text.

    Bytes rather than characters, so text in other scripts (two or three bytes per
    character, and more tokens per character too) is not grossly undercounted.
    """

    id = DEFAULT_TOKENIZER
    method = TokenMethod.APPROXIMATION

    def count(self, text: str) -> int:
        return math.ceil(len(text.encode("utf-8")) / 4)


class BpeTokenizer:
    """A tiktoken encoding built from a verified local vocabulary file."""

    method = TokenMethod.TOKENIZER

    def __init__(self, spec: TokenizerSpec, ranks: dict[bytes, int]) -> None:
        import tiktoken

        self.id = spec.id
        self._encoding = tiktoken.Encoding(
            name=spec.id,
            pat_str=spec.pat_str,
            mergeable_ranks=ranks,
            special_tokens=spec.special_tokens,
        )

    def count(self, text: str) -> int:
        # Special-token text in a document is ordinary text, never a control token.
        return len(self._encoding.encode_ordinary(text))


_O200K_PATTERN = "|".join(
    [
        r"""[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+(?i:'s|'t|'re|'ve|'m|'ll|'d)?""",
        r"""[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*(?i:'s|'t|'re|'ve|'m|'ll|'d)?""",
        r"""\p{N}{1,3}""",
        r""" ?[^\s\p{L}\p{N}]+[\r\n/]*""",
        r"""\s*[\r\n]+""",
        r"""\s+(?!\S)""",
        r"""\s+""",
    ]
)
_CL100K_PATTERN = (
    r"""'(?i:[sdmt]|ll|ve|re)|[^\r\n\p{L}\p{N}]?+\p{L}++|\p{N}{1,3}+| ?[^\s\p{L}\p{N}]++[\r\n]*+"""
    r"""|\s++$|\s*[\r\n]|\s+(?!\S)|\s"""
)
_OPENAI_FILES = "https://openaipublic.blob.core.windows.net/encodings"

TOKENIZERS: dict[str, TokenizerSpec] = {
    spec.id: spec
    for spec in [
        TokenizerSpec(
            id=DEFAULT_TOKENIZER,
            name="Approximate (no tokenizer)",
            description="UTF-8 bytes ÷ 4. Needs no download; a rough guide for any model.",
            method=TokenMethod.APPROXIMATION,
        ),
        TokenizerSpec(
            id="o200k_base",
            name="OpenAI o200k_base",
            description="Tokenizer of GPT-4o, GPT-4.1, o-series and later OpenAI models.",
            method=TokenMethod.TOKENIZER,
            url=f"{_OPENAI_FILES}/o200k_base.tiktoken",
            sha256="446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d",
            size=3_613_922,
            pat_str=_O200K_PATTERN,
            special_tokens={"<|endoftext|>": 199999, "<|endofprompt|>": 200018},
            license="MIT (tiktoken)",
        ),
        TokenizerSpec(
            id="cl100k_base",
            name="OpenAI cl100k_base",
            description="Tokenizer of GPT-4, GPT-3.5 Turbo and OpenAI embedding models.",
            method=TokenMethod.TOKENIZER,
            url=f"{_OPENAI_FILES}/cl100k_base.tiktoken",
            sha256="223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7",
            size=1_681_126,
            pat_str=_CL100K_PATTERN,
            special_tokens={
                "<|endoftext|>": 100257,
                "<|fim_prefix|>": 100258,
                "<|fim_middle|>": 100259,
                "<|fim_suffix|>": 100260,
                "<|endofprompt|>": 100276,
            },
            license="MIT (tiktoken)",
        ),
    ]
}


def known_tokenizer(value: str) -> str:
    """Validator of tokenizer ids in options and settings."""
    if value not in TOKENIZERS:
        raise ValueError(f"unknown tokenizer {value!r} (known: {', '.join(TOKENIZERS)})")
    return value


def _fetch(url: str) -> bytes:
    if not url.startswith("https://"):
        raise TokenizerError("download_failed", f"Refusing to download from {url}.")
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as response:
        data: bytes = response.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise TokenizerError("download_failed", f"{url} is larger than expected.")
    return data


def parse_ranks(data: bytes) -> dict[bytes, int]:
    """A ``.tiktoken`` file: one ``<base64 token> <rank>`` per line."""
    ranks: dict[bytes, int] = {}
    for number, line in enumerate(data.splitlines(), 1):
        if not line:
            continue
        try:
            token, rank = line.split()
            ranks[base64.b64decode(token, validate=True)] = int(rank)
        except ValueError as exc:
            raise TokenizerError("broken", f"Line {number} of the vocabulary is invalid.") from exc
    return ranks


class TokenizerManager:
    """The tokenizers known to the app, their downloads, and loaded instances.

    Thread-safe: the job queue and API requests share one manager.
    """

    def __init__(
        self,
        data_dir: Path,
        *,
        specs: dict[str, TokenizerSpec] | None = None,
        fetch: Callable[[str], bytes] = _fetch,
    ) -> None:
        self.data_dir = data_dir
        self.specs = TOKENIZERS if specs is None else specs
        self._fetch = fetch
        self._lock = threading.Lock()
        self._loaded: dict[str, Tokenizer] = {}

    @property
    def directory(self) -> Path:
        return self.data_dir / TOKENIZERS_DIR

    def spec(self, tokenizer_id: str) -> TokenizerSpec:
        try:
            return self.specs[tokenizer_id]
        except KeyError:
            known = ", ".join(self.specs)
            raise TokenizerError(
                "unknown_tokenizer", f"Unknown tokenizer {tokenizer_id!r} (known: {known})."
            ) from None

    def _path(self, spec: TokenizerSpec) -> Path:
        return self.directory / spec.file_name

    def _verified(self, spec: TokenizerSpec) -> bytes | None:
        """The stored vocabulary, or ``None`` when not downloaded; raises when broken."""
        try:
            data = self._path(spec).read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise TokenizerError("broken", f"Cannot read {self._path(spec)}: {exc}") from exc
        if hashlib.sha256(data).hexdigest() != spec.sha256:
            raise TokenizerError(
                "broken", f"{self._path(spec)} does not match its expected hash; download again."
            )
        return data

    def status(self, tokenizer_id: str) -> TokenizerStatus:
        spec = self.spec(tokenizer_id)
        downloadable = spec.url is not None
        state = TokenizerState.AVAILABLE
        if downloadable and tokenizer_id not in self._loaded:
            path = self._path(spec)
            if not path.exists():
                state = TokenizerState.NOT_DOWNLOADED
            else:
                try:
                    self._verified(spec)
                except TokenizerError:
                    state = TokenizerState.BROKEN
        return TokenizerStatus(
            id=spec.id,
            name=spec.name,
            description=spec.description,
            method=spec.method,
            state=state,
            downloadable=downloadable,
            size=spec.size,
            source_url=spec.url,
            license=spec.license,
            path=str(self._path(spec))
            if downloadable and state is not TokenizerState.NOT_DOWNLOADED
            else None,
        )

    def statuses(self) -> list[TokenizerStatus]:
        return [self.status(tokenizer_id) for tokenizer_id in self.specs]

    def get(self, tokenizer_id: str) -> Tokenizer:
        """A loaded tokenizer. Raises ``TokenizerError`` (``not_downloaded``, ``broken``)."""
        spec = self.spec(tokenizer_id)
        with self._lock:
            loaded = self._loaded.get(tokenizer_id)
            if loaded is not None:
                return loaded
            if spec.url is None:
                tokenizer: Tokenizer = ApproxTokenizer()
            else:
                data = self._verified(spec)
                if data is None:
                    raise TokenizerError(
                        "not_downloaded",
                        f"The {spec.name} tokenizer has not been downloaded "
                        f"(run: dataopt tokenizers download {spec.id}).",
                    )
                tokenizer = BpeTokenizer(spec, parse_ranks(data))
            self._loaded[tokenizer_id] = tokenizer
            return tokenizer

    def download(self, tokenizer_id: str) -> TokenizerStatus:
        """Download the vocabulary, verify its hash and store it. Idempotent."""
        spec = self.spec(tokenizer_id)
        if spec.url is None:
            return self.status(tokenizer_id)
        try:
            data = self._fetch(spec.url)
        except TokenizerError:
            raise
        except Exception as exc:
            raise TokenizerError(
                "download_failed", f"Cannot download {spec.url}: {type(exc).__name__}: {exc}"
            ) from exc
        digest = hashlib.sha256(data).hexdigest()
        if digest != spec.sha256:
            raise TokenizerError(
                "download_failed",
                f"{spec.url} does not match its expected SHA-256 (got {digest}); nothing stored.",
            )
        parse_ranks(data)
        with self._lock:
            atomic_write_bytes(self._path(spec), data)
            self._loaded.pop(tokenizer_id, None)
        return self.status(tokenizer_id)

    def remove(self, tokenizer_id: str) -> bool:
        """Delete a downloaded vocabulary. Returns ``False`` when there was none."""
        spec = self.spec(tokenizer_id)
        if spec.url is None:
            return False
        with self._lock:
            self._loaded.pop(tokenizer_id, None)
            try:
                self._path(spec).unlink()
            except FileNotFoundError:
                return False
        return True
