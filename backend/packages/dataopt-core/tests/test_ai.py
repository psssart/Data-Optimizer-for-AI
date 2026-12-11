"""AI-assisted optimization: masking, rewrite checks, providers and the task runner."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator, Sequence
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import ValidationError

from dataopt.core.ai import (
    AI_DIR,
    AI_NOTE,
    AI_NOTE_MEANING_CHECKED,
    MAX_PROMPT_CHARS,
    AIRunConflict,
    AIRunManager,
    AIRunNotFound,
    AIRunState,
    AISettings,
    Completion,
    CompressTask,
    MeaningVerdict,
    Message,
    OpenAICompatibleProvider,
    ParagraphStatus,
    ProviderConfig,
    ProviderError,
    RunStatus,
    ScriptedProvider,
    Usage,
    check_rewrite,
    configured_task,
    is_loopback_url,
    mask,
    paragraphs,
    parse_meaning,
    provider_statuses,
    read_ai_result,
    run_ai_task,
    unmask,
)
from dataopt.core.settings import Settings

PROSE = (
    "This is really a very long paragraph that really talks about the value 3.14 and "
    "the code `x = 1` and the formula $a^2 + b^2$ and a [link](https://example.org/a) "
    "and it really goes on for quite a while so that it is long enough to be sent."
)
DOCUMENT = f"""# Title

{PROSE}

Short line.

| a | b |
|---|---|
| 1 | 2 |

```python
print("really")
```

$$
x = really
$$

{PROSE.replace("3.14", "42")}
"""


def _shorter(messages: Sequence[Message]) -> str:
    return messages[-1].content.replace("really ", "")


# --- paragraphs and masking -------------------------------------------------------------


def test_only_prose_paragraphs_are_candidates() -> None:
    found = paragraphs(DOCUMENT)
    sendable = [p for p in found if p.skip is None]
    assert [p.start for p in sendable] == [2, 4, 18]
    assert {p.skip for p in found} == {None, "table"}
    assert all("print" not in p.text and "$$" not in p.text for p in found)


def test_mask_keeps_code_math_links_and_urls() -> None:
    masked = mask(PROSE)
    assert masked.kept == ["`x = 1`", "$a^2 + b^2$", "](https://example.org/a)"]
    assert "`" not in masked.text and "https" not in masked.text
    assert unmask(masked.text, masked.kept) == PROSE
    assert unmask("⟦9⟧", masked.kept) == "⟦9⟧"  # invented: left as it is


def test_check_accepts_a_faithful_rewrite() -> None:
    masked = mask(PROSE)
    assert check_rewrite(masked, masked.text.replace("really ", "")) == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda t: "", "empty"),
        (lambda t: t.replace("⟦1⟧", ""), "Lost parts"),
        (lambda t: t + " ⟦1⟧", "Repeated or invented"),
        (lambda t: t + " ⟦7⟧", "Repeated or invented"),
        (lambda t: t.replace("⟦2⟧", "⟦2"), "Broken placeholders"),
        (lambda t: t.replace("3.14", "3.15"), "Numbers changed (missing 3.14; new 3.15)"),
        (lambda t: t.replace("talks", "talks\n\nabout"), "Split"),
        (lambda t: "# " + t, "Adds headings"),
        (lambda t: "- " + t, "List or quote markers"),
    ],
)
def test_check_rejects(change: Any, reason: str) -> None:
    masked = mask(PROSE)
    reasons = check_rewrite(masked, change(masked.text))
    assert any(reason in r for r in reasons), reasons


# --- the runner -------------------------------------------------------------------------


def _raw_dir(tmp_path: Path, markdown: str = DOCUMENT) -> Path:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(parents=True)
    (raw_dir / "raw.md").write_text(markdown, encoding="utf-8")
    blocks = [
        {
            "id": "b1",
            "type": "paragraph",
            "text": "This is really a very long paragraph",
            "page": 1,
        },
        {"id": "b2", "type": "paragraph", "text": "Short line.", "page": 2},
    ]
    (raw_dir / "document.json").write_text(json.dumps({"blocks": blocks}), encoding="utf-8")
    return raw_dir


def test_run_rewrites_checks_and_stores_apart(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    provider = ScriptedProvider(
        lambda m: Completion(text=_shorter(m), usage=Usage(prompt_tokens=10, completion_tokens=5))
    )
    progress: list[tuple[int, int]] = []
    result = run_ai_task(
        raw_dir, CompressTask(), provider, min_chars=100, progress=lambda *a: progress.append(a)
    )
    record = result.record
    assert record.status is RunStatus.COMPLETED and record.input == "raw"
    assert record.counts == {"rewritten": 2}
    assert record.skipped == {"table": 1, "too_short": 1}
    assert [p.page for p in record.paragraphs] == [1, 2]
    assert record.usage == Usage(prompt_tokens=20, completion_tokens=10)
    assert record.estimated_tokens_after < record.estimated_tokens_before
    assert progress[-1] == (2, 2)
    # Only prose was sent, masked.
    sent = [r[-1].content for r in provider.requests]
    assert len(sent) == 2 and all("`" not in s and "https" not in s for s in sent)
    # The kept parts are back, the protected regions untouched.
    assert "really" not in result.text.split("```")[0]
    assert 'print("really")' in result.text and "x = really" in result.text
    assert "`x = 1`" in result.text and "[link](https://example.org/a)" in result.text
    # Stored apart; raw.md untouched.
    assert (raw_dir / "raw.md").read_text(encoding="utf-8") == DOCUMENT
    assert (raw_dir / AI_DIR / "compress.md").read_text(encoding="utf-8") == result.text
    stored = read_ai_result(raw_dir, CompressTask())
    assert stored is not None and not stored.stale and stored.text == result.text


def test_rejected_answers_keep_the_original(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    answers = iter(
        [
            Completion(text=PROSE.replace("3.14", "3")),  # unmasked and a number changed
            Completion(text="cut", truncated=True),
        ]
    )
    result = run_ai_task(raw_dir, CompressTask(), ScriptedProvider(lambda m: next(answers)))
    statuses = [p.status for p in result.record.paragraphs]
    assert statuses == [ParagraphStatus.REJECTED, ParagraphStatus.REJECTED]
    assert any("Numbers changed" in r for r in result.record.paragraphs[0].reasons)
    assert "cut off" in result.record.paragraphs[1].reasons[0]
    assert result.text == DOCUMENT


def test_not_shorter_is_rejected(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    result = run_ai_task(raw_dir, CompressTask(), ScriptedProvider(lambda m: m[-1].content))
    assert result.record.counts == {"rejected": 2}
    assert result.record.paragraphs[0].reasons == ["Not shorter."]
    assert result.text == DOCUMENT


# --- meaning check ----------------------------------------------------------------------


def _judging(verdict: str) -> ScriptedProvider:
    """Shortens prose; answers a meaning check with ``verdict``."""

    def answer(messages: Sequence[Message]) -> Completion:
        if messages[-1].content.startswith("ORIGINAL:"):
            return Completion(text=verdict, usage=Usage(prompt_tokens=7, completion_tokens=1))
        return Completion(
            text=_shorter(messages), usage=Usage(prompt_tokens=10, completion_tokens=5)
        )

    return ScriptedProvider(answer)


@pytest.mark.parametrize(
    ("text", "verdict", "issues"),
    [
        ("SAME", MeaningVerdict.SAME, []),
        ("**Same.**", MeaningVerdict.SAME, []),
        ("```\nSAME\n```", MeaningVerdict.SAME, []),
        (
            "DIFFERENT\n- 'should' became 'must'\n\n* drops 'well'",
            MeaningVerdict.DIFFERENT,
            ["'should' became 'must'", "drops 'well'"],
        ),
        ("Different", MeaningVerdict.DIFFERENT, []),
        ("The rewrite looks the same to me.", MeaningVerdict.UNCLEAR, []),
        ("SAMEISH", MeaningVerdict.UNCLEAR, []),
        ("", MeaningVerdict.UNCLEAR, []),
    ],
)
def test_parse_meaning(text: str, verdict: MeaningVerdict, issues: list[str]) -> None:
    assert parse_meaning(text) == (verdict, issues)


def test_meaning_check_is_off_by_default(tmp_path: Path) -> None:
    provider = _judging("DIFFERENT")
    result = run_ai_task(_raw_dir(tmp_path), CompressTask(), provider, min_chars=100)
    assert len(provider.requests) == 2 and result.record.counts == {"rewritten": 2}
    assert not result.record.meaning_checked and result.record.note == AI_NOTE
    assert all(p.meaning is None for p in result.record.paragraphs)


def test_meaning_check_accepts_same(tmp_path: Path) -> None:
    provider = _judging("SAME")
    result = run_ai_task(
        _raw_dir(tmp_path), CompressTask(), provider, min_chars=100, check_meaning=True
    )
    record = result.record
    assert record.counts == {"rewritten": 2}
    assert record.meaning_checked and record.note == AI_NOTE_MEANING_CHECKED
    assert all(p.meaning and p.meaning.verdict is MeaningVerdict.SAME for p in record.paragraphs)
    # Both requests counted; the check compares the masked texts.
    assert record.usage == Usage(prompt_tokens=34, completion_tokens=12)
    checks = [r[-1].content for r in provider.requests if r[-1].content.startswith("ORIGINAL:")]
    assert len(checks) == 2 and all("`" not in c and "\nREWRITE:\n" in c for c in checks)


def test_meaning_check_rejects_different_and_unclear(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    different = run_ai_task(
        raw_dir, CompressTask(), _judging("DIFFERENT\n- drops 'really'"), check_meaning=True
    )
    assert different.record.counts == {"rejected": 2}
    assert different.record.paragraphs[0].reasons == ["Meaning changed: drops 'really'"]
    assert different.record.paragraphs[0].meaning.issues == ["drops 'really'"]  # type: ignore[union-attr]
    assert different.text == DOCUMENT

    unclear = run_ai_task(raw_dir, CompressTask(), _judging("Hmm."), check_meaning=True)
    assert unclear.record.paragraphs[0].reasons == ["Meaning check gave no clear answer."]
    assert unclear.text == DOCUMENT


def test_meaning_check_skips_answers_already_rejected(tmp_path: Path) -> None:
    provider = ScriptedProvider(lambda m: m[-1].content)  # never shorter
    result = run_ai_task(_raw_dir(tmp_path), CompressTask(), provider, check_meaning=True)
    assert result.record.paragraphs[0].reasons == ["Not shorter."]
    assert result.record.paragraphs[0].meaning is None and len(provider.requests) == 2


def test_meaning_check_failure_keeps_the_original(tmp_path: Path) -> None:
    def answer(messages: Sequence[Message]) -> str:
        if messages[-1].content.startswith("ORIGINAL:"):
            raise ProviderError("timeout", "Timed out.")
        return _shorter(messages)

    result = run_ai_task(
        _raw_dir(tmp_path),
        CompressTask(),
        ScriptedProvider(answer),
        check_meaning=True,
        max_failures=2,
    )
    assert result.record.status is RunStatus.FAILED
    assert result.record.paragraphs[0].reasons == ["Meaning check failed: Timed out."]
    assert result.text == DOCUMENT


def test_fatal_error_stops_and_cancel(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)

    def refuse(messages: Sequence[Message]) -> str:
        raise ProviderError("auth_failed", "HTTP 401", fatal=True)

    result = run_ai_task(raw_dir, CompressTask(), ScriptedProvider(refuse))
    assert result.record.status is RunStatus.FAILED and result.record.message == "HTTP 401"
    assert result.record.counts == {"failed": 1, "not_sent": 1}
    assert result.text == DOCUMENT

    provider = ScriptedProvider(_shorter)
    cancelled = run_ai_task(raw_dir, CompressTask(), provider, cancel=lambda: True)
    assert cancelled.record.status is RunStatus.CANCELLED and provider.requests == []
    assert cancelled.record.counts == {"not_sent": 2}


def test_repeated_failures_stop_the_run(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)

    def busy(messages: Sequence[Message]) -> str:
        raise ProviderError("provider_error", "HTTP 503")

    result = run_ai_task(raw_dir, CompressTask(), ScriptedProvider(busy), max_failures=2)
    assert result.record.status is RunStatus.FAILED
    assert "2 requests in a row failed" in (result.record.message or "")


def test_custom_prompt_is_sent_recorded_and_makes_older_results_stale(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    default = CompressTask()
    assert not default.custom_prompt and default.prompt == default.info().default_prompt
    run_ai_task(raw_dir, default, ScriptedProvider(_shorter))

    custom = configured_task("compress", {"compress": "Shorten it."})
    assert custom.custom_prompt and custom.prompt == "Shorten it."
    stored = read_ai_result(raw_dir, custom)
    assert stored is not None and stored.stale  # made with the default prompt

    provider = ScriptedProvider(_shorter)
    result = run_ai_task(raw_dir, custom, provider)
    assert provider.requests[0][0].content == "Shorten it."
    assert result.record.prompt == "Shorten it." and result.record.custom_prompt
    stored = read_ai_result(raw_dir, custom)
    assert stored is not None and not stored.stale
    stored = read_ai_result(raw_dir, default)  # prompt reset to the default
    assert stored is not None and stored.stale

    same_as_default = configured_task("compress", {"compress": default.prompt})
    assert not same_as_default.custom_prompt
    assert configured_task("compress", {}).prompt == default.prompt


def test_record_without_prompt_counts_as_the_default(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    run_ai_task(raw_dir, CompressTask(), ScriptedProvider(_shorter))
    path = raw_dir / AI_DIR / "compress.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["prompt"], data["custom_prompt"]
    path.write_text(json.dumps(data), encoding="utf-8")
    stored = read_ai_result(raw_dir, CompressTask())
    assert stored is not None and not stored.stale
    stored = read_ai_result(raw_dir, CompressTask("Other."))
    assert stored is not None and stored.stale


@pytest.mark.parametrize("prompt", ["", "  \n", "x" * (MAX_PROMPT_CHARS + 1)])
def test_settings_reject_empty_or_huge_prompts(prompt: str) -> None:
    with pytest.raises(ValidationError):
        AISettings(prompts={"compress": prompt})


def test_result_is_stale_when_the_input_changes(tmp_path: Path) -> None:
    raw_dir = _raw_dir(tmp_path)
    run_ai_task(raw_dir, CompressTask(), ScriptedProvider(_shorter))
    (raw_dir / "raw.md").write_text(DOCUMENT + "\nMore.\n", encoding="utf-8")
    stored = read_ai_result(raw_dir, CompressTask())
    assert stored is not None and stored.stale

    (raw_dir / AI_DIR / "compress.md").write_text("tampered", encoding="utf-8")
    assert read_ai_result(raw_dir, CompressTask()) is None


# --- providers ----------------------------------------------------------------------------


def test_loopback_detection() -> None:
    assert is_loopback_url("http://127.0.0.1:11434/v1")
    assert is_loopback_url("http://localhost:8080")
    assert is_loopback_url("http://[::1]:1234/v1")
    assert not is_loopback_url("https://api.example.com/v1")
    assert not is_loopback_url("http://localhost.example.com")


def test_remote_needs_permission_and_keys_come_from_the_environment() -> None:
    remote = ProviderConfig(id="r", base_url="https://api.example.com/v1/", model="m")
    assert remote.base_url == "https://api.example.com/v1"
    with pytest.raises(ProviderError) as refused:
        OpenAICompatibleProvider(remote, env={})
    assert refused.value.code == "remote_not_allowed" and refused.value.fatal

    keyed = remote.model_copy(update={"allow_remote": True, "api_key_env": "MY_KEY"})
    with pytest.raises(ProviderError) as missing:
        OpenAICompatibleProvider(keyed, env={})
    assert missing.value.code == "missing_api_key"
    assert OpenAICompatibleProvider(keyed, env={"MY_KEY": "k"}).info().local is False


def test_provider_config_validation() -> None:
    with pytest.raises(ValidationError):
        ProviderConfig(id="Bad Id", base_url="http://127.0.0.1", model="m")
    with pytest.raises(ValidationError):
        ProviderConfig(id="a", base_url="ftp://127.0.0.1", model="m")
    with pytest.raises(ValidationError):
        ProviderConfig(id="a", base_url="http://user:pw@127.0.0.1", model="m")
    with pytest.raises(ValidationError):
        ProviderConfig(id="a", base_url="http://127.0.0.1", model="m", api_key_env="NOT VALID")


def test_ai_settings() -> None:
    local = ProviderConfig(id="local", base_url="http://127.0.0.1:11434/v1", model="m")
    remote = ProviderConfig(id="remote", base_url="https://api.example.com/v1", model="m")
    settings = AISettings(providers=[local, remote], default_provider="local")
    assert settings.provider(None) == local and settings.provider("remote") == remote
    with pytest.raises(ValidationError):
        AISettings(providers=[local, local])
    with pytest.raises(ValidationError):
        AISettings(providers=[local], default_provider="other")
    statuses = provider_statuses(settings, env={})
    assert [(s.config.id, s.usable, s.default) for s in statuses] == [
        ("local", True, True),
        ("remote", False, False),
    ]
    # Settings round-trip with the new section, and old files without it still load.
    full = Settings(ai=settings)
    assert Settings.model_validate_json(full.model_dump_json()) == full
    assert Settings.model_validate({}).ai == AISettings()


class _Handler(BaseHTTPRequestHandler):
    answers: ClassVar[list[tuple[int, dict[str, Any]]]] = []
    received: ClassVar[list[tuple[dict[str, str], dict[str, Any]]]] = []

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).received.append((dict(self.headers), body))
        status, data = type(self).answers.pop(0)
        payload = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[str]:
    _Handler.answers, _Handler.received = [], []
    httpd = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    httpd.shutdown()
    httpd.server_close()


def test_openai_compatible_provider(server: str) -> None:
    config = ProviderConfig(id="local", base_url=server, model="tiny", api_key_env="K")
    provider = OpenAICompatibleProvider(config, env={"K": "secret"})
    _Handler.answers = [
        (
            200,
            {
                "model": "tiny-q4",
                "choices": [{"message": {"content": "short"}, "finish_reason": "length"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        ),
        (401, {"error": "no"}),
        (503, {"error": "busy"}),
        (200, {"choices": []}),
    ]
    completion = provider.complete([Message(role="user", content="long")], max_tokens=50)
    assert completion.text == "short" and completion.truncated and completion.model == "tiny-q4"
    assert completion.usage == Usage(prompt_tokens=12, completion_tokens=3)
    headers, body = _Handler.received[0]
    assert headers["Authorization"] == "Bearer secret"
    assert body["model"] == "tiny" and body["max_tokens"] == 50 and body["temperature"] == 0

    codes = []
    for _ in range(3):
        with pytest.raises(ProviderError) as error:
            provider.complete([Message(role="user", content="x")], max_tokens=50)
        codes.append((error.value.code, error.value.fatal))
    assert codes == [("auth_failed", True), ("provider_error", False), ("bad_response", False)]


def test_unreachable_provider_is_fatal() -> None:
    config = ProviderConfig(id="local", base_url="http://127.0.0.1:9/v1", model="m", timeout_s=5)
    with pytest.raises(ProviderError) as error:
        OpenAICompatibleProvider(config).complete(
            [Message(role="user", content="x")], max_tokens=20
        )
    assert error.value.code == "unreachable" and error.value.fatal


# --- background runs --------------------------------------------------------------------


def test_run_manager_runs_one_at_a_time_and_cancels(tmp_path: Path) -> None:
    gate = threading.Event()
    entered = threading.Event()

    def blocking(messages: Sequence[Message]) -> str:
        entered.set()
        gate.wait(5)
        return _shorter(messages)

    first, second = _raw_dir(tmp_path / "a"), _raw_dir(tmp_path / "b")
    manager = AIRunManager()
    try:
        running = manager.start(
            raw_dir=first,
            file="a.pdf",
            provider=ScriptedProvider(blocking),
            output="/out",
            task=CompressTask(),
            provider_id="p",
        )
        queued = manager.start(
            raw_dir=second,
            file="b.pdf",
            provider=ScriptedProvider(_shorter),
            output="/out",
            task=CompressTask(),
            provider_id="p",
        )
        with pytest.raises(AIRunConflict):
            manager.start(
                raw_dir=first,
                file="a.pdf",
                provider=ScriptedProvider(_shorter),
                output="/out",
                task=CompressTask(),
                provider_id="p",
            )
        assert entered.wait(5)
        assert manager.get(running.id).state is AIRunState.RUNNING
        assert manager.get(running.id).total == 2

        assert manager.cancel(queued.id).state is AIRunState.CANCELLED
        manager.cancel(running.id)
        gate.set()
        done = manager.wait(running.id)
        assert done.state is AIRunState.CANCELLED and done.message == "Cancelled."
        assert done.counts == {"rewritten": 1, "not_sent": 1}
        # A cancelled run keeps what it did, marked so; the queued one never ran.
        stored = read_ai_result(first, CompressTask())
        assert stored is not None and stored.record.status is RunStatus.CANCELLED
        assert read_ai_result(second, CompressTask()) is None
        assert [r.id for r in manager.list(file="a.pdf")] == [running.id]
        assert [r.id for r in manager.list()] == [queued.id, running.id]
        with pytest.raises(AIRunNotFound):
            manager.get("nope")
    finally:
        gate.set()
        manager.close(5)


def test_run_manager_reports_failures(tmp_path: Path) -> None:
    def down(messages: Sequence[Message]) -> str:
        raise ProviderError("unreachable", "Server down.", fatal=True)

    manager = AIRunManager()
    try:
        failed = manager.start(
            raw_dir=_raw_dir(tmp_path / "a"),
            file="a.pdf",
            provider=ScriptedProvider(down),
            output="/out",
            task=CompressTask(),
            provider_id="p",
        )
        assert manager.wait(failed.id).state is AIRunState.FAILED
        assert manager.get(failed.id).message == "Server down."
        empty = tmp_path / "empty"
        empty.mkdir()
        no_input = manager.start(
            raw_dir=empty,
            file="b.pdf",
            provider=ScriptedProvider(_shorter),
            output="/out",
            task=CompressTask(),
            provider_id="p",
        )
        run = manager.wait(no_input.id)
        assert run.state is AIRunState.FAILED and "Cannot read" in (run.message or "")
    finally:
        manager.close(5)
    with pytest.raises(RuntimeError):
        manager.start(
            raw_dir=tmp_path,
            file="c.pdf",
            provider=ScriptedProvider(_shorter),
            output="/out",
            task=CompressTask(),
            provider_id="p",
        )
