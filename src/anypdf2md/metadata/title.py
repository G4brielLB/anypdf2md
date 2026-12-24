"""Title selection shared by the paper and general document extractors."""

from __future__ import annotations

import re

from anypdf2md.domain.models import Document

_GENERIC_TITLE_RE = re.compile(
    r"^(?:microsoft\s+word|untitled|document|paper|article|slide|powerpoint|tex\s+output|"
    r"[a-z]+-\d+-\d+)",
    re.IGNORECASE,
)

# A heading further down opens a section, it does not name the document
_OPENING_LENGTH = 800
_NOT_A_TITLE_RE = re.compile(
    r"(?:part|parte|section|seção|chapter|capítulo|step|question|questão)\b|"
    r"\W*\d{1,2}(?:º|st|nd|rd|th)?\W+(?:de\s+)?[a-zç]+\W+(?:de\s+)?\d{4}\W*$|"
    r"[a-z]+\s+\d{1,2},?\s+\d{4}\W*$|"
    r"(?:abstract|introduction|resumo|introdução|contents|table of contents|sumário|syllabus)\W*$",
    re.IGNORECASE,
)


def resolve_title(document: Document) -> str:
    """Keep the title embedded in the PDF, unless it is missing or was filled in by a tool."""
    title = document.metadata.title
    if _needs_better_title(title, document.source_pdf.stem):
        return _title_from_sections(document) or title
    return title


def resolve_general_title(document: Document) -> str:
    """Like `resolve_title`, but only trusts the first page, and prefers the filename to a guess.

    Reports, forms, and laws often open with a date or a form section instead of a title.
    """
    title = document.metadata.title
    is_guess = bool(document.sections) and title == document.sections[0].title
    if not is_guess and not _needs_better_title(title, document.source_pdf.stem):
        return title
    opening = document.markdown[:_OPENING_LENGTH]
    for section in document.sections:
        candidate = section.title.strip()
        letters = sum(char.isalpha() for char in candidate)
        if section.page_number != 1 or section.title not in opening:
            break
        is_label = candidate.endswith(":") or _NOT_A_TITLE_RE.match(candidate)
        if letters >= 5 and not is_label:
            return candidate
    return document.source_pdf.stem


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
