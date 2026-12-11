"""AI tasks: what a model is asked to do with one paragraph, and the task's own checks.

One task for now, ``compress``: say the same thing in fewer words. Planned tasks, which
fit the same shape but need more than one paragraph at a time:

- semantic deduplication: find paragraphs that repeat each other in other words and
  propose (never apply silently) which to drop;
- context optimization: shape a document for a given question or token budget.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel

from dataopt.core.ai.paragraphs import Masked
from dataopt.core.ai.providers import Message
from dataopt.core.tokens import ApproxTokenizer


class TaskInfo(BaseModel):
    id: str
    name: str
    description: str
    version: int
    """Changes when the default prompt or the checks change: older results are then stale."""
    default_prompt: str
    """The built-in system prompt; settings can replace it (``AISettings.prompts``)."""


class AITask(Protocol):
    def info(self) -> TaskInfo: ...

    @property
    def prompt(self) -> str:
        """The system prompt this task sends: the default or a custom one."""
        ...

    @property
    def custom_prompt(self) -> bool: ...

    def with_prompt(self, prompt: str | None) -> AITask:
        """The same task with a custom system prompt (``None``: the default)."""
        ...

    def messages(self, text: str) -> list[Message]:
        """The request for one masked paragraph."""
        ...

    def check(self, before: Masked, after: str) -> list[str]:
        """Task-specific reasons to reject a (masked) answer, after the common checks."""
        ...


_COMPRESS_PROMPT = """\
You shorten one paragraph of a Markdown document so that it uses fewer tokens.
Aim for about 25-30% fewer words. Ways to get there:
- Drop filler and hedging words ("in order to", "basically", "it is important to note").
- Merge sentences and clauses that share a subject.
- Prefer short forms: "30-60 mm" for "between 30 and 60 mm", "whole-core measurements"
  for "measurements on whole cores".

Rules:
- Keep every fact, number, unit, name, term and condition. Do not add anything.
- Keep what each statement claims: do not make it stronger, weaker or more general.
- Keep quantifiers and qualifiers exactly: "most", "some", "all", "every", "each", \
"often", "usually", "may", "should", "at least", "about". Never drop or swap them.
- Keep terms and descriptive phrases as written. Do not replace them with a paraphrase \
or a coined word ("members who cannot come in person" must not become "non-attendees").
- Copy garbled or unreadable text unchanged; never drop it.
- Keep the language of the paragraph. Do not translate.
- Markers like ⟦0⟧ stand for code, formulas or links: copy each of them exactly once,
  unchanged.
- Keep Markdown list and quote markers at the start of lines, and keep it one paragraph.

Example 1
Paragraph: The survey was sent out to a total of 412 households in the region, and out of \
those households, 268 of them sent back a response that was complete, which gives a \
response rate of 65%.
Answer: The survey went to 412 households in the region; 268 returned complete \
responses, a 65% response rate.

Example 2
Paragraph: When the cache is full, the function ⟦0⟧ is called in order to remove the \
entry that was used least recently, and after that the new entry is stored in its place.
Answer: When the cache is full, ⟦0⟧ removes the least recently used entry and stores \
the new one in its place.

Answer with the shortened paragraph only: no explanation, no quotes, no code fence."""


class CompressTask:
    def __init__(self, prompt: str | None = None) -> None:
        self._prompt = prompt

    @property
    def prompt(self) -> str:
        return self._prompt if self._prompt is not None else _COMPRESS_PROMPT

    @property
    def custom_prompt(self) -> bool:
        return self.prompt != _COMPRESS_PROMPT

    def with_prompt(self, prompt: str | None) -> CompressTask:
        return CompressTask(prompt)

    def info(self) -> TaskInfo:
        return TaskInfo(
            id="compress",
            name="Compress text",
            description=(
                "Rewrites prose paragraphs in fewer words. Numbers, inline code and "
                "mathematics, links and Markdown structure are checked; the meaning is not."
            ),
            version=3,
            default_prompt=_COMPRESS_PROMPT,
        )

    def messages(self, text: str) -> list[Message]:
        return [
            Message(role="system", content=self.prompt),
            Message(role="user", content=text),
        ]

    def check(self, before: Masked, after: str) -> list[str]:
        tokenizer = ApproxTokenizer()
        if tokenizer.count(after) >= tokenizer.count(before.text):
            return ["Not shorter."]
        return []


TASKS: dict[str, AITask] = {"compress": CompressTask()}
"""The tasks with their default prompts."""


def configured_task(task_id: str, prompts: Mapping[str, str]) -> AITask:
    """A task with the custom prompt from settings, if there is one (``KeyError`` if unknown)."""
    return TASKS[task_id].with_prompt(prompts.get(task_id))
