"""Results of quality checks, stored as ``quality.json`` next to ``raw.md``."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel


class CheckStatus(StrEnum):
    PASS = "pass"
    """Verified: nothing found."""
    WARN = "warn"
    """Something may be lost or changed; a person should look."""
    FAIL = "fail"
    """Substantial loss was found."""
    UNVERIFIABLE = "unverifiable"
    """The check had nothing to compare against (e.g. a scanned page) or could not run."""


_SEVERITY = {
    CheckStatus.PASS: 0,
    CheckStatus.UNVERIFIABLE: 1,
    CheckStatus.WARN: 2,
    CheckStatus.FAIL: 3,
}


def worst(statuses: list[CheckStatus]) -> CheckStatus:
    """The most severe status; ``unverifiable`` ranks above ``pass``, never below."""
    if not statuses:
        return CheckStatus.UNVERIFIABLE
    return max(statuses, key=_SEVERITY.__getitem__)


class Finding(BaseModel):
    """One thing a check flags. Nothing is corrected: findings are for people to review."""

    code: str
    status: CheckStatus
    message: str
    page: int | None = None
    """1-based source page, when the finding belongs to one."""
    excerpt: str | None = None
    """Source text the finding is about (from the PDF text layer), shortened."""


class PageCheck(BaseModel):
    page: int
    status: CheckStatus
    metrics: dict[str, float | int] = {}


class CheckResult(BaseModel):
    id: str
    title: str
    status: CheckStatus
    summary: str
    """One line for people, e.g. ``98.7% of the PDF text found``."""
    metrics: dict[str, float | int] = {}
    pages: list[PageCheck] = []
    findings: list[Finding] = []
    findings_truncated: int = 0
    """Findings left out to keep the report small."""


class QualityReport(BaseModel):
    qa_version: int
    """Bumped when checks change, so older reports can be told apart and re-run."""
    checked_at: datetime
    status: CheckStatus
    checks: list[CheckResult]

    def summary(self) -> QualitySummary:
        return QualitySummary(
            status=self.status,
            qa_version=self.qa_version,
            checks={check.id: check.status for check in self.checks},
            findings=sum(len(c.findings) + c.findings_truncated for c in self.checks),
        )


class QualitySummary(BaseModel):
    """What lists (queue, explorer) show about a file's quality report."""

    status: CheckStatus
    qa_version: int
    checks: dict[str, CheckStatus]
    findings: int
