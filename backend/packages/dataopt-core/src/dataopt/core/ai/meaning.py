"""Optional meaning check: a second request asks the model to compare a rewrite with
its original.

It runs only on answers that passed the mechanical checks, and it is a heuristic: the
model that judges can miss a change (and is often the model that made it). A clear
"different" rejects the rewrite with the changes it named; an answer that is neither
"same" nor "different" rejects it too, so uncertainty is flagged rather than accepted.
"""

from __future__ import annotations

import re
from enum import StrEnum

from pydantic import BaseModel

from dataopt.core.ai.paragraphs import clean_answer
from dataopt.core.ai.providers import Message, Usage

MEANING_PROMPT = """\
You check whether a shortened paragraph still says the same thing as the original.

Compare them claim by claim. The rewrite is DIFFERENT if it does any of these:
- drops a fact, number, name, condition or qualifier ("most", "well", "at least", "each");
- adds a claim, detail or cause that the original does not state;
- makes a statement stronger or weaker ("should" -> "must", "may" -> "will", "most" -> all);
- changes what a word refers to, or attaches a number or condition to a different thing;
- replaces a term with one that means something else.

Shorter wording, merged sentences, dropped filler and symbols for words ("30-60" for
"between 30 and 60") are not changes. Markers like ⟦0⟧ are placeholders: ignore them.

Answer in this format and nothing else:
SAME
or
DIFFERENT
- <one short line per change>"""

MEANING_MAX_TOKENS = 256
_MAX_ISSUES = 5
_VERDICT = re.compile(r"^[\s*_#>`\"']*(SAME|DIFFERENT)\b", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")


class MeaningVerdict(StrEnum):
    SAME = "same"
    DIFFERENT = "different"
    UNCLEAR = "unclear"
    """The answer named neither; the rewrite is rejected."""


class MeaningCheck(BaseModel):
    verdict: MeaningVerdict
    issues: list[str] = []
    """The changes the model named (``different`` only)."""
    usage: Usage | None = None


def meaning_messages(before: str, after: str) -> list[Message]:
    """The request comparing one (masked) paragraph with its (masked) rewrite."""
    return [
        Message(role="system", content=MEANING_PROMPT),
        Message(role="user", content=f"ORIGINAL:\n{before}\n\nREWRITE:\n{after}"),
    ]


def parse_meaning(text: str) -> tuple[MeaningVerdict, list[str]]:
    """The verdict on the answer's first non-empty line, and the changes listed after it."""
    lines = [line for line in clean_answer(text).split("\n") if line.strip()]
    match = _VERDICT.match(lines[0]) if lines else None
    if match is None:
        return MeaningVerdict.UNCLEAR, []
    if match.group(1).upper() == "SAME":
        return MeaningVerdict.SAME, []
    issues = [_BULLET.sub("", line).strip() for line in lines[1:]]
    return MeaningVerdict.DIFFERENT, [i for i in issues if i][:_MAX_ISSUES]


def meaning_reasons(check: MeaningCheck) -> list[str]:
    """Why a checked rewrite is rejected (none when the model found it the same)."""
    if check.verdict is MeaningVerdict.SAME:
        return []
    if check.verdict is MeaningVerdict.UNCLEAR:
        return ["Meaning check gave no clear answer."]
    if not check.issues:
        return ["Meaning changed."]
    return ["Meaning changed: " + "; ".join(check.issues)]
