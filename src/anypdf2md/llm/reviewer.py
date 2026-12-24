"""Selective, surgical, auditable vision LLM reviewer (--review)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Protocol

from anypdf2md.config.settings import LlmConfig
from anypdf2md.domain.models import (
    Document,
    IssueSeverity,
    Metadata,
    Page,
    QualityIssue,
    ReviewEdit,
)
from anypdf2md.llm.client import LlmConnectionError, OpenAICompatibleClient, extract_json_object
from anypdf2md.llm.page_renderer import PdfPageImageRenderer

_PAGE_REVIEW_SYSTEM_PROMPT = (
    "You are a strict academic PDF-to-Markdown conversion auditor. "
    "Compare the rendered PDF page image against the extracted Markdown for that page. "
    "NEVER rewrite, paraphrase, summarize, translate, or add commentary to the author's prose. "
    "ONLY propose minimal surgical find/replace fixes for genuine conversion errors: "
    "broken table cells/columns, garbled OCR words, lost math symbols (e.g., ✓/✗ or LaTeX), "
    "broken hyphenation across columns, or wrong figure/table captions. "
    'If the Markdown accurately matches the PDF image, return {"edits": []}. '
    "Respond ONLY with valid JSON matching: "
    '{"edits": [{"find": "exact substring in markdown", "replace": "corrected substring", '
    '"reason": "short explanation"}]}.'
)

_METADATA_SYSTEM_PROMPT = (
    "You are an academic bibliographic metadata verifier. "
    "Inspect the PDF first page image and current metadata JSON. "
    "Fill missing fields or fix obvious OCR mistakes in title, authors, year, journal, or doi, "
    "and suggest 3 to 6 concise lowercase kebab-case topic tags for Obsidian. "
    "Do NOT invent values that are not visible on the page or in the excerpt. "
    "Respond ONLY with valid JSON matching: "
    '{"title": "", "authors": [], "year": null, "journal": "", "doi": "", "tags": []}.'
)


class _PageImageProvider(Protocol):
    def render_page_png(self, pdf_path: object, page_number: int) -> bytes: ...


class SelectiveVisionLlmReviewer:
    """Reviews only flagged pages (tables, figures, low confidence, issues) with a vision LLM."""

    def __init__(
        self,
        config: LlmConfig,
        *,
        client: OpenAICompatibleClient | None = None,
        page_renderer: PdfPageImageRenderer | None = None,
        on_progress: Callable[[str], None] | None = None,
    ) -> None:
        self._config = config
        self._client = client or OpenAICompatibleClient(config)
        self._page_renderer = page_renderer or PdfPageImageRenderer(max_dim=config.image_max_dim)
        self._on_progress = on_progress

    def review(
        self,
        document: Document,
        issues: list[QualityIssue],
    ) -> tuple[Document, list[ReviewEdit]]:
        # Enforce privacy and verify local model availability up front
        self._client.ensure_privacy()
        active_model = self._client.resolve_model()
        if self._client.is_remote:
            document.warnings.append(
                f"Privacy: flagged pages (image and text) were sent to the external LLM API "
                f"'{self._client.host}' (llm.allow_remote_host = true)."
            )
            self._notify(f"PRIVACY: sending flagged pages to external API '{self._client.host}'")
        self._notify(f"LLM review started with model '{active_model}'")

        edits: list[ReviewEdit] = []

        # 1. Review and enrich metadata + Obsidian topic tags using page 1
        self._notify("Reviewing metadata and topic tags (page 1)...")
        try:
            edits.extend(self._review_metadata_and_tags(document))
        except LlmConnectionError as exc:
            document.warnings.append(f"LLM metadata review skipped: {exc}")

        # 2. Selectively review ONLY flagged pages (tables, figures, low confidence, issues)
        flagged_pages = self.select_pages_for_review(
            document,
            issues,
            max_pages=self._config.max_review_pages,
        )
        total_flagged = len(flagged_pages)
        for idx, page in enumerate(flagged_pages, start=1):
            self._notify(f"Reviewing flagged page {page.page_number} ({idx}/{total_flagged})...")
            try:
                page_edits = self._review_page(document, page, issues)
                edits.extend(page_edits)
            except LlmConnectionError as exc:
                document.warnings.append(f"LLM review skipped on page {page.page_number}: {exc}")

        return document, edits

    def _notify(self, message: str) -> None:
        if self._on_progress is not None:
            self._on_progress(message)

    @staticmethod
    def select_pages_for_review(
        document: Document,
        issues: list[QualityIssue],
        *,
        max_pages: int = 12,
    ) -> list[Page]:
        """Return only pages with tables, figures, low confidence, or non-INFO issues."""
        issue_pages = {
            issue.page_number
            for issue in issues
            if issue.page_number is not None and issue.severity != IssueSeverity.INFO
        }
        selected: list[Page] = []
        for page in document.pages:
            if (
                page.has_tables
                or page.has_figures
                or page.confidence < 0.85
                or page.page_number in issue_pages
            ):
                selected.append(page)
        return selected[: max(0, max_pages)]

    def _review_page(
        self,
        document: Document,
        page: Page,
        issues: list[QualityIssue],
    ) -> list[ReviewEdit]:
        if not page.markdown.strip():
            return []

        image_bytes = self._safe_render_page(document, page.page_number)
        page_issues = [i for i in issues if i.page_number == page.page_number]
        issue_summary = (
            "\n".join(f"- [{i.severity.value}] {i.code}: {i.message}" for i in page_issues)
            if page_issues
            else "None"
        )
        user_prompt = (
            f"Page {page.page_number} of {document.page_count}.\n"
            f"Detected quality issues on this page:\n{issue_summary}\n\n"
            "Extracted Markdown for this page:\n"
            "```markdown\n"
            f"{page.markdown[:12000]}\n"
            "```\n\n"
            "Return ONLY minimal surgical JSON edits for actual conversion errors visible in the "
            'PDF image, or {"edits": []} if none are needed.'
        )

        raw_response = self._client.chat_vision(
            system_prompt=_PAGE_REVIEW_SYSTEM_PROMPT,
            user_text=user_prompt,
            image_png_bytes=image_bytes,
        )
        data = extract_json_object(raw_response)
        raw_edits = data.get("edits")
        if not isinstance(raw_edits, list):
            return []

        applied: list[ReviewEdit] = []
        for item in raw_edits:
            if not isinstance(item, dict):
                continue
            find_text = str(item.get("find") or "")
            replace_text = str(item.get("replace") or "")
            reason = str(item.get("reason") or "Conversion fix").strip()
            if not self._is_safe_surgical_edit(page.markdown, find_text, replace_text):
                continue

            page.markdown = page.markdown.replace(find_text, replace_text, 1)
            if find_text in document.markdown:
                document.markdown = document.markdown.replace(find_text, replace_text, 1)
            page.char_count = len(page.markdown)

            applied.append(
                ReviewEdit(
                    page_number=page.page_number,
                    field_or_section="markdown",
                    reason=reason,
                    before=find_text,
                    after=replace_text,
                )
            )
        return applied

    def _review_metadata_and_tags(self, document: Document) -> list[ReviewEdit]:
        image_bytes = self._safe_render_page(document, 1)
        meta = document.metadata
        current_meta = {
            "title": meta.title,
            "authors": meta.authors,
            "year": meta.year,
            "journal": meta.journal,
            "doi": meta.doi,
        }
        user_prompt = (
            "Current extracted metadata JSON:\n"
            f"{json.dumps(current_meta, ensure_ascii=False, indent=2)}\n\n"
            "Opening text excerpt:\n"
            f"{document.markdown[:2500]}\n\n"
            "Verify/complete metadata visible on page 1 and suggest 3-6 topic tags."
        )

        raw_response = self._client.chat_vision(
            system_prompt=_METADATA_SYSTEM_PROMPT,
            user_text=user_prompt,
            image_png_bytes=image_bytes,
        )
        data = extract_json_object(raw_response)
        if not data:
            return []

        return self._apply_metadata_updates(meta, data)

    @staticmethod
    def _apply_metadata_updates(meta: Metadata, data: dict[str, object]) -> list[ReviewEdit]:
        edits: list[ReviewEdit] = []

        new_title = str(data.get("title") or "").strip()
        if new_title and not meta.title.strip():
            edits.append(
                ReviewEdit(
                    page_number=1,
                    field_or_section="metadata.title",
                    reason="Filled missing title from page 1",
                    before=meta.title,
                    after=new_title,
                )
            )
            meta.title = new_title

        raw_authors = data.get("authors")
        if isinstance(raw_authors, list) and not meta.authors:
            cleaned_authors = [str(a).strip() for a in raw_authors if str(a).strip()]
            if cleaned_authors:
                edits.append(
                    ReviewEdit(
                        page_number=1,
                        field_or_section="metadata.authors",
                        reason="Filled missing authors from page 1",
                        before=", ".join(meta.authors),
                        after=", ".join(cleaned_authors),
                    )
                )
                meta.authors = cleaned_authors

        raw_year = data.get("year")
        parsed_year: int | None = None
        if isinstance(raw_year, int):
            parsed_year = raw_year
        elif isinstance(raw_year, str) and raw_year.strip().isdigit():
            parsed_year = int(raw_year.strip())
        if parsed_year is not None and 1900 <= parsed_year <= 2100 and meta.year is None:
            edits.append(
                ReviewEdit(
                    page_number=1,
                    field_or_section="metadata.year",
                    reason="Filled missing publication year from page 1",
                    before=str(meta.year or ""),
                    after=str(parsed_year),
                )
            )
            meta.year = parsed_year

        new_journal = str(data.get("journal") or "").strip()
        if new_journal and not meta.journal.strip():
            edits.append(
                ReviewEdit(
                    page_number=1,
                    field_or_section="metadata.journal",
                    reason="Filled missing journal/venue from page 1",
                    before=meta.journal,
                    after=new_journal,
                )
            )
            meta.journal = new_journal

        new_doi = str(data.get("doi") or "").strip()
        if new_doi and not meta.doi.strip() and re.match(r"^10\.\d{4,9}/\S+$", new_doi):
            edits.append(
                ReviewEdit(
                    page_number=1,
                    field_or_section="metadata.doi",
                    reason="Filled missing DOI from page 1",
                    before=meta.doi,
                    after=new_doi,
                )
            )
            meta.doi = new_doi
            if not meta.url:
                meta.url = f"https://doi.org/{new_doi}"

        raw_tags = data.get("tags")
        if isinstance(raw_tags, list):
            sanitized_tags: list[str] = []
            seen: set[str] = set()
            for tag in raw_tags:
                norm = re.sub(r"[^a-z0-9/_-]+", "-", str(tag).strip().lower()).strip("-")
                if norm and norm not in seen:
                    seen.add(norm)
                    sanitized_tags.append(norm)
            if sanitized_tags:
                meta.extra["suggested_tags"] = sanitized_tags[:6]
                edits.append(
                    ReviewEdit(
                        page_number=1,
                        field_or_section="metadata.tags",
                        reason="Suggested topic tags from paper content",
                        before="",
                        after=", ".join(sanitized_tags[:6]),
                    )
                )

        return edits

    def _safe_render_page(self, document: Document, page_number: int) -> bytes | None:
        if not document.source_pdf.is_file():
            return None
        try:
            return self._page_renderer.render_page_png(document.source_pdf, page_number)
        except Exception:
            return None

    @staticmethod
    def _is_safe_surgical_edit(page_markdown: str, find_text: str, replace_text: str) -> bool:
        """Guardrail ensuring the LLM never rewrites whole pages or deletes large prose blocks."""
        if not find_text or find_text == replace_text:
            return False
        if find_text not in page_markdown:
            return False
        # Reject massive edits (> 40% of the page) to enforce anti-rewriting guarantee
        if len(find_text) > max(1200, int(len(page_markdown) * 0.4)):
            return False
        # Reject dropping substantial text to empty without replacement
        return not (len(find_text.strip()) > 40 and not replace_text.strip())
