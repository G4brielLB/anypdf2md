"""Filesystem writer producing the per-article Obsidian folder layout."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

from anypdf2md.config.settings import AppConfig, PdfAction
from anypdf2md.domain.models import (
    ConversionResult,
    Document,
    IssueSeverity,
    QualityIssue,
    ReviewEdit,
)
from anypdf2md.domain.protocols import PdfCompressor
from anypdf2md.services.file_hash import sha256_of_file


class FilesystemArticleWriter:
    """Writes `<output_root>/<citekey>/` with note, figures, PDF, meta.json, and report."""

    def __init__(
        self,
        config: AppConfig,
        pdf_compressor: PdfCompressor | None = None,
    ) -> None:
        self._config = config
        self._pdf_compressor = pdf_compressor

    def write(
        self,
        document: Document,
        citekey: str,
        note_markdown: str,
        issues: list[QualityIssue],
        review_edits: list[ReviewEdit],
        *,
        reviewed_by_llm: bool = False,
        html_content: str | None = None,
        output_root: Path | None = None,
    ) -> ConversionResult:
        base_dir = (
            output_root.expanduser()
            if output_root is not None
            else self._config.paths.resolve_output_root()
        )
        article_dir = base_dir / citekey
        figures_dir = article_dir / "figures"
        article_dir.mkdir(parents=True, exist_ok=True)
        figures_dir.mkdir(parents=True, exist_ok=True)

        note_path = article_dir / f"{citekey}.md"
        note_path.write_text(note_markdown, encoding="utf-8")

        html_path: Path | None = None
        if html_content is not None:
            html_path = article_dir / f"{citekey}.html"
            html_path.write_text(html_content, encoding="utf-8")

        for fig in document.figures:
            if fig.image_bytes:
                (figures_dir / fig.filename).write_bytes(fig.image_bytes)

        source_hash = sha256_of_file(document.source_pdf)
        pdf_path, orig_bytes, final_bytes = self._handle_source_pdf(
            document.source_pdf,
            article_dir / f"{citekey}.pdf",
        )

        meta_path = article_dir / "meta.json"
        meta_payload = {
            "citekey": citekey,
            "source_pdf": str(document.source_pdf),
            "source_sha256": source_hash,
            "backend": document.backend_name,
            "page_count": document.page_count,
            "figure_count": len(document.figures),
            "table_count": len(document.tables),
            "section_count": len(document.sections),
            "elapsed_seconds": round(document.elapsed_seconds, 3),
            "reviewed_by_llm": reviewed_by_llm,
            "pdf_original_bytes": orig_bytes,
            "pdf_final_bytes": final_bytes,
            "generated_at": datetime.now(UTC).isoformat(),
            "metadata": document.metadata.to_dict(),
        }
        meta_path.write_text(
            json.dumps(meta_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        report_path = article_dir / "conversion-report.md"
        report_markdown = self._build_report(
            citekey=citekey,
            document=document,
            issues=issues,
            review_edits=review_edits,
            orig_bytes=orig_bytes,
            final_bytes=final_bytes,
            reviewed_by_llm=reviewed_by_llm,
        )
        report_path.write_text(report_markdown, encoding="utf-8")

        return ConversionResult(
            citekey=citekey,
            document=document,
            output_dir=article_dir,
            note_path=note_path,
            meta_path=meta_path,
            report_path=report_path,
            html_path=html_path,
            pdf_path=pdf_path,
            figures_dir=figures_dir,
            issues=list(issues),
            review_edits=list(review_edits),
            reviewed_by_llm=reviewed_by_llm,
            pdf_original_bytes=orig_bytes,
            pdf_final_bytes=final_bytes,
        )

    def _handle_source_pdf(
        self,
        source_pdf: Path,
        destination_pdf: Path,
    ) -> tuple[Path | None, int, int]:
        action = self._config.conversion.pdf_action
        orig_bytes = source_pdf.stat().st_size if source_pdf.exists() else 0

        if action == PdfAction.NONE:
            return None, orig_bytes, 0

        source_pdf = source_pdf.resolve()
        if destination_pdf.is_symlink():
            destination_pdf.unlink()
        elif destination_pdf.exists() and destination_pdf.samefile(source_pdf):
            # Reconverting the PDF stored in this folder: it is the only copy, keep it as is
            return destination_pdf, orig_bytes, orig_bytes

        if action == PdfAction.SYMLINK:
            if destination_pdf.exists():
                destination_pdf.unlink()
            destination_pdf.symlink_to(source_pdf)
            return destination_pdf, orig_bytes, orig_bytes

        if self._config.conversion.compress_pdf and self._pdf_compressor is not None:
            orig_bytes, final_bytes = self._pdf_compressor.compress(source_pdf, destination_pdf)
            return destination_pdf, orig_bytes, final_bytes

        shutil.copy2(source_pdf, destination_pdf)
        return destination_pdf, orig_bytes, orig_bytes

    @staticmethod
    def _build_report(
        *,
        citekey: str,
        document: Document,
        issues: list[QualityIssue],
        review_edits: list[ReviewEdit],
        orig_bytes: int,
        final_bytes: int,
        reviewed_by_llm: bool,
    ) -> str:
        error_count = sum(1 for i in issues if i.severity == IssueSeverity.ERROR)
        warning_count = sum(1 for i in issues if i.severity == IssueSeverity.WARNING)
        info_count = sum(1 for i in issues if i.severity == IssueSeverity.INFO)

        lines: list[str] = [
            f"# Conversion Report — `{citekey}`",
            "",
            "## Summary",
            f"- **Source PDF**: `{document.source_pdf.name}`",
            f"- **Backend**: `{document.backend_name}`",
            f"- **Pages**: {document.page_count}",
            f"- **Figures extracted**: {len(document.figures)}",
            f"- **Tables detected**: {len(document.tables)}",
            f"- **Sections detected**: {len(document.sections)}",
            f"- **Elapsed time**: {document.elapsed_seconds:.2f}s",
            f"- **Quality issues**: {error_count} error(s), {warning_count} warning(s), "
            f"{info_count} info",
            f"- **LLM reviewed**: {'yes' if reviewed_by_llm else 'no'}",
        ]

        if orig_bytes > 0 and final_bytes > 0:
            saved = orig_bytes - final_bytes
            pct = (saved / orig_bytes) * 100.0
            lines.append(
                f"- **PDF size**: {orig_bytes / 1024:.1f} KB -> {final_bytes / 1024:.1f} KB "
                f"({pct:.1f}% saved)"
            )

        lines.extend(["", "## Quality Warnings & Issues"])
        if not issues and not document.warnings:
            lines.append("No quality issues reported.")
        else:
            severity_rank = {
                IssueSeverity.ERROR: 0,
                IssueSeverity.WARNING: 1,
                IssueSeverity.INFO: 2,
            }
            sorted_issues = sorted(
                issues,
                key=lambda i: (
                    severity_rank.get(i.severity, 3),
                    i.page_number if i.page_number is not None else 9999,
                    i.code,
                ),
            )
            for warning in document.warnings:
                lines.append(f"- **[warning]** `backend`: {warning}")
            for issue in sorted_issues:
                page_ref = (
                    f"Page {issue.page_number}" if issue.page_number is not None else "Global"
                )
                checker_tag = f" ({issue.checker})" if issue.checker else ""
                lines.append(
                    f"- **[{issue.severity.value}]** {page_ref} — `{issue.code}`{checker_tag}: "
                    f"{issue.message}"
                )

        # Highlight pages that qualify for selective local LLM vision review (Phase 5)
        issues_by_page: dict[int, int] = {}
        for issue in issues:
            if issue.page_number is not None and issue.severity != IssueSeverity.INFO:
                issues_by_page[issue.page_number] = issues_by_page.get(issue.page_number, 0) + 1

        flagged_rows: list[str] = []
        for page in document.pages:
            reasons: list[str] = []
            if page.has_tables:
                reasons.append("tables")
            if page.has_figures:
                reasons.append("figures")
            if page.confidence < 0.85:
                reasons.append(f"low-confidence ({page.confidence:.2f})")
            if page.page_number in issues_by_page:
                reasons.append(f"{issues_by_page[page.page_number]} issue(s)")
            if reasons:
                flagged_rows.append(
                    f"| {page.page_number} | {page.char_count} | {page.confidence:.2f} | "
                    f"{', '.join(reasons)} |"
                )

        lines.extend(["", "## Pages Flagged for Selective Review (`--review`)"])
        if not flagged_rows:
            lines.append("No pages flagged (all pages are high-confidence prose).")
        else:
            lines.extend(
                [
                    "| Page | Chars | Confidence | Reasons |",
                    "|---:|---:|---:|---|",
                    *flagged_rows,
                ]
            )

        lines.extend(["", "## LLM Review Changes"])
        if not review_edits:
            lines.append("No LLM review edits applied.")
        else:
            for edit in review_edits:
                page_ref = f"Page {edit.page_number}" if edit.page_number is not None else "Global"
                before_snip = edit.before.replace("\n", " ").strip()[:100]
                after_snip = edit.after.replace("\n", " ").strip()[:100]
                diff_part = (
                    f" (`{before_snip}` -> `{after_snip}`)" if before_snip or after_snip else ""
                )
                lines.append(
                    f"- **{page_ref} — `{edit.field_or_section}`**: {edit.reason}{diff_part}"
                )

        lines.append("")
        return "\n".join(lines)
