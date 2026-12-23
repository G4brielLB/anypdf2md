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
    QualityIssue,
    ReviewEdit,
)
from anypdf2md.domain.protocols import PdfCompressor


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

        pdf_path, orig_bytes, final_bytes = self._handle_source_pdf(
            document.source_pdf,
            article_dir / f"{citekey}.pdf",
        )

        meta_path = article_dir / "meta.json"
        meta_payload = {
            "citekey": citekey,
            "source_pdf": str(document.source_pdf),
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

        if action == PdfAction.SYMLINK:
            if destination_pdf.exists() or destination_pdf.is_symlink():
                destination_pdf.unlink()
            destination_pdf.symlink_to(source_pdf.resolve())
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
            for warning in document.warnings:
                lines.append(f"- **[warning]** {warning}")
            for issue in issues:
                page_ref = f" (page {issue.page_number})" if issue.page_number is not None else ""
                lines.append(
                    f"- **[{issue.severity.value}]** `{issue.code}`{page_ref}: {issue.message}"
                )

        lines.extend(["", "## LLM Review Changes"])
        if not review_edits:
            lines.append("No LLM review edits applied.")
        else:
            for edit in review_edits:
                page_ref = f"page {edit.page_number}" if edit.page_number is not None else "global"
                lines.append(f"- **{page_ref} — {edit.field_or_section}**: {edit.reason}")

        lines.append("")
        return "\n".join(lines)
