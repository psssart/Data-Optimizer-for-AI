"""Language-model providers for AI-assisted optimization.

One kind for now: an OpenAI-compatible chat-completions server, which local servers
(Ollama, llama.cpp ``llama-server``, LM Studio, vLLM) and most hosted services offer.
Nothing is sent anywhere unless a provider is configured and a task is started for it:

- Local first: a provider whose ``base_url`` is not a loopback address is refused unless
  it is explicitly configured with ``allow_remote`` (the text of the document leaves the
  machine). Loopback requests bypass proxy settings and never follow redirects.
- API keys are never stored: a provider names an environment variable to read it from.

Only the standard library is used, so the feature adds no dependency.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from enum import StrEnum
from typing import Literal, Protocol
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ProviderKind(StrEnum):
    OPENAI_COMPATIBLE = "openai_compatible"
    """``POST {base_url}/chat/completions`` (OpenAI's chat-completions format)."""


def is_loopback_url(url: str) -> bool:
    """The URL's host is this machine (``localhost`` or a loopback IP address)."""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class ProviderConfig(BaseModel):
    """A configured provider (``Settings.ai.providers``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    """Short name used to pick it (``dataopt ai run --provider``)."""
    name: str = ""
    kind: ProviderKind = ProviderKind.OPENAI_COMPATIBLE
    base_url: str
    """The API root, e.g. ``http://127.0.0.1:11434/v1`` for Ollama."""
    model: str
    api_key_env: str | None = None
    """Environment variable that holds the API key, if the server needs one. The key
    itself is never stored."""
    allow_remote: bool = False
    """Required for a server that is not on this machine: documents are sent to it."""
    timeout_s: float = Field(default=180, gt=0, le=3600)
    """Per request; local models on a CPU can be slow."""
    max_output_tokens: int = Field(default=2048, ge=16, le=65536)

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not _ID.match(value):
            raise ValueError("use 1-40 lowercase letters, digits, '-' or '_'")
        return value

    @field_validator("base_url")
    @classmethod
    def _url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http:// or https:// URL")
        if parts.username or parts.password:
            raise ValueError("must not contain credentials: use api_key_env")
        return value.rstrip("/")

    @field_validator("api_key_env")
    @classmethod
    def _env(cls, value: str | None) -> str | None:
        if value is not None and not _ENV_NAME.match(value):
            raise ValueError("must be an environment variable name")
        return value

    @property
    def label(self) -> str:
        return self.name or self.id

    @property
    def local(self) -> bool:
        return is_loopback_url(self.base_url)


class ProviderInfo(BaseModel):
    """What a result records about the provider that made it."""

    id: str
    kind: str
    model: str
    base_url: str
    local: bool
    """The server is on this machine; otherwise the text was sent elsewhere."""


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class Usage(BaseModel):
    """Tokens as reported by the provider: measured by it, unlike the local estimates."""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None

    def __add__(self, other: Usage) -> Usage:
        def add(a: int | None, b: int | None) -> int | None:
            return None if a is None and b is None else (a or 0) + (b or 0)

        return Usage(
            prompt_tokens=add(self.prompt_tokens, other.prompt_tokens),
            completion_tokens=add(self.completion_tokens, other.completion_tokens),
        )


class Completion(BaseModel):
    text: str
    model: str | None = None
    usage: Usage | None = None
    truncated: bool = False
    """The provider stopped at the output limit: the text is incomplete."""


class ProviderError(Exception):
    """A request failed. ``fatal`` errors (unreachable server, refused credentials, a
    remote server not allowed) stop a run; others only affect one request."""

    def __init__(self, code: str, message: str, *, fatal: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fatal = fatal


class LLMProvider(Protocol):
    def info(self) -> ProviderInfo: ...

    def complete(self, messages: Sequence[Message], *, max_tokens: int) -> Completion:
        """Raises :class:`ProviderError`."""
        ...


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class OpenAICompatibleProvider:
    def __init__(self, config: ProviderConfig, env: Mapping[str, str] | None = None) -> None:
        if not config.local and not config.allow_remote:
            raise ProviderError(
                "remote_not_allowed",
                f"{config.base_url} is not on this machine; documents would be sent to it. "
                "Set allow_remote on the provider to allow that.",
                fatal=True,
            )
        env = os.environ if env is None else env
        self._key: str | None = None
        if config.api_key_env:
            self._key = env.get(config.api_key_env) or None
            if self._key is None:
                raise ProviderError(
                    "missing_api_key",
                    f"The environment variable {config.api_key_env} is not set.",
                    fatal=True,
                )
        self.config = config
        handlers: list[urllib.request.BaseHandler] = [_NoRedirects()]
        if config.local:
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    def info(self) -> ProviderInfo:
        c = self.config
        return ProviderInfo(
            id=c.id, kind=c.kind.value, model=c.model, base_url=c.base_url, local=c.local
        )

    def complete(self, messages: Sequence[Message], *, max_tokens: int) -> Completion:
        body = {
            "model": self.config.model,
            "messages": [m.model_dump() for m in messages],
            "temperature": 0,
            "max_tokens": min(max_tokens, self.config.max_output_tokens),
            "stream": False,
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        request = urllib.request.Request(
            f"{self.config.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.config.timeout_s) as response:
                data = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise _http_error(exc) from exc
        except TimeoutError as exc:
            raise ProviderError("timeout", "The provider did not answer in time.") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise ProviderError("timeout", "The provider did not answer in time.") from exc
            raise ProviderError(
                "unreachable", f"Cannot reach {self.config.base_url}: {exc.reason}", fatal=True
            ) from exc
        except (OSError, ValueError) as exc:
            raise ProviderError("bad_response", f"Unreadable response: {exc}") from exc
        return _completion(data)


def _http_error(exc: urllib.error.HTTPError) -> ProviderError:
    try:
        detail = exc.read(2000).decode("utf-8", "replace").strip()
    except OSError:
        detail = ""
    message = f"HTTP {exc.code}" + (f": {detail}" if detail else "")
    if exc.code in (401, 403):
        return ProviderError("auth_failed", message, fatal=True)
    if 300 <= exc.code < 400:
        return ProviderError("redirected", f"{message} (redirects are not followed)", fatal=True)
    if exc.code in (400, 404, 405, 422):
        return ProviderError("bad_request", message, fatal=True)
    return ProviderError("provider_error", message)


def _completion(data: object) -> Completion:
    text = choice = None
    if isinstance(data, dict):
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            pass
    if not isinstance(data, dict) or not isinstance(choice, dict) or not isinstance(text, str):
        raise ProviderError("bad_response", "The response has no message text.")
    usage = data.get("usage")
    return Completion(
        text=text,
        model=data.get("model") if isinstance(data.get("model"), str) else None,
        usage=Usage(
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )
        if isinstance(usage, dict)
        else None,
        truncated=choice.get("finish_reason") == "length",
    )


class ScriptedProvider:
    """Answers with a function of the request: for tests and for trying tasks offline."""

    def __init__(
        self, answer: Callable[[Sequence[Message]], str | Completion], model: str = "scripted"
    ) -> None:
        self._answer = answer
        self._model = model
        self.requests: list[list[Message]] = []

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            id="scripted", kind="scripted", model=self._model, base_url="", local=True
        )

    def complete(self, messages: Sequence[Message], *, max_tokens: int) -> Completion:
        self.requests.append(list(messages))
        answer = self._answer(messages)
        return answer if isinstance(answer, Completion) else Completion(text=answer)


def open_provider(config: ProviderConfig, env: Mapping[str, str] | None = None) -> LLMProvider:
    """A provider for a configuration (``ProviderError`` if it may not or cannot be used)."""
    return OpenAICompatibleProvider(config, env)


MAX_PROMPT_CHARS = 20_000


class AISettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    providers: list[ProviderConfig] = []
    default_provider: str | None = None
    prompts: dict[str, str] = {}
    """Custom system prompts by task id; a task without one uses its default prompt."""

    @model_validator(mode="after")
    def _ids(self) -> AISettings:
        ids = [p.id for p in self.providers]
        if len(ids) != len(set(ids)):
            raise ValueError("provider ids must be unique")
        if self.default_provider is not None and self.default_provider not in ids:
            raise ValueError(f"default_provider {self.default_provider!r} is not configured")
        for task_id, prompt in self.prompts.items():
            if not prompt.strip():
                raise ValueError(f"the {task_id} prompt is empty")
            if len(prompt) > MAX_PROMPT_CHARS:
                raise ValueError(
                    f"the {task_id} prompt is longer than {MAX_PROMPT_CHARS} characters"
                )
        return self

    def provider(self, provider_id: str | None) -> ProviderConfig | None:
        wanted = provider_id or self.default_provider
        return next((p for p in self.providers if p.id == wanted), None)


class ProviderStatus(BaseModel):
    """A configured provider and whether it can be used now (nothing is sent to check)."""

    config: ProviderConfig
    local: bool
    default: bool
    usable: bool
    problem: str | None = None
    """Why it cannot be used (remote not allowed, API key variable not set)."""


def provider_statuses(
    settings: AISettings, env: Mapping[str, str] | None = None
) -> list[ProviderStatus]:
    statuses = []
    for config in settings.providers:
        try:
            open_provider(config, env)
            problem = None
        except ProviderError as exc:
            problem = exc.message
        statuses.append(
            ProviderStatus(
                config=config,
                local=config.local,
                default=config.id == settings.default_provider,
                usable=problem is None,
                problem=problem,
            )
        )
    return statuses
