"""AI tasks: what a model is asked to do with one paragraph, and the task's own checks.

One task for now, ``compress``: say the same thing in fewer words. Planned tasks, which
fit the same shape but need more than one paragraph at a time:

- semantic deduplication: find paragraphs that repeat each other in other words and
  propose (never apply silently) which to drop;
- context optimization: shape a document for a given question or token budget.
"""

from __future__ import annotations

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
    """Changes when the prompt or the checks change: older results are then stale."""


class AITask(Protocol):
    def info(self) -> TaskInfo: ...

    def messages(self, text: str) -> list[Message]:
        """The request for one masked paragraph."""
        ...

    def check(self, before: Masked, after: str) -> list[str]:
        """Task-specific reasons to reject a (masked) answer, after the common checks."""
        ...


_COMPRESS_PROMPT = """\
You shorten one paragraph of a Markdown document so that it uses fewer tokens.

Rules:
- Keep every fact, number, name, term and condition. Do not add anything.
- Keep the language of the paragraph. Do not translate.
- Markers like ⟦0⟧ stand for code, formulas or links: copy each of them exactly once,
  unchanged.
- Keep Markdown list and quote markers at the start of lines, and keep it one paragraph.
- If the paragraph cannot be shortened without losing information, return it unchanged.

Answer with the shortened paragraph only: no explanation, no quotes, no code fence."""


class CompressTask:
    def info(self) -> TaskInfo:
        return TaskInfo(
            id="compress",
            name="Compress text",
            description=(
                "Rewrites prose paragraphs in fewer words. Numbers, inline code and "
                "mathematics, links and Markdown structure are checked; the meaning is not."
            ),
            version=1,
        )

    def messages(self, text: str) -> list[Message]:
        return [
            Message(role="system", content=_COMPRESS_PROMPT),
            Message(role="user", content=text),
        ]

    def check(self, before: Masked, after: str) -> list[str]:
        tokenizer = ApproxTokenizer()
        if tokenizer.count(after) >= tokenizer.count(before.text):
            return ["Not shorter."]
        return []


TASKS: dict[str, AITask] = {"compress": CompressTask()}
