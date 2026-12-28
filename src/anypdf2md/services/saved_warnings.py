"""Quality warnings kept in `meta.json`, so other programs can tell which pages have a problem."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any

from anypdf2md.domain.models import IssueSeverity, QualityIssue

_PAGE_PREFIX_RE = re.compile(r"Page (\d+): ")


@dataclass(frozen=True, slots=True)
class SavedWarning:
    """`page` is empty when the problem is about the whole document."""

    message: str
    severity: IssueSeverity = IssueSeverity.WARNING
    page: int | None = None
    code: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SavedWarning:
        page = data.get("page")
        return cls(
            message=str(data.get("message") or ""),
            severity=IssueSeverity(data.get("severity", IssueSeverity.WARNING)),
            page=page if isinstance(page, int) else None,
            code=str(data.get("code") or ""),
        )


def collect_warnings(
    conversion_warnings: Iterable[str], issues: Iterable[QualityIssue]
) -> list[SavedWarning]:
    """Join what the conversion itself reported with what the quality checkers found."""
    saved: list[SavedWarning] = []
    for text in conversion_warnings:
        match = _PAGE_PREFIX_RE.match(text)
        saved.append(
            SavedWarning(text[match.end() :], page=int(match[1])) if match else SavedWarning(text)
        )
    saved += [
        SavedWarning(issue.message, issue.severity, issue.page_number, issue.code)
        for issue in issues
    ]
    return saved


def read_warnings(meta: dict[str, Any]) -> list[SavedWarning] | None:
    """Return nothing when they were not recorded, which is different from having no warnings."""
    stored = meta.get("warnings")
    if not isinstance(stored, list):
        return None
    try:
        return [SavedWarning.from_dict(item) for item in stored]
    except (AttributeError, ValueError):
        return None
