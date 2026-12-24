"""Title selection shared by the paper and general document extractors."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document

_GENERIC_TITLE_RE = re.compile(
    r"^(?:microsoft\s+word|untitled|document|paper|article|slide|powerpoint|tex\s+output|"
    r"[a-z]+-\d+-\d+)",
    re.IGNORECASE,
)


def resolve_title(document: Document) -> str:
    """Keep the title embedded in the PDF, unless it is missing or was filled in by a tool."""
    title = document.metadata.title
    if _needs_better_title(title, document.source_pdf.stem):
        return _title_from_sections(document) or title
    return title


def _needs_better_title(current_title: str, pdf_stem: str) -> bool:
    cleaned = current_title.strip()
    if not cleaned or cleaned == pdf_stem:
        return True
    if _GENERIC_TITLE_RE.match(cleaned):
        return True
    return cleaned.lower().endswith((".pdf", ".doc", ".docx", ".tex"))


def _title_from_sections(document: Document) -> str:
    skip_titles = {"abstract", "introduction", "resumo", "contents", "table of contents"}
    for sec in document.sections[:5]:
        candidate = sec.title.strip()
        if (
            len(candidate) >= 10
            and candidate.lower().rstrip(".:") not in skip_titles
            and not re.match(r"^\d+\.?\s+", candidate)
        ):
            return candidate
    return document.metadata.title or document.source_pdf.stem
