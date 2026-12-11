"""Run an AI task on a stored conversion, next to it and apart from everything else.

The input is the exported text (the verified optimized Markdown, else ``raw.md``); the
output goes to ``ai/<task>.md`` with its record ``ai/<task>.json`` in the raw directory.
``raw.md``, the optimization result and the export are never touched, and an AI result
is never exported automatically. Every paragraph sent is recorded with the answer and,
when it was not used, why: a rejected or failed paragraph keeps its original text.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from dataopt.core.ai.meaning import (
    MEANING_MAX_TOKENS,
    MeaningCheck,
    meaning_messages,
    meaning_reasons,
    parse_meaning,
)
from dataopt.core.ai.paragraphs import check_rewrite, clean_answer, mask, paragraphs, unmask
from dataopt.core.ai.providers import LLMProvider, ProviderError, ProviderInfo, Usage
from dataopt.core.ai.tasks import AITask
from dataopt.core.fsutil import atomic_write_text
from dataopt.core.optimize.models import OptimizeInput, normalize_line_endings
from dataopt.core.optimize.optimizer import read_optimized
from dataopt.core.tokens import ApproxTokenizer
from dataopt.engine_sdk.models import Block

AI_DIR = "ai"
AI_NOTE = (
    "Rewritten by a language model. Numbers, inline code and mathematics, links and the "
    "Markdown structure were checked mechanically; the meaning was not verified. This "
    "result is never exported automatically; raw.md and the exported Markdown are unchanged."
)
AI_NOTE_MEANING_CHECKED = (
    "Rewritten by a language model. Numbers, inline code and mathematics, links and the "
    "Markdown structure were checked mechanically; the meaning was checked by a language "
    "model, which can miss changes. This result is never exported automatically; raw.md "
    "and the exported Markdown are unchanged."
)
_RAW_MARKDOWN = "raw.md"
_DOCUMENT_JSON = "document.json"


class ParagraphStatus(StrEnum):
    REWRITTEN = "rewritten"
    REJECTED = "rejected"
    """The answer failed a check; the original is kept."""
    FAILED = "failed"
    """The request failed; the original is kept."""
    NOT_SENT = "not_sent"
    """The run stopped (cancelled or a fatal error) before this paragraph."""


class ParagraphRecord(BaseModel):
    line: int
    """First line, 1-based, in the input Markdown."""
    end_line: int
    page: int | None = None
    status: ParagraphStatus
    reasons: list[str] = []
    before: str
    after: str | None = None
    """The model's answer with the kept parts restored (also when rejected)."""
    usage: Usage | None = None
    meaning: MeaningCheck | None = None
    """The meaning check, when the run asked for one and the answer reached it."""


class RunStatus(StrEnum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class AIRecord(BaseModel):
    task: str
    task_version: int
    provider: ProviderInfo
    started_at: datetime
    finished_at: datetime
    input: Literal["raw", "optimized"]
    input_sha256: str
    output_sha256: str
    status: RunStatus
    message: str | None = None
    paragraphs: list[ParagraphRecord] = []
    skipped: dict[str, int] = {}
    """Paragraphs never sent, by reason (``too_short``, ``table``, ...)."""
    counts: dict[str, int] = {}
    """Sent paragraphs by status."""
    usage: Usage = Usage()
    """Tokens as reported by the provider (measured), over all requests."""
    estimated_tokens_before: int
    """Local approximation of the input; an estimate, not measured API usage."""
    estimated_tokens_after: int
    meaning_checked: bool = False
    """Rewrites that passed the mechanical checks were also compared by the model."""
    prompt: str | None = None
    """The system prompt that was sent (absent in records older than custom prompts)."""
    custom_prompt: bool = False
    """The prompt was edited in settings rather than the task's default."""
    note: str = AI_NOTE


class AIResult(BaseModel):
    record: AIRecord
    text: str
    stale: bool
    """The input changed since the run (new conversion or optimization) or the task did."""


class AIInputError(RuntimeError):
    pass


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _paths(raw_dir: Path, task_id: str) -> tuple[Path, Path]:
    folder = raw_dir / AI_DIR
    return folder / f"{task_id}.md", folder / f"{task_id}.json"


def _read_input(raw_dir: Path) -> tuple[str, Literal["raw", "optimized"]]:
    optimized = read_optimized(raw_dir)
    if optimized is not None:
        return normalize_line_endings(optimized), "optimized"
    try:
        raw = (raw_dir / _RAW_MARKDOWN).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AIInputError(f"Cannot read the conversion in {raw_dir}: {exc}") from exc
    return normalize_line_endings(raw), "raw"


def _read_blocks(raw_dir: Path) -> list[Block]:
    try:
        document = json.loads((raw_dir / _DOCUMENT_JSON).read_text(encoding="utf-8"))
        return [Block.model_validate(b) for b in document.get("blocks", [])]
    except (OSError, ValueError, ValidationError, AttributeError):
        return []  # pages are then unknown, nothing else depends on them


def run_ai_task(
    raw_dir: Path,
    task: AITask,
    provider: LLMProvider,
    *,
    min_chars: int = 200,
    check_meaning: bool = False,
    max_failures: int = 3,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> AIResult:
    """Send the input's prose paragraphs one by one and store the checked result.

    ``max_failures`` failed requests in a row stop the run, as does a fatal provider
    error; paragraphs not reached are recorded as not sent. ``progress(done, total)``
    counts paragraphs to send. ``check_meaning`` sends every rewrite that passed the
    mechanical checks back to the provider for a meaning comparison (a second request).
    """
    started = datetime.now(UTC)
    text, source = _read_input(raw_dir)
    pages = OptimizeInput(text, _read_blocks(raw_dir))
    info = task.info()
    lines = text.split("\n")

    skipped: Counter[str] = Counter()
    to_send = []
    for paragraph in paragraphs(text):
        if paragraph.skip:
            skipped[paragraph.skip] += 1
        elif len(paragraph.text.strip()) < min_chars:
            skipped["too_short"] += 1
        else:
            to_send.append(paragraph)

    records: list[ParagraphRecord] = []
    replacements: dict[int, tuple[int, str]] = {}
    usage = Usage()
    status, message = RunStatus.COMPLETED, None
    failures = 0
    for done, paragraph in enumerate(to_send):
        record = ParagraphRecord(
            line=paragraph.start + 1,
            end_line=paragraph.end + 1,
            page=pages.page_of(paragraph.start + 1),
            status=ParagraphStatus.NOT_SENT,
            before=paragraph.text,
        )
        records.append(record)
        if status is not RunStatus.COMPLETED:
            continue
        if cancel is not None and cancel():
            status, message = RunStatus.CANCELLED, "Cancelled."
            continue
        if progress is not None:
            progress(done, len(to_send))
        masked = mask(paragraph.text)
        try:
            completion = provider.complete(
                task.messages(masked.text), max_tokens=_budget(masked.text)
            )
        except ProviderError as exc:
            record.status, record.reasons = ParagraphStatus.FAILED, [exc.message]
            failures += 1
            if exc.fatal or failures >= max_failures:
                status, message = _failed(exc, max_failures)
            continue
        record.usage = completion.usage
        if completion.usage is not None:
            usage = usage + completion.usage
        answer = clean_answer(completion.text)
        record.after = unmask(answer, masked.kept) if answer else answer
        if completion.truncated:
            reasons = ["The answer was cut off at the output limit."]
        else:
            reasons = check_rewrite(masked, answer) or task.check(masked, answer)
        if not reasons and check_meaning:
            try:
                judged = provider.complete(
                    meaning_messages(masked.text, answer), max_tokens=MEANING_MAX_TOKENS
                )
            except ProviderError as exc:
                record.status = ParagraphStatus.FAILED
                record.reasons = [f"Meaning check failed: {exc.message}"]
                failures += 1
                if exc.fatal or failures >= max_failures:
                    status, message = _failed(exc, max_failures)
                continue
            if judged.usage is not None:
                usage = usage + judged.usage
            verdict, issues = parse_meaning(judged.text)
            record.meaning = MeaningCheck(verdict=verdict, issues=issues, usage=judged.usage)
            reasons = meaning_reasons(record.meaning)
        failures = 0
        if reasons:
            record.status, record.reasons = ParagraphStatus.REJECTED, reasons
        else:
            record.status = ParagraphStatus.REWRITTEN
            assert record.after is not None
            replacements[paragraph.start] = (paragraph.end, record.after)
    if progress is not None and status is RunStatus.COMPLETED:
        progress(len(to_send), len(to_send))

    output: list[str] = []
    index = 0
    while index < len(lines):
        if index in replacements:
            end, after = replacements[index]
            output.append(after)
            index = end + 1
        else:
            output.append(lines[index])
            index += 1
    result_text = "\n".join(output)

    tokenizer = ApproxTokenizer()
    ai_record = AIRecord(
        task=info.id,
        task_version=info.version,
        provider=provider.info(),
        started_at=started,
        finished_at=datetime.now(UTC),
        input=source,
        input_sha256=_sha256(text),
        output_sha256=_sha256(result_text),
        status=status,
        message=message,
        paragraphs=records,
        skipped=dict(skipped),
        counts=dict(Counter(r.status.value for r in records)),
        usage=usage,
        estimated_tokens_before=tokenizer.count(text),
        estimated_tokens_after=tokenizer.count(result_text),
        meaning_checked=check_meaning,
        prompt=task.prompt,
        custom_prompt=task.custom_prompt,
        note=AI_NOTE_MEANING_CHECKED if check_meaning else AI_NOTE,
    )
    markdown_path, record_path = _paths(raw_dir, info.id)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(markdown_path, result_text)
    # The record last: a result counts only when its record names it.
    atomic_write_text(record_path, ai_record.model_dump_json(indent=2))
    return AIResult(record=ai_record, text=result_text, stale=False)


def _failed(exc: ProviderError, max_failures: int) -> tuple[RunStatus, str]:
    """The run's status and message once a request failure stops it."""
    if exc.fatal:
        return RunStatus.FAILED, exc.message
    return RunStatus.FAILED, f"{max_failures} requests in a row failed; last: {exc.message}"


def _budget(text: str) -> int:
    """Output tokens for one answer: room for the paragraph unchanged, and some."""
    return max(64, 2 * ApproxTokenizer().count(text) + 32)


def read_ai_result(raw_dir: Path, task: AITask) -> AIResult | None:
    """The stored result of a task, or ``None`` when there is none or it is unreadable."""
    info = task.info()
    markdown_path, record_path = _paths(raw_dir, info.id)
    try:
        record = AIRecord.model_validate_json(record_path.read_bytes())
        text = markdown_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, ValidationError):
        return None
    if _sha256(text) != record.output_sha256:
        return None
    try:
        current, _ = _read_input(raw_dir)
        stale = _sha256(current) != record.input_sha256
    except AIInputError:
        stale = True
    used = record.prompt if record.prompt is not None else info.default_prompt
    stale = stale or record.task_version != info.version or used != task.prompt
    return AIResult(record=record, text=text, stale=stale)
